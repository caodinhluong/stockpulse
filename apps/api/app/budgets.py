"""Monthly purchasing budgets. An order counts towards the month in which it is approved."""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from app.business_day import business_timezone, business_today
from app.db import get_conn
from app.shared import MAX_VND, broadcaster, record_audit, require_auth

router = APIRouter()

MAX_MONTHS_AHEAD = 24

_MONTH = "date_trunc('month', {} AT TIME ZONE %(tz)s)::date"

# What a month's approved orders cost. Of one that was closed short, only what arrived.
_APPROVED_BY_MONTH = f"""
    SELECT {_MONTH.format("po.approved_at")} AS month,
           SUM(i.unit_cost_vnd * CASE WHEN po.status = 'CLOSED_SHORT' THEN i.received_qty ELSE i.ordered_qty END)::bigint
               AS approved_vnd
    FROM purchase_orders po JOIN purchase_order_items i ON i.po_id = po.id
    WHERE po.approved_at IS NOT NULL AND po.status NOT IN ('REJECTED', 'CANCELLED')
    GROUP BY 1
"""


def _params(**more: Any) -> Dict[str, Any]:
    return {"tz": str(business_timezone()), **more}


class BudgetRequest(BaseModel):
    month: str = Field(..., pattern=r"^\d{4}-\d{2}$", examples=["2027-01"])
    # null takes the limit away
    limit_vnd: Optional[int] = Field(..., ge=0, le=MAX_VND)

    @field_validator("month")
    @classmethod
    def _this_month_or_later(cls, value: str) -> str:
        month, today = date.fromisoformat(f"{value}-01"), business_today()
        ahead = (month.year - today.year) * 12 + month.month - today.month
        if not 0 <= ahead <= MAX_MONTHS_AHEAD:
            raise ValueError(f"must be from this month ({today:%Y-%m}) to {MAX_MONTHS_AHEAD} months ahead")
        return value


def check_budget(conn: Any, po: Dict[str, Any]) -> None:
    """Refuses an order that does not fit into this month's budget. Call it before approving, in the same transaction."""
    # NOW() is also what approved_at will be. The lock makes approvals wait for each other, so that two
    # orders cannot both take the last of a budget.
    budget = conn.execute(
        f"SELECT month, limit_vnd FROM budgets WHERE month = {_MONTH.format('NOW()')} FOR UPDATE",
        _params(),
    ).fetchone()
    if not budget:
        return
    spent = conn.execute(
        f"SELECT approved_vnd FROM ({_APPROVED_BY_MONTH}) m WHERE month = %(month)s",
        _params(month=budget["month"]),
    ).fetchone()
    left = int(budget["limit_vnd"]) - (int(spent["approved_vnd"]) if spent else 0)
    cost = int(po["total_cost_vnd"])
    if cost > left:
        raise HTTPException(
            status_code=409,
            detail=(
                f"{po['po_code']} costs {cost:,} VND, but only {max(0, left):,} VND of the "
                f"{int(budget['limit_vnd']):,} VND budget for {budget['month']:%Y-%m} is left."
            ),
        )


@router.get("/v1/budgets")
def list_budgets(request: Request) -> Dict[str, Any]:
    """Every month with a limit or approved orders, newest first, and always the current one."""
    require_auth(request, "VIEWER")
    this_month = business_today().replace(day=1)
    with get_conn() as conn:
        rows = conn.execute(
            f"""
            SELECT month, b.limit_vnd, COALESCE(a.approved_vnd, 0) AS approved_vnd
            FROM budgets b
            FULL JOIN ({_APPROVED_BY_MONTH}) a USING (month)
            FULL JOIN (SELECT %(this_month)s::date AS month) t USING (month)
            ORDER BY month DESC
            """,
            _params(this_month=this_month),
        ).fetchall()
        waiting = conn.execute(
            "SELECT COALESCE(SUM(total_cost_vnd), 0)::bigint AS vnd FROM purchase_orders WHERE status = 'SUBMITTED'"
        ).fetchone()
    return {
        "current_month": f"{this_month:%Y-%m}",
        "awaiting_approval_vnd": int(waiting["vnd"]),
        "months": [
            {
                "month": f"{r['month']:%Y-%m}",
                "limit_vnd": r["limit_vnd"],
                "approved_vnd": int(r["approved_vnd"]),
                # Below zero if the limit was lowered after the approvals
                "remaining_vnd": None if r["limit_vnd"] is None else r["limit_vnd"] - int(r["approved_vnd"]),
            }
            for r in rows
        ],
    }


@router.post("/v1/budgets")
def set_budget(request: Request, payload: BudgetRequest) -> Dict[str, Any]:
    actor = require_auth(request, "SUPPLY_ADMIN")
    month = date.fromisoformat(f"{payload.month}-01")
    with get_conn() as conn:
        if payload.limit_vnd is None:
            conn.execute("DELETE FROM budgets WHERE month = %s", (month,))
            summary = f"Removed the budget limit for {payload.month}"
        else:
            conn.execute(
                """
                INSERT INTO budgets (month, limit_vnd, set_by) VALUES (%s, %s, %s)
                ON CONFLICT (month) DO UPDATE
                SET limit_vnd = EXCLUDED.limit_vnd, set_by = EXCLUDED.set_by, updated_at = NOW()
                """,
                (month, payload.limit_vnd, actor.email),
            )
            summary = f"Set the budget for {payload.month} to {payload.limit_vnd:,} VND"
        record_audit(conn, actor, "BUDGET_SET", payload.month, summary)

    broadcaster.publish("BUDGET_SET", summary, actor.email, payload.month)
    return {"month": payload.month, "limit_vnd": payload.limit_vnd}
