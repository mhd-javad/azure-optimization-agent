import json

import pandas as pd
from django.conf import settings
from django.test import SimpleTestCase

from .analysis import investigate_spike, load_data


class SpikeInvestigationTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.df = load_data(settings.BASE_DIR / "data" / "azure_costs.csv")
        cls.daily = cls.df.groupby("date")["cost_inr"].sum().round(2)

    def prior_median(self, day):
        # Match the dashboard's half-paisa rounding using only earlier CSV rows.
        prior = self.daily[self.daily.index < day].tail(14)
        return round((prior * 100).round().median()) / 100

    def test_demo_spike_traces_excess_to_service_and_resource(self):
        result = investigate_spike(self.df, "01-12-2026")
        json.dumps(result, allow_nan=False)
        self.assertTrue(result["is_spike"])
        self.assertEqual(result["date"], "2026-12-01")
        self.assertEqual(result["cost_inr"], 4444.53)
        self.assertAlmostEqual(result["ratio"], 1.71, places=2)

        period = pd.date_range("2026-12-01", "2026-12-03")
        extras = {
            day.date().isoformat(): round(self.daily[day] - self.prior_median(day), 2)
            for day in period
        }
        self.assertEqual(result["previous_14_day_median_inr"], self.prior_median(period[0]))
        self.assertEqual(result["extra_cost_inr"], extras["2026-12-01"])

        costs = self.df[self.df["resource"] == "openai-main"].set_index("date")["cost_inr"]
        normal = costs.loc["2026-11-24":"2026-11-30"].mean()
        actual = costs[period[0]]
        change = actual - normal
        service = result["service_changes"][0]
        self.assertEqual(service["service"], "Azure OpenAI")
        self.assertEqual(service["change_inr"], round(change, 2))
        self.assertEqual(service["change_pct"], round(100 * change / normal, 2))
        share = 100 * change / extras["2026-12-01"]
        self.assertEqual(result["top_service_share_pct"], round(share, 2))
        resource = result["top_resource"]
        self.assertEqual(resource["resource"], "openai-main")
        self.assertEqual(resource["cost_inr"], actual)
        self.assertEqual(resource["normal_inr"], round(normal, 2))
        self.assertEqual(resource["change_inr"], round(change, 2))
        self.assertEqual(resource["multiple"], round(actual / normal, 2))

        phases = {
            "before": pd.date_range("2026-11-28", "2026-11-30"),
            "during": period,
            "after": pd.date_range("2026-12-04", "2026-12-06"),
        }
        for phase, days in phases.items():
            expected = {day.date().isoformat(): costs[day] for day in days}
            self.assertEqual(result["timeline"][phase], expected)
        conclusion = result["conclusion"]
        self.assertEqual(conclusion["cause_service"], "Azure OpenAI")
        self.assertEqual(conclusion["cause_resource"], "openai-main")
        self.assertEqual(conclusion["extra_cost_per_day_inr"], extras)
        self.assertEqual(conclusion["duration_days"], 3)
        self.assertEqual(conclusion["returned_to_normal"], "2026-12-04")

    def test_default_is_largest_spike_and_uses_the_whole_period(self):
        result = investigate_spike(self.df)
        self.assertEqual(result["date"], self.daily.idxmax().date().isoformat())
        self.assertEqual(result["cost_inr"], self.daily.max())
        self.assertEqual(result["conclusion"]["duration_days"], 3)
        self.assertEqual(result["timeline"], investigate_spike(self.df, "2026-12-01")["timeline"])

    def test_normal_day_has_a_comparison_without_attribution(self):
        day = pd.Timestamp("2026-11-30")
        result = investigate_spike(self.df, day)
        self.assertFalse(result["is_spike"])
        self.assertTrue(result["message"])
        self.assertEqual(result["cost_inr"], self.daily[day])
        self.assertEqual(result["previous_14_day_median_inr"], self.prior_median(day))
        self.assertEqual(result["ratio"], round(self.daily[day] / self.prior_median(day), 2))
        self.assertNotIn("conclusion", result)

    def test_largest_increase_can_come_from_a_cheaper_resource(self):
        steady = pd.DataFrame({
            "date": pd.date_range("2026-01-01", periods=15),
            "service": "Compute", "resource": "steady", "cost_inr": 100,
        })
        rising = steady.assign(resource="rising", cost_inr=[1] * 14 + [81])
        result = investigate_spike(pd.concat([steady, rising], ignore_index=True))
        self.assertEqual(result["top_resource"]["resource"], "rising")
        self.assertEqual(result["top_resource"]["change_inr"], 80)
        self.assertEqual(result["timeline"]["after"], {})
        self.assertIsNone(result["conclusion"]["returned_to_normal"])

    def test_zero_baseline_has_no_infinite_ratios(self):
        df = pd.DataFrame({
            "date": pd.date_range("2026-01-01", periods=15),
            "service": "Storage", "resource": "archive", "cost_inr": [0] * 14 + [50],
        })
        result = investigate_spike(df)
        self.assertTrue(result["is_spike"])
        self.assertIsNone(result["ratio"])
        self.assertIsNone(result["service_changes"][0]["change_pct"])
        self.assertIsNone(result["top_resource"]["multiple"])
        json.dumps(result, allow_nan=False)
