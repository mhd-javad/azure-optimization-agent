"""Read-only chat tools for synthetic Azure demo costs."""

import asyncio
import os
import re

from asgiref.sync import async_to_sync
from django.conf import settings
from dotenv import load_dotenv

from . import analysis, data
from .forecast import forecast_next_7_days
from .templatetags.dashboard_format import display_date, inr


INSTRUCTIONS = """You are the Azure Optimization Agent. This demo dataset is synthetic.
For every number about this dataset, call the appropriate tool and use only its
results. Never invent figures. Savings are upper estimates requiring human
confirmation that the resource is unused. Oversized databases are for review
only, with no saving claimed. Answer general Azure and machine learning questions
normally without tools. Keep answers short and clear. Write dates as DD-MM-YYYY
and money in Indian rupees (₹)."""


def _dataset(df):
    if df is not None:
        return df
    try:
        return analysis.load_data(settings.BASE_DIR / "data" / "azure_costs.csv")
    except FileNotFoundError:
        return data.generate_demo_data()


def get_total_cost(df=None):
    """Get total cost in INR across all recorded days."""
    return {"total_cost_inr": analysis.total_cost(_dataset(df))}


def get_cost_by_service(df=None):
    """List service costs in INR, highest first."""
    return analysis.cost_by_service(_dataset(df)).to_dict("records")


def get_idle_resources(df=None):
    """List idle resources and the upper estimate of potential 30-day savings."""
    resources = analysis.find_idle_resources(_dataset(df))
    return {
        "resources": resources,
        "estimated_30_day_saving_inr": round(
            sum(item["estimated_30_day_saving_inr"] for item in resources), 2
        ),
        "notice": "Upper estimate only. A human must confirm each resource is unused.",
    }


def get_oversized_databases(df=None):
    """List databases for sizing review only. No savings are claimed."""
    return analysis.find_oversized_databases(_dataset(df))


def get_cost_spikes(df=None):
    """List spike dates, daily costs, previous 14-day medians and ratios."""
    return analysis.find_cost_spikes(_dataset(df))


def get_forecast(df=None):
    """Get the next seven daily forecasts, total, winning model and test errors."""
    return forecast_next_7_days(_dataset(df))


TOOLS = (
    get_total_cost, get_cost_by_service, get_idle_resources,
    get_oversized_databases, get_cost_spikes, get_forecast,
)

PROVIDERS = (
    ("groq", "https://api.groq.com/openai/v1", "openai/gpt-oss-120b"),
    ("gemini", "https://generativelanguage.googleapis.com/v1beta/openai/", "gemini-3.8-flash"),
)


async def _run_provider(question, df, url, key, model, used):
    # Offline requests never need to initialise a provider SDK.
    from agent_framework import Agent, tool
    from agent_framework.openai import OpenAIChatCompletionClient
    from openai import AsyncOpenAI

    def bind(function):
        # Only expose a zero-argument tool. The caller controls the dataset.
        @tool(name=function.__name__, description=function.__doc__)
        def invoke():
            result = function(df)
            used.append(function.__name__)
            return result

        return invoke

    async with asyncio.timeout(20), AsyncOpenAI(
        api_key=key, base_url=url, timeout=15, max_retries=0
    ) as sdk:
        client = OpenAIChatCompletionClient(
            model=model, async_client=sdk, instruction_role="system"
        )
        async with Agent(
            client=client,
            name="AzureOptimizationAgent",
            instructions=INSTRUCTIONS,
            tools=[bind(function) for function in TOOLS],
        ) as agent:
            response = await agent.run(question)
            return response.text


def answer_question(question, df=None):
    """Answer against one dataset, keeping provider credentials out of tool inputs."""
    if os.getenv("AGENT_OFFLINE") != "1":
        load_dotenv(settings.BASE_DIR / ".env", override=False)
    if os.getenv("AGENT_OFFLINE") == "1":
        return _offline(question, df)

    for mode, url, default_model in PROVIDERS:
        key = os.getenv(f"{mode.upper()}_API_KEY", "").strip()
        if not key:
            continue
        model = os.getenv(f"{mode.upper()}_MODEL", "").strip() or default_model
        used = []
        try:
            answer = async_to_sync(_run_provider)(question, df, url, key, model, used)
            if answer and answer.strip() and key not in answer:
                return {"answer": answer.strip(), "mode": mode, "tools_used": used}
        except Exception:
            # Provider failures can contain private request details. Never echo them.
            continue
    return _offline(question, df)


def _offline(question, df):
    text = question.casefold()
    used = []

    def run(function):
        used.append(function.__name__)
        return function(df)

    if re.search(r"forecast|predict|next (week|7|seven)|\bmae\b|winning model", text):
        result = run(get_forecast)
        model = result["winner"].replace("_", " ").title()
        error = result["mae_inr"][result["winner"]]
        answer = (
            f"Seven-day forecast: {inr(result['forecast_total_inr'])}. "
            f"{model} won with a mean absolute error of {inr(error)} per day."
        )
    elif re.search(r"spike|anomal|unusual|surge", text):
        spikes = run(get_cost_spikes)
        lines = []
        for item in spikes:
            ratio = f"{item['ratio']:.2f}×" if item["ratio"] is not None else "undefined ratio"
            lines.append(
                f"{display_date(item['date'])} — {inr(item['cost_inr'])} "
                f"({ratio}, median {inr(item['previous_14_day_median_inr'])})"
            )
        answer = "Cost spikes against the prior 14-day median:\n" + "\n".join(lines)
        if not lines:
            answer = "No cost spikes found."
    elif re.search(r"oversiz|database|\bsql\b|right.?siz", text):
        rows = run(get_oversized_databases)
        lines = [
            f"{row['resource']} — {row['average_cpu_percent']}% average CPU, "
            f"{inr(row['average_daily_cost_inr'])} per day."
            for row in rows
        ]
        answer = "\n".join(lines + ["Review only. No savings claimed."])
        if not lines:
            answer = "No oversized databases found."
    elif re.search(r"idle|unused|inactive|sav(e|ing)|waste|low cpu|underutil|reduce costs", text):
        result = run(get_idle_resources)
        lines = []
        for item in result["resources"]:
            reason = (
                f"{item['average_cpu_percent']}% average CPU"
                if item["average_cpu_percent"] is not None
                else f"{item['days_since_access']} days since access"
            )
            lines.append(f"{item['resource']} — {reason}, {inr(item['estimated_30_day_saving_inr'])}")
        answer = "\n".join([
            f"Estimated 30-day saving: {inr(result['estimated_30_day_saving_inr'])}.",
            *lines, result["notice"],
        ])
    elif re.search(r"service|breakdown|break down|most expensive", text):
        answer = "\n".join(
            f"{row['service']} — {inr(row['cost_inr'])}" for row in run(get_cost_by_service)
        )
    elif re.search(r"total|overall|spen[dt]|how much|\bcosts?\b|\bbill\b", text):
        answer = f"Total cost: {inr(run(get_total_cost)['total_cost_inr'])}."
    elif re.search(r"\b(hi|hello|hey|greetings)\b|who are you|your name|what are you", text):
        answer = "Hello! I’m the Azure Optimization Agent. I can help explain synthetic demo costs."
    else:
        answer = (
            "Ask about total cost, cost by service, idle resources and savings, "
            "oversized databases, cost spikes or the seven-day forecast."
        )
    return {"answer": answer, "mode": "offline", "tools_used": used}
