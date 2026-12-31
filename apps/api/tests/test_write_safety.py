from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import subprocess
import sys
import threading

from fastapi.testclient import TestClient
import pytest

from app.business_day import business_today
from app.db import MIGRATIONS, get_conn, init_db, reset_and_reseed, seed_demo_data
from app.engine.auth import needs_rehash, sign_jwt
from app.main import app

pytestmark = pytest.mark.usefixtures("fresh_database")

ADMIN = ("admin@stockpulse.dev", "Admin@2026")
PLANNER = ("planner@stockpulse.dev", "Planner@2026")
BIG_BUDGET = 5_000_000_000


@pytest.fixture
def client(fresh_database):
    with TestClient(app) as c:
        yield c


def _signed_in(client: TestClient, account=PLANNER) -> dict[str, str]:
    res = client.post("/v1/auth/login", json={"email": account[0], "password": account[1]})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def _row(sql: str, *args):
    with get_conn() as conn:
        return conn.execute(sql, args).fetchone()


def _stock(sku_id: int) -> tuple[int, int]:
    row = _row("SELECT on_hand_qty, on_order_qty FROM skus WHERE id = %s", sku_id)
    return row["on_hand_qty"], row["on_order_qty"]


def _po_count() -> int:
    return _row("SELECT COUNT(*) AS n FROM purchase_orders")["n"]


def _at_once(count: int, call):
    barrier = threading.Barrier(count)

    def run(index: int):
        barrier.wait()
        return call(index)

    with ThreadPoolExecutor(max_workers=count) as pool:
        return list(pool.map(run, range(count)))


# --- Purchase orders -------------------------------------------------------------------------------


def _commit(client, headers, key=None, **body):
    extra = {"Idempotency-Key": key} if key else {}
    return client.post("/v1/po/commit", headers={**headers, **extra}, json=body)


def _plan(client, headers, budget=BIG_BUDGET):
    return client.post("/v1/po/optimize", headers=headers, json={"cash_budget_vnd": budget}).json()


def _plan_items(plan):
    return [
        {"sku_id": o["sku_id"], "ordered_qty": o["allocated_qty"], "expected_on_order_qty": o["on_order_qty"]}
        for o in plan["approved_orders"]
    ]


def _in_days(days: int) -> str:
    return (business_today() + timedelta(days=days)).isoformat()


def _sku(client, headers, sku_id):
    return next(s for s in client.get("/v1/overview", headers=headers).json()["skus"] if s["id"] == sku_id)


def _reschedule(client, headers, po_id, day):
    return client.post(f"/v1/po/{po_id}/expected-arrival", headers=headers, json={"expected_arrival_date": day})


