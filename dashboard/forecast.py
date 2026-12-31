"""Compare daily cost forecasts for the synthetic Azure demo."""

import pandas as pd
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error

from . import analysis


def _features(dates: pd.DatetimeIndex, start_index: int) -> pd.DataFrame:
    """Use the same seven weekday columns for every date range."""
    features = pd.DataFrame({
        "day_index": range(start_index, start_index + len(dates)),
        "is_weekend": (dates.day_of_week >= 5).astype(int),
    })
    for weekday in range(7):
        features[f"weekday_{weekday}"] = (dates.day_of_week == weekday).astype(int)
    return features


def forecast_next_7_days(df: pd.DataFrame) -> dict:
    """Compare models on the newest 14 daily totals and forecast the next week."""
    daily = analysis.daily_cost(df)
    if len(daily) < 30:
        raise ValueError("Forecasting requires at least 30 days of daily cost data.")

    dates = pd.DatetimeIndex(daily["date"])
    costs = daily["cost_inr"]
    features = _features(dates, 0)
    split = len(daily) - 14
    actual = costs.iloc[split:]

    # Each test prediction can use actual costs up to the day before it.
    baseline = costs.shift(1).rolling(7).mean().iloc[split:]
    scores = {"baseline": round(float(mean_absolute_error(actual, baseline)), 2)}
    models = {
        "linear_regression": LinearRegression(),
        "gradient_boosting": GradientBoostingRegressor(random_state=42),
    }
    for name, model in models.items():
        model.fit(features.iloc[:split], costs.iloc[:split])
        predictions = model.predict(features.iloc[split:])
        scores[name] = round(float(mean_absolute_error(actual, predictions)), 2)

    # min keeps the first tied score: baseline, then linear regression.
    winner = min(scores, key=scores.get)
    future = pd.date_range(dates[-1] + pd.Timedelta(days=1), periods=7)
    if winner == "baseline":
        predictions = [costs.iloc[-7:].mean()] * 7
    else:
        model = models[winner]
        model.fit(features, costs)
        predictions = model.predict(_features(future, len(daily)))

    forecast = [
        {"date": date.date().isoformat(), "cost_inr": round(max(0.0, float(cost)), 2)}
        for date, cost in zip(future, predictions)
    ]
    return {
        "winner": winner,
        "mae_inr": scores,
        "train_days": split,
        "test_days": len(actual),
        "forecast": forecast,
        "forecast_total_inr": round(sum(day["cost_inr"] for day in forecast), 2),
    }
