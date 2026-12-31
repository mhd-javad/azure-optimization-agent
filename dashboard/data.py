"""Generate a repeatable, synthetic Azure cost history for the demo."""

from pathlib import Path
from random import Random

import pandas as pd


# Synthetic demo inputs only. All daily INR costs are invented.
# Each entry gives the resource, service, base cost and optional CPU range.
RESOURCES = (
    ("vm-prod-01", "Virtual Machines", 480, (60, 85)),
    ("vm-old-01", "Virtual Machines", 165, (2, 5)),
    ("vm-test-01", "Virtual Machines", 115, (6, 10)),
    ("sql-main", "Databases", 650, (14, 20)),
    ("storage-backup", "Storage", 85, None),
    ("network-main", "Networking", 120, None),
    ("openai-main", "Azure OpenAI", 860, None),
)


def generate_demo_data() -> pd.DataFrame:
    """Return one row per resource per day for the 90-day demo."""
    rng = Random(42)
    dates = pd.date_range(end="2026-12-22", periods=90)
    spike_dates = pd.date_range("2026-12-01", "2026-12-03")
    rows = []

    for day_number, date in enumerate(dates):
        growth = 1 + 0.001 * day_number
        for resource, service, base_cost, cpu_range in RESOURCES:
            cost = base_cost * growth * rng.uniform(0.97, 1.03)
            if date.day_of_week >= 5 and resource in ("vm-prod-01", "openai-main"):
                cost *= 0.85
            if resource == "openai-main" and date in spike_dates:
                cost *= 3

            days_since_access = 0
            if resource == "storage-backup":
                days_since_access = 120 - (dates[-1] - date).days

            cpu = round(rng.uniform(*cpu_range), 2) if cpu_range else None
            rows.append(
                {
                    "date": date,
                    "service": service,
                    "resource": resource,
                    "cost_inr": round(cost, 2),
                    "cpu_percent": cpu,
                    "days_since_access": days_since_access,
                }
            )

    return pd.DataFrame(rows)


def save_demo_data(path: str | Path) -> None:
    """Create the parent directory if needed and write the demo as CSV."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    generate_demo_data().to_csv(
        path, index=False, date_format="%Y-%m-%d", float_format="%.2f"
    )


if __name__ == "__main__":
    save_demo_data(Path("data") / "azure_costs.csv")
