from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import hashlib
import math
import random

import pytest

from app.engine.analytics import (
    compute_abc_xyz_inventory_metrics,
    daily_series,
    optimize_purchase_orders,
    replenishment,
)
from app.engine.auth import (
    PBKDF2_ROUNDS,
    PUBLISHED_SECRETS,
    UNKNOWN_USER_HASH,
    get_jwt_secret,
    hash_password,
    needs_rehash,
    role_has_at_least,
    sign_jwt,
    verify_jwt,
    verify_password,
)
from app.engine.csv_export import escape_csv_cell, export_purchase_orders_csv, export_skus_csv
from app.engine.forecast import forecast_sku_demand
from app.engine.simulator import simulate_supply_shock


def _sample_skus_and_sales(today: date):
    skus = [
        {
            "id": 1, "sku_code": "A-FAST", "name": "Fast Flagship", "category": "Core",
            "supplier_name": "Sup1", "unit_cost_vnd": 500000, "unit_price_vnd": 1000000,
            "on_hand_qty": 40, "on_order_qty": 0, "moq": 20, "lead_time_days": 10.0, "lead_time_std_days": 2.0,
        },
        {
            "id": 2, "sku_code": "B-MED", "name": "Mid Runner", "category": "Core",
            "supplier_name": "Sup2", "unit_cost_vnd": 200000, "unit_price_vnd": 380000,
            "on_hand_qty": 30, "on_order_qty": 0, "moq": 20, "lead_time_days": 7.0, "lead_time_std_days": 1.0,
        },
        {
            "id": 3, "sku_code": "C-DEAD", "name": "Slow Dead Stock", "category": "Old",
            "supplier_name": "Sup3", "unit_cost_vnd": 300000, "unit_price_vnd": 450000,
            "on_hand_qty": 200, "on_order_qty": 0, "moq": 10, "lead_time_days": 7.0, "lead_time_std_days": 1.0,
        },
        {
            "id": 4, "sku_code": "B-HEALTHY", "name": "Healthy Runner", "category": "Core",
            "supplier_name": "Sup2", "unit_cost_vnd": 100000, "unit_price_vnd": 220000,
            "on_hand_qty": 250, "on_order_qty": 0, "moq": 10, "lead_time_days": 5.0, "lead_time_std_days": 0.5,
        },
    ]
    sales = []
    for i in range(60):
        dt = today - timedelta(days=59 - i)
        sales.append({"sale_date": dt, "sku_id": 1, "units_sold": 10})
        sales.append({"sale_date": dt, "sku_id": 2, "units_sold": 4})
        sales.append({"sale_date": dt, "sku_id": 3, "units_sold": 1 if i % 10 == 0 else 0})
        sales.append({"sale_date": dt, "sku_id": 4, "units_sold": 5 if i % 2 == 0 else 3})
    return skus, sales


# ---------------------------------------------------------------------------
# 1. Forecasting Engine (Holt-Winters P=7 & Croston-SBA)
# ---------------------------------------------------------------------------

def test_holt_winters_seasonal_accuracy_and_intervals():
    start = date(2026, 1, 1)
    dates = [start + timedelta(days=i) for i in range(90)]
    pattern = [-3.0, 0.0, 0.5, 1.0, 2.0, 6.0, 5.5]
    qtys = [20.0 + 0.05 * i + pattern[i % 7] for i in range(90)]

    fc = forecast_sku_demand(dates, qtys, horizon=30)
    assert "Holt-Winters" in str(fc["model"])
    assert fc["backtest_days"] == 14
    assert float(fc["wape_pct"]) < 12.0
    assert len(fc["points"]) == 30
    for pt in fc["points"]:
        assert pt["p10"] <= pt["expected"] <= pt["p90"]


def test_holt_winters_short_series_fallback():
    start = date(2026, 1, 1)
    dates = [start + timedelta(days=i) for i in range(8)]
    qtys = [5.0, 6.0, 4.0, 5.0, 7.0, 5.0, 6.0, 5.0]
    fc = forecast_sku_demand(dates, qtys, horizon=7)
    # Too short to leave days out: no figures, rather than zeros that look like a perfect score
    assert fc["backtest_days"] == 0
    assert fc["wape_pct"] is fc["mae_units"] is fc["backtest_forecast_units"] is None
    assert {(p["p10"], p["p90"]) for p in fc["points"]} == {(None, None)}
    assert len(fc["points"]) == 7
    assert float(fc["avg_daily_forecast"]) > 0


