"""The stock ledger: what moved a SKU's stock, counting the shelf, and checking that it all adds up."""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.db import get_conn
from app.shared import Reason, broadcaster, record_audit, record_movement, require_auth

router = APIRouter()

MAX_STOCK = 2_147_483_647  # What the column holds; many deliveries can add up to more than one may bring


class StockCountRequest(BaseModel):
    counted_qty: int = Field(..., ge=0, le=MAX_STOCK)
    # The stock on hand the count was compared with. If it has moved since, the count is out of date.
    on_hand_qty: int = Field(..., ge=0)
    reason: Reason


@router.get("/v1/skus/{sku_id}/movements")
def list_movements(
    request: Request,
    sku_id: int,
    limit: int = Query(default=50, ge=1, le=200),
    before_id: Optional[int] = Query(default=None, ge=1),
) -> Dict[str, Any]:
    """Newest first, each with the stock it left behind. Pass next_before_id as before_id to get older ones."""
    require_auth(request, "VIEWER")
    with get_conn() as conn:
        sku = conn.execute("SELECT sku_code FROM skus WHERE id = %s", (sku_id,)).fetchone()
        if not sku:
            raise HTTPException(status_code=404, detail=f"SKU {sku_id} not found")
        # ponytail: adds up the SKU's whole ledger for every page; store the balance in the row if that gets slow.
        rows = conn.execute(
            """
            SELECT * FROM (
                SELECT m.*, po.po_code,
                       SUM(m.delta_on_hand) OVER upto AS on_hand_after,
                       SUM(m.delta_on_order) OVER upto AS on_order_after
                FROM inventory_movements m LEFT JOIN purchase_orders po ON po.id = m.po_id
                WHERE m.sku_id = %(sku_id)s
                -- The upgrade from 2.0 wrote opening balances after older movements
                WINDOW upto AS (ORDER BY m.movement_type <> 'OPENING_BALANCE', m.id)
            ) ledger
            WHERE %(before_id)s::bigint IS NULL OR id < %(before_id)s::bigint
            ORDER BY id DESC
            LIMIT %(limit)s + 1
            """,
            {"sku_id": sku_id, "before_id": before_id, "limit": limit},
        ).fetchall()
    page = rows[:limit]
    return {
        "sku_id": sku_id,
        "sku_code": sku["sku_code"],
        "movements": [
            {
                "id": r["id"],
                "movement_type": r["movement_type"],
                "delta_on_hand": r["delta_on_hand"],
                "delta_on_order": r["delta_on_order"],
                "on_hand_after": int(r["on_hand_after"]),
                "on_order_after": int(r["on_order_after"]),
                "po_code": r["po_code"],
                "actor_email": r["actor_email"],
                "notes": r["notes"],
                "created_at": r["created_at"].isoformat(),
            }
            for r in page
        ],
        "next_before_id": page[-1]["id"] if len(rows) > limit else None,
    }


@router.post("/v1/skus/{sku_id}/count")
def count_stock(request: Request, sku_id: int, payload: StockCountRequest) -> Dict[str, Any]:
    """
    Sets the stock on hand to what was counted. A count that finds nothing wrong is recorded too.
    Sales that are entered after the count are still deducted, so enter those made before it first.
    """
    actor = require_auth(request, "PLANNER")
    with get_conn() as conn:
        sku = conn.execute("SELECT sku_code, on_hand_qty FROM skus WHERE id = %s FOR UPDATE", (sku_id,)).fetchone()
        if not sku:
            raise HTTPException(status_code=404, detail=f"SKU {sku_id} not found")
        code, before = str(sku["sku_code"]), int(sku["on_hand_qty"])
        if before != payload.on_hand_qty:
            raise HTTPException(
                status_code=409,
                detail=f"{code} now has {before} on hand, not {payload.on_hand_qty}. Check the count again.",
            )
        change = payload.counted_qty - before
        conn.execute("UPDATE skus SET on_hand_qty = %s WHERE id = %s", (payload.counted_qty, sku_id))
        record_movement(conn, actor, sku_id, "STOCK_COUNT", change, 0, payload.reason)
        summary = f"Counted {payload.counted_qty} of {code} ({change:+d}): {payload.reason}"
        record_audit(conn, actor, "STOCK_COUNTED", code, summary)

    broadcaster.publish("STOCK_COUNTED", summary, actor.email, code)
    return {"sku_id": sku_id, "sku_code": code, "on_hand_qty": payload.counted_qty, "change": change}


@router.get("/v1/stock/check")
def check_stock(request: Request) -> Dict[str, Any]:
    """Compares the stock of every SKU with its ledger, and what is on order with the open orders."""
    require_auth(request, "VIEWER")
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT s.sku_code, s.on_hand_qty, s.on_order_qty,
                   COALESCE(m.on_hand, 0)::bigint AS ledger_on_hand,
                   COALESCE(m.on_order, 0)::bigint AS ledger_on_order,
                   COALESCE(o.units, 0)::bigint AS open_order_units
            FROM skus s
            LEFT JOIN (
                SELECT sku_id, SUM(delta_on_hand) AS on_hand, SUM(delta_on_order) AS on_order
                FROM inventory_movements GROUP BY sku_id
            ) m ON m.sku_id = s.id
            LEFT JOIN (
                SELECT i.sku_id, SUM(i.ordered_qty - i.received_qty) AS units
                FROM purchase_order_items i JOIN purchase_orders po ON po.id = i.po_id
                WHERE po.status IN ('SUBMITTED', 'APPROVED', 'PARTIALLY_RECEIVED')
                GROUP BY i.sku_id
            ) o ON o.sku_id = s.id
            ORDER BY s.id
            """
        ).fetchall()
    return {
        "skus_checked": len(rows),
        "differences": [
            r
            for r in rows
            if r["on_hand_qty"] != r["ledger_on_hand"]
            or not r["on_order_qty"] == r["ledger_on_order"] == r["open_order_units"]
        ],
    }