def test_approved_order_gets_an_arrival_date_that_decides_the_risk(client):
    planner, admin = _signed_in(client), _signed_in(client, ADMIN)
    with get_conn() as conn:  # 32.48 a day: four days on the shelf
        conn.execute("UPDATE skus SET on_hand_qty = 130 WHERE id = 1")
        conn.execute("UPDATE inventory_movements SET delta_on_hand = 130 WHERE sku_id = 1")
        conn.execute("UPDATE skus SET lead_time_days = 11.2 WHERE id = 5")
    body = dict(cash_budget_vnd=BIG_BUDGET, items=[{"sku_id": 1, "ordered_qty": 1500}, {"sku_id": 5, "ordered_qty": 100}])
    po_id = _commit(client, planner, **body).json()["purchase_orders"][0]["id"]
    # Nothing is on its way before the approval
    assert _reschedule(client, planner, po_id, _in_days(2)).status_code == 409
    assert _sku(client, planner, 1)["arrivals"] == []

    # Both SKUs come in one delivery, so the slower one decides: 11.2 days, rounded up
    approved = client.post(f"/v1/po/{po_id}/approve", headers=admin)
    assert approved.json()["expected_arrival_date"] == _in_days(12)
    sku = _sku(client, planner, 1)
    assert sku["arrivals"] == [{"date": _in_days(12), "days_ahead": 12, "units": 1500}]
    assert (sku["risk_status"], sku["projected_stockout_date"]) == ("STOCKOUT_IMMINENT", _in_days(4))

    # The supplier can deliver sooner
    assert _reschedule(client, planner, po_id, _in_days(2)).status_code == 200
    sku = _sku(client, planner, 1)
    assert sku["risk_status"] == "HEALTHY" and sku["projected_stockout_date"] == _in_days(50)
    points = client.get("/v1/skus/1/forecast?horizon=7", headers=planner).json()["inventory_projection"]
    assert all(p["projected_on_hand"] > 0 for p in points)
    assert next(p for p in points if p["date"] == _in_days(2))["projected_on_hand"] > 1500
    assert next(p for p in points if p["date"] == _in_days(1))["projected_on_hand"] < 130

    listed = next(p for p in client.get("/v1/po", headers=planner).json()["purchase_orders"] if p["id"] == po_id)
    assert listed["expected_arrival_date"] == _in_days(2)
    logs = client.get("/v1/audit-logs", headers=admin).json()["logs"]
    assert logs[0]["action"] == "PO_RESCHEDULED" and f"{_in_days(12)} -> {_in_days(2)}" in logs[0]["summary"]

    # Once received it is stock, not a delivery
    assert client.post(f"/v1/po/{po_id}/receive", headers=planner).status_code == 200
    assert _sku(client, planner, 1)["arrivals"] == []
    assert _reschedule(client, planner, po_id, _in_days(5)).status_code == 409


def test_overdue_order_is_not_counted_on_until_it_gets_a_new_date(client):
    planner = _signed_in(client)
    with get_conn() as conn:
        conn.execute("UPDATE purchase_orders SET expected_arrival_date = %s WHERE id = 1", (_in_days(-1),))
    sku = _sku(client, planner, 4)
    assert (sku["overdue_qty"], sku["arrivals"], sku["on_order_qty"]) == (40, [], 40)
    assert _reschedule(client, planner, 1, _in_days(0)).status_code == 200
    sku = _sku(client, planner, 4)
    assert (sku["overdue_qty"], len(sku["arrivals"])) == (0, 1)


def test_stock_projection_starts_today_when_sales_are_reported_late(client):
    headers = _signed_in(client)
    today = business_today()

    def projection():
        body = client.get("/v1/skus/4/forecast?horizon=14", headers=headers).json()
        return body, [(p["date"], p["projected_on_hand"]) for p in body["inventory_projection"]]

    body, rows = projection()  # Everything is in: from tomorrow on
    assert (rows[0][0], len(rows), body["history"][-1]["units_sold"] is None) == (_in_days(1), 14, False)

    # 320 on hand now, whatever was sold in the five days nobody has reported
    with get_conn() as conn:
        conn.execute("DELETE FROM sales_daily WHERE sale_date > %s", (today - timedelta(days=6),))
    body, rows = projection()
    assert (rows[0][0], len(rows)) == (_in_days(0), 14)
    assert 300 < rows[0][1] < 320
    assert [h["date"] for h in body["history"] if h["units_sold"] is None] == [_in_days(-i) for i in (5, 4, 3, 2, 1)]
    assert body["forecast"]["points"][0]["date"] == _in_days(0)


def test_arrival_date_is_checked_and_needs_a_planner(client):
    planner = _signed_in(client)
    for day in (_in_days(-1), _in_days(731), "soon", None):
        assert _reschedule(client, planner, 1, day).status_code == 422
    assert _reschedule(client, planner, 999, _in_days(1)).status_code == 404
    viewer = _signed_in(client, ("viewer@stockpulse.dev", "Viewer@2026"))
    assert _reschedule(client, viewer, 1, _in_days(1)).status_code == 403
    assert str(_row("SELECT expected_arrival_date AS d FROM purchase_orders WHERE id = 1")["d"]) == _in_days(9)


def test_committed_plan_is_not_suggested_again(client):
    headers = _signed_in(client)
    plan = _plan(client, headers)
    assert len(plan["approved_orders"]) > 1
    res = _commit(client, headers, cash_budget_vnd=BIG_BUDGET, items=_plan_items(plan))
    assert res.status_code == 201, res.text
    assert _plan(client, headers)["approved_orders"] == []


