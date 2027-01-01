"""Read-only chat tools for synthetic Azure demo costs."""

import asyncio
import json
import os
import re
import time
from decimal import Decimal
from functools import cache

from asgiref.sync import async_to_sync
from django.conf import settings
from dotenv import load_dotenv

from . import analysis, data
from .forecast import forecast_next_7_days
from .templatetags.dashboard_format import display_date, inr


INSTRUCTIONS = """You are the Azure Optimization Agent. Follow the conversation naturally.
For every synthetic demo figure call a tool this turn. Use only its exact results,
never invent numbers or trust history as evidence. Savings are upper estimates
requiring human confirmation. Database sizing is review only.
For a spike on a date or why costs rose, call investigate_spike exactly once,
with no other tools. The question supplies the date or defaults to the largest
spike. Label the data synthetic demo data. Explain the day's total, 14-day
median and excess, then the service and resource increases versus the 7-day
average before the spike period. Show the resource before, during and after.
Conclude with the main contributor, duration and any observed return to normal
(at or below the pre-spike week's high). Do not infer an operational cause.
If is_spike is false, give the reason and any available comparison only.
For a list of spikes use get_cost_spikes. Answer general Azure/ML questions
directly. Use ₹, Indian grouping and DD-MM-YYYY. Use short
headings, bullets or tables when helpful. Stay under 180 words unless asked for detail."""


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
    resources.sort(key=lambda item: (item["service"] != "Virtual Machines", item["resource"]))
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


def investigate_spike(df=None, date=None):
    """Explain a cost increase or spike, using the question's date or the largest spike.
    Get the daily comparison, service, resource, timeline and conclusion in one call."""
    return analysis.investigate_spike(_dataset(df), date)


def get_forecast(df=None):
    """Get the next seven daily forecasts, total, winning model and test errors."""
    return forecast_next_7_days(_dataset(df))


TOOLS = (
    get_total_cost, get_cost_by_service, get_idle_resources,
    get_oversized_databases, get_cost_spikes, get_forecast, investigate_spike,
)

GROQ_URL = "https://api.groq.com/openai/v1"
HISTORY_LIMIT = 6


def _question_date(text):
    """Bind the user's date in Python, including invalid dates for an honest reply."""
    match = re.search(
        r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}[-/]\d{1,2}[-/]\d{4}|"
        r"\d{1,2}(?:st|nd|rd|th)?\s+[a-z]+,?\s+\d{4}|"
        r"[a-z]+\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})\b",
        text, re.I,
    )
    if match:
        return re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", match[0], flags=re.I).replace("/", "-")
    return None


def _wants_investigation(text):
    text = text.casefold()
    spike = re.search(r"spik|anomal|unusual|surg", text)
    if spike and _question_date(text):
        return True
    increase = re.search(r"cost|spen[dt]|bill|charge", text) and re.search(
        r"increas|rais|ris[ei]|rose|jump|climb|high|went up|go up|soar", text
    )
    return bool((spike or increase) and re.search(
        r"\bwhy\b|caus|explain|explanation|investigat|reason|drove|driv|behind|"
        r"contribut|responsible|led to|break down|which (service|resource)",
        text,
    ))


def _token_count(response):
    try:
        usage = response.usage_details or {}
        count = usage.get("total_token_count")
        if count is None:
            count = usage["input_token_count"] + usage["output_token_count"]
        return count if isinstance(count, int) and 0 <= count <= 2147483647 else None
    except Exception:
        # Usage is optional metadata. A provider-specific accessor can also fail.
        return None


def _transient(error):
    """Look through framework wrappers without inspecting private error bodies."""
    seen = set()
    transient = False
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        status = getattr(error, "status_code", None)
        if status is None:
            status = getattr(getattr(error, "response", None), "status_code", None)
        if isinstance(status, int) and 400 <= status < 500 and status != 408:
            return False
        if type(error).__name__ in {"RateLimitError", "AuthenticationError", "QuotaError"}:
            return False
        if isinstance(error, TimeoutError) or type(error).__name__ == "APITimeoutError":
            transient = True
        if isinstance(status, int) and (status == 408 or 500 <= status < 600):
            transient = True
        nested = next((item for item in error.args if isinstance(item, Exception)), None)
        error = error.__cause__ or nested or error.__context__
    return transient