def test_croston_sba_triggers_on_intermittent_and_all_zero():
    start = date(2026, 1, 1)
    dates = [start + timedelta(days=i) for i in range(90)]
    qtys = [3.0 if i % 6 == 0 else 0.0 for i in range(90)]

    fc = forecast_sku_demand(dates, qtys, horizon=14)
    assert "Croston-SBA" in str(fc["model"])
    assert float(fc["zero_demand_ratio"]) > 0.7
    assert 0.2 <= float(fc["avg_daily_forecast"]) <= 1.0

    # All-zero demand handled cleanly without division by zero
    fc_zero = forecast_sku_demand(dates, [0.0] * 90, horizon=7)
    assert float(fc_zero["total_forecast_units"]) == 0.0
    assert len(fc_zero["points"]) == 7
    assert fc_zero["mae_units"] == 0 and fc_zero["wape_pct"] is None


def _forecast(qtys, horizon=30):
    return forecast_sku_demand([date(2026, 1, 1) + timedelta(days=i) for i in range(len(qtys))], qtys, horizon)


def test_eight_of_ten_days_fall_between_p10_and_p90():
    # Forecast from several past dates and compare with what was sold afterwards
    def steady(rng, day):
        return rng.gauss((20 + 0.03 * day) * (1.22 if day % 7 >= 5 else 1.0), 3)

    def volatile(rng, day):
        return rng.gauss(8 * (2.4 if rng.random() < 0.08 else 1.0), 4)

    def drifting(rng, _day):  # Harder to foresee the further ahead it is
        level[0] = max(3.0, level[0] + rng.gauss(0, 0.5))
        return rng.gauss(level[0], 3)

    def wavy(rng, day):  # A month-long wave that the model does not know about
        return rng.gauss(14 * (1.22 if day % 7 >= 5 else 1.0) * (1 + 0.18 * math.sin(math.tau * day / 30)), 4)

    def poisson(rng, _day):  # Mean 3
        return sum(rng.random() < 0.05 for _ in range(60))

    for demand in (steady, volatile, drifting, wavy, poisson):
        inside = days = 0
        for seed in range(40):
            rng = random.Random(seed)
            level = [20.0]
            sold = [float(max(0, round(demand(rng, day)))) for day in range(180)]
            for origin in (60, 90, 120, 150):
                for point, actual in zip(_forecast(sold[:origin])["points"], sold[origin:]):
                    inside += point["p10"] <= actual <= point["p90"]
                    days += 1
        assert 0.75 <= inside / days <= 0.86, (demand.__name__, inside / days)


def test_range_needs_four_weeks_and_holds_the_expected_units():
    rng = random.Random(1)
    sold = [float(round(rng.gauss(20, 4))) for _ in range(28)]
    assert all(p["p10"] is p["p90"] is None for p in _forecast(sold[:27])["points"])
    assert all(p["p10"] < p["expected"] < p["p90"] for p in _forecast(sold)["points"])
    rare = [2.0 if i % 4 == 0 else 0.0 for i in range(28)]
    assert _forecast(rare[:27])["points"][0]["p90"] is None and _forecast(rare)["points"][0]["p90"] == 2.0
    # Speeding up, where every forecast so far was too low
    assert all(p["p10"] <= p["expected"] <= p["p90"] for p in _forecast([i * i / 10 for i in range(60)])["points"])


def test_forecast_can_start_later_than_the_day_after_the_history():
    sold = [10.0 + i % 7 for i in range(60)]
    days = [date(2026, 1, 1) + timedelta(days=i) for i in range(60)]
    late = forecast_sku_demand(days, sold, horizon=7, skip_days=3)
    assert late["points"] == forecast_sku_demand(days, sold, horizon=10)["points"][3:]
    assert late["horizon_days"] == 7 and late["avg_daily_forecast"] == round(late["total_forecast_units"] / 7, 2)


def test_range_of_a_sku_that_rarely_sells_is_that_of_its_past_days():
    # Of every 20 days one sells 6, two sell 2 and the others nothing
    sold = [6.0 if i % 20 == 0 else 2.0 if i % 20 in (7, 14) else 0.0 for i in range(180)]
    points = _forecast(sold)["points"]
    assert {(p["p10"], p["p90"]) for p in points} == {(0.0, 2.0)}
    assert 0.3 < points[0]["expected"] < 0.7


