"""Purchase orders: planning within a budget, and the life of an order until its goods are in."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
import hashlib
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import PlainTextResponse
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, field_validator

from app.business_day import business_today
from app.db import get_conn
from app.engine.analytics import optimize_purchase_orders
from app.engine.auth import AuthClaims
from app.engine.csv_export import export_purchase_orders_csv
from app.shared import MAX_QTY, analytics, broadcaster, load_analytics, record_audit, record_movement, require_auth

router = APIRouter()

MAX_ARRIVAL_DAYS = 2 * 365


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


@router.post("/v1/po/{po_id}/approve")
def approve_purchase_order(request: Request, po_id: int) -> Dict[str, Any]:
    actor = require_auth(request, "SUPPLY_ADMIN")
    with get_conn() as conn:
        po = conn.execute(
            "SELECT * FROM purchase_orders WHERE id = %s FOR UPDATE",
            (po_id,),
        ).fetchone()
        if not po:
            raise HTTPException(status_code=404, detail=f"Purchase order {po_id} not found.")
        if po["status"] != "SUBMITTED":
            raise HTTPException(
                status_code=409,
                detail=f"Cannot approve PO {po['po_code']} in status {po['status']} (expected SUBMITTED).",
            )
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
        record_audit(
            conn,
            actor,
            "PO_APPROVED",
            po["po_code"],
            f"CFO/Admin approved {po['po_code']} ({int(po['total_cost_vnd']):,} VND)",
        )
        po_code = str(po["po_code"])

    broadcaster.publish("PO_APPROVED", f"Approved {po_code} for warehouse receipt", actor.email, po_code)
    return {
        "po_id": po_id,
        "po_code": po_code,
        "status": "APPROVED",
        "approved_by": actor.email,
        "expected_arrival_date": expected.isoformat(),
    }


@router.post("/v1/po/{po_id}/expected-arrival")
def set_expected_arrival(request: Request, po_id: int, payload: ExpectedArrivalRequest) -> Dict[str, Any]:
    """Records the date the supplier confirmed, or a delay, on an order that is on its way."""
    actor = require_auth(request, "PLANNER")
    new_date = payload.expected_arrival_date
    with get_conn() as conn:
        po = conn.execute("SELECT * FROM purchase_orders WHERE id = %s FOR UPDATE", (po_id,)).fetchone()
        if not po:
            raise HTTPException(status_code=404, detail=f"Purchase order {po_id} not found.")
        po_code = str(po["po_code"])
        if po["status"] != "APPROVED":
            raise HTTPException(
                status_code=409,
                detail=f"{po_code} is {po['status']}; only an approved order has an arrival date.",
            )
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


@router.post("/v1/po/{po_id}/receive")
def receive_purchase_order(request: Request, po_id: int) -> Dict[str, Any]:
    actor = require_auth(request, "PLANNER")
    with get_conn() as conn:
        po = conn.execute(
            "SELECT * FROM purchase_orders WHERE id = %s FOR UPDATE",
            (po_id,),
        ).fetchone()
        if not po:
            raise HTTPException(status_code=404, detail=f"Purchase order {po_id} not found.")
        if po["status"] != "APPROVED":
            raise HTTPException(
                status_code=409,
                detail=f"Cannot receive PO {po['po_code']} in status {po['status']} (expected APPROVED).",
            )

        items = conn.execute(
            "SELECT sku_id, sku_code, ordered_qty FROM purchase_order_items WHERE po_id = %s ORDER BY sku_id ASC",
            (po_id,),
        ).fetchall()
        sku_ids = sorted({int(it["sku_id"]) for it in items})
        if sku_ids:
            conn.execute("SELECT id FROM skus WHERE id = ANY(%s) ORDER BY id ASC FOR UPDATE", (sku_ids,))

        received_units = 0
        for it in items:
            qty = int(it["ordered_qty"])
            received_units += qty
            conn.execute(
                """
                UPDATE skus
                SET on_hand_qty = on_hand_qty + %s,
                    on_order_qty = on_order_qty - %s
                WHERE id = %s
                """,
                (qty, qty, it["sku_id"]),
            )
            record_movement(conn, actor, it["sku_id"], "PO_RECEIVED", qty, -qty, f"Received {po['po_code']}", po_id)

        conn.execute(
            "UPDATE purchase_orders SET status = 'RECEIVED', received_at = NOW() WHERE id = %s",
            (po_id,),
        )
        po_code = str(po["po_code"])
        record_audit(
            conn,
            actor,
            "PO_RECEIVED",
            po_code,
            f"Received goods for {po_code}: +{received_units} units transferred from on-order to on-hand",
        )

    broadcaster.publish("PO_RECEIVED", f"Received {po_code} (+{received_units} units on-hand)", actor.email, po_code)
    return {"po_id": po_id, "po_code": po_code, "status": "RECEIVED", "received_units": received_units}


@router.post("/v1/po/{po_id}/cancel")
def cancel_purchase_order(request: Request, po_id: int) -> Dict[str, Any]:
    actor = require_auth(request, "SUPPLY_ADMIN")
    with get_conn() as conn:
        po = conn.execute(
            "SELECT * FROM purchase_orders WHERE id = %s FOR UPDATE",
            (po_id,),
        ).fetchone()
        if not po:
            raise HTTPException(status_code=404, detail=f"Purchase order {po_id} not found.")
        if po["status"] not in ("SUBMITTED", "APPROVED"):
            raise HTTPException(
                status_code=409,
                detail=f"Cannot cancel PO {po['po_code']} in status {po['status']}.",
            )

        items = conn.execute(
            "SELECT sku_id, ordered_qty FROM purchase_order_items WHERE po_id = %s ORDER BY sku_id ASC",
            (po_id,),
        ).fetchall()
        sku_ids = sorted({int(it["sku_id"]) for it in items})
        if sku_ids:
            conn.execute("SELECT id FROM skus WHERE id = ANY(%s) ORDER BY id ASC FOR UPDATE", (sku_ids,))

        for it in items:
            qty = int(it["ordered_qty"])
            conn.execute(
                "UPDATE skus SET on_order_qty = on_order_qty - %s WHERE id = %s",
                (qty, it["sku_id"]),
            )
            record_movement(conn, actor, it["sku_id"], "PO_CANCELLED", 0, -qty, f"Cancelled {po['po_code']}", po_id)

        conn.execute(
            "UPDATE purchase_orders SET status = 'CANCELLED', cancelled_at = NOW() WHERE id = %s",
            (po_id,),
        )
        po_code = str(po["po_code"])
        record_audit(conn, actor, "PO_CANCELLED", po_code, f"Cancelled {po_code} and released on-order reservation")

    broadcaster.publish("PO_CANCELLED", f"Cancelled {po_code}", actor.email, po_code)
    return {"po_id": po_id, "po_code": po_code, "status": "CANCELLED"}
