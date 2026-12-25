from __future__ import annotations

import asyncio
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
import json
import os
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.db import get_conn, init_db, seed_demo_data
from app.engine.analytics import compute_abc_xyz_inventory_metrics, optimize_purchase_orders
from app.engine.auth import AuthClaims, role_has_at_least, sign_jwt, verify_jwt, verify_password
from app.engine.csv_export import export_purchase_orders_csv, export_skus_csv
from app.engine.forecast import forecast_sku_demand
from app.engine.simulator import simulate_supply_shock
from app.events import EventBroadcaster


def get_jwt_secret() -> str:
    return os.getenv("JWT_SECRET", "stockpulse-v2-dev-jwt-secret-change-in-prod")


broadcaster = EventBroadcaster()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    seed_demo_data()
    yield


app = FastAPI(
    title="StockPulse v2.0 — Inventory Intelligence, ABC-XYZ & Time-Series Forecasting API",
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Request DTOs
# ---------------------------------------------------------------------------

class LoginRequest(BaseModel):
    email: str
    password: str


class CreateSkuRequest(BaseModel):
    sku_code: str = Field(..., min_length=3, max_length=40)
    name: str = Field(..., min_length=2, max_length=160)
    category: str = Field(..., min_length=2, max_length=60)
    supplier_name: str = Field(..., min_length=2, max_length=120)
    unit_cost_vnd: int = Field(..., gt=0)
    unit_price_vnd: int = Field(..., gt=0)
    on_hand_qty: int = Field(default=0, ge=0)
    moq: int = Field(default=10, ge=1)
    lead_time_days: float = Field(default=7.0, gt=0)
    lead_time_std_days: float = Field(default=1.5, ge=0)


class OptimizePORequest(BaseModel):
    cash_budget_vnd: int = Field(..., ge=0)


class CommitPOItem(BaseModel):
    sku_id: int
    ordered_qty: int = Field(..., gt=0)


class CommitPORequest(BaseModel):
    cash_budget_vnd: Optional[int] = Field(default=None, ge=0)
    items: Optional[List[CommitPOItem]] = None
    notes: str = ""


class SaleIngestRequest(BaseModel):
    sku_id: int
    sale_date: date
    units_sold: int = Field(..., ge=0)
    deduct_on_hand: bool = False


class BatchSaleIngestRequest(BaseModel):
    records: List[SaleIngestRequest] = Field(..., min_length=1, max_length=500)


class ShockSimulationRequest(BaseModel):
    lead_time_multiplier: float = Field(default=1.5, ge=0.5, le=3.0)
    demand_multiplier: float = Field(default=1.3, ge=0.5, le=3.0)
    cash_budget_vnd: int = Field(default=800_000_000, ge=0)


# ---------------------------------------------------------------------------
# Auth & Shared Helpers
# ---------------------------------------------------------------------------

def _require_auth(request: Request, min_role: str = "VIEWER") -> AuthClaims:
    token: Optional[str] = None
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
    if not token:
        token = request.query_params.get("token")

    claims = verify_jwt(token, get_jwt_secret())
    if claims is None:
        raise HTTPException(status_code=401, detail="Missing or invalid authentication token.")
    if not role_has_at_least(claims.role, min_role):
        raise HTTPException(
            status_code=403,
            detail=f"Role {claims.role} lacks permission; requires {min_role} or higher.",
        )
    return claims


def _record_audit(conn: Any, actor: AuthClaims, action: str, entity_id: str, summary: str) -> None:
    conn.execute(
        """
        INSERT INTO audit_logs (actor_email, actor_role, action, entity_id, summary)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (actor.email, actor.role, action, entity_id, summary),
    )


def _load_all_analytics() -> Dict[str, Any]:
    with get_conn() as conn:
        skus = conn.execute("SELECT * FROM skus ORDER BY id ASC").fetchall()
        sales = conn.execute(
            "SELECT sale_date, sku_id, units_sold FROM sales_daily ORDER BY sale_date ASC"
        ).fetchall()
    return compute_abc_xyz_inventory_metrics(skus, sales)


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
                "received_at": po["received_at"].isoformat() if po["received_at"] else None,
                "cancelled_at": po["cancelled_at"].isoformat() if po["cancelled_at"] else None,
                "items": by_po[int(po["id"])],
            }
        )
    return out


# ---------------------------------------------------------------------------
# Public Health & Authentication Endpoints
# ---------------------------------------------------------------------------

@app.get("/health")
def health() -> Dict[str, Any]:
    with get_conn() as conn:
        ts_ok = conn.execute(
            "SELECT EXISTS(SELECT 1 FROM pg_extension WHERE extname = 'timescaledb') AS ok"
        ).fetchone()
        ht_ok = conn.execute(
            "SELECT EXISTS(SELECT 1 FROM timescaledb_information.hypertables WHERE hypertable_name = 'sales_daily') AS ok"
        ).fetchone()
        sku_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM skus").fetchone()
        sales_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM sales_daily").fetchone()
        po_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM purchase_orders").fetchone()

    return {
        "status": "ok",
        "version": "2.0.0",
        "database": "connected",
        "timescaledb": bool(ts_ok["ok"]) if ts_ok else False,
        "hypertable_sales_daily": bool(ht_ok["ok"]) if ht_ok else False,
        "skus_count": int(sku_cnt["cnt"]),
        "sales_rows_count": int(sales_cnt["cnt"]),
        "purchase_orders_count": int(po_cnt["cnt"]),
    }


@app.post("/v1/auth/login")
def login(payload: LoginRequest) -> Dict[str, Any]:
    email_norm = payload.email.strip().lower()
    with get_conn() as conn:
        user = conn.execute(
            "SELECT id, email, full_name, role, password_hash FROM users WHERE LOWER(email) = %s",
            (email_norm,),
        ).fetchone()
    if not user or not verify_password(payload.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    token = sign_jwt(
        int(user["id"]),
        str(user["email"]),
        str(user["full_name"]),
        str(user["role"]),
        get_jwt_secret(),
    )
    return {
        "token": token,
        "user": {
            "id": int(user["id"]),
            "email": user["email"],
            "fullName": user["full_name"],
            "role": user["role"],
        },
    }


@app.get("/v1/auth/me")
def get_me(request: Request) -> Dict[str, Any]:
    claims = _require_auth(request, "VIEWER")
    return {
        "id": claims.user_id,
        "email": claims.email,
        "fullName": claims.full_name,
        "role": claims.role,
    }


# ---------------------------------------------------------------------------
# Inventory Intelligence, Forecasting & SKU Registry
# ---------------------------------------------------------------------------

@app.get("/v1/overview")
def get_overview(request: Request, abc_xyz: Optional[str] = Query(default=None)) -> Dict[str, Any]:
    _require_auth(request, "VIEWER")
    data = _load_all_analytics()
    skus = data["skus"]
    if abc_xyz:
        target = abc_xyz.strip().upper()
        skus = [s for s in skus if s["abc_xyz"] == target]
    return {
        "summary": data["summary"],
        "abc_xyz_matrix": data["abc_xyz_matrix"],
        "skus": skus,
    }


@app.post("/v1/skus", status_code=201)
def create_sku(request: Request, payload: CreateSkuRequest) -> Dict[str, Any]:
    actor = _require_auth(request, "SUPPLY_ADMIN")
    code = payload.sku_code.strip().upper()
    with get_conn() as conn:
        dup = conn.execute("SELECT id FROM skus WHERE sku_code = %s", (code,)).fetchone()
        if dup:
            raise HTTPException(status_code=409, detail=f"SKU code '{code}' already exists.")
        row = conn.execute(
            """
            INSERT INTO skus (
                sku_code, name, category, supplier_name,
                unit_cost_vnd, unit_price_vnd, on_hand_qty, on_order_qty,
                moq, lead_time_days, lead_time_std_days
            )
            VALUES (%s,%s,%s,%s,%s,%s,%s,0,%s,%s,%s)
            RETURNING *
            """,
            (
                code,
                payload.name.strip(),
                payload.category.strip(),
                payload.supplier_name.strip(),
                payload.unit_cost_vnd,
                payload.unit_price_vnd,
                payload.on_hand_qty,
                payload.moq,
                payload.lead_time_days,
                payload.lead_time_std_days,
            ),
        ).fetchone()
        _record_audit(conn, actor, "SKU_CREATED", code, f"Registered SKU {code} ({payload.name.strip()})")

    broadcaster.publish("SKU_CREATED", f"Registered new SKU {code}", actor.email, code)
    return {"sku": dict(row)}


@app.get("/v1/skus/export.csv")
def export_skus(request: Request) -> PlainTextResponse:
    _require_auth(request, "VIEWER")
    data = _load_all_analytics()
    csv_body = export_skus_csv(data["skus"])
    return PlainTextResponse(
        content=csv_body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="stockpulse-skus.csv"'},
    )


@app.get("/v1/skus/{sku_id}/forecast")
def get_sku_forecast(
    request: Request,
    sku_id: int,
    horizon: int = Query(default=30, ge=7, le=90),
) -> Dict[str, Any]:
    _require_auth(request, "VIEWER")
    analytics = _load_all_analytics()
    sku_metric = next((s for s in analytics["skus"] if s["id"] == sku_id), None)
    if not sku_metric:
        raise HTTPException(status_code=404, detail=f"SKU {sku_id} not found")

    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT sale_date, units_sold
            FROM sales_daily
            WHERE sku_id = %s
            ORDER BY sale_date ASC
            """,
            (sku_id,),
        ).fetchall()

    dates = [r["sale_date"] for r in rows]
    qtys = [float(r["units_sold"]) for r in rows]
    fc = forecast_sku_demand(dates, qtys, horizon=horizon)

    projected_inv: List[Dict[str, Any]] = []
    running_stock = float(sku_metric["on_hand_qty"])
    for pt in fc["points"]:
        running_stock = max(0.0, round(running_stock - float(pt["p50"]), 1))
        projected_inv.append({"date": pt["date"], "projected_on_hand": running_stock})

    return {
        "sku": sku_metric,
        "history": [
            {"date": r["sale_date"].isoformat(), "units_sold": int(r["units_sold"])}
            for r in rows[-90:]
        ],
        "forecast": fc,
        "inventory_projection": projected_inv,
    }


# ---------------------------------------------------------------------------
# Cash-Flow PO Optimizer & Persisted Row-Locked PO Lifecycle
# ---------------------------------------------------------------------------

@app.post("/v1/po/optimize")
def optimize_po(request: Request, payload: OptimizePORequest) -> Dict[str, Any]:
    _require_auth(request, "VIEWER")
    analytics = _load_all_analytics()
    return optimize_purchase_orders(analytics["skus"], payload.cash_budget_vnd)


@app.get("/v1/po")
def list_purchase_orders(request: Request) -> Dict[str, Any]:
    _require_auth(request, "VIEWER")
    return {"purchase_orders": _fetch_po_list()}


@app.get("/v1/po/export.csv")
def export_pos(request: Request) -> PlainTextResponse:
    _require_auth(request, "VIEWER")
    csv_body = export_purchase_orders_csv(_fetch_po_list())
    return PlainTextResponse(
        content=csv_body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="stockpulse-purchase-orders.csv"'},
    )


@app.post("/v1/po/commit", status_code=201)
def commit_purchase_orders(request: Request, payload: CommitPORequest) -> Dict[str, Any]:
    actor = _require_auth(request, "PLANNER")

    requested_items: List[Dict[str, int]] = []
    if payload.items:
        for it in payload.items:
            requested_items.append({"sku_id": it.sku_id, "ordered_qty": it.ordered_qty})
    elif payload.cash_budget_vnd is not None:
        analytics = _load_all_analytics()
        plan = optimize_purchase_orders(analytics["skus"], payload.cash_budget_vnd)
        for o in plan["approved_orders"]:
            requested_items.append({"sku_id": int(o["sku_id"]), "ordered_qty": int(o["allocated_qty"])})
    else:
        raise HTTPException(status_code=422, detail="Provide either cash_budget_vnd or explicit items.")

    if not requested_items:
        raise HTTPException(status_code=422, detail="No orderable SKUs fit inside the requested budget.")

    # Merge duplicate sku_ids and sort deterministically to prevent lock-order deadlocks
    merged_qty: Dict[int, int] = defaultdict(int)
    for it in requested_items:
        merged_qty[it["sku_id"]] += it["ordered_qty"]
    sorted_ids = sorted(merged_qty.keys())

    created_pos: List[Dict[str, Any]] = []
    year_str = datetime.now(timezone.utc).strftime("%Y")

    with get_conn() as conn:
        sku_rows = conn.execute(
            "SELECT * FROM skus WHERE id = ANY(%s) ORDER BY id ASC FOR UPDATE",
            (sorted_ids,),
        ).fetchall()
        sku_map = {int(r["id"]): r for r in sku_rows}
        if len(sku_map) != len(sorted_ids):
            missing = [sid for sid in sorted_ids if sid not in sku_map]
            raise HTTPException(status_code=404, detail=f"SKU ID(s) not found: {missing}")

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
                conn.execute(
                    """
                    INSERT INTO inventory_movements (sku_id, po_id, movement_type, delta_on_hand, delta_on_order, actor_email, notes)
                    VALUES (%s, %s, 'PO_COMMITTED', 0, %s, %s, %s)
                    """,
                    (ln["sku_id"], po_id, ln["ordered_qty"], actor.email, f"Committed {po_code}"),
                )

            _record_audit(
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

    codes_str = ", ".join(p["po_code"] for p in created_pos)
    broadcaster.publish("PO_COMMITTED", f"Committed {len(created_pos)} PO(s): {codes_str}", actor.email, codes_str)
    return {"created_count": len(created_pos), "purchase_orders": created_pos}


@app.post("/v1/po/{po_id}/approve")
def approve_purchase_order(request: Request, po_id: int) -> Dict[str, Any]:
    actor = _require_auth(request, "SUPPLY_ADMIN")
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
        conn.execute(
            """
            UPDATE purchase_orders
            SET status = 'APPROVED', approved_by = %s, approved_at = NOW()
            WHERE id = %s
            """,
            (actor.email, po_id),
        )
        _record_audit(
            conn,
            actor,
            "PO_APPROVED",
            po["po_code"],
            f"CFO/Admin approved {po['po_code']} ({int(po['total_cost_vnd']):,} VND)",
        )
        po_code = str(po["po_code"])

    broadcaster.publish("PO_APPROVED", f"Approved {po_code} for warehouse receipt", actor.email, po_code)
    return {"po_id": po_id, "po_code": po_code, "status": "APPROVED", "approved_by": actor.email}


@app.post("/v1/po/{po_id}/receive")
def receive_purchase_order(request: Request, po_id: int) -> Dict[str, Any]:
    actor = _require_auth(request, "PLANNER")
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
                    on_order_qty = GREATEST(0, on_order_qty - %s)
                WHERE id = %s
                """,
                (qty, qty, it["sku_id"]),
            )
            conn.execute(
                """
                INSERT INTO inventory_movements (sku_id, po_id, movement_type, delta_on_hand, delta_on_order, actor_email, notes)
                VALUES (%s, %s, 'PO_RECEIVED', %s, %s, %s, %s)
                """,
                (it["sku_id"], po_id, qty, -qty, actor.email, f"Received {po['po_code']}"),
            )

        conn.execute(
            "UPDATE purchase_orders SET status = 'RECEIVED', received_at = NOW() WHERE id = %s",
            (po_id,),
        )
        po_code = str(po["po_code"])
        _record_audit(
            conn,
            actor,
            "PO_RECEIVED",
            po_code,
            f"Received goods for {po_code}: +{received_units} units transferred from on-order to on-hand",
        )

    broadcaster.publish("PO_RECEIVED", f"Received {po_code} (+{received_units} units on-hand)", actor.email, po_code)
    return {"po_id": po_id, "po_code": po_code, "status": "RECEIVED", "received_units": received_units}


@app.post("/v1/po/{po_id}/cancel")
def cancel_purchase_order(request: Request, po_id: int) -> Dict[str, Any]:
    actor = _require_auth(request, "SUPPLY_ADMIN")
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
                "UPDATE skus SET on_order_qty = GREATEST(0, on_order_qty - %s) WHERE id = %s",
                (qty, it["sku_id"]),
            )
            conn.execute(
                """
                INSERT INTO inventory_movements (sku_id, po_id, movement_type, delta_on_hand, delta_on_order, actor_email, notes)
                VALUES (%s, %s, 'PO_CANCELLED', 0, %s, %s, %s)
                """,
                (it["sku_id"], po_id, -qty, actor.email, f"Cancelled {po['po_code']}"),
            )

        conn.execute(
            "UPDATE purchase_orders SET status = 'CANCELLED', cancelled_at = NOW() WHERE id = %s",
            (po_id,),
        )
        po_code = str(po["po_code"])
        _record_audit(conn, actor, "PO_CANCELLED", po_code, f"Cancelled {po_code} and released on-order reservation")

    broadcaster.publish("PO_CANCELLED", f"Cancelled {po_code}", actor.email, po_code)
    return {"po_id": po_id, "po_code": po_code, "status": "CANCELLED"}


# ---------------------------------------------------------------------------
# TimescaleDB Hypertable Sales Ingestion, What-If Simulator, Audit & Live SSE
# ---------------------------------------------------------------------------

def _upsert_sales_batch(conn: Any, actor: AuthClaims, records: List[SaleIngestRequest]) -> int:
    # Sort deterministically by (sku_id, sale_date) to eliminate deadlocks under concurrent batch storms!
    sorted_recs = sorted(records, key=lambda r: (r.sku_id, r.sale_date))
    sku_ids = sorted({r.sku_id for r in sorted_recs})
    existing = conn.execute(
        "SELECT id FROM skus WHERE id = ANY(%s) ORDER BY id ASC FOR UPDATE",
        (sku_ids,),
    ).fetchall()
    existing_ids = {int(r["id"]) for r in existing}
    if len(existing_ids) != len(sku_ids):
        missing = [sid for sid in sku_ids if sid not in existing_ids]
        raise HTTPException(status_code=404, detail=f"SKU ID(s) not found: {missing}")

    for rec in sorted_recs:
        conn.execute(
            """
            INSERT INTO sales_daily (sale_date, sku_id, units_sold)
            VALUES (%s, %s, %s)
            ON CONFLICT (sale_date, sku_id)
            DO UPDATE SET units_sold = EXCLUDED.units_sold
            """,
            (rec.sale_date, rec.sku_id, rec.units_sold),
        )
        if rec.deduct_on_hand and rec.units_sold > 0:
            conn.execute(
                "UPDATE skus SET on_hand_qty = GREATEST(0, on_hand_qty - %s) WHERE id = %s",
                (rec.units_sold, rec.sku_id),
            )
            conn.execute(
                """
                INSERT INTO inventory_movements (sku_id, movement_type, delta_on_hand, delta_on_order, actor_email, notes)
                VALUES (%s, 'SALE_DEDUCTION', %s, 0, %s, %s)
                """,
                (rec.sku_id, -rec.units_sold, actor.email, f"Sale on {rec.sale_date.isoformat()}"),
            )

    _record_audit(
        conn,
        actor,
        "SALES_INGESTED",
        f"BATCH-{len(sorted_recs)}",
        f"Ingested {len(sorted_recs)} daily sale record(s) into TimescaleDB hypertable",
    )
    return len(sorted_recs)


@app.post("/v1/sales/ingest", status_code=201)
def ingest_sale(request: Request, payload: SaleIngestRequest) -> Dict[str, Any]:
    actor = _require_auth(request, "PLANNER")
    with get_conn() as conn:
        _upsert_sales_batch(conn, actor, [payload])
    broadcaster.publish(
        "SALES_INGESTED",
        f"Logged {payload.units_sold} sold on SKU #{payload.sku_id} ({payload.sale_date.isoformat()})",
        actor.email,
        str(payload.sku_id),
    )
    return {
        "status": "ingested",
        "sku_id": payload.sku_id,
        "sale_date": payload.sale_date.isoformat(),
        "units_sold": payload.units_sold,
    }


@app.post("/v1/sales/batch", status_code=201)
def ingest_sales_batch(request: Request, payload: BatchSaleIngestRequest) -> Dict[str, Any]:
    actor = _require_auth(request, "PLANNER")
    with get_conn() as conn:
        count = _upsert_sales_batch(conn, actor, payload.records)
    broadcaster.publish("SALES_INGESTED", f"Batch ingested {count} POS records", actor.email, f"BATCH-{count}")
    return {"status": "ingested", "ingested_count": count}


@app.post("/v1/simulate/shock")
def simulate_shock(request: Request, payload: ShockSimulationRequest) -> Dict[str, Any]:
    _require_auth(request, "VIEWER")
    analytics = _load_all_analytics()
    return simulate_supply_shock(
        analytics["skus"],
        lead_time_multiplier=payload.lead_time_multiplier,
        demand_multiplier=payload.demand_multiplier,
        cash_budget_vnd=payload.cash_budget_vnd,
    )


@app.get("/v1/audit-logs")
def list_audit_logs(request: Request) -> Dict[str, Any]:
    _require_auth(request, "SUPPLY_ADMIN")
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, actor_email, actor_role, action, entity_id, summary, created_at
            FROM audit_logs
            ORDER BY created_at DESC, id DESC
            LIMIT 100
            """
        ).fetchall()
    return {
        "logs": [
            {
                "id": int(r["id"]),
                "actor_email": r["actor_email"],
                "actor_role": r["actor_role"],
                "action": r["action"],
                "entity_id": r["entity_id"],
                "summary": r["summary"],
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            }
            for r in rows
        ]
    }


@app.get("/v1/events/stream")
async def events_stream(request: Request) -> StreamingResponse:
    claims = _require_auth(request, "VIEWER")

    async def event_generator():
        sub_id, queue = broadcaster.subscribe()
        try:
            init_payload = json.dumps(
                {"status": "connected", "user": claims.email, "role": claims.role}
            )
            yield f"event: connected\ndata: {init_payload}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"event: stockpulse_event\ndata: {msg}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            broadcaster.unsubscribe(sub_id)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