def test_parallel_budget_commits_order_the_plan_once(client):
    headers = _signed_in(client)
    wanted = {o["sku_id"]: o["allocated_qty"] for o in _plan(client, headers)["approved_orders"]}
    before = {sku_id: _stock(sku_id)[1] for sku_id in wanted}
    results = _at_once(6, lambda _i: _commit(client, headers, cash_budget_vnd=BIG_BUDGET).status_code)
    assert sorted(results) == [201] + [422] * 5
    assert {sku_id: _stock(sku_id)[1] - before[sku_id] for sku_id in wanted} == wanted


def test_same_key_orders_once_and_returns_the_same_answer(client):
    headers = _signed_in(client)
    body = dict(cash_budget_vnd=BIG_BUDGET, items=[{"sku_id": 1, "ordered_qty": 50}])
    before = _po_count()
    answers = _at_once(8, lambda _i: _commit(client, headers, key="same-key-123", **body))
    assert [a.status_code for a in answers] == [201] * 8
    assert len({a.text for a in answers}) <= 2  # JSONB may order the fields differently
    assert len({a.json()["purchase_orders"][0]["po_code"] for a in answers}) == 1
    assert _po_count() == before + 1 and _stock(1)[1] == 50

    # Not for another order, and not shared between people
    other = _commit(client, headers, key="same-key-123", cash_budget_vnd=BIG_BUDGET, items=[{"sku_id": 2, "ordered_qty": 30}])
    assert other.status_code == 422 and "already used" in other.json()["detail"]
    assert _commit(client, _signed_in(client, ADMIN), key="same-key-123", **body).status_code == 201
    assert _stock(1)[1] == 100


def test_key_of_a_refused_order_can_be_used_again(client):
    headers = _signed_in(client)
    body = dict(cash_budget_vnd=1_000, items=[{"sku_id": 1, "ordered_qty": 50}])
    assert _commit(client, headers, key="retry-key-1", **body).status_code == 422
    assert _commit(client, headers, key="retry-key-1", **{**body, "cash_budget_vnd": BIG_BUDGET}).status_code == 201


def test_two_people_committing_the_same_plan_order_it_once(client):
    planner, admin = _signed_in(client), _signed_in(client, ADMIN)
    items = _plan_items(_plan(client, planner))
    before = _po_count()
    results = _at_once(
        2, lambda i: _commit(client, (planner, admin)[i], key=f"person-{i}-key", cash_budget_vnd=BIG_BUDGET, items=items)
    )
    assert sorted(r.status_code for r in results) == [201, 409]
    refused = next(r for r in results if r.status_code == 409)
    assert "Orders changed" in refused.json()["detail"]
    suppliers = {o["supplier_name"] for o in next(r for r in results if r.status_code == 201).json()["purchase_orders"]}
    assert _po_count() == before + len(suppliers)


@pytest.mark.parametrize(
    "body, status, message",
    [
        ({"items": [{"sku_id": 1, "ordered_qty": 50}]}, 422, None),
        ({"cash_budget_vnd": 20_999_999, "items": [{"sku_id": 1, "ordered_qty": 50}]}, 422, "over the budget"),
        ({"cash_budget_vnd": BIG_BUDGET, "items": [{"sku_id": 1, "ordered_qty": 1}]}, 422, "lots of 50"),
        ({"cash_budget_vnd": BIG_BUDGET, "items": [{"sku_id": 1, "ordered_qty": 75}]}, 422, "lots of 50"),
        ({"cash_budget_vnd": BIG_BUDGET, "items": [{"sku_id": 1, "ordered_qty": 10_000_000}]}, 422, None),
        ({"cash_budget_vnd": BIG_BUDGET, "items": []}, 422, None),
        ({"cash_budget_vnd": BIG_BUDGET, "items": [{"sku_id": 999, "ordered_qty": 10}]}, 404, "999"),
        ({"cash_budget_vnd": 0}, 422, "Nothing needs ordering"),
    ],
)
def test_orders_that_break_a_rule_change_nothing(client, body, status, message):
    before = _po_count()
    res = client.post("/v1/po/commit", headers=_signed_in(client), json=body)
    assert res.status_code == status, res.text
    if message:
        assert message in res.json()["detail"]
    assert _po_count() == before and _stock(1) == (165, 0)


