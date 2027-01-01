import json
import os
from uuid import uuid4

import numpy as np
import pandas as pd
from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.db.models import Q, Window
from django.db.models.functions import RowNumber
from django.forms.models import model_to_dict
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from . import analysis, data
from .agent import HISTORY_LIMIT, answer_question
from .forecast import forecast_next_7_days
from .forms import RecommendationDecisionForm
from .models import ChatConversation, RecommendationDecision


COLUMNS = ("date", "service", "resource", "cost_inr", "cpu_percent", "days_since_access")
MODELS = {
    "baseline": "Baseline",
    "linear_regression": "Linear Regression",
    "gradient_boosting": "Gradient Boosting",
}


def _read_upload(upload):
    if not upload or not upload.name.lower().endswith(".csv") or upload.size > 2 * 1024**2:
        raise ValueError("Choose a .csv file no larger than 2 MB.")
    try:
        df = pd.read_csv(upload.file, dtype=str, keep_default_na=False, engine="python")
    except ValueError:
        raise ValueError("Could not read the CSV. Check the encoding and row format.") from None
    if set(df.columns) != set(COLUMNS) or not isinstance(df.index, pd.RangeIndex):
        raise ValueError("Incorrect CSV columns. Use exactly the six columns listed below.")
    for column in COLUMNS:
        df[column] = df[column].str.strip()
        if column != "cpu_percent" and df[column].fillna("").eq("").any():
            raise ValueError(f"Missing value in {column}. Only cpu_percent may be blank.")

    if df.empty or not df["date"].str.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}").all():
        raise ValueError("Invalid date. Use YYYY-MM-DD.")
    if df["date"].max() > "9999-12-24" or df["date"].min() < "0001-01-01":
        raise ValueError("Dates must allow room for a seven-day forecast.")
    df["date"] = pd.to_datetime(df["date"], format="%Y-%m-%d", errors="coerce")
    if df["date"].isna().any():
        raise ValueError("Invalid date. Use YYYY-MM-DD.")
    for column in ("cost_inr", "cpu_percent", "days_since_access"):
        numbers = pd.to_numeric(df[column], errors="coerce")
        invalid = ~np.isfinite(numbers)
        if column == "cpu_percent":
            invalid &= df[column].ne("")
        if invalid.any():
            raise ValueError(f"Invalid number in {column}.")
        df[column] = numbers.astype(float)
    if df["date"].nunique() < 30:
        raise ValueError("Include at least 30 distinct days for forecasting.")
    return df


def _dashboard(df):
    daily = analysis.daily_cost(df)
    daily["date"] = daily["date"].dt.strftime("%Y-%m-%d")
    idle = analysis.find_idle_resources(df)
    forecast = forecast_next_7_days(df)
    return {
        "row_count": len(df),
        "total": analysis.total_cost(df),
        "start": daily["date"].iloc[0],
        "end": daily["date"].iloc[-1],
        "daily": daily.to_dict("records"),
        "services": analysis.cost_by_service(df).to_dict("records"),
        "idle": idle,
        "saving": round(sum(item["estimated_30_day_saving_inr"] for item in idle), 2),
        "databases": analysis.find_oversized_databases(df),
        "spikes": analysis.find_cost_spikes(df),
        "forecast": forecast,
        "winner": MODELS[forecast["winner"]],
        "scores": [(MODELS[key], score) for key, score in forecast["mae_inr"].items()],
    }


def _chat_label():
    # The provider is only known for certain after an answer, unless forced offline.
    return "Offline" if os.getenv("AGENT_OFFLINE") == "1" else "Groq / Offline"


def index(request):
    context = {
        "title": "Azure Optimization Agent",
        "chat_label": _chat_label(),
        "source": "Synthetic demo data",
        "demo": True,
        "columns": ", ".join(COLUMNS),
    }
    if request.method == "POST":
        upload = request.FILES.get("csv_file")
        try:
            df = _read_upload(upload)
        except ValueError as error:
            context["error"] = str(error)
        else:
            try:
                context.update(_dashboard(df))
            except (ValueError, ArithmeticError, TypeError):
                context["error"] = "Could not analyse this CSV. Check the dates and numeric ranges."
            else:
                context.update(source=upload.name, demo=False)

    if context["demo"]:
        try:
            df = analysis.load_data(settings.BASE_DIR / "data" / "azure_costs.csv")
        except FileNotFoundError:
            df = data.generate_demo_data()
        context.update(_dashboard(df))
    # Keep every current decision reachable even after it leaves the recent ten.
    ordering = ["-created_at", "-pk"]
    ranked = RecommendationDecision.objects.annotate(
        position=Window(
            RowNumber(), partition_by=["resource", "data_source"], order_by=ordering
        ),
        recency=Window(RowNumber(), order_by=ordering),
    )
    rows = list(ranked.filter(Q(recency__lte=10) | Q(position=1)))
    context["audit_entries"] = rows[:10]
    context["older_current"] = rows[10:]
    context["latest_decisions"] = {
        entry.resource: entry for entry in rows
        if entry.position == 1 and entry.data_source == context["source"]
    }
    for item in context["idle"]:
        item["latest"] = context["latest_decisions"].get(item["resource"])
    return render(request, "dashboard/home.html", context)


