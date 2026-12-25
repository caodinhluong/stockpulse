from __future__ import annotations

from datetime import date
import os
import threading
import time

from fastapi.testclient import TestClient
import httpx
import pytest
import uvicorn

from app.db import reset_and_reseed
from app.main import app


def _require_timescale() -> None:
    if not os.getenv("STOCKPULSE_TEST_DB"):
        pytest.skip("STOCKPULSE_TEST_DB not set; skipping real TimescaleDB integration test")
    reset_and_reseed()


def _login(client: TestClient, email: str, password: str) -> str:
    res = client.post("/v1/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return res.json()["token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_integration_health_timescaledb_and_rbac_matrix():
    _require_timescale()
    with TestClient(app) as client:
        # /health is public & confirms TimescaleDB hypertable active
        h = client.get("/health")
        assert h.status_code == 200
        hdata = h.json()
        assert hdata["timescaledb"] is True
        assert hdata["hypertable_sales_daily"] is True
        assert hdata["skus_count"] == 12
        assert hdata["sales_rows_count"] == 2160

        # Protected endpoints reject unauthenticated callers (401)
        assert client.get("/v1/overview").status_code == 401
        assert client.get("/v1/po").status_code == 401
        assert client.get("/v1/audit-logs").status_code == 401

        viewer_tok = _login(client, "viewer@stockpulse.dev", "Viewer@2026")
        planner_tok = _login(client, "planner@stockpulse.dev", "Planner@2026")
        admin_tok = _login(client, "admin@stockpulse.dev", "Admin@2026")

        # Viewer reads overview & POs, blocked on mutations & audit logs (403)
        assert client.get("/v1/overview", headers=_auth(viewer_tok)).status_code == 200
        assert client.post("/v1/po/commit", headers=_auth(viewer_tok), json={"cash_budget_vnd": 300_000_000}).status_code == 403
        assert client.get("/v1/audit-logs", headers=_auth(viewer_tok)).status_code == 403

        # Planner blocked on CFO-only approve, cancel, SKU creation, and audit logs (403)
        assert client.post("/v1/po/2/approve", headers=_auth(planner_tok)).status_code == 403
        assert client.post("/v1/po/2/cancel", headers=_auth(planner_tok)).status_code == 403
        assert client.get("/v1/audit-logs", headers=_auth(planner_tok)).status_code == 403

        # Admin has full access
        assert client.get("/v1/audit-logs", headers=_auth(admin_tok)).status_code == 200
        me = client.get("/v1/auth/me", headers=_auth(admin_tok))
        assert me.status_code == 200 and me.json()["role"] == "SUPPLY_ADMIN"


def test_integration_full_po_lifecycle_commit_approve_receive_and_cancel():
    _require_timescale()
    with TestClient(app) as client:
        planner_tok = _login(client, "planner@stockpulse.dev", "Planner@2026")
        admin_tok = _login(client, "admin@stockpulse.dev", "Admin@2026")

        # 1. Inspect baseline SKU #1 on_hand & on_order
        ov_before = client.get("/v1/overview", headers=_auth(planner_tok)).json()
        sku1_before = next(s for s in ov_before["skus"] if s["id"] == 1)
        assert sku1_before["on_hand_qty"] == 165
        assert sku1_before["on_order_qty"] == 0

        # 2. Planner commits an explicit PO for 100 units of SKU #1 -> on_order becomes 100
        commit = client.post(
            "/v1/po/commit",
            headers=_auth(planner_tok),
            json={"items": [{"sku_id": 1, "ordered_qty": 100}], "notes": "Integration PO test"},
        )
        assert commit.status_code == 201, commit.text
        po_id = commit.json()["purchase_orders"][0]["id"]
        assert commit.json()["purchase_orders"][0]["status"] == "SUBMITTED"

        ov_mid = client.get("/v1/overview", headers=_auth(planner_tok)).json()
        sku1_mid = next(s for s in ov_mid["skus"] if s["id"] == 1)
        assert sku1_mid["on_order_qty"] == 100

        # Cannot receive SUBMITTED PO before CFO approval (409)
        assert client.post(f"/v1/po/{po_id}/receive", headers=_auth(planner_tok)).status_code == 409

        # 3. Supply Admin approves SUBMITTED -> APPROVED
        approve = client.post(f"/v1/po/{po_id}/approve", headers=_auth(admin_tok))
        assert approve.status_code == 200 and approve.json()["status"] == "APPROVED"

        # 4. Planner receives goods APPROVED -> RECEIVED (on_order 100->0, on_hand 165->265!)
        receive = client.post(f"/v1/po/{po_id}/receive", headers=_auth(planner_tok))
        assert receive.status_code == 200 and receive.json()["received_units"] == 100

        # Double receive must return 409 Conflict!
        assert client.post(f"/v1/po/{po_id}/receive", headers=_auth(planner_tok)).status_code == 409

        ov_after = client.get("/v1/overview", headers=_auth(planner_tok)).json()
        sku1_after = next(s for s in ov_after["skus"] if s["id"] == 1)
        assert sku1_after["on_hand_qty"] == 265
        assert sku1_after["on_order_qty"] == 0

        # 5. Cancel seeded SUBMITTED PO #2 (20 units of SKU #3) -> releases on_order 20->0
        cancel = client.post("/v1/po/2/cancel", headers=_auth(admin_tok))
        assert cancel.status_code == 200 and cancel.json()["status"] == "CANCELLED"
        ov_c = client.get("/v1/overview", headers=_auth(admin_tok)).json()
        sku3 = next(s for s in ov_c["skus"] if s["id"] == 3)
        assert sku3["on_order_qty"] == 0


def test_integration_forecast_batch_sales_shock_sim_and_sku_create():
    _require_timescale()
    with TestClient(app) as client:
        planner_tok = _login(client, "planner@stockpulse.dev", "Planner@2026")
        admin_tok = _login(client, "admin@stockpulse.dev", "Admin@2026")

        # Forecast endpoint returns Holt-Winters for fast SKU #1 and Croston-SBA for intermittent SKU #9
        fc1 = client.get("/v1/skus/1/forecast?horizon=30", headers=_auth(planner_tok))
        assert fc1.status_code == 200
        assert "Holt-Winters" in fc1.json()["forecast"]["model"]
        assert len(fc1.json()["forecast"]["points"]) == 30

        fc9 = client.get("/v1/skus/9/forecast?horizon=14", headers=_auth(planner_tok))
        assert fc9.status_code == 200
        assert "Croston-SBA" in fc9.json()["forecast"]["model"]

        # Batch POS sales upsert with deduct_on_hand=True
        today_iso = date.today().isoformat()
        batch = client.post(
            "/v1/sales/batch",
            headers=_auth(planner_tok),
            json={
                "records": [
                    {"sku_id": 1, "sale_date": today_iso, "units_sold": 15, "deduct_on_hand": True},
                    {"sku_id": 2, "sale_date": today_iso, "units_sold": 10, "deduct_on_hand": True},
                ]
            },
        )
        assert batch.status_code == 201 and batch.json()["ingested_count"] == 2
        ov = client.get("/v1/overview", headers=_auth(planner_tok)).json()
        sku1 = next(s for s in ov["skus"] if s["id"] == 1)
        assert sku1["on_hand_qty"] == 150  # 165 - 15

        # What-If Supply Shock Simulator
        sim = client.post(
            "/v1/simulate/shock",
            headers=_auth(planner_tok),
            json={"lead_time_multiplier": 1.8, "demand_multiplier": 1.4, "cash_budget_vnd": 600_000_000},
        )
        assert sim.status_code == 200
        assert sim.json()["impact"]["delta_cash_shock_vnd"] > 0

        # Admin registers a new SKU; duplicate returns 409
        new_sku = {
            "sku_code": "SKU-NEW-999",
            "name": "USB4 NVMe Enclosure Pro",
            "category": "Storage",
            "supplier_name": "Shenzhen PowerCore Co.",
            "unit_cost_vnd": 650000,
            "unit_price_vnd": 1190000,
            "on_hand_qty": 80,
            "moq": 20,
            "lead_time_days": 8.0,
            "lead_time_std_days": 1.5,
        }
        r_new = client.post("/v1/skus", headers=_auth(admin_tok), json=new_sku)
        assert r_new.status_code == 201
        assert client.post("/v1/skus", headers=_auth(admin_tok), json=new_sku).status_code == 409


def test_integration_csv_exports_and_live_sse_stream():
    _require_timescale()

    # Boot real uvicorn on an ephemeral port to test real async SSE streaming
    port = 18086
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    srv = uvicorn.Server(config)
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{port}"
        for _ in range(40):
            try:
                if httpx.get(f"{base}/health", timeout=1.0).status_code == 200:
                    break
            except Exception:
                time.sleep(0.1)

        token = httpx.post(
            f"{base}/v1/auth/login",
            json={"email": "admin@stockpulse.dev", "password": "Admin@2026"},
        ).json()["token"]

        # 1. Verify both formula-safe CSV exports
        r_skus = httpx.get(f"{base}/v1/skus/export.csv", headers=_auth(token))
        assert r_skus.status_code == 200 and "text/csv" in r_skus.headers["content-type"]
        assert "SKU-EL-001" in r_skus.text

        r_pos = httpx.get(f"{base}/v1/po/export.csv", headers=_auth(token))
        assert r_pos.status_code == 200 and "PO-2026-0001" in r_pos.text

        # 2. Connect SSE stream, trigger PO approval, verify live stockpulse_event arrives!
        got_connected = False
        got_live_event = ""
        with httpx.Client(timeout=8.0) as client:
            with client.stream("GET", f"{base}/v1/events/stream?token={token}") as resp:
                assert resp.status_code == 200
                lines_iter = resp.iter_lines()
                for line in lines_iter:
                    if line.startswith("data:") and "connected" in line:
                        got_connected = True
                        # Trigger live mutation from another request
                        ap = httpx.post(f"{base}/v1/po/2/approve", headers=_auth(token))
                        assert ap.status_code == 200
                    elif line.startswith("data:") and "PO_APPROVED" in line:
                        got_live_event = line
                        break

        assert got_connected is True
        assert "PO-2026-0002" in got_live_event
    finally:
        srv.should_exit = True
        thread.join(timeout=3.0)