def test_backtest_compares_totals_and_leaves_out_a_meaningless_percentage():
    steady = _forecast([10.0] * 60)
    assert (steady["backtest_forecast_units"], steady["backtest_actual_units"]) == (140.0, 140.0)
    assert steady["wape_pct"] == 0.0
    # Sold every third day: the total is about right, though no single day is
    rare = _forecast([3.0 if i % 3 == 0 else 0.0 for i in range(60)])
    assert "Croston" in rare["model"] and rare["wape_pct"] is None
    assert abs(rare["backtest_forecast_units"] - rare["backtest_actual_units"]) < 3
    # Sold nothing in the tested days
    stopped = _forecast([10.0] * 60 + [0.0] * 14)
    assert stopped["backtest_actual_units"] == 0 and stopped["wape_pct"] is None and stopped["mae_units"] > 5


def test_backtest_chooses_the_model_without_seeing_the_days_it_is_tested_on():
    # 29% quiet days before the last two weeks, 43% with them
    known = [0.0 if i % 7 in (0, 1) else 10.0 for i in range(42)]
    fc = _forecast(known + [0.0] * 10 + [10.0] * 4)
    assert "Croston" in fc["model"]
    assert fc["backtest_forecast_units"] == _forecast(known, horizon=14)["total_forecast_units"]
    assert "Holt-Winters" in _forecast(known)["model"] and fc["wape_pct"] is not None


# ---------------------------------------------------------------------------
# 2. Polars + DuckDB ABC-XYZ & Cash-Flow PO Optimizer
# ---------------------------------------------------------------------------

def test_polars_duckdb_abc_xyz_rop_and_budget_po_optimizer():
    today = date(2026, 6, 1)
    skus, sales = _sample_skus_and_sales(today)

    res = compute_abc_xyz_inventory_metrics(skus, sales, as_of_date=today)
    by_code = {s["sku_code"]: s for s in res["skus"]}

    assert by_code["A-FAST"]["abc_class"] == "A"
    assert by_code["A-FAST"]["xyz_class"] == "X"
    assert by_code["A-FAST"]["risk_status"] == "STOCKOUT_IMMINENT"
    assert by_code["A-FAST"]["safety_stock"] > 0
    assert by_code["A-FAST"]["reorder_point"] > 100

    assert by_code["C-DEAD"]["risk_status"] == "DEAD_STOCK_TRAP"
    assert by_code["C-DEAD"]["suggested_order_qty"] == 0
    assert by_code["B-HEALTHY"]["risk_status"] == "HEALTHY"

    # Tight budget triggers PARTIAL_MOQ_FIT and deferred SKUs
    po = optimize_purchase_orders(res["skus"], cash_budget_vnd=120_000_000)
    assert po["allocated_spend_vnd"] <= 120_000_000
    assert po["approved_orders"][0]["sku_code"] == "A-FAST"
    assert po["total_gross_margin_protected_vnd"] > 0

    # Tiny budget defers all SKUs cleanly
    po_tiny = optimize_purchase_orders(res["skus"], cash_budget_vnd=1_000)
    assert len(po_tiny["approved_orders"]) == 0
    assert len(po_tiny["deferred_skus"]) >= 1

    # Huge budget fulfills all candidates with FULL allocation
    po_full = optimize_purchase_orders(res["skus"], cash_budget_vnd=5_000_000_000)
    assert len(po_full["deferred_skus"]) == 0
    assert all(o["allocation_type"] == "FULL" for o in po_full["approved_orders"])


TODAY = date(2026, 6, 1)


def _sku(sku_id: int = 1, **changes):
    return {
        "id": sku_id, "sku_code": f"SKU-{sku_id}", "name": "Item", "category": "Core", "supplier_name": "Sup",
        "unit_cost_vnd": 100_000, "unit_price_vnd": 200_000, "on_hand_qty": 100, "on_order_qty": 0, "moq": 10,
        "lead_time_days": 10.0, "lead_time_std_days": 2.0, **changes,
    }


def _sales(sku_id: int, units_by_days_ago: dict[int, int]):
    return [
        {"sale_date": TODAY - timedelta(days=ago), "sku_id": sku_id, "units_sold": units}
        for ago, units in units_by_days_ago.items()
    ]


def _metrics(skus, sales):
    result = compute_abc_xyz_inventory_metrics(skus, sales, as_of_date=TODAY)
    return {s["id"]: s for s in result["skus"]}, result