def test_budget_covers_the_whole_order_and_may_be_used_up_exactly(client):
    headers = _signed_in(client)
    items = [{"sku_id": 1, "ordered_qty": 25}, {"sku_id": 2, "ordered_qty": 30}, {"sku_id": 1, "ordered_qty": 25}]
    cost = 50 * 420_000 + 30 * 890_000
    assert _commit(client, headers, cash_budget_vnd=cost - 1, items=items).status_code == 422
    assert _commit(client, headers, cash_budget_vnd=cost, items=items).status_code == 201
    assert _stock(1)[1] == 50 and _stock(2)[1] == 30


# --- Sales and stock -------------------------------------------------------------------------------


def _sale(sku_id: int, units: int, days_ago: int = 0, deduct: bool = True):
    day = business_today() - timedelta(days=days_ago)
    return {"sku_id": sku_id, "sale_date": day.isoformat(), "units_sold": units, "deduct_on_hand": deduct}


def _sold(sku_id: int, days_ago: int = 0) -> int:
    day = business_today() - timedelta(days=days_ago)
    return _row("SELECT units_sold FROM sales_daily WHERE sku_id = %s AND sale_date = %s", sku_id, day)["units_sold"]


def test_sending_or_correcting_a_day_moves_stock_by_the_difference(client):
    headers = _signed_in(client)

    def send(units, deduct=True):
        res = client.post("/v1/sales/ingest", headers=headers, json=_sale(1, units, deduct=deduct))
        assert res.status_code == 201, res.text
        return _sold(1), _stock(1)[0]

    assert send(12) == (12, 153)
    assert send(12) == (12, 153)
    assert send(5) == (5, 160)
    assert send(20) == (20, 145)
    assert send(8, deduct=False) == (8, 145)  # Stock is left alone...
    assert send(8) == (8, 157)  # ...until told otherwise, and then matches the total
    assert send(0) == (0, 165)


def test_same_batch_sent_by_many_at_once_is_deducted_once(client):
    headers = _signed_in(client)
    body = {"records": [_sale(1, 10), _sale(1, 7, days_ago=1), _sale(2, 4)]}
    codes = _at_once(8, lambda _i: client.post("/v1/sales/batch", headers=headers, json=body).status_code)
    assert codes == [201] * 8
    assert _stock(1)[0] == 165 - 17 and _stock(2)[0] == 195 - 4


def test_selling_more_than_is_in_stock_saves_nothing(client):
    headers = _signed_in(client)
    sold_before = _sold(2)
    res = client.post("/v1/sales/batch", headers=headers, json={"records": [_sale(2, 1), _sale(3, 49)]})
    assert res.status_code == 409
    assert "SKU-HM-003 has 48 on hand, but 49" in res.json()["detail"]
    assert _stock(2)[0] == 195 and _stock(3)[0] == 48 and _sold(2) == sold_before
    assert client.post("/v1/sales/ingest", headers=headers, json=_sale(3, 48)).status_code == 201
    assert _stock(3)[0] == 0
    # The sale did happen: it can still be recorded without touching stock
    assert client.post("/v1/sales/ingest", headers=headers, json=_sale(3, 60, deduct=False)).status_code == 201
    assert _sold(3) == 60 and _stock(3)[0] == 0


def test_stock_returned_by_a_correction_covers_the_rest_of_the_batch(client):
    headers = _signed_in(client)
    assert client.post("/v1/sales/ingest", headers=headers, json=_sale(3, 48, days_ago=0)).status_code == 201
    moved = {"records": [_sale(3, 40, days_ago=1), _sale(3, 8, days_ago=0)]}
    assert client.post("/v1/sales/batch", headers=headers, json=moved).status_code == 201
    assert _stock(3)[0] == 0


