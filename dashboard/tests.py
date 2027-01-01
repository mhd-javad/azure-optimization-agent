import json
import os
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, SimpleTestCase, TestCase
from django.urls import reverse

from . import agent
from .analysis import (
    cost_by_service,
    daily_cost,
    find_cost_spikes,
    find_idle_resources,
    find_oversized_databases,
    load_data,
    total_cost,
)
from .forecast import forecast_next_7_days
from .models import ChatConversation, ChatMessage, RecommendationDecision
from .templatetags.dashboard_format import inr


class HomePageTests(TestCase):
    def test_investigate_actions_are_for_demo_spikes_only(self):
        page = self.client.get("/")
        for day in ("01-12-2026", "02-12-2026", "03-12-2026"):
            self.assertContains(page, f'data-investigate="{day}"', count=1)
        self.assertContains(page, "Why did cost spike in December?")
        self.assertContains(page, "?v=15", count=3)
        csv = (settings.BASE_DIR / "data" / "azure_costs.csv").read_bytes()
        upload = self.client.post("/", {"csv_file": SimpleUploadedFile("uploaded.csv", csv)})
        self.assertContains(upload, "₹4,444.53")
        self.assertNotContains(upload, "data-investigate=")

    def test_home_page_loads(self):
        response = self.client.get(reverse("index"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Azure Optimization Agent")
        self.assertContains(response, "Synthetic demo data")
        self.assertContains(response, "₹2,33,028.46")
        self.assertContains(response, "₹11,788.36")
        self.assertContains(response, 'id="forecast-data"')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')

    def test_indian_currency(self):
        self.assertEqual(inr(12345678.9), "₹1,23,45,678.90")

    def test_missing_demo_csv(self):
        with self.settings(BASE_DIR=Path("missing-demo-directory")):
            response = self.client.get("/")
        self.assertContains(response, "₹2,33,028.46")

    def test_upload_requires_csrf_token(self):
        self.assertEqual(Client(enforce_csrf_checks=True).post("/").status_code, 403)


class UploadTests(TestCase):
    def setUp(self):
        self.df = pd.DataFrame({
            "date": pd.date_range("2026-01-01", periods=30),
            "service": "Storage",
            "resource": "archive",
            "cost_inr": 100,
            "cpu_percent": "",
            "days_since_access": 0,
        })

    def upload(self, df):
        csv = SimpleUploadedFile("archive.csv", df.to_csv(index=False).encode(), "text/csv")
        return self.client.post("/", {"csv_file": csv})

    def test_custom_picker_starts_without_a_selection(self):
        page = self.client.get("/")
        self.assertContains(page, '<label id="drop-zone" for="csv-file">')
        self.assertContains(page, "Drag your CSV here or click to browse")
        self.assertContains(page, "CSV only, maximum 2 MB, processed in memory")
        self.assertContains(page, 'class="visually-hidden" name="csv_file" accept=".csv" required')
        self.assertContains(page, '<button type="submit" id="analyse-csv" disabled>Analyse CSV</button>')

    def test_valid_upload_replaces_demo_for_one_request(self):
        response = self.upload(self.df)
        self.assertContains(response, "archive.csv")
        self.assertContains(response, "₹3,000.00")
        self.assertNotContains(response, "Synthetic demo data")
        self.assertEqual(response.context["forecast"]["winner"], "baseline")
        self.assertContains(self.client.get("/"), "Synthetic demo data")

    def test_missing_column_displays_error_and_demo(self):
        response = self.upload(self.df.drop(columns="service"))
        self.assertContains(response, "Incorrect CSV columns")
        self.assertContains(response, "₹2,33,028.46")

    def test_invalid_uploads(self):
        for df, message in [
            (self.df.iloc[:29], "30 distinct days"),
            (self.df.assign(date="bad"), "Invalid date"),
            (self.df.assign(cost_inr="inf"), "Invalid number"),
            (self.df.assign(cpu_percent="bad"), "Invalid number"),
        ]:
            with self.subTest(message=message):
                self.assertContains(self.upload(df), message)

    def test_file_limits(self):
        for name, content in [("wrong.txt", b"abc"), ("large.csv", b"x" * (3 * 1024**2))]:
            upload = SimpleUploadedFile(name, content)
            response = self.client.post("/", {"csv_file": upload})
            self.assertContains(response, "no larger than 2 MB")


class DecisionTests(TestCase):
    def setUp(self):
        self.url = reverse("decide")
        self.payload = {
            "resource": "vm-old-01",
            "service": "Virtual Machines",
            "decision": "approved",
            "estimated_saving_inr": "5321.91",
            "reason": "Average CPU was below 10%.",
            "data_source": "Synthetic demo data",
        }

    def test_approve_creates_record_and_redirects(self):
        response = self.client.post(self.url, self.payload)
        self.assertRedirects(response, "/", fetch_redirect_response=False)
        entry = RecommendationDecision.objects.get()
        for name, value in self.payload.items():
            expected = Decimal(value) if name == "estimated_saving_inr" else value
            self.assertEqual(getattr(entry, name), expected)
        self.assertIsNotNone(entry.created_at)
        self.assertContains(
            self.client.get("/"),
            "Decision recorded for vm-old-01: approved. Nothing was changed in Azure.",
        )

    def test_reject_keeps_approval_and_updates_card(self):
        self.client.post(self.url, self.payload)
        self.client.post(self.url, {**self.payload, "decision": "rejected"})
        entries = RecommendationDecision.objects.all()
        self.assertEqual(list(entries.values_list("decision", flat=True)), ["rejected", "approved"])
        # An evening decision in UTC falls on the next calendar day in India.
        entries.update(created_at=datetime(2026, 12, 31, 20, 15, tzinfo=UTC))
        page = self.client.get("/")
        self.assertContains(page, "Rejected on 01-01-2027")
        self.assertContains(page, "Date and time (IST)")
        self.assertContains(page, "01-01-2027 01:45:00")
        self.assertNotContains(page, "Approved on ")
        self.assertContains(page, 'value="approved"', count=2)
        self.assertContains(page, 'value="rejected"', count=2)

    def test_only_undecided_cards_have_buttons(self):
        self.client.post(self.url, self.payload)
        html = self.client.get("/").content.decode()
        decided = html.split("<h3>vm-old-01</h3>", 1)[1].split("</article>", 1)[0]
        self.assertIn('class="tag decision-status approved">Approved on ', decided)
        self.assertNotIn("<form", decided)
        undecided = html.split("<h3>vm-test-01</h3>", 1)[1].split("</article>", 1)[0]
        self.assertIn(">Approve</button>", undecided)
        self.assertIn(">Reject</button>", undecided)

    def test_log_change_appends_and_preserves_evidence(self):
        self.client.post(self.url, self.payload)
        original = RecommendationDecision.objects.values().get()
        page = self.client.get("/")
        self.assertContains(page, "Change to Rejected")
        self.assertContains(page, f'name="change_id" value="{original["id"]}"')
        change = {
            "resource": original["resource"], "data_source": original["data_source"],
            "change_id": original["id"],
        }
        response = self.client.post(self.url, change, follow=True)
        self.assertRedirects(response, "/")
        self.assertContains(response, "Decision recorded for vm-old-01: rejected.")
        self.assertContains(response, "Rejected on ")
        self.assertContains(response, "Change to Approved", count=1)
        self.assertNotContains(response, "Change to Rejected")
        newest, previous = RecommendationDecision.objects.values()
        self.assertEqual(previous, original)
        self.assertNotEqual(newest["id"], original["id"])
        self.assertEqual(newest["decision"], "rejected")
        for field in ("service", "reason", "resource", "estimated_saving_inr", "data_source"):
            self.assertEqual(newest[field], original[field])
        self.assertEqual(self.client.post(self.url, change).status_code, 400)
        self.assertEqual(RecommendationDecision.objects.count(), 2)

    def test_latest_change_is_scoped_to_resource_and_source(self):
        self.client.post(self.url, self.payload)
        self.client.post(self.url, {**self.payload, "data_source": "same-name.csv"})
        self.client.post(self.url, {**self.payload, "decision": "rejected"})
        page = self.client.get("/")
        self.assertContains(page, 'class="change-form"', count=2)
        self.assertContains(page, "Change to Approved", count=1)
        self.assertContains(page, "Change to Rejected", count=1)

    def test_invalid_inputs_save_nothing(self):
        for changes in [
            {"decision": "pending"}, {"resource": "  "}, {"estimated_saving_inr": "-1"},
            {"estimated_saving_inr": "bad"}, {"estimated_saving_inr": "NaN"},
            {"estimated_saving_inr": "0.001"}, {"estimated_saving_inr": "10000000000"},
        ]:
            with self.subTest(changes=changes):
                response = self.client.post(self.url, {**self.payload, **changes})
                self.assertEqual(response.status_code, 400)
                self.assertFalse(RecommendationDecision.objects.exists())

    def test_get_not_allowed(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)

    def test_csrf_and_audit_log(self):
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(client.post(self.url, self.payload).status_code, 403)
        self.assertFalse(RecommendationDecision.objects.exists())
        page = client.get("/")
        self.assertContains(page, "No decisions recorded yet.")
        response = client.post(self.url, {
            **self.payload, "csrfmiddlewaretoken": client.cookies["csrftoken"].value,
        })
        self.assertEqual(response.status_code, 302)
        html = client.get("/").content.decode()
        log = html.split('id="audit-log"', 1)[1].split("</section>", 1)[0]
        for value in ("vm-old-01", "Approved", "₹5,321.91", "Synthetic demo data"):
            self.assertIn(value, log)

    def test_card_status_survives_audit_limit(self):
        self.client.post(self.url, self.payload)
        for index in range(11):
            self.client.post(self.url, {**self.payload, "resource": f"other-{index}"})
        page = self.client.get("/")
        self.assertContains(page, "Approved on ")
        self.assertContains(page, "Older decisions still in effect")
        self.assertContains(page, 'aria-label="Change decision for vm-old-01 in Synthetic demo data"')
        self.assertEqual(
            [entry.resource for entry in page.context["audit_entries"]],
            [f"other-{index}" for index in range(10, 0, -1)],
        )

    def test_uploaded_decision_stays_with_its_source(self):
        df = pd.DataFrame({
            "date": pd.date_range("2026-01-01", periods=30),
            "service": "Virtual Machines", "resource": "vm-old-01",
            "cost_inr": 10, "cpu_percent": 5, "days_since_access": 0,
        })

        def upload():
            file = SimpleUploadedFile("my-costs.csv", df.to_csv(index=False).encode())
            return self.client.post("/", {"csv_file": file})

        page = upload()
        self.assertContains(page, 'name="data_source" value="my-costs.csv"')
        self.assertContains(page, 'name="estimated_saving_inr" value="300.00"')
        self.client.post(self.url, {
            **self.payload, "data_source": "my-costs.csv", "estimated_saving_inr": "300.00",
            "reason": page.context["idle"][0]["reason"],
        })
        self.assertEqual(RecommendationDecision.objects.get().data_source, "my-costs.csv")
        self.assertContains(upload(), "Approved on ")
        self.assertNotContains(self.client.get("/"), "Approved on ")


class CostSummaryTests(SimpleTestCase):
    def setUp(self):
        self.df = pd.DataFrame({
            "date": pd.to_datetime(["2026-12-02", "2026-12-01", "2026-12-01"]),
            "service": ["Storage", "Networking", "Storage"],
            "cost_inr": [10.25, 5.50, 2.75],
        })

    def test_total_cost(self):
        total = total_cost(self.df)
        self.assertIsInstance(total, float)
        self.assertEqual(total, 18.50)

    def test_daily_cost_groups_and_sorts_dates(self):
        daily = daily_cost(self.df)
        self.assertEqual(list(daily.columns), ["date", "cost_inr"])
        self.assertEqual(
            daily["date"].tolist(),
            [pd.Timestamp("2026-12-01"), pd.Timestamp("2026-12-02")],
        )
        self.assertEqual(daily["cost_inr"].tolist(), [8.25, 10.25])

    def test_cost_by_service_orders_largest_first(self):
        services = cost_by_service(self.df)
        self.assertEqual(list(services.columns), ["service", "cost_inr"])
        self.assertEqual(services["service"].tolist(), ["Storage", "Networking"])
        self.assertEqual(services["cost_inr"].tolist(), [13.00, 5.50])


class ResourceAnalysisTests(SimpleTestCase):
    def resource_data(self, rows):
        df = pd.DataFrame(rows, columns=[
            "date", "service", "resource", "cost_inr", "cpu_percent", "days_since_access",
        ])
        df["date"] = pd.to_datetime(df["date"])
        return df

    def test_idle_resources_use_last_30_days_and_latest_storage_access(self):
        df = self.resource_data([
            ("2026-12-01", "Virtual Machines", "idle", 500, 95, 0),
            ("2026-12-02", "Virtual Machines", "idle", 25, 6, 0),
            ("2026-12-31", "Virtual Machines", "idle", 35, 8, 0),
            ("2026-12-31", "Virtual Machines", "busy", 45, 75, 0),
            ("2026-12-31", "Virtual Machines", "at-limit", 30, 10, 0),
            ("2026-12-31", "Storage", "backup", 20, None, 90),
            ("2026-12-30", "Storage", "backup", 15, None, 89),
        ])

        idle = {item["resource"]: item for item in find_idle_resources(df)}
        self.assertEqual(set(idle), {"idle", "backup"})
        self.assertEqual(idle["idle"]["average_cpu_percent"], 7)
        self.assertIsNone(idle["idle"]["days_since_access"])
        self.assertIsNone(idle["backup"]["average_cpu_percent"])
        self.assertEqual(idle["backup"]["days_since_access"], 90)
        for resource, cost in [("idle", 60), ("backup", 35)]:
            self.assertEqual(idle[resource]["last_30_day_cost_inr"], cost)
            self.assertEqual(idle[resource]["estimated_30_day_saving_inr"], cost)

    def test_oversized_databases_require_low_cpu_and_high_daily_cost(self):
        df = self.resource_data([
            ("2026-12-01", "Databases", "review", 100, 95, 0),
            ("2026-12-02", "Databases", "review", 390, 18, 0),
            ("2026-12-31", "Databases", "review", 410, 20, 0),
            ("2026-12-31", "Databases", "busy", 500, 20, 0),
            ("2026-12-31", "Databases", "cheap", 399, 5, 0),
        ])

        candidates = find_oversized_databases(df)
        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertEqual(candidate["resource"], "review")
        self.assertEqual(candidate["average_cpu_percent"], 19)
        self.assertEqual(candidate["average_daily_cost_inr"], 400)
        self.assertEqual(candidate["last_30_day_cost_inr"], 800)
        self.assertNotIn("estimated_30_day_saving_inr", candidate)


class CostSpikeTests(SimpleTestCase):
    def test_spike_uses_previous_14_days_and_excludes_exact_threshold(self):
        # The median rises from 110 to 120, so 170 is a spike and 180 is not.
        df = pd.DataFrame({
            "date": pd.date_range("2026-12-01", periods=16),
            "cost_inr": [100] * 7 + [120] * 7 + [170, 180],
        })

        self.assertEqual(find_cost_spikes(df), [{
            "date": "2026-12-15",
            "cost_inr": 170,
            "previous_14_day_median_inr": 110,
            "ratio": 1.55,
        }])


class ForecastTests(SimpleTestCase):
    def setUp(self):
        # Synthetic costs rise by INR 1 per day for a single resource.
        self.df = pd.DataFrame({
            "date": pd.date_range("2026-01-01", periods=40),
            "resource": "demo-vm",
            "service": "Virtual Machines",
            "cost_inr": range(100, 140),
        })

    def test_forecast_dates_scores_and_total(self):
        result = forecast_next_7_days(self.df)
        self.assertEqual((result["train_days"], result["test_days"]), (26, 14))
        scores = result["mae_inr"]
        self.assertEqual(set(scores), {"baseline", "linear_regression", "gradient_boosting"})
        self.assertTrue(all(score >= 0 for score in scores.values()))
        self.assertIn(result["winner"], scores)
        self.assertEqual(scores[result["winner"]], min(scores.values()))
        # The previous seven actuals average exactly INR 4 below today's cost.
        self.assertEqual(scores["baseline"], 4.0)

        forecast = result["forecast"]
        self.assertEqual(len(forecast), 7)
        self.assertEqual(
            [day["date"] for day in forecast],
            pd.date_range("2026-02-10", periods=7).strftime("%Y-%m-%d").tolist(),
        )
        self.assertTrue(all(day["cost_inr"] >= 0 for day in forecast))
        self.assertAlmostEqual(
            result["forecast_total_inr"],
            sum(day["cost_inr"] for day in forecast),
            delta=0.01,
        )

    def test_baseline_wins_a_tie(self):
        result = forecast_next_7_days(self.df.assign(cost_inr=125.0))
        self.assertEqual(result["winner"], "baseline")
        self.assertEqual([day["cost_inr"] for day in result["forecast"]], [125.0] * 7)

    def test_minimum_history_counts_days_across_resources(self):
        short = self.df.iloc[:29]
        resources = pd.concat([short, short.assign(resource="second-vm")])
        with self.assertRaisesRegex(ValueError, "at least 30 days"):
            forecast_next_7_days(resources)


@patch.dict(os.environ, {"AGENT_OFFLINE": "1"})
class ChatTests(TestCase):
    def setUp(self):
        self.df = load_data(settings.BASE_DIR / "data" / "azure_costs.csv")

    def test_idle_saving(self):
        reply = agent.answer_question("Which resources are idle?")
        idle = find_idle_resources(self.df)
        total = sum(r["estimated_30_day_saving_inr"] for r in idle)
        self.assertIn("vm-old-01", reply["answer"])
        self.assertIn(inr(total), reply["answer"])
        self.assertIn("Upper estimate", reply["answer"])
        self.assertEqual(reply["tools_used"], ["get_idle_resources"])

    def test_forecast(self):
        reply = agent.answer_question("What is the forecast?")
        self.assertIn(inr(forecast_next_7_days(self.df)["forecast_total_inr"]), reply["answer"])

    def test_idle_follow_up(self):
        question = "Which resources are idle?"
        first = agent.answer_question(question, self.df)
        history = [
            {"role": "user", "content": question},
            {"role": "assistant", "content": first["answer"]},
        ]
        for follow_up in ["Tell me about the first one", "How much could that VM save?"]:
            result = agent.answer_question(follow_up, self.df, history=history)
            self.assertIn("vm-old-01", result["answer"])
            self.assertIn("₹5,321.91", result["answer"])
            self.assertNotIn("vm-test-01", result["answer"])
            self.assertIn("human", result["answer"])
            self.assertEqual(result["tools_used"], ["get_idle_resources"])

    def test_conversation_lifecycle(self):
        first = self.client.post("/chat/", {"message": "Idle resources?"}).json()
        pk = first["conversation_id"]
        self.assertEqual(ChatMessage.objects.count(), 2)
        second = self.client.post("/chat/", {
            "message": "The first one?", "conversation_id": pk,
        }, content_type="application/json").json()
        self.assertEqual(second["conversation_id"], pk)
        self.assertIn("₹5,321.91", second["answer"])
        items = self.client.get("/chat/history/").json()["conversations"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "Idle resources?")
        self.assertIn("updated_at", items[0])
        url = f"/chat/history/{pk}/"
        turns = self.client.get(url).json()["messages"]
        self.assertEqual([m["role"] for m in turns], ["user", "assistant"] * 2)
        self.assertEqual(turns[-1]["tools_used"], ["get_idle_resources"])
        self.assertEqual(self.client.get(url + "delete/").status_code, 405)
        self.assertEqual(self.client.post(url + "delete/").status_code, 200)
        self.assertFalse(ChatConversation.objects.exists())
        self.assertFalse(ChatMessage.objects.exists())
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.post(url + "delete/").status_code, 404)
        self.assertEqual(self.client.post("/chat/", {"message": "hi", "conversation_id": pk}).status_code, 404)

    def test_session_isolation_and_delete_csrf(self):
        pk = self.client.post("/chat/", {"message": "hello"}).json()["conversation_id"]
        url = f"/chat/history/{pk}/"
        other = Client()
        self.assertEqual(other.get("/chat/history/").json()["conversations"], [])
        self.assertEqual(other.get(url).status_code, 404)
        self.assertEqual(other.post(url + "delete/").status_code, 404)
        self.assertEqual(other.post("/chat/", {"message": "hey", "conversation_id": pk}).status_code, 404)
        self.assertEqual(Client(enforce_csrf_checks=True).post(url + "delete/").status_code, 403)
        self.assertTrue(ChatConversation.objects.filter(pk=pk).exists())

    def test_html_is_stored_and_returned_as_text(self):
        text = "<script>alert(1)</script>" + " hey" * 12
        pk = self.client.post("/chat/", {"message": text}).json()["conversation_id"]
        self.assertEqual(ChatMessage.objects.get(role="user").content, text)
        self.assertEqual(ChatConversation.objects.get().title, text[:60].rstrip())
        detail = self.client.get(f"/chat/history/{pk}/")
        self.assertEqual(detail.json()["messages"][0]["content"], text)
        self.assertNotContains(self.client.get("/"), "<script>alert(1)</script>")

    @patch("dashboard.views.answer_question", return_value={
        "answer": "Hello!", "mode": "groq", "tools_used": [], "token_count": 43,
    })
    def test_token_count_saved(self, fake):
        reply = self.client.post("/chat/", {"message": "Hello"}).json()
        self.assertEqual(reply["token_count"], 43)
        self.assertEqual(ChatMessage.objects.get(role="assistant").token_count, 43)

    def test_spikes(self):
        reply = agent.answer_question("List the spikes")
        self.assertIn("01-12-2026", reply["answer"])

    def test_offline_investigation_is_saved_with_its_evidence(self):
        reply = self.client.post("/chat/", {"message": "Why did cost spike on 01-12-2026?"}).json()
        self.assertEqual(reply["mode"], "offline")
        self.assertEqual(reply["tools_used"], ["investigate_spike"])
        for phrase in (
            "Synthetic demo data", "01-12-2026", "₹4,444.53", "Azure OpenAI", "openai-main",
            "**Before**", "**During**", "**After**", "**Conclusion**", "04-12-2026",
        ):
            self.assertIn(phrase, reply["answer"])
        self.assertNotIn("2026-", reply["answer"])
        saved = ChatMessage.objects.get(role="assistant")
        self.assertEqual(saved.content, reply["answer"])
        self.assertEqual(saved.tools_used, reply["tools_used"])

    def test_spike_questions_pick_the_requested_date_or_the_largest_spike(self):
        for question, expected in [
            ("What caused the spike on 1 Dec 2026?", "01-12-2026"),
            ("Why did cost spike in December?", "02-12-2026"),
            ("Explain the cost increase on December 3, 2026", "03-12-2026"),
            ("Investigate the spike on 03-12-2026", "03-12-2026"),
            ("Spike on 01-12-2026?", "01-12-2026"),
        ]:
            with self.subTest(question=question):
                reply = agent.answer_question(question, self.df)
                self.assertEqual(reply["tools_used"], ["investigate_spike"])
                self.assertIn(expected, reply["answer"].splitlines()[0])

    def test_normal_and_invalid_dates_do_not_fall_back_to_largest_spike(self):
        for day, phrase in [
            ("30-11-2026", "not a cost spike"),
            ("31-02-2026", "Invalid date"),
            ("01-01-2025", "No costs recorded"),
            ("24-09-2026", "Not enough history"),
        ]:
            with self.subTest(day=day):
                reply = agent.answer_question(f"Why did cost spike on {day}?", self.df)
                self.assertIn(phrase, reply["answer"])
                self.assertNotIn("openai-main", reply["answer"])

    def test_any_spikes_still_lists_all_three_days(self):
        reply = agent.answer_question("Any spikes?", self.df)
        self.assertEqual(reply["tools_used"], ["get_cost_spikes"])
        for line in (
            "01-12-2026 — ₹4,444.53 (1.71×",
            "02-12-2026 — ₹4,573.64 (1.75×",
            "03-12-2026 — ₹4,561.16 (1.74×",
        ):
            self.assertIn(line, reply["answer"])

    def test_other_routes_and_custom_data(self):
        df = self.df.iloc[:1].assign(cost_inr=31.5)
        for question in ["Total cost?", "Spend by service?"]:
            self.assertIn("₹31.50", agent.answer_question(question, df)["answer"])
        databases = agent.answer_question("Oversized databases?")
        self.assertIn("sql-main", databases["answer"])
        self.assertIn("No savings claimed", databases["answer"])
        self.assertIn("Azure Optimization Agent", agent.answer_question("Hello")["answer"])
        self.assertEqual(agent.answer_question("What can you do?")["tools_used"], [])
        for function in agent.TOOLS:
            json.dumps(function(self.df), allow_nan=False)

    def test_chat_json_and_form(self):
        url = reverse("chat")
        for response in [
            self.client.post(url, {"message": "Total cost?"}, content_type="application/json"),
            self.client.post(url, {"message": "Total cost?"}),
        ]:
            self.assertEqual(response.status_code, 200)
            result = response.json()
            self.assertEqual(result["mode"], "offline")
            self.assertEqual(result["tools_used"], ["get_total_cost"])
            self.assertIn(inr(total_cost(self.df)), result["answer"])

    def test_full_window_chat(self):
        response = self.client.get(reverse("chat"))
        self.assertEqual(response.status_code, 200)
        for hook in ("chat-form", "thread-list", "new-chat", "back-dashboard", "send-chat"):
            self.assertContains(response, f'id="{hook}"')
        self.assertContains(response, "Synthetic demo data")
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertNotContains(response, 'id="cost-chart"')
        self.assertFalse(ChatConversation.objects.exists())

    def test_full_window_post_keeps_json_contract(self):
        client = Client(enforce_csrf_checks=True)
        client.get(reverse("chat"))
        response = client.post(
            reverse("chat"), {"message": "Total cost?"}, content_type="application/json",
            HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
        )
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result["mode"], "offline")
        self.assertEqual(result["tools_used"], ["get_total_cost"])
        self.assertIn(inr(total_cost(self.df)), result["answer"])
        self.assertEqual(result["conversation_id"], ChatConversation.objects.get().pk)

    def test_bad_input_and_unsupported_method(self):
        self.assertEqual(self.client.put("/chat/").status_code, 405)
        for payload in ['{"message":"  "}', '[]', '{"message":3}', '{']:
            response = self.client.post("/chat/", payload, content_type="application/json")
            self.assertEqual(response.status_code, 400)
            self.assertIn("error", response.json())

    def test_csrf(self):
        client = Client(enforce_csrf_checks=True)
        payload = {"message": "Hello"}
        self.assertEqual(client.post("/chat/", payload).status_code, 403)
        page = client.get("/")
        self.assertContains(page, 'id="chat-form"')
        response = client.post(
            "/chat/", payload, content_type="application/json",
            HTTP_X_CSRFTOKEN=client.cookies["csrftoken"].value,
        )
        self.assertEqual(response.status_code, 200)

    @patch("dashboard.views.answer_question", side_effect=RuntimeError("private detail"))
    def test_generic_error(self, mocked):
        response = self.client.post("/chat/", {"message": "Hello"})
        self.assertEqual(response.status_code, 500)
        self.assertNotIn("private detail", response.json()["error"])


