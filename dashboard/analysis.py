"""Summarize costs and identify resources for human review."""

from datetime import datetime
from pathlib import Path

import pandas as pd


def load_data(path: str | Path) -> pd.DataFrame:
    """Read the cost CSV in chronological order, then by resource."""
    df = pd.read_csv(path, parse_dates=["date"])
    return df.sort_values(["date", "resource"], ignore_index=True)


def total_cost(df: pd.DataFrame) -> float:
    """Return the total INR cost of the supplied rows."""
    return round(float(df["cost_inr"].sum()), 2)


def daily_cost(df: pd.DataFrame) -> pd.DataFrame:
    """Sum all resource costs for each date in ascending order."""
    totals = df.groupby("date", as_index=False, sort=True)["cost_inr"].sum()
    return totals.round({"cost_inr": 2})


def cost_by_service(df: pd.DataFrame) -> pd.DataFrame:
    """Rank services by their total spend."""
    totals = df.groupby("service", as_index=False)["cost_inr"].sum()
    totals = totals.round({"cost_inr": 2})
    return totals.sort_values("cost_inr", ascending=False, ignore_index=True)


def _last_30_days(df: pd.DataFrame) -> pd.DataFrame:
    """Include the latest date in the input and the 29 days before it."""
    dates = pd.to_datetime(df["date"])
    start = dates.max() - pd.Timedelta(days=29)
    return df.loc[dates >= start].sort_values("date")


def find_idle_resources(df: pd.DataFrame) -> list[dict]:
    """Flag low-CPU VMs and old storage, subject to human confirmation."""
    recent = _last_30_days(df)
    idle = []
    for (service, resource), rows in recent.groupby(["service", "resource"]):
        average_cpu = None
        days_since_access = None
        if service == "Virtual Machines":
            cpu = rows["cpu_percent"].mean()
            if pd.isna(cpu) or cpu >= 10:
                continue
            average_cpu = round(float(cpu), 2)
            reason = "Average CPU was below 10%."
        elif service == "Storage":
            latest = rows["days_since_access"].iloc[-1]
            if pd.isna(latest) or latest < 90:
                continue
            days_since_access = int(latest)
            reason = "No access for at least 90 days."
        else:
            continue

        cost = total_cost(rows)
        idle.append(
            {
                "resource": resource,
                "service": service,
                "reason": (
                    f"{reason} The saving is an upper estimate only if a human "
                    "confirms the resource is unused."
                ),
                "average_cpu_percent": average_cpu,
                "days_since_access": days_since_access,
                "last_30_day_cost_inr": cost,
                "estimated_30_day_saving_inr": cost,
            }
        )
    return idle


def find_oversized_databases(df: pd.DataFrame) -> list[dict]:
    """Identify costly, lightly used databases for review without claiming savings."""
    recent = _last_30_days(df)
    databases = recent.loc[recent["service"] == "Databases"]
    candidates = []
    for resource, rows in databases.groupby("resource"):
        cpu = rows["cpu_percent"].mean()
        average_cost = daily_cost(rows)["cost_inr"].mean()
        if pd.notna(cpu) and cpu < 20 and average_cost >= 400:
            candidates.append(
                {
                    "resource": resource,
                    "service": "Databases",
                    "reason": (
                        "Review sizing. CPU averaged below 20% and daily cost "
                        "averaged at least INR 400."
                    ),
                    "average_cpu_percent": round(float(cpu), 2),
                    "average_daily_cost_inr": round(float(average_cost), 2),
                    "last_30_day_cost_inr": total_cost(rows),
                }
            )
    return candidates


def _spike_history(df):
    """Use the same unrounded threshold for the dashboard and investigations."""
    daily = daily_cost(df)
    # Work in paise so a median ending in half a paisa stays exact.
    daily["cost_paise"] = (daily["cost_inr"] * 100).round()
    # Shift first so the day being checked never affects its own baseline.
    daily["median_paise"] = daily["cost_paise"].shift(1).rolling(14).median()
    daily["is_spike"] = daily["cost_paise"] > 1.5 * daily["median_paise"]
    return daily


def _comparison(row):
    median = row.median_paise
    return {
        "date": pd.Timestamp(row.date).date().isoformat(),
        "cost_inr": float(row.cost_inr),
        "previous_14_day_median_inr": round(median) / 100 if pd.notna(median) else None,
        "ratio": round(float(row.cost_paise / median), 2) if pd.notna(median) and median else None,
    }


def find_cost_spikes(df: pd.DataFrame) -> list[dict]:
    """Flag daily totals above 1.5 times the median of the preceding 14 days."""
    daily = _spike_history(df)
    return [_comparison(row) for row in daily.loc[daily["is_spike"]].itertuples()]