@pytest.mark.parametrize(
    "records",
    [
        [_sale(1, 5, days_ago=-1)],
        [_sale(1, 5, days_ago=-400)],
        [_sale(1, 5, days_ago=3 * 365 + 1)],
        [_sale(1, 3_000_000_000)],
        [_sale(1, -1)],
        [_sale(1, 5), _sale(1, 6)],
    ],
)
def test_impossible_sales_are_refused(client, records):
    headers = _signed_in(client)
    before = client.get("/v1/overview", headers=headers).json()
    assert client.post("/v1/sales/batch", headers=headers, json={"records": records}).status_code == 422
    assert client.get("/v1/overview", headers=headers).json() == before


def test_receiving_and_cancelling_keep_the_ledger_in_line(client):
    admin = _signed_in(client, ADMIN)
    assert client.post("/v1/po/1/receive", headers=admin).status_code == 200
    assert client.post("/v1/po/2/cancel", headers=admin).status_code == 200
    assert _stock(4) == (360, 0) and _stock(3) == (48, 0)


def test_stock_that_does_not_cover_an_order_is_reported_not_hidden(client):
    with get_conn() as conn:
        conn.execute("UPDATE skus SET on_order_qty = 0 WHERE id = 4")
        conn.execute("UPDATE inventory_movements SET delta_on_order = 0 WHERE sku_id = 4")
    res = client.post("/v1/po/1/receive", headers=_signed_in(client))
    assert res.status_code == 409 and "negative" in res.json()["detail"]
    assert _stock(4) == (320, 0)
    assert _row("SELECT status FROM purchase_orders WHERE id = 1")["status"] == "APPROVED"


NEW_SKU = {
    "sku_code": "SKU-NEW-1", "name": "New item", "category": "Core", "supplier_name": "Sup",
    "unit_cost_vnd": 1000, "unit_price_vnd": 2000, "on_hand_qty": 7,
}


def test_registering_the_same_sku_at_once_creates_one(client):
    admin = _signed_in(client, ADMIN)
    codes = _at_once(6, lambda _i: client.post("/v1/skus", headers=admin, json=NEW_SKU).status_code)
    assert sorted(codes) == [201] + [409] * 5


def test_new_sku_without_sales_can_be_viewed_and_forecast(client):
    admin = _signed_in(client, ADMIN)
    sku_id = client.post("/v1/skus", headers=admin, json=NEW_SKU).json()["sku"]["id"]
    res = client.get(f"/v1/skus/{sku_id}/forecast?horizon=7", headers=admin)
    assert res.status_code == 200
    assert res.json()["forecast"]["total_forecast_units"] == 0


# --- Access ----------------------------------------------------------------------------------------


def test_token_in_the_address_is_not_accepted(client):
    token = _signed_in(client)["Authorization"][7:]
    for path in ("/v1/overview", "/v1/events/stream", "/v1/auth/me"):
        assert client.get(f"{path}?token={token}").status_code == 401


@pytest.mark.parametrize("token", ["%C3%A9.b.cccc", "a.b", "a.b.c", ""])
def test_malformed_tokens_are_refused_cleanly(client, token):
    from urllib.parse import unquote_to_bytes

    res = client.get("/v1/overview", headers={"Authorization": b"Bearer " + unquote_to_bytes(token)})
    assert res.status_code == 401


def test_tokens_signed_with_a_published_key_are_refused(client):
    forged = sign_jwt(1, ADMIN[0], "X", "SUPPLY_ADMIN", "stockpulse-v2-dev-secret-change-in-production")
    assert client.get("/v1/audit-logs", headers={"Authorization": f"Bearer {forged}"}).status_code == 401


def test_sixth_wrong_password_is_refused_even_if_the_next_is_right(client):
    def attempt(password, email=PLANNER[0]):
        return client.post("/v1/auth/login", json={"email": email, "password": password})

    assert [attempt("wrong").status_code for _ in range(5)] == [401] * 5
    blocked = attempt(PLANNER[1])
    assert blocked.status_code == 429 and int(blocked.headers["Retry-After"]) > 800
    assert attempt(PLANNER[1], " PLANNER@stockpulse.dev ").status_code == 429
    assert attempt(ADMIN[1], ADMIN[0]).status_code == 200