def test_replenishment_by_hand():
    # 10 a day, deviation 3, lead time 9 +- 2 days, z = 2:
    # safety = ceil(2 * sqrt(9*9 + 100*4)) = ceil(43.86) = 44; reorder point = 90 + 44; target = 390 + 44 = 434
    known = dict(z=2.0, daily=10.0, daily_std=3.0, units_30d=300, lead=9.0, lead_std=2.0, moq=25)
    low = replenishment(on_hand=100, on_order=0, **known)
    assert low == {
        "safety_stock": 44, "reorder_point": 134, "days_of_supply": 10.0, "days_until_empty": 10.0,
        "suggested_order_qty": 350,  # 434 - 100 = 334, in lots of 25
        "risk_status": "REORDER_NOW",
    }
    assert replenishment(on_hand=90, on_order=0, **known)["risk_status"] == "STOCKOUT_IMMINENT"
    assert replenishment(on_hand=134, on_order=0, **known)["risk_status"] == "REORDER_NOW"
    # Above the reorder point but with less than lead time + 10 days: ordered early, not yet a risk
    assert replenishment(on_hand=190, on_order=0, **known)["risk_status"] == "HEALTHY"
    assert replenishment(on_hand=190, on_order=0, **known)["suggested_order_qty"] == 250
    assert replenishment(on_hand=191, on_order=0, **known)["suggested_order_qty"] == 0

    # So little demand that one unit is both the reorder point and the target
    tiny = dict(z=0.0, daily=0.02, daily_std=0.0, units_30d=1, lead=10.0, lead_std=0.0, moq=25)
    assert replenishment(on_hand=1, on_order=0, **tiny)["suggested_order_qty"] == 0
    assert replenishment(on_hand=0, on_order=0, **tiny)["suggested_order_qty"] == 25


def test_a_delivery_averts_a_stockout_only_if_it_comes_in_time():
    # 10 a day and 60 on hand last 6 days; an order placed now would take 9
    known = dict(z=2.0, daily=10.0, daily_std=3.0, units_30d=300, lead=9.0, lead_std=2.0, moq=25, on_hand=60)

    def plan(*arrivals):
        return replenishment(on_order=400, arrivals=arrivals, **known)

    assert (plan()["risk_status"], plan()["days_until_empty"]) == ("STOCKOUT_IMMINENT", 6.0)
    assert (plan((5, 400))["risk_status"], plan((5, 400))["days_until_empty"]) == ("HEALTHY", 46.0)
    # Coming on the day the shelf is empty is too late, whatever its size
    assert (plan((6, 400))["risk_status"], plan((6, 400))["days_until_empty"]) == ("STOCKOUT_IMMINENT", 6.0)
    # What comes today refills even an empty shelf; what comes tomorrow does not
    empty = {**known, "on_hand": 0}
    assert replenishment(on_order=400, arrivals=[(0, 400)], **empty)["days_until_empty"] == 40.0
    assert replenishment(on_order=400, arrivals=[(1, 400)], **empty)["risk_status"] == "STOCKOUT_IMMINENT"
    # A small delivery bridges to the next one, or does not
    assert plan((3, 30), (8, 370))["days_until_empty"] == 46.0
    assert plan((3, 20), (8, 380))["days_until_empty"] == 8.0
    # In time but too little to last until a new order would come
    assert plan((3, 30))["risk_status"] == "STOCKOUT_IMMINENT"
    # The dates change the risk, never the quantity
    assert plan((5, 400))["suggested_order_qty"] == plan()["suggested_order_qty"] == 0


def _delivery(days_from_today, units, sku_id=1):
    return {"sku_id": sku_id, "ordered_qty": units, "expected_arrival_date": TODAY + timedelta(days=days_from_today)}