def _rank_changes(df, dimension, day, baseline):
    """Compare daily totals, counting days without a charge as zero."""
    current = df.loc[df["date"] == day].groupby(dimension)["cost_inr"].sum()
    prior = df.loc[df["date"].isin(baseline)].groupby(dimension)["cost_inr"].sum()
    costs = pd.DataFrame({"cost": current, "normal": prior / len(baseline)}).fillna(0)
    costs["change"] = costs["cost"] - costs["normal"]
    return costs.sort_values("change", ascending=False)


def _cost_details(row):
    return {
        "cost_inr": round(float(row.cost), 2),
        "normal_inr": round(float(row.normal), 2),
        "change_inr": round(float(row.change), 2),
    }


def _resource_timeline(rows, start, end, baseline):
    costs = rows.groupby("date", sort=True)["cost_inr"].sum().round(2)
    before, after = costs[costs.index < start], costs[costs.index > end]
    # A missing observation cannot confirm recovery. Look for an actual charge
    # at or below the highest daily cost in the pre-spike week.
    high = float(costs.reindex(baseline, fill_value=0).max())
    recovered = after[after <= high]

    def dated(series):
        return {day.date().isoformat(): float(cost) for day, cost in series.items()}

    return (
        {
            "before": dated(before.tail(3)),
            "during": dated(costs.loc[start:end]),
            "after": dated(after.head(3)),
        },
        high,
        recovered.index[0].date().isoformat() if not recovered.empty else None,
    )


def investigate_spike(df: pd.DataFrame, date=None) -> dict:
    """Explain a selected day's excess or, by default, the highest-cost spike."""
    daily = _spike_history(df)
    spikes = daily.loc[daily["is_spike"]]
    if date is None:
        if spikes.empty:
            return {"is_spike": False, "message": "No cost spikes found."}
        index = spikes["cost_inr"].idxmax()
    else:
        try:
            if isinstance(date, str) and "-" in date and len(date.split("-", 1)[0]) <= 2:
                date = datetime.strptime(date, "%d-%m-%Y")
            day = pd.Timestamp(date)
        except (ValueError, TypeError):
            return {"is_spike": False, "message": "Invalid date. Use DD-MM-YYYY."}
        matches = daily.index[daily["date"] == day]
        if matches.empty:
            return {"is_spike": False, "message": "No costs recorded for that date."}
        index = matches[0]

    selected = daily.loc[index]
    result = _comparison(selected)
    if not selected.is_spike:
        message = (
            "Not enough history for a 14-day median."
            if pd.isna(selected.median_paise) else "This day was not a cost spike."
        )
        return {**result, "is_spike": False, "message": message}

    # Consecutive calendar dates form one period. Freeze the comparison week
    # before its start so later spike days never count earlier ones as normal.
    groups = spikes["date"].diff().ne(pd.Timedelta(days=1)).cumsum()
    period = spikes.loc[groups == groups.loc[index]]
    start, end = period["date"].iloc[[0, -1]]
    baseline = daily.loc[daily["date"] < start, "date"].tail(7)
    extras = {
        row.date.date().isoformat(): (row.cost_paise - round(row.median_paise)) / 100
        for row in period.itertuples()
    }
    extra = extras[result["date"]]
    services = _rank_changes(df, "service", selected.date, baseline)
    service = services.index[0]
    service_rows = df.loc[df["service"] == service]
    resources = _rank_changes(service_rows, "resource", selected.date, baseline)
    resource, top = resources.index[0], resources.iloc[0]
    timeline, high, returned = _resource_timeline(
        service_rows.loc[service_rows["resource"] == resource], start, end, baseline
    )

    return {
        **result,
        "is_spike": True,
        "extra_cost_inr": extra,
        "service_changes": [
            {
                "service": row.Index,
                **_cost_details(row),
                "change_pct": round(100 * row.change / row.normal, 2) if row.normal else None,
            }
            for row in services.head(3).itertuples()
        ],
        "top_service_share_pct": round(100 * float(services.iloc[0].change) / extra, 2) if extra else None,
        "top_resource": {
            "resource": resource,
            **_cost_details(top),
            "multiple": round(float(top.cost / top.normal), 2) if top.normal else None,
            "pre_spike_high_inr": high,
        },
        "timeline": timeline,
        "conclusion": {
            "cause_service": service,
            "cause_resource": resource,
            "extra_cost_per_day_inr": extras,
            "duration_days": len(period),
            "returned_to_normal": returned,
        },
    }
