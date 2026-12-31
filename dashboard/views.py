import json

import numpy as np
import pandas as pd
from django.conf import settings
from django.contrib import messages
from django.db.models import Window
from django.db.models.functions import RowNumber
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from . import analysis, data
from .agent import answer_question
from .forecast import forecast_next_7_days
from .forms import RecommendationDecisionForm
from .models import RecommendationDecision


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


def index(request):
    context = {
        "title": "Azure Optimization Agent",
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
    # A card's latest decision may be older than the ten visible log entries.
    latest = RecommendationDecision.objects.filter(
        data_source=context["source"],
        resource__in=[item["resource"] for item in context["idle"]],
    ).annotate(
        position=Window(RowNumber(), partition_by="resource", order_by=["-created_at", "-pk"])
    ).filter(position=1)
    context["latest_decisions"] = {entry.resource: entry for entry in latest}
    for item in context["idle"]:
        item["latest"] = context["latest_decisions"].get(item["resource"])
    context["audit_entries"] = RecommendationDecision.objects.all()[:10]
    return render(request, "dashboard/home.html", context)


@require_POST
def decide(request):
    form = RecommendationDecisionForm(request.POST)
    if not form.is_valid():
        return JsonResponse({"errors": form.errors}, status=400)
    entry = form.save()
    messages.success(
        request,
        f"Decision recorded for {entry.resource}: {entry.decision}. Nothing was changed in Azure.",
    )
    return redirect("index")


@require_POST
def chat(request):
    try:
        payload = json.loads(request.body) if request.content_type == "application/json" else request.POST
    except (ValueError, RecursionError):
        return JsonResponse({"error": "Send valid JSON with a message."}, status=400)
    message = payload.get("message") if isinstance(payload, dict) else None
    if not isinstance(message, str) or not message.strip():
        return JsonResponse({"error": "Enter a message to ask the agent."}, status=400)
    try:
        return JsonResponse(answer_question(message.strip()))
    except Exception:
        return JsonResponse({"error": "Chat is unavailable. Please try again."}, status=500)