def test_deliveries_count_from_today_and_overdue_ones_do_not():
    sales = _sales(1, {i: 10 for i in range(180)}) + _sales(2, {i: 10 for i in range(180)})
    skus = [_sku(1, on_hand_qty=60, on_order_qty=400), _sku(2, on_hand_qty=60)]

    def first(*deliveries):
        return compute_abc_xyz_inventory_metrics(skus, sales, TODAY, deliveries)["skus"][0]

    late = first(_delivery(-1, 400))
    assert (late["risk_status"], late["overdue_qty"], late["arrivals"]) == ("STOCKOUT_IMMINENT", 400, [])
    assert late["projected_stockout_date"] == "2026-06-07"

    result = compute_abc_xyz_inventory_metrics(skus, sales, TODAY, [_delivery(5, 300), _delivery(0, 100)])
    one, other = result["skus"]
    assert one["arrivals"] == [
        {"date": "2026-06-01", "days_ahead": 0, "units": 100}, {"date": "2026-06-06", "days_ahead": 5, "units": 300},
    ]
    assert (one["risk_status"], one["overdue_qty"], one["projected_stockout_date"]) == ("HEALTHY", 0, "2026-07-17")
    assert (other["risk_status"], other["arrivals"]) == ("STOCKOUT_IMMINENT", [])
    assert result["summary"]["stockout_imminent_count"] == 1


def test_a_shock_delays_orders_on_their_way_too():
    sales = _sales(1, {i: 10 for i in range(180)})
    skus = [_sku(on_hand_qty=60, on_order_qty=400, lead_time_days=8.0)]
    base = compute_abc_xyz_inventory_metrics(skus, sales, TODAY, [_delivery(5, 400)])["skus"]
    assert base[0]["risk_status"] == "HEALTHY"
    assert simulate_supply_shock(base, 1.0, 1.0)["affected_skus"] == []
    assert simulate_supply_shock(base, 1.1, 1.0)["impact"]["delta_stockout_imminent"] == 0  # Day 5.5 of 6
    assert simulate_supply_shock(base, 1.3, 1.0)["impact"]["delta_stockout_imminent"] == 1  # Day 6.5 of 6


def test_nothing_more_is_suggested_once_the_plan_is_on_order():
    skus, sales = _sample_skus_and_sales(TODAY)
    _, result = _metrics(skus, sales)
    plan = optimize_purchase_orders(result["skus"], cash_budget_vnd=5_000_000_000)
    assert len(plan["approved_orders"]) >= 2
    ordered = {o["sku_id"]: o["allocated_qty"] for o in plan["approved_orders"]}
    for sku in skus:
        sku["on_order_qty"] += ordered.get(sku["id"], 0)
    _, after = _metrics(skus, sales)
    assert optimize_purchase_orders(after["skus"], cash_budget_vnd=5_000_000_000)["approved_orders"] == []
    assert after["summary"]["total_suggested_po_vnd"] == 0


def test_partial_order_leaves_only_the_rest_to_be_suggested():
    sales = _sales(1, {i: 10 for i in range(180)})
    before, _ = _metrics([_sku(on_hand_qty=0)], sales)
    part = 100
    after, _ = _metrics([_sku(on_hand_qty=0, on_order_qty=part)], sales)
    assert after[1]["suggested_order_qty"] == before[1]["suggested_order_qty"] - part


def test_sku_that_stopped_selling_is_not_treated_as_selling():
    # 5 a day until 30 days ago, then nothing: 0.45 * (150 * 5 / 180)
    skus, _ = _metrics([_sku(on_hand_qty=300)], _sales(1, {i: 5 for i in range(30, 180)}) + _sales(2, {0: 1}))
    assert skus[1]["units_30d"] == 0
    assert skus[1]["effective_daily_demand"] == 1.88
    assert skus[1]["risk_status"] == "DEAD_STOCK_TRAP"
    assert skus[1]["suggested_order_qty"] == 0
    # One more unit sold must not turn the picture around
    one, _ = _metrics([_sku(on_hand_qty=300)], _sales(1, {**{i: 5 for i in range(30, 180)}, 0: 1}))
    assert abs(one[1]["effective_daily_demand"] - 1.88) < 0.05


def test_days_without_a_record_count_as_nothing_sold():
    # 14 sold every seventh day is 2 a day, the same as writing down the zeros
    sparse = {i: 14 for i in range(0, 175, 7)}
    listed = datetime(2025, 1, 1, tzinfo=timezone.utc)
    gaps, _ = _metrics([_sku(created_at=listed)], _sales(1, sparse))
    full, _ = _metrics([_sku(created_at=listed)], _sales(1, {**{i: 0 for i in range(180)}, **sparse}))
    assert gaps == full
    assert gaps[1]["avg_daily_demand"] == round(25 * 14 / 180, 2)
    assert gaps[1]["xyz_class"] == "Z"
    mean = 350 / 180
    assert gaps[1]["std_daily_demand"] == round(math.sqrt((25 * (14 - mean) ** 2 + 155 * mean ** 2) / 180), 4)


