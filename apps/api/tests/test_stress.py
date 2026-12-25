from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import os
import threading

from fastapi.testclient import TestClient
import pytest

from app.db import reset_and_reseed
from app.main import app


def _require_timescale() -> None:
    if not os.getenv("STOCKPULSE_TEST_DB"):
        pytest.skip("STOCKPULSE_TEST_DB not set; skipping real TimescaleDB stress test")
    reset_and_reseed()


def _login(client: TestClient, email: str, password: str) -> str:
    res = client.post("/v1/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200
    return res.json()["token"]


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_stress_10way_po_receive_race_zero_double_stock_inflation():
    _require_timescale()
    with TestClient(app) as client:
        planner_tok = _login(client, "planner@stockpulse.dev", "Planner@2026")

        # Seeded PO #1 (PO-2026-0001) is APPROVED for 40 units of SKU #4 (on_hand=320, on_order=40)
        workers = 10
        barrier = threading.Barrier(workers)

        def worker(_idx: int) -> int:
            barrier.wait()
            r = client.post("/v1/po/1/receive", headers=_auth(planner_tok))
            return r.status_code

        with ThreadPoolExecutor(max_workers=workers) as pool:
            codes = list(pool.map(worker, range(workers)))

        assert codes.count(200) == 1, f"Expected strictly 1 winner, got {codes}"
        assert codes.count(409) == workers - 1, f"Expected {workers - 1} conflicts, got {codes}"
        assert all(c < 500 for c in codes)

        # Verify SKU #4 on_hand increased EXACTLY once (320 + 40 = 360) and on_order = 0!
        ov = client.get("/v1/overview", headers=_auth(planner_tok)).json()
        sku4 = next(s for s in ov["skus"] if s["id"] == 4)
        assert sku4["on_hand_qty"] == 360
        assert sku4["on_order_qty"] == 0


def test_stress_12way_batch_sales_hypertable_upsert_storm():
    _require_timescale()
    with TestClient(app) as client:
        planner_tok = _login(client, "planner@stockpulse.dev", "Planner@2026")

        workers = 12
        barrier = threading.Barrier(workers)
        today = date.today()

        def worker(idx: int) -> int:
            barrier.wait()
            # Overlapping SKUs & dates to hammer TimescaleDB hypertable row locks in sorted order
            r = client.post(
                "/v1/sales/batch",
                headers=_auth(planner_tok),
                json={
                    "records": [
                        {"sku_id": 1, "sale_date": (today - timedelta(days=idx % 3)).isoformat(), "units_sold": 20 + idx},
                        {"sku_id": 2, "sale_date": (today - timedelta(days=(idx + 1) % 3)).isoformat(), "units_sold": 10 + idx},
                    ]
                },
            )
            return r.status_code

        with ThreadPoolExecutor(max_workers=workers) as pool:
            codes = list(pool.map(worker, range(workers)))

        assert codes.count(201) == workers, f"Expected {workers}/12 201 Created, got {codes}"
        assert all(c < 500 for c in codes)


def test_stress_10way_po_commit_storm_unique_codes_exact_on_order():
    _require_timescale()
    with TestClient(app) as client:
        planner_tok = _login(client, "planner@stockpulse.dev", "Planner@2026")

        workers = 10
        barrier = threading.Barrier(workers)

        def worker(idx: int):
            barrier.wait()
            r = client.post(
                "/v1/po/commit",
                headers=_auth(planner_tok),
                json={
                    "items": [{"sku_id": 1, "ordered_qty": 10}],
                    "notes": f"Concurrent commit #{idx}",
                },
            )
            po_code = r.json()["purchase_orders"][0]["po_code"] if r.status_code == 201 else None
            return r.status_code, po_code

        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(worker, range(workers)))

        statuses = [s for s, _ in results]
        po_codes = [c for _, c in results if c is not None]

        assert statuses.count(201) == workers, f"Expected {workers} 201s, got {statuses}"
        assert len(set(po_codes)) == workers, f"Duplicate PO codes generated: {po_codes}"

        # SKU #1 started at on_order=0; 10 concurrent commits of 10 units -> strictly 100!
        ov = client.get("/v1/overview", headers=_auth(planner_tok)).json()
        sku1 = next(s for s in ov["skus"] if s["id"] == 1)
        assert sku1["on_order_qty"] == 100
