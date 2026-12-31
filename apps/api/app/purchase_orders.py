"""Purchase orders: planning within a budget, and the life of an order until its goods are in."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
import hashlib
from typing import Any, Dict, List, Optional, Sequence

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import PlainTextResponse
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, field_validator

from app.budgets import check_budget
from app.business_day import business_today
from app.db import get_conn
from app.engine.analytics import optimize_purchase_orders
from app.engine.auth import AuthClaims
from app.engine.csv_export import export_purchase_orders_csv
from app.shared import MAX_QTY, Reason, analytics, broadcaster, load_analytics, record_audit, record_movement, require_auth

router = APIRouter()

MAX_ARRIVAL_DAYS = 2 * 365
ON_ITS_WAY = ("APPROVED", "PARTIALLY_RECEIVED")


class OptimizePORequest(BaseModel):
    cash_budget_vnd: int = Field(..., ge=0)


class CommitPOItem(BaseModel):
    sku_id: int
    ordered_qty: int = Field(..., gt=0, le=MAX_QTY)
    # The on-order quantity the plan was made with. If it has changed, someone else has ordered meanwhile.
    expected_on_order_qty: Optional[int] = Field(default=None, ge=0)


class CommitPORequest(BaseModel):
    """With items, exactly those are ordered. Without, the server plans within the budget itself."""

    cash_budget_vnd: int = Field(..., ge=0)
    items: Optional[List[CommitPOItem]] = Field(default=None, min_length=1, max_length=10_000)
    notes: str = ""


class ExpectedArrivalRequest(BaseModel):
    expected_arrival_date: date

    @field_validator("expected_arrival_date")
    @classmethod
    def _still_to_come(cls, value: date) -> date:
        today = business_today()
        if not today <= value <= today + timedelta(days=MAX_ARRIVAL_DAYS):
            raise ValueError(f"must be from today ({today.isoformat()}) to {MAX_ARRIVAL_DAYS} days ahead")
        return value


class ReceivedLine(BaseModel):
    sku_id: int
    received_qty: int = Field(..., gt=0, le=MAX_QTY)
    # What had arrived before this delivery. If it has changed, someone has recorded a delivery meanwhile,
    # or this very request is being repeated.
    already_received_qty: int = Field(..., ge=0)


class ReceiveRequest(BaseModel):
    items: List[ReceivedLine] = Field(..., min_length=1, max_length=10_000)

    @field_validator("items")
    @classmethod
    def _one_line_per_sku(cls, value: List[ReceivedLine]) -> List[ReceivedLine]:
        if len({line.sku_id for line in value}) != len(value):
            raise ValueError("a SKU appears twice; send one quantity per SKU")
        return value


class RejectRequest(BaseModel):
    reason: Reason


class CancelRequest(BaseModel):
    reason: str = Field(default="", max_length=500)


def _fetch_po_list() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        pos = conn.execute(
            "SELECT * FROM purchase_orders ORDER BY created_at DESC, id DESC"
        ).fetchall()
        items = conn.execute(
            "SELECT * FROM purchase_order_items ORDER BY id ASC"
        ).fetchall()

    by_po: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for it in items:
        by_po[int(it["po_id"])].append(
            {
                "id": int(it["id"]),
                "sku_id": int(it["sku_id"]),
                "sku_code": it["sku_code"],
                "sku_name": it["sku_name"],
                "ordered_qty": int(it["ordered_qty"]),
                "received_qty": int(it["received_qty"]),
                "unit_cost_vnd": int(it["unit_cost_vnd"]),
                "subtotal_vnd": int(it["subtotal_vnd"]),
            }
        )

    out: List[Dict[str, Any]] = []
    for po in pos:
        out.append(
            {
                "id": int(po["id"]),
                "po_code": po["po_code"],
                "supplier_name": po["supplier_name"],
                "status": po["status"],
                "total_units": int(po["total_units"]),
                "received_units": sum(it["received_qty"] for it in by_po[int(po["id"])]),
                "total_cost_vnd": int(po["total_cost_vnd"]),
                "notes": po["notes"],
                "created_by": po["created_by"],
                "approved_by": po["approved_by"],
                "created_at": po["created_at"].isoformat() if po["created_at"] else None,
                "approved_at": po["approved_at"].isoformat() if po["approved_at"] else None,
                "expected_arrival_date": (
                    po["expected_arrival_date"].isoformat() if po["expected_arrival_date"] else None
                ),
                "received_at": po["received_at"].isoformat() if po["received_at"] else None,
                "cancelled_at": po["cancelled_at"].isoformat() if po["cancelled_at"] else None,
                "closed_by": po["closed_by"],
                "close_reason": po["close_reason"],
                "items": by_po[int(po["id"])],
            }
        )
    return out


@router.post("/v1/po/optimize")
def optimize_po(request: Request, payload: OptimizePORequest) -> Dict[str, Any]:
    require_auth(request, "VIEWER")
    return optimize_purchase_orders(load_analytics()["skus"], payload.cash_budget_vnd)


@router.get("/v1/po")
def list_purchase_orders(request: Request) -> Dict[str, Any]:
    require_auth(request, "VIEWER")
    return {"purchase_orders": _fetch_po_list()}


@router.get("/v1/po/export.csv")
def export_pos(request: Request) -> PlainTextResponse:
    require_auth(request, "VIEWER")
    csv_body = export_purchase_orders_csv(_fetch_po_list())
    return PlainTextResponse(
        content=csv_body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="stockpulse-purchase-orders.csv"'},
    )


def _claim_idempotency_key(
    conn: Any, actor: AuthClaims, key: str, payload: CommitPORequest
) -> Optional[Dict[str, Any]]:
    """
    Returns the first answer if this key was used before, or None if the caller is the first.
    While the first request is still running, the insert waits for it to finish.
    """
    fingerprint = hashlib.sha256(payload.model_dump_json().encode("utf-8")).hexdigest()
    claimed = conn.execute(
        """
        INSERT INTO idempotency_keys (actor_email, key, fingerprint) VALUES (%s, %s, %s)
        ON CONFLICT DO NOTHING
        RETURNING key
        """,
        (actor.email, key, fingerprint),
    ).fetchone()
    if claimed:
        return None
    earlier = conn.execute(
        "SELECT fingerprint, response FROM idempotency_keys WHERE actor_email = %s AND key = %s",
        (actor.email, key),
    ).fetchone()
    if earlier["fingerprint"] != fingerprint:
        raise HTTPException(status_code=422, detail="This Idempotency-Key was already used for a different order.")
    return earlier["response"]


def _check_order(payload: CommitPORequest, quantities: Dict[int, int], sku_map: Dict[int, Any]) -> None:
    """Called with the SKU rows locked: the order must be up to date, in whole MOQ lots and within budget."""
    stale = sorted(
        {
            str(sku_map[it.sku_id]["sku_code"])
            for it in payload.items or []
            if it.expected_on_order_qty not in (None, int(sku_map[it.sku_id]["on_order_qty"]))
        }
    )
    if stale:
        raise HTTPException(
            status_code=409,
            detail=f"Orders changed since this plan was made ({', '.join(stale)}). Review the new plan first.",
        )

    odd_lots = [
        f"{sku_map[sid]['sku_code']} comes in lots of {sku_map[sid]['moq']}, not {qty}"
        for sid, qty in quantities.items()
        if qty % max(1, int(sku_map[sid]["moq"])) != 0
    ]
    if odd_lots:
        raise HTTPException(status_code=422, detail=f"{'; '.join(odd_lots)}.")

    total = sum(qty * int(sku_map[sid]["unit_cost_vnd"]) for sid, qty in quantities.items())
    if total > payload.cash_budget_vnd:
        raise HTTPException(
            status_code=422,
            detail=f"The order costs {total:,} VND, over the budget of {payload.cash_budget_vnd:,} VND.",
        )


@router.post("/v1/po/commit", status_code=201)
def commit_purchase_orders(
    request: Request,
    payload: CommitPORequest,
    idempotency_key: Optional[str] = Header(default=None, min_length=8, max_length=200),
) -> Dict[str, Any]:
    """
    Creates one purchase order per supplier. A repeated request with the same Idempotency-Key gets the
    first answer again instead of a second set of orders.
    """
    actor = require_auth(request, "PLANNER")

    created_pos: List[Dict[str, Any]] = []
    year_str = business_today().strftime("%Y")

    with get_conn() as conn:
        if idempotency_key:
            earlier = _claim_idempotency_key(conn, actor, idempotency_key, payload)
            if earlier is not None:
                return earlier

        # SKU rows are always locked in id order, so two commits cannot deadlock.
        merged_qty: Dict[int, int] = defaultdict(int)
        if payload.items:
            for it in payload.items:
                merged_qty[it.sku_id] += it.ordered_qty
            sku_rows = conn.execute(
                "SELECT * FROM skus WHERE id = ANY(%s) ORDER BY id ASC FOR UPDATE",
                (sorted(merged_qty),),
            ).fetchall()
        else:
            # Plan only once every SKU is locked: a second request then sees what the first one ordered.
            sku_rows = conn.execute("SELECT * FROM skus ORDER BY id ASC FOR UPDATE").fetchall()
            plan = optimize_purchase_orders(analytics(conn)["skus"], payload.cash_budget_vnd)
            for o in plan["approved_orders"]:
                merged_qty[int(o["sku_id"])] = int(o["allocated_qty"])
            if not merged_qty:
                raise HTTPException(status_code=422, detail="Nothing needs ordering within this budget.")

        sku_map = {int(r["id"]): r for r in sku_rows}
        sorted_ids = sorted(merged_qty)
        missing = [sid for sid in sorted_ids if sid not in sku_map]
        if missing:
            raise HTTPException(status_code=404, detail=f"SKU ID(s) not found: {missing}")
        _check_order(payload, merged_qty, sku_map)

        by_supplier: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for sid in sorted_ids:
            s = sku_map[sid]
            qty = merged_qty[sid]
            by_supplier[str(s["supplier_name"])].append(
                {
                    "sku_id": sid,
                    "sku_code": str(s["sku_code"]),
                    "sku_name": str(s["name"]),
                    "ordered_qty": qty,
                    "unit_cost_vnd": int(s["unit_cost_vnd"]),
                    "subtotal_vnd": qty * int(s["unit_cost_vnd"]),
                }
            )

        for supplier_name in sorted(by_supplier.keys()):
            lines = by_supplier[supplier_name]
            seq_val = int(conn.execute("SELECT nextval('po_code_seq') AS seq").fetchone()["seq"])
            po_code = f"PO-{year_str}-{seq_val:04d}"
            total_units = sum(x["ordered_qty"] for x in lines)
            total_cost = sum(x["subtotal_vnd"] for x in lines)

            po_row = conn.execute(
                """
                INSERT INTO purchase_orders (
                    po_code, supplier_name, status, total_units, total_cost_vnd, notes, created_by
                )
                VALUES (%s, %s, 'SUBMITTED', %s, %s, %s, %s)
                RETURNING id, created_at
                """,
                (po_code, supplier_name, total_units, total_cost, payload.notes.strip(), actor.email),
            ).fetchone()
            po_id = int(po_row["id"])

            for ln in lines:
                conn.execute(
                    """
                    INSERT INTO purchase_order_items (
                        po_id, sku_id, sku_code, sku_name, ordered_qty, unit_cost_vnd, subtotal_vnd
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        po_id,
                        ln["sku_id"],
                        ln["sku_code"],
                        ln["sku_name"],
                        ln["ordered_qty"],
                        ln["unit_cost_vnd"],
                        ln["subtotal_vnd"],
                    ),
                )
                conn.execute(
                    "UPDATE skus SET on_order_qty = on_order_qty + %s WHERE id = %s",
                    (ln["ordered_qty"], ln["sku_id"]),
                )
                record_movement(
                    conn, actor, ln["sku_id"], "PO_COMMITTED", 0, ln["ordered_qty"], f"Committed {po_code}", po_id
                )

            record_audit(
                conn,
                actor,
                "PO_COMMITTED",
                po_code,
                f"Committed {po_code} to {supplier_name}: {total_units} units ({total_cost:,} VND)",
            )
            created_pos.append(
                {
                    "id": po_id,
                    "po_code": po_code,
                    "supplier_name": supplier_name,
                    "status": "SUBMITTED",
                    "total_units": total_units,
                    "total_cost_vnd": total_cost,
                    "items": lines,
                }
            )

        result = {"created_count": len(created_pos), "purchase_orders": created_pos}
        if idempotency_key:
            conn.execute(
                "UPDATE idempotency_keys SET response = %s WHERE actor_email = %s AND key = %s",
                (Jsonb(result), actor.email, idempotency_key),
            )

    codes_str = ", ".join(p["po_code"] for p in created_pos)
    broadcaster.publish("PO_COMMITTED", f"Committed {len(created_pos)} PO(s): {codes_str}", actor.email, codes_str)
    return result


