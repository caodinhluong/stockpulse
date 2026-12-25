from __future__ import annotations

from datetime import date, timedelta

from app.engine.analytics import compute_abc_xyz_inventory_metrics, optimize_purchase_orders
from app.engine.auth import hash_password, role_has_at_least, sign_jwt, verify_jwt, verify_password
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
        assert pt["p10"] <= pt["p50"] <= pt["p90"]


def test_holt_winters_short_series_fallback():
    start = date(2026, 1, 1)
    dates = [start + timedelta(days=i) for i in range(8)]
    qtys = [5.0, 6.0, 4.0, 5.0, 7.0, 5.0, 6.0, 5.0]
    fc = forecast_sku_demand(dates, qtys, horizon=7)
    assert fc["backtest_days"] == 1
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
            }
        ]
    )
    assert "po_code,supplier_name,status,total_units" in po_csv
    assert "PO-2026-0001,KeyCraft Taiwan,APPROVED,40,44800000" in po_csv