def test_one_sale_of_a_new_sku_is_averaged_over_a_week():
    created = datetime(2026, 6, 1, 3, 0, tzinfo=timezone.utc)
    skus, _ = _metrics([_sku(created_at=created)], _sales(1, {0: 50}))
    assert skus[1]["avg_daily_demand"] == 7.14
    assert skus[1]["effective_daily_demand"] == 7.14  # The recent window is no longer than its history
    assert skus[1]["xyz_class"] == "Z"
    # Listed for 100 days and sold once: the quiet days count
    old, _ = _metrics([_sku(created_at=created - timedelta(days=99))], _sales(1, {0: 50}))
    assert old[1]["avg_daily_demand"] == 0.5


def test_sales_dated_after_today_are_ignored():
    sales = _sales(1, {i: 5 for i in range(180)}) + _sales(2, {i: 3 for i in range(180)})
    clean, _ = _metrics([_sku(1), _sku(2)], sales)
    dirty, result = _metrics([_sku(1), _sku(2)], sales + _sales(1, {-400: 9999}))
    assert dirty == clean
    assert result["summary"]["sales_as_of"] == "2026-06-01"


def test_reporting_one_sku_does_not_add_a_quiet_day_to_the_others():
    # Everything is reported up to yesterday; then the first SKU of the day is entered
    history = {i: 20 + i % 3 for i in range(1, 180)}
    both = _sales(1, history) + _sales(2, history)
    before, _ = _metrics([_sku(1), _sku(2)], both)
    after, result = _metrics([_sku(1), _sku(2)], both + _sales(1, {0: 20}))
    assert result["summary"]["sales_as_of"] == "2026-06-01"
    assert after[2] == before[2]
    other = [r for r in both if r["sku_id"] == 2]
    assert daily_series(other, TODAY) == daily_series(other, TODAY - timedelta(days=1))
    # The same up to a week; after that it has stopped selling
    late = _sales(3, {i: 20 for i in range(7, 180)}) + _sales(1, {0: 1})
    assert _metrics([_sku(1), _sku(3)], late)[0][3]["units_30d"] == 600
    assert daily_series([r for r in late if r["sku_id"] == 3], TODAY)[0][-1] == TODAY - timedelta(days=7)
    stopped = _sales(3, {i: 20 for i in range(8, 180)}) + _sales(1, {0: 1})
    assert _metrics([_sku(1), _sku(3)], stopped)[0][3]["units_30d"] == 22 * 20
    assert daily_series([r for r in stopped if r["sku_id"] == 3], TODAY)[1][-8:] == [0.0] * 8


def test_windows_end_on_the_last_reported_day_and_are_180_and_30_days_long():
    sales = _sales(1, {**{i: 1 for i in range(2, 300)}, 32: 100, 181: 1000, 182: 5000})
    skus, result = _metrics([_sku()], sales)
    assert result["summary"]["sales_as_of"] == "2026-05-30"
    assert skus[1]["units_30d"] == 30  # 100 units on the 31st day are outside
    assert skus[1]["avg_daily_demand"] == round((178 + 100 + 1000) / 180, 2)  # 5000 on the 181st day are outside


def test_no_skus_no_sales_and_no_revenue():
    result = compute_abc_xyz_inventory_metrics([], [], as_of_date=TODAY)
    assert result["skus"] == [] and result["summary"]["total_skus"] == 0
    skus, _ = _metrics([_sku(1), _sku(2, on_hand_qty=0)], [])
    assert [s["abc_class"] for s in skus.values()] == ["C", "C"]
    assert skus[2]["suggested_order_qty"] == 0
    assert skus[2]["risk_status"] != "REORDER_NOW"


def test_daily_series_fills_gaps_and_stays_inside_the_window():
    rows = _sales(1, {5: 7, 2: 3, -3: 99})
    days, sold = daily_series(rows, TODAY)
    assert days[0] == TODAY - timedelta(days=5) and days[-1] == TODAY - timedelta(days=2)
    assert sold == [7.0, 0.0, 0.0, 3.0]
    assert len(daily_series(rows, TODAY, listed_on=TODAY - timedelta(days=9))[0]) == 8
    assert len(daily_series(_sales(1, {900: 1}), TODAY)[0]) == 180
    assert daily_series([], TODAY) == ([TODAY], [0.0])