def _lock_order(conn: Any, po_id: int, action: str, allowed: Sequence[str]) -> Dict[str, Any]:
    po = conn.execute("SELECT * FROM purchase_orders WHERE id = %s FOR UPDATE", (po_id,)).fetchone()
    if not po:
        raise HTTPException(status_code=404, detail=f"Purchase order {po_id} not found.")
    if po["status"] not in allowed:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot {action} PO {po['po_code']} in status {po['status']} (expected {' or '.join(allowed)}).",
        )
    return po


def _lock_lines(conn: Any, po_id: int) -> List[Dict[str, Any]]:
    """The lines of an order that is locked already, with their SKUs locked in id order."""
    lines = conn.execute(
        """
        SELECT id, sku_id, sku_code, received_qty, ordered_qty - received_qty AS open_qty
        FROM purchase_order_items WHERE po_id = %s ORDER BY sku_id ASC
        """,
        (po_id,),
    ).fetchall()
    conn.execute(
        "SELECT id FROM skus WHERE id = ANY(%s) ORDER BY id ASC FOR UPDATE",
        (sorted({int(line["sku_id"]) for line in lines}),),
    )
    return lines


def _close_order(conn: Any, actor: AuthClaims, po: Dict[str, Any], status: str, reason: str) -> int:
    """Ends an order without the units that have not arrived, and returns how many that are."""
    movement = "PO_REJECTED" if status == "REJECTED" else "PO_CANCELLED"
    released = 0
    for line in _lock_lines(conn, po["id"]):
        qty = int(line["open_qty"])
        if not qty:
            continue
        released += qty
        conn.execute("UPDATE skus SET on_order_qty = on_order_qty - %s WHERE id = %s", (qty, line["sku_id"]))
        note = f"{status.replace('_', ' ').capitalize()} {po['po_code']}"
        record_movement(conn, actor, line["sku_id"], movement, 0, -qty, note, po["id"])
    conn.execute(
        "UPDATE purchase_orders SET status = %s, cancelled_at = NOW(), closed_by = %s, close_reason = %s WHERE id = %s",
        (status, actor.email, reason, po["id"]),
    )
    return released


