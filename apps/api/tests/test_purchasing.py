"""Deliveries in parts, rejected and closed orders, monthly budgets, and the stock ledger."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json

import pytest

from app.business_day import business_today
from app.db import get_conn, init_db
from test_write_safety import (  # client is a fixture
    ADMIN,
    BIG_BUDGET,
    _at_once,
    _back_to_release_2_2,
    _commit,
    _in_days,
    _reschedule,
    _row,
    _signed_in,
    _sku,
    _stock,
    client,
)

pytestmark = pytest.mark.usefixtures("fresh_database")


@pytest.fixture
def planner(client):
    return _signed_in(client)


@pytest.fixture
def admin(client):
    return _signed_in(client, ADMIN)


def _line(sku_id, received, before=0):
    return {"sku_id": sku_id, "received_qty": received, "already_received_qty": before}


def _receive(client, headers, po_id, *lines):
    return client.post(f"/v1/po/{po_id}/receive", headers=headers, json={"items": list(lines)})


def _order(client, headers, po_id):
    return next(p for p in client.get("/v1/po", headers=headers).json()["purchase_orders"] if p["id"] == po_id)


def _approved(client, planner, admin, *items):
    body = [{"sku_id": sku_id, "ordered_qty": qty} for sku_id, qty in items]
    po_id = _commit(client, planner, cash_budget_vnd=BIG_BUDGET, items=body).json()["purchase_orders"][0]["id"]
    assert client.post(f"/v1/po/{po_id}/approve", headers=admin).status_code == 200
    return po_id


def _differences(client, headers):
    return client.get("/v1/stock/check", headers=headers).json()["differences"]


# --- Deliveries ------------------------------------------------------------------------------------


def test_order_can_arrive_in_parts(client, planner, admin):
    po_id = _approved(client, planner, admin, (1, 100), (5, 200))
    first = _receive(client, planner, po_id, _line(1, 60))
    assert first.status_code == 200, first.text
    assert (first.json()["status"], first.json()["received_units"], first.json()["open_units"]) == (
        "PARTIALLY_RECEIVED", 60, 240,
    )
    assert _stock(1) == (225, 40) and _stock(5) == (95, 200)
    # Only the rest is still a delivery to count on, and its date can still change
    assert [a["units"] for a in _sku(client, planner, 1)["arrivals"]] == [40]
    assert _reschedule(client, planner, po_id, _in_days(3)).status_code == 200
    assert _sku(client, planner, 1)["arrivals"][0]["date"] == _in_days(3)
    order = _order(client, planner, po_id)
    assert order["received_units"] == 60 and [it["received_qty"] for it in order["items"]] == [60, 0]
    assert _differences(client, planner) == []

    # Without a list, the rest has arrived
    last = client.post(f"/v1/po/{po_id}/receive", headers=planner).json()
    assert (last["status"], last["received_units"], last["open_units"]) == ("RECEIVED", 240, 0)
    assert _stock(1) == (265, 0) and _stock(5) == (295, 0)
    assert client.post(f"/v1/po/{po_id}/receive", headers=planner).status_code == 409
    assert _differences(client, planner) == []


def test_listing_the_last_units_completes_the_order(client, planner, admin):
    po_id = _approved(client, planner, admin, (1, 50), (5, 100))
    assert _receive(client, planner, po_id, _line(1, 50)).json()["status"] == "PARTIALLY_RECEIVED"
    assert _sku(client, planner, 1)["arrivals"] == []
    assert _receive(client, planner, po_id, _line(5, 100)).json()["status"] == "RECEIVED"


def test_same_delivery_sent_many_times_at_once_counts_once(client, planner, admin):
    po_id = _approved(client, planner, admin, (1, 100))
    codes = [r.status_code for r in _at_once(6, lambda _i: _receive(client, planner, po_id, _line(1, 10)))]
    assert sorted(codes) == [200] + [409] * 5
    assert _stock(1) == (175, 90)
    assert "recorded meanwhile (SKU-EL-001)" in _receive(client, planner, po_id, _line(1, 10)).json()["detail"]
    # Looking first and then recording the same quantity is a second delivery
    assert _receive(client, planner, po_id, _line(1, 10, before=10)).status_code == 200
    assert _stock(1) == (185, 80)


@pytest.mark.parametrize(
    "lines, status, message",
    [
        ([_line(1, 101)], 422, "SKU-EL-001 has 100 still to come, not 101"),
        ([_line(1, 10), _line(5, 201)], 422, "SKU-AC-005 has 200 still to come, not 201"),
        ([_line(1, 10), _line(2, 1)], 422, "not on PO-"),
        ([_line(1, 10), _line(1, 10)], 422, "appears twice"),
        ([_line(1, 0)], 422, "greater than 0"),
        ([_line(1, 10, before=5)], 409, "Nothing was saved"),
        ([{"sku_id": 1, "received_qty": 10}], 422, "Field required"),
        ([], 422, "at least 1"),
    ],
)
def test_delivery_that_cannot_be_right_changes_nothing(client, planner, admin, lines, status, message):
    po_id = _approved(client, planner, admin, (1, 100), (5, 200))
    res = _receive(client, planner, po_id, *lines)
    assert res.status_code == status and message in res.text
    assert _stock(1) == (165, 100) and _stock(5) == (95, 200)
    assert _order(client, planner, po_id)["status"] == "APPROVED"


# --- Orders that end early -------------------------------------------------------------------------


def test_rejecting_needs_a_reason_and_frees_the_units(client, planner, admin):
    path = "/v1/po/2/reject"
    assert client.post(path, headers=planner, json={"reason": "Too expensive"}).status_code == 403
    for body in ({}, {"reason": "   "}, {"reason": " a "}):
        assert client.post(path, headers=admin, json=body).status_code == 422
    assert _stock(3) == (48, 20)

    assert client.post(path, headers=admin, json={"reason": "  Too expensive "}).json()["status"] == "REJECTED"
    order = _order(client, planner, 2)
    assert (order["status"], order["closed_by"], order["close_reason"]) == ("REJECTED", ADMIN[0], "Too expensive")
    assert order["cancelled_at"] and _stock(3) == (48, 0)
    for action, body in (("reject", {"reason": "Again"}), ("approve", None), ("cancel", None), ("receive", None)):
        assert client.post(f"/v1/po/2/{action}", headers=admin, json=body).status_code == 409, action
    # An approved order is cancelled, not rejected
    assert client.post("/v1/po/1/reject", headers=admin, json={"reason": "Changed my mind"}).status_code == 409
    assert _differences(client, planner) == []


def test_rest_of_a_partly_delivered_order_can_be_given_up(client, planner, admin):
    po_id = _approved(client, planner, admin, (1, 100), (5, 200))
    _receive(client, planner, po_id, _line(1, 60), _line(5, 200))
    assert client.post(f"/v1/po/{po_id}/cancel", headers=planner).status_code == 403
    closed = client.post(f"/v1/po/{po_id}/cancel", headers=admin, json={"reason": "Supplier ran out"}).json()
    assert (closed["status"], closed["released_units"]) == ("CLOSED_SHORT", 40)
    # What arrived stays in stock
    assert _stock(1) == (225, 0) and _stock(5) == (295, 0)
    assert _sku(client, planner, 1)["arrivals"] == []
    assert _order(client, planner, po_id)["close_reason"] == "Supplier ran out"
    assert client.post(f"/v1/po/{po_id}/receive", headers=planner).status_code == 409
    assert _differences(client, planner) == []
    csv = client.get("/v1/po/export.csv", headers=planner).text.split("\r\n")
    assert csv[0].endswith(",received_units,closed_by,close_reason")
    assert csv[1].endswith(f",260,{ADMIN[0]},Supplier ran out") and ",CLOSED_SHORT,300," in csv[1]


def test_receiving_and_cancelling_at_once_leave_one_consistent_result(client, planner, admin):
    po_id = _approved(client, planner, admin, (1, 100))
    _receive(client, planner, po_id, _line(1, 10))
    codes = _at_once(
        2,
        lambda i: (
            client.post(f"/v1/po/{po_id}/cancel", headers=admin)
            if i
            else client.post(f"/v1/po/{po_id}/receive", headers=planner)
        ).status_code,
    )
    assert sorted(codes) == [200, 409]
    assert _stock(1) in ((265, 0), (175, 0))
    assert _differences(client, planner) == []


# --- Budgets ---------------------------------------------------------------------------------------


def _budget(client, headers, limit, month=None):
    month = month or f"{business_today():%Y-%m}"
    return client.post("/v1/budgets", headers=headers, json={"month": month, "limit_vnd": limit})


def _this_month(client, headers):
    body = client.get("/v1/budgets", headers=headers).json()
    return next(m for m in body["months"] if m["month"] == body["current_month"])


def test_approval_stays_within_the_budget_of_the_month(client, planner, admin):
    # The seeded keyboard order, approved just now, cost 44.8 million; order 2 costs 33 million
    assert _this_month(client, planner) == {
        "month": f"{business_today():%Y-%m}", "limit_vnd": None, "approved_vnd": 44_800_000, "remaining_vnd": None,
    }
    assert client.get("/v1/budgets", headers=planner).json()["awaiting_approval_vnd"] == 33_000_000
    assert _budget(client, planner, 1).status_code == 403

    assert _budget(client, admin, 77_799_999).status_code == 200
    refused = client.post("/v1/po/2/approve", headers=admin)
    assert refused.status_code == 409
    assert "PO-2026-0002 costs 33,000,000 VND, but only 32,999,999 VND of the 77,799,999 VND" in refused.json()["detail"]
    assert _order(client, planner, 2)["status"] == "SUBMITTED"

    # Exactly enough
    assert _budget(client, admin, 77_800_000).status_code == 200
    assert client.post("/v1/po/2/approve", headers=admin).status_code == 200
    assert _this_month(client, planner)["remaining_vnd"] == 0
    # Lowered afterwards, it is overdrawn; the orders stand
    assert _budget(client, admin, 50_000_000).status_code == 200
    assert _this_month(client, planner)["remaining_vnd"] == -27_800_000


def test_orders_that_end_early_give_their_budget_back(client, planner, admin):
    po_id = _approved(client, planner, admin, (1, 100))  # 42 million
    assert _this_month(client, planner)["approved_vnd"] == 86_800_000
    _receive(client, planner, po_id, _line(1, 50))
    assert _this_month(client, planner)["approved_vnd"] == 86_800_000
    client.post(f"/v1/po/{po_id}/cancel", headers=admin)
    assert _this_month(client, planner)["approved_vnd"] == 65_800_000  # Half of it arrived
    client.post("/v1/po/1/cancel", headers=admin)
    assert _this_month(client, planner)["approved_vnd"] == 21_000_000


def test_two_approvals_at_once_cannot_both_take_the_last_of_the_budget(client, planner, admin):
    ids = [
        _commit(client, planner, cash_budget_vnd=BIG_BUDGET, items=[{"sku_id": 1, "ordered_qty": 50}]).json()[
            "purchase_orders"
        ][0]["id"]
        for _ in range(6)
    ]
    _budget(client, admin, 44_800_000 + 2 * 21_000_000)
    codes = _at_once(6, lambda i: client.post(f"/v1/po/{ids[i]}/approve", headers=admin).status_code)
    assert sorted(codes) == [200] * 2 + [409] * 4
    assert _this_month(client, planner)["remaining_vnd"] == 0


def test_month_follows_the_business_time_zone(client, planner, admin):
    first = business_today().replace(day=1)
    with get_conn() as conn:  # 00:30 on the first in Vietnam is still last month in UTC
        conn.execute(
            "UPDATE purchase_orders SET approved_at = (%s::timestamp + interval '30 minutes') AT TIME ZONE %s WHERE id = 1",
            (first, "Asia/Ho_Chi_Minh"),
        )
    assert _this_month(client, planner)["approved_vnd"] == 44_800_000
    with get_conn() as conn:
        conn.execute("UPDATE purchase_orders SET approved_at = approved_at - interval '1 hour' WHERE id = 1")
    last_month = f"{first - timedelta(days=1):%Y-%m}"
    assert [(m["month"], m["approved_vnd"]) for m in client.get("/v1/budgets", headers=planner).json()["months"]] == [
        (f"{first:%Y-%m}", 0), (last_month, 44_800_000),
    ]
    # Last month's orders do not use up this month's budget
    _budget(client, admin, 33_000_000)
    assert client.post("/v1/po/2/approve", headers=admin).status_code == 200


def test_budget_month_is_checked_and_a_limit_can_be_removed(client, planner, admin):
    today = business_today()
    past = f"{today.replace(day=1) - timedelta(days=1):%Y-%m}"
    for month in (past, "2026-13", "0000-01", f"{today.year + 3}-01", "2027-1", "soon"):
        assert _budget(client, admin, 1, month).status_code == 422, month
    assert _budget(client, admin, -1).status_code == 422
    assert client.post("/v1/budgets", headers=admin, json={"month": f"{today:%Y-%m}"}).status_code == 422

    _budget(client, admin, 0)
    assert client.post("/v1/po/2/approve", headers=admin).status_code == 409
    assert _budget(client, admin, None).status_code == 200
    assert _this_month(client, planner)["limit_vnd"] is None
    assert client.post("/v1/po/2/approve", headers=admin).status_code == 200


# --- Stock ledger ----------------------------------------------------------------------------------


def _count(client, headers, sku_id, counted, on_hand, reason="Yearly stock count"):
    body = {"counted_qty": counted, "on_hand_qty": on_hand, "reason": reason}
    return client.post(f"/v1/skus/{sku_id}/count", headers=headers, json=body)


def test_count_sets_the_stock_and_explains_the_difference(client, planner, admin):
    done = _count(client, planner, 4, 315, 320, "Five damaged in the flood")
    assert done.status_code == 200 and done.json()["change"] == -5
    assert _stock(4) == (315, 40)
    assert _count(client, planner, 4, 315, 315).json()["change"] == 0  # Counted, and right
    # The answer got lost and the page sends it again, or a sale came in between
    assert "now has 315 on hand, not 320" in _count(client, planner, 4, 310, 320).json()["detail"]
    assert client.post("/v1/po/1/receive", headers=planner).status_code == 200

    moves = client.get("/v1/skus/4/movements", headers=planner).json()
    assert [(m["movement_type"], m["delta_on_hand"], m["on_hand_after"], m["on_order_after"]) for m in moves["movements"]] == [
        ("PO_RECEIVED", 40, 355, 0), ("STOCK_COUNT", 0, 315, 40), ("STOCK_COUNT", -5, 315, 40), ("OPENING_BALANCE", 320, 320, 40),
    ]
    assert moves["movements"][0]["po_code"] == "PO-2026-0001"
    assert moves["movements"][2]["notes"] == "Five damaged in the flood" and moves["next_before_id"] is None
    logs = client.get("/v1/audit-logs", headers=admin).json()["logs"]
    assert any(log["action"] == "STOCK_COUNTED" and "(-5): Five damaged" in log["summary"] for log in logs)
    assert _differences(client, planner) == []


def test_count_is_checked(client, planner):
    viewer = _signed_in(client, ("viewer@stockpulse.dev", "Viewer@2026"))
    assert _count(client, viewer, 4, 1, 320).status_code == 403
    assert _count(client, planner, 999, 1, 1).status_code == 404
    assert _count(client, planner, 4, -1, 320).status_code == 422
    assert _count(client, planner, 4, 1, 320, " ").status_code == 422
    assert _stock(4) == (320, 40)


def test_count_waits_for_a_sale_under_way_and_does_not_overwrite_it(client, planner):
    with ThreadPoolExecutor(1) as pool, get_conn() as conn:
        conn.execute("UPDATE skus SET on_hand_qty = 308 WHERE id = 4")
        conn.execute(
            "INSERT INTO inventory_movements (sku_id, movement_type, delta_on_hand, actor_email) "
            "VALUES (4, 'SALE_DEDUCTION', -12, 'planner@stockpulse.dev')"
        )
        count = pool.submit(_count, client, planner, 4, 300, 320)
        with pytest.raises(TimeoutError):
            count.result(timeout=1)
        conn.commit()
        assert count.result(timeout=10).status_code == 409
    assert _stock(4)[0] == 308


def test_stock_beyond_the_limit_of_one_delivery_can_be_counted(client, planner):
    with get_conn() as conn:
        conn.execute("UPDATE skus SET on_hand_qty = 1500000 WHERE id = 4")
        conn.execute("UPDATE inventory_movements SET delta_on_hand = 1500000 WHERE sku_id = 4")
    assert _count(client, planner, 4, 1_499_999, 1_500_000).json()["change"] == -1
    assert _count(client, planner, 4, 2**31, 1_499_999).status_code == 422


@pytest.mark.parametrize("text", ["abc\x00def", "abc\ud800def"])
def test_text_that_cannot_be_stored_is_refused(client, planner, admin, text):
    body = json.dumps({"reason": text, "counted_qty": 1, "on_hand_qty": 320})
    for headers, path in ((admin, "/v1/po/2/reject"), (admin, "/v1/po/1/cancel"), (planner, "/v1/skus/4/count")):
        res = client.post(path, headers={**headers, "Content-Type": "application/json"}, content=body)
        assert res.status_code == 422 and "cannot be stored" in res.json()["detail"], path
    assert _stock(3) == (48, 20) and _stock(4) == (320, 40)


def test_ledger_is_read_in_pages(client, planner):
    for on_hand in (320, 319, 318, 317):
        assert _count(client, planner, 4, on_hand - 1, on_hand).status_code == 200
    seen, before = [], ""
    for _ in range(3):
        page = client.get(f"/v1/skus/4/movements?limit=2{before}", headers=planner).json()
        seen.append([m["on_hand_after"] for m in page["movements"]])
        before = f"&before_id={page['next_before_id']}"
    assert seen == [[316, 317], [318, 319], [320]] and page["next_before_id"] is None
    assert client.get("/v1/skus/4/movements?limit=5", headers=planner).json()["next_before_id"] is None
    assert client.get("/v1/skus/999/movements", headers=planner).status_code == 404
    assert client.get("/v1/skus/4/movements").status_code == 401


def test_check_finds_stock_that_does_not_add_up(client, planner):
    assert client.get("/v1/stock/check", headers=planner).json() == {"skus_checked": 12, "differences": []}
    with get_conn() as conn:
        conn.execute("UPDATE skus SET on_hand_qty = 100 WHERE id = 1")
        conn.execute("UPDATE purchase_orders SET status = 'CANCELLED' WHERE id = 2")
    assert [(d["sku_code"], d["ledger_on_hand"], d["on_order_qty"], d["open_order_units"]) for d in _differences(client, planner)] == [
        ("SKU-EL-001", 165, 0, 0), ("SKU-HM-003", 48, 20, 0),
    ]
    with get_conn() as conn:
        conn.execute("UPDATE skus SET on_hand_qty = 165 WHERE id = 1")


# --- Upgrade ---------------------------------------------------------------------------------------


def test_upgrade_from_2_2_knows_what_received_orders_brought(client, planner):
    assert client.post("/v1/po/1/receive", headers=planner).status_code == 200
    with get_conn() as conn:
        _back_to_release_2_2(conn)
    init_db()
    assert _row("SELECT received_qty AS n FROM purchase_order_items WHERE po_id = 1")["n"] == 40
    assert _row("SELECT received_qty AS n FROM purchase_order_items WHERE po_id = 2")["n"] == 0
    assert _differences(client, planner) == []
    assert _this_month(client, planner)["approved_vnd"] == 44_800_000