def _grounded(answer, evidence):
    """Reject figures absent from the current tool calls, including new currency amounts."""
    if not evidence:
        return not re.search(
            r"₹|\bINR\b|(?:demo|dataset|spend|saving|forecast|costs?|total|idle|spike).*\d",
            answer, re.I | re.S,
        )

    def numbers(text):
        text = re.sub(r"(\d{4})-(\d{2})-(\d{2})", r"\3-\2-\1", text)
        return {Decimal(n) for n in re.findall(r"\d+(?:\.\d+)?", text.replace(",", ""))}

    available = numbers(" ".join(evidence))
    # Window lengths are part of the tool definitions. Ignore Markdown list markers.
    prose = re.sub(r"(?m)^\s*\d+\.\s+", "", answer)
    prose = re.sub(r"\b(?:7|14|30)[ -]days?\b", "", prose, flags=re.I)
    return numbers(prose) <= available


async def _run_provider(question, call_tool, key, model, used, history):
    # Offline requests never need to initialise a provider SDK.
    from agent_framework import Agent, Message, tool
    from agent_framework.openai import OpenAIChatCompletionClient
    from openai import AsyncOpenAI

    evidence = []
    investigating = _wants_investigation(question)

    def bind(function):
        # Only expose a zero-argument tool. The caller controls the dataset.
        @tool(name=function.__name__, description=function.__doc__)
        def invoke():
            result = call_tool(function)
            used.append(function.__name__)
            if function is get_idle_resources:
                for row in result["resources"]:
                    row.pop("reason")
                    row.pop("last_30_day_cost_inr")
            compact = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
            evidence.append(compact)
            return compact

        return invoke

    async with asyncio.timeout(20), AsyncOpenAI(
        api_key=key, base_url=GROQ_URL, timeout=15, max_retries=0
    ) as sdk:
        client = OpenAIChatCompletionClient(
            model=model, async_client=sdk, instruction_role="system"
        )
        if investigating:
            # One tool round, then the framework asks only for the narrative.
            client.function_invocation_configuration["max_iterations"] = 1
        async with Agent(
            client=client,
            name="AzureOptimizationAgent",
            instructions=INSTRUCTIONS,
            tools=[bind(investigate_spike)] if investigating else [bind(fn) for fn in TOOLS],
            default_options=(
                {"tool_choice": "required", "allow_multiple_tool_calls": False}
                if investigating else None
            ),
        ) as agent:
            messages = [Message(turn["role"], [turn["content"]]) for turn in history]
            messages.append(Message("user", [question]))
            response = await agent.run(messages)
            answer = response.text.strip()
            if investigating and used != ["investigate_spike"]:
                return "", None
            if not answer or not _grounded(answer, evidence):
                return "", None
            if "investigate_spike" in used:
                answer = re.sub(r"\b(\d{4})-(\d{2})-(\d{2})\b", r"\3-\2-\1", answer)
                if "synthetic" not in answer.lower():
                    answer = "Synthetic demo data\n\n" + answer
            if "get_idle_resources" in used and not (
                "upper estimate" in answer.lower() and "human" in answer.lower()
            ):
                answer += "\n\nSavings are upper estimates requiring human confirmation."
            return answer, _token_count(response)


def answer_question(question, df=None, history=None):
    """Answer against one dataset, keeping provider credentials out of tool inputs."""
    # A retry or rejected narrative can reuse this turn's calculation only.
    @cache
    def investigation():
        return investigate_spike(df, _question_date(question))

    def call_tool(function):
        return investigation() if function is investigate_spike else function(df)

    if os.getenv("AGENT_OFFLINE") != "1":
        load_dotenv(settings.BASE_DIR / ".env", override=False)
    recent = [
        {"role": turn["role"], "content": turn["content"][:500]}
        for turn in (history or [])[-HISTORY_LIMIT:]
        if turn["role"] in ("user", "assistant")
    ]
    if os.getenv("AGENT_OFFLINE") == "1":
        return _offline(question, call_tool, recent)
    key = os.getenv("GROQ_API_KEY", "").strip()
    if not key:
        return _offline(question, call_tool, recent)
    model = os.getenv("GROQ_MODEL", "").strip() or "openai/gpt-oss-120b"
    for attempt in range(2):
        used = []
        try:
            answer, tokens = async_to_sync(_run_provider)(question, call_tool, key, model, used, recent)
        except Exception as error:
            if not attempt and _transient(error):
                time.sleep(0.5)
                continue
            break
        if answer and key not in answer:
            result = {"answer": answer, "mode": "groq", "tools_used": used}
            if tokens is not None:
                result["token_count"] = tokens
            return result
        break
    return _offline(question, call_tool, recent)