def test_forecast_keeps_the_weekly_shape_when_quiet_days_are_missing():
    # 5 on weekdays, 20 at weekends, nothing on Wednesdays, for which no rows exist
    rows = []
    for i in range(140):
        day = TODAY - timedelta(days=i)
        if day.weekday() != 2:
            rows.append({"sale_date": day, "sku_id": 1, "units_sold": 20 if day.weekday() >= 5 else 5})
    fc = forecast_sku_demand(*daily_series(rows, TODAY), horizon=14)
    assert fc["points"][0]["date"] == "2026-06-02"
    for point in fc["points"]:
        weekday = date.fromisoformat(point["date"]).weekday()
        expected = 0 if weekday == 2 else 20 if weekday >= 5 else 5
        assert abs(point["expected"] - expected) < 1.5, point


# ---------------------------------------------------------------------------
# 3. What-If Supply Shock Simulator
# ---------------------------------------------------------------------------

def test_simulate_supply_shock_escalates_risk_and_cash_need():
    today = date(2026, 6, 1)
    skus, sales = _sample_skus_and_sales(today)
    base = compute_abc_xyz_inventory_metrics(skus, sales, as_of_date=today)

    sim = simulate_supply_shock(
        base["skus"],
        lead_time_multiplier=2.0,
        demand_multiplier=1.6,
        cash_budget_vnd=200_000_000,
    )
    assert sim["scenario"]["lead_time_multiplier"] == 2.0
    assert sim["impact"]["shocked_safety_stock_units"] > sim["impact"]["baseline_safety_stock_units"]
    assert sim["impact"]["delta_cash_shock_vnd"] > 0
    assert len(sim["affected_skus"]) >= 1


def test_simulating_no_shock_changes_nothing():
    skus, sales = _sample_skus_and_sales(TODAY)
    skus[0].update(lead_time_days=7.25, lead_time_std_days=1.333)
    # Recent demand far from the average, where the deviation cannot be guessed from the variation coefficient
    skus.append(_sku(5, lead_time_std_days=0.0))
    sales += _sales(5, {i: 30 if i < 30 else 5 for i in range(180)})
    base = compute_abc_xyz_inventory_metrics(skus, sales, as_of_date=TODAY)
    sim = simulate_supply_shock(base["skus"], lead_time_multiplier=1.0, demand_multiplier=1.0)
    assert sim["affected_skus"] == []
    assert {k: v for k, v in sim["impact"].items() if k.startswith("delta")} == {
        "delta_stockout_imminent": 0, "delta_safety_stock_units": 0, "delta_cash_shock_vnd": 0,
    }


# ---------------------------------------------------------------------------
# 4. Pure-Python Auth Engine (PBKDF2 + HS256 JWT + 3-Tier RBAC)
# ---------------------------------------------------------------------------

def test_auth_password_hashing_and_malformed_hashes():
    h1 = hash_password("Admin@2026")
    h2 = hash_password("Admin@2026")
    assert h1 != h2
    assert verify_password("Admin@2026", h1)
    assert verify_password("Admin@2026", h2)
    assert not verify_password("Wrong!", h1)
    for bad in ("", "bad", "bcrypt$10$aa$bb", "pbkdf2_sha256$0$aa$bb", "pbkdf2_sha256$100$zzzz$0000", "pbkdf2_sha256$100$aa$bb"):
        assert not verify_password("Admin@2026", bad)


def test_older_weaker_hashes_still_verify_and_are_marked_for_renewal():
    salt = bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", b"Old password 1", salt, 10_000, dklen=32)
    old = f"pbkdf2_sha256$10000${salt.hex()}${digest.hex()}"
    assert verify_password("Old password 1", old)
    assert needs_rehash(old)
    assert not needs_rehash(hash_password("New password 1"))
    assert PBKDF2_ROUNDS >= 600_000
    # An unknown email costs as much time as a known one, and never matches
    assert not needs_rehash(UNKNOWN_USER_HASH)
    assert not verify_password("", UNKNOWN_USER_HASH)