@router.post("/v1/po/{po_id}/approve")
def approve_purchase_order(request: Request, po_id: int) -> Dict[str, Any]:
    actor = require_auth(request, "SUPPLY_ADMIN")
    with get_conn() as conn:
        po = _lock_order(conn, po_id, "approve", ("SUBMITTED",))
        check_budget(conn, po)
        lead = conn.execute(
            """
            SELECT CEIL(MAX(s.lead_time_days))::int AS days
            FROM purchase_order_items i JOIN skus s ON s.id = i.sku_id WHERE i.po_id = %s
            """,
            (po_id,),
        ).fetchone()
        # The supplier's usual lead time, until someone enters the date the supplier confirms
        expected = business_today() + timedelta(days=lead["days"] or 0)
        conn.execute(
            """
            UPDATE purchase_orders
            SET status = 'APPROVED', approved_by = %s, approved_at = NOW(), expected_arrival_date = %s
            WHERE id = %s
            """,
            (actor.email, expected, po_id),
        )
        po_code = str(po["po_code"])
        record_audit(
            conn, actor, "PO_APPROVED", po_code, f"CFO/Admin approved {po_code} ({int(po['total_cost_vnd']):,} VND)"
        )

    broadcaster.publish("PO_APPROVED", f"Approved {po_code} for warehouse receipt", actor.email, po_code)
    return {
        "po_id": po_id,
        "po_code": po_code,
        "status": "APPROVED",
        "approved_by": actor.email,
        "expected_arrival_date": expected.isoformat(),
    }