def _format_investigation(result):
    """Present the same evidence the provider receives, including gaps in the data."""
    label = "Synthetic demo data"
    if "date" not in result:
        return f"### Spike check · {label}\n\n{result['message']}"

    day = display_date(result["date"])
    total = inr(result["cost_inr"])
    median = result["previous_14_day_median_inr"]
    ratio = result["ratio"]
    comparison = f"Daily cost was {total}"
    if ratio is not None:
        comparison += f", {ratio:.2f}× the prior 14-day median of {inr(median)}"
    elif median is not None:
        comparison += f" against a prior 14-day median of {inr(median)}"
    if not result["is_spike"]:
        return f"### Spike check for {day} · {label}\n\n{result['message']} {comparison}."

    service = result["service_changes"][0]
    resource = result["top_resource"]
    conclusion = result["conclusion"]
    service_line = (
        f"**{service['service']}** averaged {inr(service['normal_inr'])} per day in the "
        f"7 days before the spike. It reached {inr(service['cost_inr'])}, up {inr(service['change_inr'])}"
    )
    if service["change_pct"] is not None:
        service_line += f" ({service['change_pct']:.2f}%)"
    share = result["top_service_share_pct"]
    if share is not None:
        service_line += f". That increase equals {share:.2f}% of the day's excess above the median"
    resource_line = (
        f"**{resource['resource']}** cost {inr(resource['cost_inr'])}, "
        f"up {inr(resource['change_inr'])} from its usual {inr(resource['normal_inr'])}"
    )
    if resource["multiple"] is not None:
        resource_line += f" ({resource['multiple']:.2f}× normal)"

    lines = [
        f"### Cost spike on {day} · {label}",
        "",
        f"- {comparison}. That was **{inr(result['extra_cost_inr'])} extra**.",
        f"- {service_line}.",
        f"- {resource_line}.",
    ]
    for phase, costs in result["timeline"].items():
        figures = ", ".join(f"{display_date(date)} {inr(cost)}" for date, cost in costs.items())
        lines.append(f"- **{phase.title()}** — {figures or 'No observations available'}.")

    duration = conclusion["duration_days"]
    returned = conclusion["returned_to_normal"]
    recovery = (
        f"On {display_date(returned)}, the resource returned to normal. Its cost was "
        f"back at or below the pre-spike week's high of {inr(resource['pre_spike_high_inr'])}."
        if returned else "The data does not show a return to normal."
    )
    lines.extend([
        "",
        f"**Conclusion** — {conclusion['cause_resource']} in {conclusion['cause_service']} "
        f"accounted for the largest increase. The spike lasted {duration} "
        f"{'day' if duration == 1 else 'days'}. {recovery}",
    ])
    return "\n".join(lines)


def _offline(question, call_tool, history):
    text = question.casefold()
    used = []

    def run(function):
        used.append(function.__name__)
        return call_tool(function)

    last_answer = next(
        (turn["content"].lower() for turn in reversed(history) if turn["role"] == "assistant"), ""
    )
    follow_up = re.search(r"\b(first (one|vm|resource)|that (one|vm|resource)|it|the first)\b", text)
    if _wants_investigation(text):
        answer = _format_investigation(run(investigate_spike))
    elif follow_up and re.search(r"idle|average cpu|30-day saving|days since access", last_answer):
        result = run(get_idle_resources)
        if result["resources"]:
            item = result["resources"][0]
            answer = (
                f"{item['resource']} has an estimated 30-day saving of "
                f"{inr(item['estimated_30_day_saving_inr'])}. {result['notice']}"
            )
        else:
            answer = "No idle resources found."
    elif "this project" in text:
        answer = (
            "This dashboard analyses synthetic Azure costs, flags idle resources, "
            "oversized databases and spikes, and compares forecasting methods. "
            "I use Python tools to answer questions. Decisions are logged locally "
            "and never change anything in Azure."
        )
    elif re.search(r"forecast|predict|next (week|7|seven)|\bmae\b|winning model", text):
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