@require_POST
def decide(request):
    payload = request.POST
    if "change_id" in payload:
        # Only copy a current decision. Reuse its stored evidence and insert a new row.
        previous = RecommendationDecision.objects.filter(
            resource=payload.get("resource"), data_source=payload.get("data_source")
        ).first()
        if previous is None or str(previous.pk) != payload["change_id"]:
            return JsonResponse({"error": "This decision is out of date. Refresh the audit log."}, status=400)
        payload = model_to_dict(previous, fields=RecommendationDecisionForm.Meta.fields)
        payload["decision"] = "rejected" if previous.decision == "approved" else "approved"
    form = RecommendationDecisionForm(payload)
    if not form.is_valid():
        return JsonResponse({"errors": form.errors}, status=400)
    entry = form.save()
    messages.success(
        request,
        f"Decision recorded for {entry.resource}: {entry.decision}. Nothing was changed in Azure.",
    )
    return redirect("index")


def _conversations(request):
    # Use an opaque owner ID instead of storing a session cookie in the chat tables.
    return ChatConversation.objects.filter(session_key=request.session.get("chat_owner"))


@require_GET
def workspace_settings(request):
    try:
        demo = analysis.load_data(settings.BASE_DIR / "data" / "azure_costs.csv")
    except FileNotFoundError:
        demo = data.generate_demo_data()

    # A saved response tells us which provider actually answered, without a probe.
    latest = (_conversations(request).filter(messages__role="assistant")
              .order_by("-messages__pk").values_list("messages__mode", flat=True).first())
    return render(request, "dashboard/settings.html", {
        "title": "Settings · Azure Optimization Agent",
        "settings_page": True,
        "chat_label": _chat_label(),
        "last_provider": latest,
        "row_count": len(demo),
        "total": analysis.total_cost(demo),
    })


def _conversation(request, pk):
    if not isinstance(pk, (int, str)) or not str(pk).isascii() or not str(pk).isdigit():
        return None
    if len(str(pk)) > 19 or int(pk) > 2**63 - 1:
        return None
    return _conversations(request).filter(pk=pk).first()


def _missing_conversation():
    return JsonResponse({"error": "Conversation not found."}, status=404)


@require_GET
def chat_history(request):
    recent = _conversations(request).values("id", "title", "updated_at")[:50]
    return JsonResponse({"conversations": list(recent)})


@require_GET
def chat_detail(request, pk):
    thread = _conversation(request, pk)
    if thread is None:
        return _missing_conversation()
    turns = thread.messages.values("role", "content", "mode", "tools_used", "token_count", "created_at")
    return JsonResponse({"id": thread.pk, "title": thread.title, "messages": list(turns)})


@require_POST
def chat_delete(request, pk):
    thread = _conversation(request, pk)
    if thread is None:
        return _missing_conversation()
    thread.delete()
    return JsonResponse({"deleted": True})


@require_http_methods(["GET", "POST"])
def chat(request):
    if request.method == "GET":
        return render(request, "dashboard/workspace.html", {
            "full_chat": True,
            "title": "Azure Agent",
            "chat_label": _chat_label(),
        })
    try:
        payload = json.loads(request.body) if request.content_type == "application/json" else request.POST
    except (ValueError, RecursionError):
        return JsonResponse({"error": "Send valid JSON with a message."}, status=400)
    message = payload.get("message") if isinstance(payload, dict) else None
    if not isinstance(message, str) or not message.strip():
        return JsonResponse({"error": "Enter a message to ask the agent."}, status=400)
    message = message.strip()
    thread = None
    history = []
    if payload.get("conversation_id") is not None:
        thread = _conversation(request, payload["conversation_id"])
        if thread is None:
            return _missing_conversation()
        newest = thread.messages.order_by("-pk").values("role", "content")[:HISTORY_LIMIT]
        history = list(newest)[::-1]
    try:
        result = answer_question(message, history=history)
        # Keep network waits outside the transaction. Save both turns or neither.
        with transaction.atomic():
            if thread is None:
                owner = request.session.setdefault("chat_owner", uuid4().hex)
                thread = ChatConversation.objects.create(
                    session_key=owner, title=" ".join(message.split())[:60].rstrip()
                )
            else:
                thread.save(update_fields=["updated_at"])
            thread.messages.create(role="user", content=message, mode=result["mode"])
            thread.messages.create(
                role="assistant", content=result["answer"], mode=result["mode"],
                tools_used=result["tools_used"], token_count=result.get("token_count"),
            )
        return JsonResponse({**result, "conversation_id": thread.pk})
    except Exception:
        return JsonResponse({"error": "Chat is unavailable. Please try again."}, status=500)