@router.post("/v1/po/{po_id}/reject")
def reject_purchase_order(request: Request, po_id: int, payload: RejectRequest) -> Dict[str, Any]:
    actor = require_auth(request, "SUPPLY_ADMIN")
    with get_conn() as conn:
        po = _lock_order(conn, po_id, "reject", ("SUBMITTED",))
        _close_order(conn, actor, po, "REJECTED", payload.reason)
        po_code = str(po["po_code"])
        record_audit(conn, actor, "PO_REJECTED", po_code, f"Rejected {po_code}: {payload.reason}")

    broadcaster.publish("PO_REJECTED", f"Rejected {po_code}: {payload.reason}", actor.email, po_code)
    return {"po_id": po_id, "po_code": po_code, "status": "REJECTED"}


@router.post("/v1/po/{po_id}/expected-arrival")
def set_expected_arrival(request: Request, po_id: int, payload: ExpectedArrivalRequest) -> Dict[str, Any]:
    """Records the date the supplier confirmed, or a delay, on an order of which something is still to come."""
    actor = require_auth(request, "PLANNER")
    new_date = payload.expected_arrival_date
    with get_conn() as conn:
        po = _lock_order(conn, po_id, "change the arrival date of", ON_ITS_WAY)
        po_code = str(po["po_code"])
        conn.execute("UPDATE purchase_orders SET expected_arrival_date = %s WHERE id = %s", (new_date, po_id))
        record_audit(
            conn,
            actor,
            "PO_RESCHEDULED",
            po_code,
            f"Expected arrival of {po_code}: {po['expected_arrival_date'] or 'not set'} -> {new_date}",
        )

    broadcaster.publish("PO_RESCHEDULED", f"{po_code} is now expected on {new_date}", actor.email, po_code)
    return {"po_id": po_id, "po_code": po_code, "expected_arrival_date": new_date.isoformat()}


