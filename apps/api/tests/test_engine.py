from __future__ import annotations

from datetime import date, timedelta

from app.engine.analytics import compute_abc_xyz_inventory_metrics, optimize_purchase_orders
from app.engine.forecast import forecast_sku_demand


def test_holt_winters_seasonal_accuracy_and_intervals():
    start = date(2026, 1, 1)
    dates = [start + timedelta(days=i) for i in range(90)]
    # Clear weekly seasonality (+6 on Sat/Sun, -3 on Mon) + gentle upward trend
    pattern = [-3.0, 0.0, 0.5, 1.0, 2.0, 6.0, 5.5]
    qtys = [20.0 + 0.05 * i + pattern[i % 7] for i in range(90)]

    fc = forecast_sku_demand(dates, qtys, horizon=30)
    assert "Holt-Winters" in str(fc["model"])
    assert fc["backtest_days"] == 14
    assert float(fc["wape_pct"]) < 12.0
    assert len(fc["points"]) == 30
    for pt in fc["points"]:
        assert pt["p10"] <= pt["p50"] <= pt["p90"]


def test_croston_sba_triggers_on_intermittent_demand():
    start = date(2026, 1, 1)
    dates = [start + timedelta(days=i) for i in range(90)]
    qtys = [3.0 if i % 6 == 0 else 0.0 for i in range(90)]

    fc = forecast_sku_demand(dates, qtys, horizon=14)
    assert "Croston-SBA" in str(fc["model"])
    assert float(fc["zero_demand_ratio"]) > 0.7
    assert 0.2 <= float(fc["avg_daily_forecast"]) <= 1.0


def test_polars_duckdb_abc_xyz_rop_and_budget_po_optimizer():
    today = date(2026, 6, 1)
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
    ]

    sales = []
    for i in range(60):
        dt = today - timedelta(days=59 - i)
        sales.append({"sale_date": dt, "sku_id": 1, "units_sold": 10})
        sales.append({"sale_date": dt, "sku_id": 2, "units_sold": 4})
        sales.append({"sale_date": dt, "sku_id": 3, "units_sold": 1 if i % 10 == 0 else 0})

    res = compute_abc_xyz_inventory_metrics(skus, sales, as_of_date=today)
    by_code = {s["sku_code"]: s for s in res["skus"]}

    assert by_code["A-FAST"]["abc_class"] == "A"
    assert by_code["A-FAST"]["xyz_class"] == "X"
    assert by_code["A-FAST"]["risk_status"] == "STOCKOUT_IMMINENT"
    assert by_code["A-FAST"]["safety_stock"] > 0
    assert by_code["A-FAST"]["reorder_point"] > 100

    assert by_code["C-DEAD"]["risk_status"] == "DEAD_STOCK_TRAP"
    assert by_code["C-DEAD"]["suggested_order_qty"] == 0

    # Strict cash budget cap of 120M VND -> must respect budget strictly and prioritize A-FAST first
    po = optimize_purchase_orders(res["skus"], cash_budget_vnd=120_000_000)
    assert po["allocated_spend_vnd"] <= 120_000_000
    assert po["approved_orders"][0]["sku_code"] == "A-FAST"
    assert po["total_gross_margin_protected_vnd"] > 0
