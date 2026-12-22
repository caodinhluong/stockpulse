from __future__ import annotations

from datetime import date, timedelta
import math
from typing import Dict, List, Sequence, Tuple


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


def _fit_croston_sba(series: Sequence[float], horizon: int = 30, alpha: float = 0.2) -> Tuple[List[float], List[float]]:
    """
    Syntetos-Boylan Approximation (Croston-SBA) for intermittent / lumpy demand SKUs
    where >= 35% of days record zero units sold.
    """
    non_zero = [(i, float(v)) for i, v in enumerate(series) if v > 0]
    if not non_zero:
        return [0.0] * horizon, [0.0] * len(series)

    z = non_zero[0][1]  # demand size estimate
    p = max(1.0, float(non_zero[0][0] + 1))  # inter-demand interval estimate
    last_idx = non_zero[0][0]
    residuals: List[float] = []

    for idx, val in non_zero[1:]:
        interval = float(idx - last_idx)
        pred_rate = (1.0 - alpha / 2.0) * (z / max(1.0, p))
        residuals.append(val - pred_rate)
        z = alpha * val + (1.0 - alpha) * z
        p = alpha * interval + (1.0 - alpha) * p
        last_idx = idx

    rate = max(0.0, (1.0 - alpha / 2.0) * (z / max(1.0, p)))
    return [round(rate, 2)] * horizon, residuals


def forecast_sku_demand(
    dates: Sequence[date],
    quantities: Sequence[float],
    horizon: int = 30,
) -> Dict[str, object]:
    """
    Selects between Holt-Winters Seasonal Smoothing and Croston-SBA based on intermittency,
    performs a 14-day out-of-sample backtest (WAPE + MAE), and generates horizon-day forecasts
    with 90% prediction bands (p10 / p50 / p90).
    """
    n = len(quantities)
    zero_ratio = sum(1 for q in quantities if q <= 0) / max(1, n)
    model_name = "Croston-SBA (Intermittent)" if zero_ratio >= 0.35 else "Holt-Winters Seasonal (P=7)"

    # 1. Holdout 14-day backtest
    holdout = 14 if n >= 42 else max(0, n // 5)
    wape = 0.0
    mae = 0.0
    if holdout >= 7:
        train = quantities[:-holdout]
        actuals = quantities[-holdout:]
        if zero_ratio >= 0.35:
            bt_preds, _ = _fit_croston_sba(train, horizon=holdout)
        else:
            bt_preds, _ = _fit_holt_winters_additive(train, horizon=holdout)

        abs_err = sum(abs(a - p) for a, p in zip(actuals, bt_preds))
        total_actual = sum(actuals)
        mae = round(abs_err / holdout, 2)
        wape = round((abs_err / total_actual) * 100.0, 1) if total_actual > 0 else 0.0

    # 2. Full-series fit & forward forecast
    if zero_ratio >= 0.35:
        preds, residuals = _fit_croston_sba(quantities, horizon=horizon)
    else:
        preds, residuals = _fit_holt_winters_additive(quantities, horizon=horizon)

    if residuals:
        sigma = math.sqrt(sum(r * r for r in residuals) / len(residuals))
    else:
        sigma = 1.0

    last_date = dates[-1] if dates else date.today()
    points: List[Dict[str, object]] = []
    for h, p50 in enumerate(preds, start=1):
        # Prediction interval widens modestly with sqrt(horizon)
        spread = 1.645 * sigma * math.sqrt(1.0 + 0.06 * h)
        p10 = round(max(0.0, p50 - spread), 2)
        p90 = round(p50 + spread, 2)
        points.append(
            {
                "date": (last_date + timedelta(days=h)).isoformat(),
                "p10": p10,
                "p50": p50,
                "p90": p90,
            }
        )

    return {
        "model": model_name,
        "horizon_days": horizon,
        "backtest_days": holdout,
        "wape_pct": wape,
        "mae_units": mae,
        "zero_demand_ratio": round(zero_ratio, 3),
        "total_forecast_units": round(sum(preds), 1),
        "avg_daily_forecast": round(sum(preds) / max(1, len(preds)), 2),
        "points": points,
    }