@pytest.mark.parametrize("value", [None, "", "   ", "x" * 31, *sorted(PUBLISHED_SECRETS)])
def test_missing_short_or_published_signing_keys_are_refused(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("JWT_SECRET", raising=False)
    else:
        monkeypatch.setenv("JWT_SECRET", value)
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        get_jwt_secret()


def test_private_signing_key_is_accepted(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "k" * 32)
    assert get_jwt_secret() == "k" * 32


def test_auth_jwt_sign_verify_expiry_and_rbac():
    secret = "unit-test-secret"
    tok = sign_jwt(1, "admin@stockpulse.dev", "Nam", "SUPPLY_ADMIN", secret, ttl_seconds=3600)
    claims = verify_jwt(tok, secret)
    assert claims is not None
    assert claims.user_id == 1
    assert claims.role == "SUPPLY_ADMIN"

    assert verify_jwt(tok, "wrong-secret") is None
    parts = tok.split(".")
    assert verify_jwt(f"{parts[0]}.{parts[1]}x.{parts[2]}", secret) is None
    assert verify_jwt(tok, secret, now_unix=claims.exp + 5) is None
    assert verify_jwt("", secret) is None
    assert verify_jwt("two.parts", secret) is None
    assert verify_jwt("a.b.!!!", secret) is None
    assert verify_jwt("\u00e9.b.cccc", secret) is None
    assert verify_jwt("a.b.\u00e9", secret) is None

    # Default TTL when <= 0
    assert verify_jwt(sign_jwt(2, "p@sp.dev", "Anh", "PLANNER", secret, ttl_seconds=0), secret) is not None

    assert role_has_at_least("SUPPLY_ADMIN", "VIEWER")
    assert role_has_at_least("SUPPLY_ADMIN", "PLANNER")
    assert role_has_at_least("PLANNER", "PLANNER")
    assert not role_has_at_least("PLANNER", "SUPPLY_ADMIN")
    assert not role_has_at_least("VIEWER", "PLANNER")
    assert not role_has_at_least("INVALID", "VIEWER")


# ---------------------------------------------------------------------------
# 5. RFC 4180 Formula-Safe CSV Exporter
# ---------------------------------------------------------------------------

def test_csv_escape_and_exports():
    assert escape_csv_cell("Normal") == "Normal"
    assert escape_csv_cell("Has, comma") == '"Has, comma"'
    assert escape_csv_cell('Has "quote"') == '"Has ""quote"""'
    assert escape_csv_cell("=CMD|' /C calc'!A0") == "'=CMD|' /C calc'!A0"
    assert escape_csv_cell("+SUM(A1:A2)") == "'+SUM(A1:A2)"
    assert escape_csv_cell('@HYPERLINK("bad")') == '"\'@HYPERLINK(""bad"")"'
    assert escape_csv_cell("-42.5") == "-42.5"
    assert escape_csv_cell("-CMD()") == "'-CMD()"

    sku_csv = export_skus_csv(
        [
            {
                "sku_code": "SKU-EL-001",
                "name": "=HYPERLINK(\"evil\")",
                "category": "Electronics",
                "supplier_name": "Shenzhen, Co.",
                "abc_xyz": "AX",
                "risk_status": "STOCKOUT_IMMINENT",
                "on_hand_qty": 165,
                "on_order_qty": 0,
                "reorder_point": 350,
                "safety_stock": 80,
                "days_of_supply": 5.5,
                "unit_cost_vnd": 420000,
                "unit_price_vnd": 790000,
                "suggested_order_qty": 950,
                "suggested_po_cost_vnd": 399000000,
            }
        ]
    )
    assert "sku_code,name,category,supplier_name" in sku_csv
    assert '"\'=HYPERLINK(""evil"")"' in sku_csv
    assert '"Shenzhen, Co."' in sku_csv

    po_csv = export_purchase_orders_csv(
        [
            {
                "po_code": "PO-2026-0001",
                "supplier_name": "KeyCraft Taiwan",
                "status": "APPROVED",
                "total_units": 40,
                "total_cost_vnd": 44800000,
                "created_by": "planner@stockpulse.dev",
                "approved_by": "admin@stockpulse.dev",
                "created_at": "2026-12-25T00:00:00+00:00",
                "received_at": None,
                "expected_arrival_date": "2027-01-03",
                "received_units": 15,
                "closed_by": None,
                "close_reason": "=1+1, really",
            }
        ]
    )
    assert "po_code,supplier_name,status,total_units" in po_csv
    assert "PO-2026-0001,KeyCraft Taiwan,APPROVED,40,44800000" in po_csv
    assert po_csv.endswith("+00:00,,2027-01-03,15,,\"'=1+1, really\"\r\n") and sku_csv.count("\r\n") == sku_csv.count("\n") == 2