def _delivered(po_code: str, lines: List[Dict[str, Any]], payload: Optional[ReceiveRequest]) -> Dict[int, int]:
    """The units that arrived per SKU: those listed, or without a list everything that was still to come."""
    if payload is None:
        return {int(line["sku_id"]): int(line["open_qty"]) for line in lines if line["open_qty"]}

    by_sku = {int(line["sku_id"]): line for line in lines}
    strangers = [it.sku_id for it in payload.items if it.sku_id not in by_sku]
    if strangers:
        raise HTTPException(status_code=422, detail=f"SKU ID(s) not on {po_code}: {strangers}")
    moved = [
        str(by_sku[it.sku_id]["sku_code"])
        for it in payload.items
        if it.already_received_qty != by_sku[it.sku_id]["received_qty"]
    ]
    if moved:
        raise HTTPException(
            status_code=409,
            detail=(
                f"A delivery of {po_code} has been recorded meanwhile ({', '.join(moved)}). "
                "Nothing was saved. Check what is still to come first."
            ),
        )
    too_many = [
        f"{by_sku[it.sku_id]['sku_code']} has {by_sku[it.sku_id]['open_qty']} still to come, not {it.received_qty}"
        for it in payload.items
        if it.received_qty > by_sku[it.sku_id]["open_qty"]
    ]
    if too_many:
        raise HTTPException(status_code=422, detail=f"{'; '.join(too_many)}.")
    return {it.sku_id: it.received_qty for it in payload.items}


