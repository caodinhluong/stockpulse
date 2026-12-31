"""What the endpoints of every module need: who is asking, what gets recorded, and the current figures."""

from __future__ import annotations

from typing import Annotated, Any, Dict, Optional

from fastapi import HTTPException, Request
from pydantic import StringConstraints

from app.business_day import business_today
from app.db import DEMO_USERS, auto_seed_enabled, get_conn
from app.engine.analytics import compute_abc_xyz_inventory_metrics
from app.engine.auth import AuthClaims, get_jwt_secret, role_has_at_least, verify_jwt
from app.events import EventBroadcaster

broadcaster = EventBroadcaster()

MAX_QTY = 1_000_000
MAX_VND = 1_000_000_000_000

# Why something was done, for whoever reads the history later
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]


def require_auth(request: Request, min_role: str = "VIEWER") -> AuthClaims:
    token: Optional[str] = None
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()

    claims = verify_jwt(token, get_jwt_secret())
    if claims is None or (claims.email in DEMO_USERS and not auto_seed_enabled()):
        raise HTTPException(status_code=401, detail="Missing or invalid authentication token.")
    if not role_has_at_least(claims.role, min_role):
        raise HTTPException(
            status_code=403,
            detail=f"Role {claims.role} lacks permission; requires {min_role} or higher.",
        )
    return claims


def record_audit(conn: Any, actor: AuthClaims, action: str, entity_id: str, summary: str) -> None:
    conn.execute(
        """
        INSERT INTO audit_logs (actor_email, actor_role, action, entity_id, summary)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (actor.email, actor.role, action, entity_id, summary),
    )


def record_movement(
    conn: Any,
    actor: AuthClaims,
    sku_id: int,
    movement_type: str,
    delta_on_hand: int,
    delta_on_order: int,
    notes: str,
    po_id: Optional[int] = None,
) -> None:
    """Every change of on_hand_qty or on_order_qty goes with one of these, so a SKU's movements add up to its stock."""
    conn.execute(
        """
        INSERT INTO inventory_movements (sku_id, po_id, movement_type, delta_on_hand, delta_on_order, actor_email, notes)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (sku_id, po_id, movement_type, delta_on_hand, delta_on_order, actor.email, notes),
    )


def analytics(conn: Any) -> Dict[str, Any]:
    skus = conn.execute("SELECT * FROM skus ORDER BY id ASC").fetchall()
    sales = conn.execute(
        "SELECT sale_date, sku_id, units_sold FROM sales_daily ORDER BY sale_date ASC"
    ).fetchall()
    deliveries = conn.execute(
        """
        SELECT i.sku_id, i.ordered_qty - i.received_qty AS ordered_qty, po.expected_arrival_date
        FROM purchase_order_items i JOIN purchase_orders po ON po.id = i.po_id
        WHERE po.status IN ('APPROVED', 'PARTIALLY_RECEIVED') AND i.received_qty < i.ordered_qty
          AND po.expected_arrival_date IS NOT NULL
        """
    ).fetchall()
    return compute_abc_xyz_inventory_metrics(skus, sales, business_today(), deliveries)


def load_analytics() -> Dict[str, Any]:
    with get_conn() as conn:
        return analytics(conn)
