"""Summarize costs and identify resources for human review."""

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


def find_cost_spikes(df: pd.DataFrame) -> list[dict]:
    """Flag daily totals above 1.5 times the median of the preceding 14 days."""
    daily = daily_cost(df)
    # Work in paise so a median ending in half a paisa stays exact.
    daily["cost_paise"] = (daily["cost_inr"] * 100).round()
    # Shift first so the day being checked never affects its own baseline.
    daily["median_paise"] = daily["cost_paise"].shift(1).rolling(14).median()
    spikes = daily.loc[daily["cost_paise"] > 1.5 * daily["median_paise"]]
    return [
        {
            "date": pd.Timestamp(row.date).date().isoformat(),
            "cost_inr": float(row.cost_inr),
            "previous_14_day_median_inr": round(row.median_paise) / 100,
            "ratio": (
                round(row.cost_paise / row.median_paise, 2)
                if row.median_paise else None
            ),
        }
        for row in spikes.itertuples()
    ]