def test_demo_accounts_only_work_while_demo_data_is_on(client, monkeypatch):
    assert client.get("/health").json()["demo_mode"] is True
    earlier = _signed_in(client, ADMIN)
    monkeypatch.setenv("AUTO_SEED", "false")
    assert client.get("/health").json()["demo_mode"] is False
    res = client.post("/v1/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]})
    assert res.status_code == 403 and "switched off" in res.json()["detail"]
    assert client.post("/v1/auth/login", json={"email": ADMIN[0], "password": "wrong"}).status_code == 401
    # Nor do sessions opened before it was switched off
    assert client.get("/v1/overview", headers=earlier).status_code == 401
    # And they are not advertised when they do not exist
    monkeypatch.setenv("AUTO_SEED", "true")
    with get_conn() as conn:
        conn.execute("DELETE FROM users")
    assert client.get("/health").json()["demo_mode"] is False


def test_wrong_settings_stop_the_start(monkeypatch):
    for name, value in (("JWT_SECRET", "short"), ("BUSINESS_TIMEZONE", "Asia/Hanoi")):
        with monkeypatch.context() as m:
            m.setenv(name, value)
            with pytest.raises(Exception, match="JWT_SECRET|Asia/Hanoi"):
                with TestClient(app):
                    pass


def test_sign_ins_during_a_database_outage_are_not_failures(monkeypatch):
    with TestClient(app, raise_server_exceptions=False) as client:
        with monkeypatch.context() as m:
            m.setenv("DATABASE_URL", "postgresql://nobody@127.0.0.1:1/none")
            for _ in range(6):
                assert client.post("/v1/auth/login", json={"email": PLANNER[0], "password": PLANNER[1]}).status_code == 500
        _signed_in(client)


def test_other_sites_are_not_allowed_by_cors(client):
    ask = {"Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "authorization"}
    evil = client.options("/v1/overview", headers={**ask, "Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in evil.headers
    own = client.options("/v1/overview", headers={**ask, "Origin": "http://localhost:5178"})
    assert own.headers["access-control-allow-origin"] == "http://localhost:5178"
    assert "access-control-allow-credentials" not in own.headers


def _create_user(email: str, password: str, role: str = "SUPPLY_ADMIN"):
    return subprocess.run(
        [sys.executable, "-m", "app.create_user", email, role, "Mai Tran"],
        input=password + "\n", text=True, capture_output=True, timeout=60,
    )


def test_empty_installation_can_be_started_and_signed_in_to(client):
    with get_conn() as conn:
        conn.execute(
            "TRUNCATE audit_logs, inventory_movements, purchase_order_items, purchase_orders, sales_daily, skus, users CASCADE"
        )
    done = _create_user("Mai@Example.com", "a long password")
    assert done.returncode == 0, done.stderr
    assert "password" not in done.stdout
    headers = _signed_in(client, ("mai@example.com", "a long password"))
    overview = client.get("/v1/overview", headers=headers)
    assert overview.status_code == 200 and overview.json()["skus"] == []
    for path in ("/v1/po", "/v1/skus/export.csv", "/v1/po/export.csv", "/v1/audit-logs"):
        assert client.get(path, headers=headers).status_code == 200, path
    assert client.post("/v1/simulate/shock", headers=headers, json={}).status_code == 200

    assert "already an account" in _create_user("mai@example.com", "another long one").stderr
    assert "reserved" in _create_user(ADMIN[0], "a long password").stderr
    assert "at least 12" in _create_user("other@example.com", "short").stderr


def test_password_hash_is_renewed_at_the_next_sign_in(client):
    import hashlib

    digest = hashlib.pbkdf2_hmac("sha256", ADMIN[1].encode(), bytes(16), 10_000, dklen=32)
    with get_conn() as conn:
        conn.execute(
            "UPDATE users SET password_hash = %s WHERE email = %s",
            (f"pbkdf2_sha256$10000${bytes(16).hex()}${digest.hex()}", ADMIN[0]),
        )
    _signed_in(client, ADMIN)
    assert not needs_rehash(_row("SELECT password_hash FROM users WHERE email = %s", ADMIN[0])["password_hash"])
    _signed_in(client, ADMIN)


# --- Upgrade and test safety -----------------------------------------------------------------------


def test_forecast_of_other_skus_is_unmoved_by_the_first_entry_of_the_day(client):
    headers = _signed_in(client)
    with get_conn() as conn:  # A normal morning: nothing entered for today yet
        conn.execute("DELETE FROM sales_daily WHERE sale_date = %s", (business_today(),))

    def forecasts():
        return [
            client.get(f"/v1/skus/{i}/forecast?horizon=30", headers=headers).json()["forecast"] for i in (1, 2, 5, 9)
        ]

    before = forecasts()
    assert client.post("/v1/sales/ingest", headers=headers, json=_sale(4, 9)).status_code == 201
    assert forecasts() == before


def test_plan_longer_than_a_page_can_be_committed(client):
    headers = _signed_in(client)
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO skus (sku_code, name, category, supplier_name, unit_cost_vnd, unit_price_vnd, moq)
            SELECT 'BULK-' || i, 'Bulk', 'Core', 'Sup', 1000, 2000, 1 FROM generate_series(1, 600) i
            """
        )
        ids = [r["id"] for r in conn.execute("SELECT id FROM skus WHERE sku_code LIKE 'BULK-%'").fetchall()]
    items = [{"sku_id": i, "ordered_qty": 1, "expected_on_order_qty": 0} for i in ids]
    assert _commit(client, headers, cash_budget_vnd=BIG_BUDGET, items=items).status_code == 201


def _back_to_release_2_2(conn):
    conn.execute("DELETE FROM schema_migrations WHERE name LIKE '003%'")
    conn.execute("DROP TABLE budgets")
    conn.execute("DROP INDEX idx_inventory_movements_sku")
    conn.execute("ALTER TABLE inventory_movements DROP CONSTRAINT inventory_movements_type_check")
    conn.execute("ALTER TABLE purchase_order_items DROP COLUMN received_qty")
    conn.execute("ALTER TABLE purchase_orders DROP COLUMN closed_by, DROP COLUMN close_reason, DROP CONSTRAINT purchase_orders_status_check")
    conn.execute(
        "ALTER TABLE purchase_orders ADD CONSTRAINT purchase_orders_status_check "
        "CHECK (status IN ('SUBMITTED', 'APPROVED', 'RECEIVED', 'CANCELLED'))"
    )


def _back_to_release_2_1(conn):
    _back_to_release_2_2(conn)
    conn.execute("DROP TABLE schema_migrations")
    conn.execute("ALTER TABLE purchase_orders DROP COLUMN expected_arrival_date")


def _back_to_release_2_0(conn):
    _back_to_release_2_1(conn)
    conn.execute("ALTER TABLE sales_daily DROP COLUMN units_deducted")


def test_upgrade_dates_the_orders_already_on_their_way():
    with get_conn() as conn:
        _back_to_release_2_1(conn)
        conn.execute("UPDATE purchase_orders SET approved_at = '2026-12-19 20:00+00'")
        conn.execute("UPDATE purchase_orders SET status = 'CANCELLED' WHERE id = 2")
    init_db()
    # Approved on the 20th, Vietnamese time, and the keyboard takes 9 days. Order 2 is not coming any more.
    assert str(_row("SELECT expected_arrival_date AS d FROM purchase_orders WHERE id = 1")["d"]) == "2026-12-29"
    assert _row("SELECT expected_arrival_date AS d FROM purchase_orders WHERE id = 2")["d"] is None


def test_each_migration_runs_once_even_when_two_processes_start_together():
    files = sorted(f.name for f in MIGRATIONS.glob("*.sql"))
    with get_conn() as conn:
        _back_to_release_2_1(conn)
    _at_once(4, lambda _i: init_db())
    with get_conn() as conn:
        assert [r["name"] for r in conn.execute("SELECT name FROM schema_migrations ORDER BY name")] == files


def test_processes_starting_together_on_an_empty_database_seed_it_once():
    with get_conn() as conn:
        conn.execute("TRUNCATE users, skus, purchase_orders, sales_daily, inventory_movements, audit_logs RESTART IDENTITY CASCADE")
    _at_once(3, lambda _i: seed_demo_data())
    assert (_row("SELECT COUNT(*) AS n FROM users")["n"], _row("SELECT COUNT(*) AS n FROM skus")["n"], _po_count()) == (3, 12, 2)


def test_upgrade_gives_back_what_the_previous_release_deducted_twice():
    today = business_today()
    with get_conn() as conn:
        _back_to_release_2_0(conn)
        conn.execute("DELETE FROM inventory_movements")
        # A day entered as 20 and corrected to 5 took out 25
        conn.execute("UPDATE sales_daily SET units_sold = 5 WHERE sku_id = 2 AND sale_date = %s", (today,))
        conn.execute("UPDATE skus SET on_hand_qty = 170 WHERE id = 2")
        for units in (20, 5):
            conn.execute(
                """
                INSERT INTO inventory_movements (sku_id, movement_type, delta_on_hand, actor_email, notes)
                VALUES (2, 'SALE_DEDUCTION', %s, 'planner@stockpulse.dev', %s)
                """,
                (-units, f"Sale on {today.isoformat()}"),
            )
    init_db()
    assert _stock(2)[0] == 170
    with TestClient(app) as client:
        assert client.post("/v1/sales/ingest", headers=_signed_in(client), json=_sale(2, 5)).status_code == 201
    assert _stock(2)[0] == 190


def test_upgrade_brings_the_ledger_in_line_and_knows_what_was_deducted():
    today = business_today()
    with get_conn() as conn:
        # As the previous release left it: no column, no opening balances, stock clamped at zero
        _back_to_release_2_0(conn)
        conn.execute("DELETE FROM inventory_movements")
        conn.execute("UPDATE sales_daily SET units_sold = 12 WHERE sku_id = 1 AND sale_date = %s", (today,))
        conn.execute("UPDATE skus SET on_hand_qty = 153 WHERE id = 1")
        conn.execute(
            """
            INSERT INTO inventory_movements (sku_id, movement_type, delta_on_hand, actor_email, notes)
            VALUES (1, 'SALE_DEDUCTION', -12, 'planner@stockpulse.dev', %s)
            """,
            (f"Sale on {today.isoformat()}",),
        )
    init_db()
    init_db()  # Starting again changes nothing
    assert _row("SELECT COUNT(*) AS n FROM inventory_movements WHERE sku_id = 1")["n"] == 2
    assert _row("SELECT SUM(units_deducted) AS n FROM sales_daily")["n"] == 12
    with TestClient(app) as client:
        headers = _signed_in(client)
        # The balance the ledger opened with was written last, but counts first
        moves = client.get("/v1/skus/1/movements", headers=headers).json()["movements"]
        assert {m["movement_type"]: m["on_hand_after"] for m in moves} == {"OPENING_BALANCE": 165, "SALE_DEDUCTION": 153}
        assert client.post("/v1/sales/ingest", headers=headers, json=_sale(1, 12)).status_code == 201
        assert _stock(1)[0] == 153
        assert client.post("/v1/sales/ingest", headers=headers, json=_sale(1, 10)).status_code == 201
        assert _stock(1)[0] == 155


def test_wiping_refuses_a_database_not_meant_for_tests(monkeypatch):
    # The address answers nothing, so this also shows that the database is not touched first
    for url in ("postgresql://nobody@127.0.0.1:1/stockpulse", "postgresql://nobody@127.0.0.1:1/x_test_copy"):
        monkeypatch.setenv("DATABASE_URL", url)
        with pytest.raises(RuntimeError, match="Refusing to wipe"):
            reset_and_reseed()
    monkeypatch.delenv("DATABASE_URL")
    with pytest.raises(RuntimeError, match="Refusing to wipe database 'stockpulse'"):
        reset_and_reseed()
    monkeypatch.undo()
