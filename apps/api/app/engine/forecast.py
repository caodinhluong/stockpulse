from __future__ import annotations

from datetime import date, timedelta
import math
from statistics import quantiles
from typing import Dict, List, Optional, Sequence, Tuple

# (p10, expected, p90) of one day
Day = Tuple[Optional[float], float, Optional[float]]

INTERMITTENT_ZERO_RATIO = 0.35
# With fewer days the range is far too narrow: after one week only 7 of 10 days fall inside, after two days 3.
MIN_RANGE_HISTORY_DAYS = 28
# How much the range widens per day ahead. Measured by forecasting from past dates of steady, wavy, volatile,
# Poisson and drifting demand: 78-85% of the days fell inside p10-p90. A test repeats a part of that.
VARIANCE_GROWTH_PER_DAY = 0.02

def _fit_holt_winters_additive(
    series: Sequence[float],
    horizon: int = 30,
    season_len: int = 7,
    alpha: float = 0.28,
    beta: float = 0.06,
    gamma: float = 0.22,
) -> Tuple[List[float], List[float]]:
    """
    Additive Holt-Winters triple exponential smoothing capturing level, linear trend,
    and weekly (period=7) retail seasonality. Returns (forecast[horizon], residuals).
    """
    n = len(series)
    if n < season_len * 2:
        avg = max(0.0, sum(series) / max(1, n))
        return [round(avg, 2)] * horizon, [y - avg for y in series]

    # Initialize level, damped trend, and first-cycle seasonal offsets
    level = sum(series[:season_len]) / season_len
    second_avg = sum(series[season_len : 2 * season_len]) / season_len
    trend = (second_avg - level) / season_len
    seasonals = [series[i] - level for i in range(season_len)]

    residuals: List[float] = []
    for t in range(season_len, n):
        s_prev = seasonals[t % season_len]
        pred = max(0.0, level + trend + s_prev)
        actual = float(series[t])
        residuals.append(actual - pred)

        new_level = alpha * (actual - s_prev) + (1.0 - alpha) * (level + trend)
        new_trend = beta * (new_level - level) + (1.0 - beta) * trend
        # Dampen extreme trend extrapolation on noisy series
        new_trend = max(-level * 0.03, min(level * 0.03, new_trend))
        seasonals[t % season_len] = gamma * (actual - new_level) + (1.0 - gamma) * s_prev
        level, trend = new_level, new_trend

    forecasts: List[float] = []
    phi = 0.94  # Trend damping factor
    cum_phi = 0.0
    for h in range(1, horizon + 1):
        cum_phi += phi ** h
        s_idx = (n + h - 1) % season_len
        val = max(0.0, level + cum_phi * trend + seasonals[s_idx])
        forecasts.append(round(val, 2))

    return forecasts, residuals


def _croston_sba_rate(series: Sequence[float], alpha: float = 0.2) -> float:
    """Average units per day by the Syntetos-Boylan Approximation, for SKUs that sell nothing on many days."""
    non_zero = [(i, float(v)) for i, v in enumerate(series) if v > 0]
    if not non_zero:
        return 0.0

    last_idx, z = non_zero[0]  # z: demand size estimate
    p = float(last_idx + 1)  # inter-demand interval estimate
    for idx, val in non_zero[1:]:
        z = alpha * val + (1.0 - alpha) * z
        p = alpha * (idx - last_idx) + (1.0 - alpha) * p
        last_idx = idx
    return (1.0 - alpha / 2.0) * (z / p)


def _p10_p90(values: Sequence[float]) -> Tuple[float, float]:
    deciles = quantiles(values, n=10, method="inclusive")
    return round(deciles[0], 2), round(deciles[-1], 2)


def _fit(series: Sequence[float], horizon: int) -> Tuple[str, List[Day]]:
    """Chooses the model from this series alone. Returns its name and the days ahead."""
    enough = len(series) >= MIN_RANGE_HISTORY_DAYS
    if _zero_ratio(series) >= INTERMITTENT_ZERO_RATIO:
        # Single days are nothing or a whole sale, never the average, so their range is that of past days.
        rate = round(_croston_sba_rate(series), 2)
        low, high = _p10_p90(series) if enough else (None, None)
        return "Croston-SBA (Intermittent)", [(low, rate, high)] * horizon

    expected, residuals = _fit_holt_winters_additive(series, horizon=horizon)
    name = "Holt-Winters Seasonal (P=7)"
    if not enough:
        return name, [(None, value, None) for value in expected]

    low, high = _p10_p90(residuals)
    # Demand that keeps speeding up errs to one side only; the range still includes the expected units
    low, high = min(low, 0.0), max(high, 0.0)
    days: List[Day] = []
    for h, value in enumerate(expected, start=1):
        widen = math.sqrt(1.0 + VARIANCE_GROWTH_PER_DAY * h)
        days.append((round(max(0.0, value + low * widen), 2), value, round(max(0.0, value + high * widen), 2)))
    return name, days


def _zero_ratio(series: Sequence[float]) -> float:
    return sum(1 for q in series if q <= 0) / max(1, len(series))


def forecast_sku_demand(
    dates: Sequence[date],
    quantities: Sequence[float],
    horizon: int = 30,
    skip_days: int = 0,
) -> Dict[str, object]:
    """
    Selects between Holt-Winters Seasonal Smoothing and Croston-SBA based on intermittency, checks it on
    the last days of the history (left out of the fit), and forecasts the expected units of each day with
    the range that 8 of 10 days should fall in (p10 to p90).

    The expected units are an average. On a SKU that rarely sells they can lie above p90, which is then 0.
    p10 and p90 are None with less than 4 weeks of history.

    The horizon starts skip_days after the day following the history, for sales that are reported late.
    """
    n = len(quantities)
    model_name, days = _fit(quantities, skip_days + horizon)
    days = days[skip_days:]

    # Backtest on the last 14 days, or on fewer (at least 7) of a history shorter than 6 weeks
    holdout = 14 if n >= 42 else n // 5
    if holdout < 7:
        holdout = 0
    backtest: Dict[str, object] = {
        "backtest_days": holdout,
        "backtest_forecast_units": None,
        "backtest_actual_units": None,
        "mae_units": None,
        "wape_pct": None,
    }
    if holdout:
        actuals = quantities[-holdout:]
        tested_model, tested = _fit(quantities[:-holdout], holdout)
        predicted = [expected for _, expected, _ in tested]
        abs_err = sum(abs(a - p) for a, p in zip(actuals, predicted))
        total_actual = sum(actuals)
        backtest["backtest_forecast_units"] = round(sum(predicted), 1)
        backtest["backtest_actual_units"] = round(total_actual, 1)
        backtest["mae_units"] = round(abs_err / holdout, 2)
        # Day by day, an average is always far off a SKU that sells once a week; compare its totals instead.
        if total_actual > 0 and tested_model.startswith("Holt-Winters"):
            backtest["wape_pct"] = round((abs_err / total_actual) * 100.0, 1)

    last_date = dates[-1] if dates else date.today()
    total = sum(expected for _, expected, _ in days)
    return {
        "model": model_name,
        "horizon_days": horizon,
        **backtest,
        "zero_demand_ratio": round(_zero_ratio(quantities), 3),
        "total_forecast_units": round(total, 1),
        "avg_daily_forecast": round(total / max(1, horizon), 2),
        "points": [
            {
                "date": (last_date + timedelta(days=h)).isoformat(),
                "p10": p10,
                "expected": expected,
                "p90": p90,
            }
            for h, (p10, expected, p90) in enumerate(days, start=skip_days + 1)
        ],
    }