@patch.dict(os.environ, {
    "AGENT_OFFLINE": "0", "GROQ_API_KEY": "fake-groq", "GROQ_MODEL": "",
})
class ProviderTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(patch("dashboard.agent.load_dotenv"))
        self.pause = self.enterContext(patch("dashboard.agent.time.sleep"))

    @patch("dashboard.agent._run_provider", side_effect=[TimeoutError(), ("Retry answer", None)])
    def test_groq_timeout_retries_once(self, run):
        result = agent.answer_question("What is Azure?")
        self.assertEqual(result, {"answer": "Retry answer", "mode": "groq", "tools_used": []})
        self.assertEqual(run.await_count, 2)
        self.assertEqual(run.await_args.args[3], "openai/gpt-oss-120b")
        self.pause.assert_called_once()

    @patch("dashboard.agent._run_provider", side_effect=TimeoutError("private provider error"))
    def test_retry_fails(self, run):
        result = agent.answer_question("Total cost?")
        self.assertEqual(run.await_count, 2)
        self.assertEqual(result["mode"], "offline")
        self.assertEqual(result["tools_used"], ["get_total_cost"])
        self.assertNotIn("private", result["answer"])

    @patch.dict(os.environ, {"GROQ_MODEL": "test-model"})
    @patch("dashboard.agent._run_provider", return_value=("A simulated answer", None))
    def test_model_override(self, run):
        result = agent.answer_question("What is MAE?")
        self.assertEqual(result["mode"], "groq")
        run.assert_awaited_once()
        self.assertEqual(run.await_args.args[3], "test-model")

    def test_wrapped_http_errors_retry_only_server_failures(self):
        for status, attempts in [(429, 1), (401, 1), (403, 1), (503, 2)]:
            error = RuntimeError("private error")
            error.status_code = status
            wrapped = RuntimeError("framework", error)
            with self.subTest(status=status), patch("dashboard.agent._run_provider", side_effect=wrapped) as run:
                self.assertEqual(agent.answer_question("Hi")["mode"], "offline")
                self.assertEqual(run.await_count, attempts)

    def test_unsupported_amounts_are_rejected(self):
        self.assertFalse(agent._grounded("₹400.00", []))
        self.assertFalse(agent._grounded("₹400.00", ['{"total":100}']))
        self.assertTrue(agent._grounded("₹1,200.00", ['{"total":1200.0}']))

    def test_usage_is_optional(self):
        self.assertIsNone(agent._token_count(object()))

        class Response:
            usage_details = {"input_token_count": 34, "output_token_count": 12}

        self.assertEqual(agent._token_count(Response()), 46)

    def test_rate_limit_does_not_retry_in_framework_or_sdk(self):
        import httpx2

        requests = []

        async def rate_limited(client, request, **kwargs):
            requests.append(request)
            return httpx2.Response(429, request=request, json={"error": {"message": "quota"}})

        with (
            patch("httpx2.AsyncClient.send", rate_limited),
            patch("asyncio.BaseEventLoop.create_connection", side_effect=AssertionError),
        ):
            result = agent.answer_question("Total cost?", pd.DataFrame({"cost_inr": [31.5]}))
        self.assertEqual(len(requests), 1)
        self.assertEqual(result["mode"], "offline")
        self.assertIn("₹31.50", result["answer"])
        self.pause.assert_not_called()

    @patch.dict(os.environ, {"GROQ_API_KEY": ""})
    @patch("dashboard.agent._run_provider")
    def test_no_keys(self, run):
        self.assertEqual(agent.answer_question("hello")["mode"], "offline")
        run.assert_not_called()

    @patch.dict(os.environ, {"AGENT_OFFLINE": "1"})
    @patch("dashboard.agent._run_provider")
    def test_force_offline(self, run):
        self.assertEqual(agent.answer_question("hello")["mode"], "offline")
        run.assert_not_called()

    def simulated_completions(self, tool_name, answer):
        import httpx2

        requests = []

        async def fake_send(client, request, **kwargs):
            requests.append(json.loads(request.content))
            if len(requests) == 1:
                message = {
                    "role": "assistant",
                    "tool_calls": [{
                        "id": "call_test", "type": "function",
                        "function": {"name": tool_name, "arguments": "{}"},
                    }],
                }
                reason = "tool_calls"
            else:
                message = {"role": "assistant", "content": answer}
                reason = "stop"
            return httpx2.Response(200, request=request, json={
                "id": "test", "object": "chat.completion", "created": 1,
                "model": requests[-1]["model"],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                "choices": [{"index": 0, "message": message, "finish_reason": reason}],
            })

        self.enterContext(patch("httpx2.AsyncClient.send", fake_send))
        self.enterContext(patch("asyncio.BaseEventLoop.create_connection", side_effect=AssertionError))
        return requests

    def test_framework_investigates_with_one_tool_call(self):
        requests = self.simulated_completions(
            "investigate_spike",
            "On 2026-12-01, cost was ₹4,444.53. Azure OpenAI's openai-main rose from "
            "₹920.38 the day before to ₹2,703.79. It returned to ₹921.52 on 2026-12-04.",
        )
        with patch.object(agent.analysis, "investigate_spike", wraps=agent.analysis.investigate_spike) as run:
            result = agent.answer_question("Why did cost spike on 01-12-2026?")
        run.assert_called_once()
        self.assertEqual(result["mode"], "groq")
        self.assertEqual(result["tools_used"], ["investigate_spike"])
        self.assertIn("Synthetic demo data", result["answer"])
        self.assertIn("01-12-2026", result["answer"])
        self.assertIn("04-12-2026", result["answer"])
        self.assertEqual(len(requests), 2)
        self.assertEqual([t["function"]["name"] for t in requests[0]["tools"]], ["investigate_spike"])
        self.assertEqual(requests[0]["tool_choice"], "required")
        self.assertFalse(requests[0]["parallel_tool_calls"])
        self.assertEqual(requests[1]["tool_choice"], "none")
        evidence = json.loads(requests[1]["messages"][-1]["content"])
        self.assertEqual(evidence["date"], "2026-12-01")
        self.assertEqual(evidence["conclusion"]["cause_resource"], "openai-main")
        self.assertEqual(set(evidence["timeline"]), {"before", "during", "after"})

    def test_unsupported_spike_amount_reuses_calculation_for_offline_reply(self):
        self.simulated_completions("investigate_spike", "The spike cost ₹99,999.99.")
        with patch.object(agent.analysis, "investigate_spike", wraps=agent.analysis.investigate_spike) as run:
            result = agent.answer_question("What caused the spike on 1 Dec 2026?")
        run.assert_called_once()
        self.assertEqual(result["mode"], "offline")
        self.assertEqual(result["tools_used"], ["investigate_spike"])
        self.assertIn("₹4,444.53", result["answer"])
        self.assertNotIn("₹99,999.99", result["answer"])

    def test_framework_calls_bound_tool_with_simulated_completions(self):
        requests = self.simulated_completions("get_total_cost", "Total cost is ₹42.50.")
        df = pd.DataFrame({"cost_inr": [20, 22.5]})
        history = [{"role": role, "content": str(i) * 600}
                   for i in range(4) for role in ("user", "assistant")]
        result = agent.answer_question("Total cost?", df, history=history)
        self.assertEqual(result["mode"], "groq")
        self.assertEqual(result["answer"], "Total cost is ₹42.50.")
        self.assertEqual(result["tools_used"], ["get_total_cost"])
        self.assertEqual(len(requests), 2)
        self.assertEqual(result["token_count"], 30)
        recent = requests[0]["messages"][1:-1]
        self.assertEqual(len(recent), 6)
        self.assertEqual(recent[0]["content"], "1" * 500)
        self.assertEqual(recent[-1]["content"], "3" * 500)
        self.assertEqual(len(requests[0]["tools"]), 7)
        for item in requests[0]["tools"]:
            self.assertNotIn("df", item["function"]["parameters"].get("properties", {}))
        self.assertIn("42.5", str(requests[1]["messages"][-1]))