@router.post("/v1/po/{po_id}/receive")
def receive_purchase_order(
    request: Request, po_id: int, payload: Optional[ReceiveRequest] = None
) -> Dict[str, Any]:
    """Moves a delivery from on order to on hand. Without a body, everything that is still to come has arrived."""
    actor = require_auth(request, "PLANNER")
    with get_conn() as conn:
        po = _lock_order(conn, po_id, "receive", ON_ITS_WAY)
        po_code = str(po["po_code"])
        lines = _lock_lines(conn, po_id)
        delivered = _delivered(po_code, lines, payload)
        for line in lines:
            qty = delivered.get(int(line["sku_id"]), 0)
            if not qty:
                continue
            conn.execute(
                "UPDATE skus SET on_hand_qty = on_hand_qty + %s, on_order_qty = on_order_qty - %s WHERE id = %s",
                (qty, qty, line["sku_id"]),
            )
            conn.execute(
                "UPDATE purchase_order_items SET received_qty = received_qty + %s WHERE id = %s", (qty, line["id"])
            )
            record_movement(conn, actor, line["sku_id"], "PO_RECEIVED", qty, -qty, f"Received {po_code}", po_id)

        units = sum(delivered.values())
        still_open = sum(int(line["open_qty"]) for line in lines) - units
        status = "PARTIALLY_RECEIVED" if still_open else "RECEIVED"
        # received_at is the day of the latest delivery
        conn.execute("UPDATE purchase_orders SET status = %s, received_at = NOW() WHERE id = %s", (status, po_id))
        rest = f", {still_open} still to come" if still_open else ""
        record_audit(
            conn,
            actor,
            "PO_RECEIVED",
            po_code,
            f"Received goods for {po_code}: +{units} units transferred from on-order to on-hand{rest}",
        )

    broadcaster.publish("PO_RECEIVED", f"Received {po_code} (+{units} units on-hand{rest})", actor.email, po_code)
    return {
        "po_id": po_id,
        "po_code": po_code,
        "status": status,
        "received_units": units,
        "open_units": still_open,
    }


@router.post("/v1/po/{po_id}/cancel")
def cancel_purchase_order(request: Request, po_id: int, payload: Optional[CancelRequest] = None) -> Dict[str, Any]:
    """Cancels what is still to come. Goods that have arrived stay, and the order is then CLOSED_SHORT."""
    actor = require_auth(request, "SUPPLY_ADMIN")
    reason = payload.reason.strip() if payload else ""
    with get_conn() as conn:
        po = _lock_order(conn, po_id, "cancel", ("SUBMITTED", *ON_ITS_WAY))
        status = "CLOSED_SHORT" if po["status"] == "PARTIALLY_RECEIVED" else "CANCELLED"
        released = _close_order(conn, actor, po, status, reason)
        po_code = str(po["po_code"])
        done = f"Closed {po_code} short" if status == "CLOSED_SHORT" else f"Cancelled {po_code}"
        because = f": {reason}" if reason else ""
        record_audit(conn, actor, f"PO_{status}", po_code, f"{done}, {released} units are not coming{because}")

    broadcaster.publish(f"PO_{status}", f"{done}{because}", actor.email, po_code)
    return {"po_id": po_id, "po_code": po_code, "status": status, "released_units": released}