class SettingsPageTests(TestCase):
    @patch.dict(os.environ, {"AGENT_OFFLINE": "1"})
    def test_demo_settings_are_read_only(self):
        page = self.client.get(reverse("settings"))
        for value in ("Synthetic demo data", "630 records", "₹2,33,028.46", "Offline",
                      "Email alerts", 'href="/#upload"', 'id="ask-agent"', 'id="chat-form"'):
            self.assertContains(page, value)
        self.assertNotContains(page, "GROQ_API_KEY")
        self.assertEqual(self.client.post("/settings/").status_code, 405)
        self.assertFalse(ChatConversation.objects.exists())

    @patch.dict(os.environ, {"AGENT_OFFLINE": "0"})
    @patch("dashboard.views.answer_question", return_value={
        "answer": "Hello", "mode": "groq", "tools_used": [],
    })
    def test_last_provider_is_session_scoped(self, mock):
        self.client.post("/chat/", {"message": "Hello"})
        self.assertEqual(self.client.get("/settings/").context["last_provider"], "groq")
        self.assertIsNone(Client().get("/settings/").context["last_provider"])
        mock.assert_called_once()

    def test_settings_navigation(self):
        self.assertContains(self.client.get("/"), 'href="/settings/"')
        self.assertContains(self.client.get("/settings/"), 'aria-current="page"')
