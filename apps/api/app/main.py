from __future__ import annotations

import asyncio
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import logging
import os
import time
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
import psycopg
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, field_validator, model_validator

from app.business_day import business_timezone, business_today
from app.db import DEMO_USERS, auto_seed_enabled, get_conn, init_db, seed_demo_data
from app.engine.analytics import compute_abc_xyz_inventory_metrics, daily_series, optimize_purchase_orders
from app.engine.auth import (
    UNKNOWN_USER_HASH,
    AuthClaims,
    get_jwt_secret,
    hash_password,
    needs_rehash,
    role_has_at_least,
    sign_jwt,
    verify_jwt,
    verify_password,
)
from app.engine.csv_export import export_purchase_orders_csv, export_skus_csv
from app.engine.forecast import forecast_sku_demand
from app.engine.simulator import simulate_supply_shock
from app.events import EventBroadcaster
from app.login_limiter import LoginLimiter

broadcaster = EventBroadcaster()
login_limiter = LoginLimiter()

MAX_QTY = 1_000_000
MAX_VND = 1_000_000_000_000
# Older days no longer count towards anything; a date this far back is a typing error.
MAX_SALE_AGE_DAYS = 3 * 365
MAX_ARRIVAL_DAYS = 2 * 365


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Refuse to start without a private signing key or with an unknown time zone
    get_jwt_secret()
    business_today()
    init_db()
    seed_demo_data()
    with get_conn() as conn:
        if not conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            logging.getLogger("uvicorn.error").warning(
                "There are no accounts yet. Add one with: "
                'python -m app.create_user you@example.com SUPPLY_ADMIN "Your Name"'
            )
    yield


app = FastAPI(
    title="StockPulse — Inventory Intelligence, ABC-XYZ & Time-Series Forecasting API",
    version="2.2.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        o.strip()
        for o in (os.getenv("CORS_ORIGINS") or "http://localhost:5178,http://127.0.0.1:5178").split(",")
        if o.strip()
    ],
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
)


@app.exception_handler(psycopg.errors.CheckViolation)
def on_check_violation(_request: Request, _err: Exception) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": "This would make a stock quantity negative."})


@app.exception_handler(psycopg.errors.NumericValueOutOfRange)
def on_number_out_of_range(_request: Request, _err: Exception) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": "The resulting quantity or amount is too large."})


# ---------------------------------------------------------------------------
# Request DTOs
# ---------------------------------------------------------------------------

class LoginRequest(BaseModel):
    email: str = Field(..., max_length=320)
    password: str = Field(..., max_length=1024)


class CreateSkuRequest(BaseModel):
    sku_code: str = Field(..., min_length=3, max_length=40)
    name: str = Field(..., min_length=2, max_length=160)
    category: str = Field(..., min_length=2, max_length=60)
    supplier_name: str = Field(..., min_length=2, max_length=120)
    unit_cost_vnd: int = Field(..., gt=0, le=MAX_VND)
    unit_price_vnd: int = Field(..., gt=0, le=MAX_VND)
    on_hand_qty: int = Field(default=0, ge=0, le=MAX_QTY)
    moq: int = Field(default=10, ge=1, le=MAX_QTY)
    lead_time_days: float = Field(default=7.0, gt=0, le=365)
    lead_time_std_days: float = Field(default=1.5, ge=0, le=365)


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


class SaleIngestRequest(BaseModel):
    """The total sold on one day. Sending a day again replaces its total."""

    sku_id: int
    sale_date: date
    units_sold: int = Field(..., ge=0, le=MAX_QTY)
    deduct_on_hand: bool = False

    @field_validator("sale_date")
    @classmethod
    def _within_reach(cls, value: date) -> date:
        today = business_today()
        if value > today:
            raise ValueError(f"must not be after today ({today.isoformat()})")
        if value < today - timedelta(days=MAX_SALE_AGE_DAYS):
            raise ValueError(f"must be within the last {MAX_SALE_AGE_DAYS} days")
        return value


class BatchSaleIngestRequest(BaseModel):
    records: List[SaleIngestRequest] = Field(..., min_length=1, max_length=500)

    @model_validator(mode="after")
    def _one_total_per_day(self) -> "BatchSaleIngestRequest":
        if len({(r.sku_id, r.sale_date) for r in self.records}) != len(self.records):
            raise ValueError("a SKU appears twice on the same day; send one total per day")
        return self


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

    claims = verify_jwt(token, get_jwt_secret())
    if claims is None or (claims.email in DEMO_USERS and not auto_seed_enabled()):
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


def _record_movement(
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


def _analytics(conn: Any) -> Dict[str, Any]:
    skus = conn.execute("SELECT * FROM skus ORDER BY id ASC").fetchall()
    sales = conn.execute(
        "SELECT sale_date, sku_id, units_sold FROM sales_daily ORDER BY sale_date ASC"
    ).fetchall()
    deliveries = conn.execute(
        """
        SELECT i.sku_id, i.ordered_qty, po.expected_arrival_date
        FROM purchase_order_items i JOIN purchase_orders po ON po.id = i.po_id
        WHERE po.status = 'APPROVED' AND po.expected_arrival_date IS NOT NULL
        """
    ).fetchall()
    return compute_abc_xyz_inventory_metrics(skus, sales, business_today(), deliveries)


def _load_all_analytics() -> Dict[str, Any]:
    with get_conn() as conn:
        return _analytics(conn)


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
        demo_ok = conn.execute(
            "SELECT EXISTS(SELECT 1 FROM users WHERE email = ANY(%s)) AS ok", (list(DEMO_USERS),)
        ).fetchone()
        po_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM purchase_orders").fetchone()

    return {
        "status": "ok",
        "version": "2.2.0",
        "business_date": business_today().isoformat(),
        "demo_mode": auto_seed_enabled() and bool(demo_ok["ok"]),
        "database": "connected",
        "timescaledb": bool(ts_ok["ok"]) if ts_ok else False,
        "hypertable_sales_daily": bool(ht_ok["ok"]) if ht_ok else False,
        "skus_count": int(sku_cnt["cnt"]),
        "sales_rows_count": int(sales_cnt["cnt"]),
        "purchase_orders_count": int(po_cnt["cnt"]),
    }


@app.post("/v1/auth/login")
def login(request: Request, payload: LoginRequest) -> Dict[str, Any]:
    email_norm = payload.email.strip().lower()
    with get_conn() as conn:
        user = conn.execute(
            "SELECT id, email, full_name, role, password_hash FROM users WHERE LOWER(email) = %s",
            (email_norm,),
        ).fetchone()

    address = request.client.host if request.client else ""
    wait = login_limiter.start(address, email_norm)
    if wait:
        raise HTTPException(
            status_code=429,
            detail=f"Too many failed sign-ins. Try again in {-(-wait // 60)} minute(s).",
            headers={"Retry-After": str(wait)},
        )
    stored_hash = str(user["password_hash"]) if user else UNKNOWN_USER_HASH
    if not verify_password(payload.password, stored_hash) or not user:
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    login_limiter.succeeded(address, email_norm)

    if email_norm in DEMO_USERS and not auto_seed_enabled():
        raise HTTPException(status_code=403, detail="Demo accounts are switched off on this server.")
    if needs_rehash(stored_hash):
        with get_conn() as conn:
            conn.execute(
                "UPDATE users SET password_hash = %s WHERE id = %s AND password_hash = %s",
                (hash_password(payload.password), user["id"], stored_hash),
            )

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
        "business_date": business_today().isoformat(),
        "summary": data["summary"],
        "abc_xyz_matrix": data["abc_xyz_matrix"],
        "skus": skus,
    }


@app.post("/v1/skus", status_code=201)
def create_sku(request: Request, payload: CreateSkuRequest) -> Dict[str, Any]:
    actor = _require_auth(request, "SUPPLY_ADMIN")
    code = payload.sku_code.strip().upper()
    with get_conn() as conn:
        row = conn.execute(
            """
            INSERT INTO skus (
                sku_code, name, category, supplier_name,
                unit_cost_vnd, unit_price_vnd, on_hand_qty, on_order_qty,
                moq, lead_time_days, lead_time_std_days
            )
            VALUES (%s,%s,%s,%s,%s,%s,%s,0,%s,%s,%s)
            ON CONFLICT (sku_code) DO NOTHING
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
        if not row:
            raise HTTPException(status_code=409, detail=f"SKU code '{code}' already exists.")
        if payload.on_hand_qty:
            _record_movement(conn, actor, row["id"], "OPENING_BALANCE", payload.on_hand_qty, 0, "Stock at registration")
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
        listed = conn.execute("SELECT created_at FROM skus WHERE id = %s", (sku_id,)).fetchone()
        rows = conn.execute(
            "SELECT sale_date, units_sold FROM sales_daily WHERE sku_id = %s",
            (sku_id,),
        ).fetchall()

    dates, qtys = daily_series(
        rows,
        date.fromisoformat(analytics["summary"]["sales_as_of"]),
        listed["created_at"].astimezone(business_timezone()).date() if listed else None,
    )
    # Stock on hand is what is there now, so the forecast starts today even if the last sales are not in yet
    unreported = [dates[-1] + timedelta(days=i) for i in range(1, (business_today() - dates[-1]).days)]
    fc = forecast_sku_demand(dates, qtys, horizon=horizon, skip_days=len(unreported))

    projected_inv: List[Dict[str, Any]] = []
    running_stock = float(sku_metric["on_hand_qty"])
    arrivals = list(sku_metric["arrivals"])
    for pt in fc["points"]:
        while arrivals and arrivals[0]["date"] <= pt["date"]:
            running_stock += arrivals.pop(0)["units"]
        running_stock = max(0.0, round(running_stock - float(pt["expected"]), 1))
        projected_inv.append({"date": pt["date"], "projected_on_hand": running_stock})

    return {
        "sku": sku_metric,
        "history": [
            {"date": d.isoformat(), "units_sold": int(q)}
            for d, q in list(zip(dates, qtys))[-90:]
        ]
        + [{"date": d.isoformat(), "units_sold": None} for d in unreported],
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


@app.post("/v1/po/commit", status_code=201)
def commit_purchase_orders(
    request: Request,
    payload: CommitPORequest,
    idempotency_key: Optional[str] = Header(default=None, min_length=8, max_length=200),
) -> Dict[str, Any]:
    """
    Creates one purchase order per supplier. A repeated request with the same Idempotency-Key gets the
    first answer again instead of a second set of orders.
    """
    actor = _require_auth(request, "PLANNER")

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
            plan = optimize_purchase_orders(_analytics(conn)["skus"], payload.cash_budget_vnd)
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
                _record_movement(
                    conn, actor, ln["sku_id"], "PO_COMMITTED", 0, ln["ordered_qty"], f"Committed {po_code}", po_id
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

        result = {"created_count": len(created_pos), "purchase_orders": created_pos}
        if idempotency_key:
            conn.execute(
                "UPDATE idempotency_keys SET response = %s WHERE actor_email = %s AND key = %s",
                (Jsonb(result), actor.email, idempotency_key),
            )

    codes_str = ", ".join(p["po_code"] for p in created_pos)
    broadcaster.publish("PO_COMMITTED", f"Committed {len(created_pos)} PO(s): {codes_str}", actor.email, codes_str)
    return result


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
        _record_audit(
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


@app.post("/v1/po/{po_id}/expected-arrival")
def set_expected_arrival(request: Request, po_id: int, payload: ExpectedArrivalRequest) -> Dict[str, Any]:
    """Records the date the supplier confirmed, or a delay, on an order that is on its way."""
    actor = _require_auth(request, "PLANNER")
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
        _record_audit(
            conn,
            actor,
            "PO_RESCHEDULED",
            po_code,
            f"Expected arrival of {po_code}: {po['expected_arrival_date'] or 'not set'} -> {new_date}",
        )

    broadcaster.publish("PO_RESCHEDULED", f"{po_code} is now expected on {new_date}", actor.email, po_code)
    return {"po_id": po_id, "po_code": po_code, "expected_arrival_date": new_date.isoformat()}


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
                    on_order_qty = on_order_qty - %s
                WHERE id = %s
                """,
                (qty, qty, it["sku_id"]),
            )
            _record_movement(conn, actor, it["sku_id"], "PO_RECEIVED", qty, -qty, f"Received {po['po_code']}", po_id)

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
                "UPDATE skus SET on_order_qty = on_order_qty - %s WHERE id = %s",
                (qty, it["sku_id"]),
            )
            _record_movement(conn, actor, it["sku_id"], "PO_CANCELLED", 0, -qty, f"Cancelled {po['po_code']}", po_id)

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

    changes: List[tuple[int, SaleIngestRequest]] = []
    for rec in sorted_recs:
        row = conn.execute(
            """
            INSERT INTO sales_daily (sale_date, sku_id, units_sold)
            VALUES (%s, %s, %s)
            ON CONFLICT (sale_date, sku_id)
            DO UPDATE SET units_sold = EXCLUDED.units_sold
            RETURNING units_deducted
            """,
            (rec.sale_date, rec.sku_id, rec.units_sold),
        ).fetchone()
        # A day already taken out of stock only moves it by the difference to the new total.
        change = rec.units_sold - int(row["units_deducted"])
        if rec.deduct_on_hand and change:
            changes.append((change, rec))

    # Corrections that give stock back go first, so that they can cover the deductions of the same batch.
    for change, rec in sorted(changes, key=lambda c: c[0]):
        stocked = conn.execute(
            """
            UPDATE skus SET on_hand_qty = on_hand_qty - %(change)s
            WHERE id = %(sku_id)s AND on_hand_qty >= %(change)s
            RETURNING id
            """,
            {"change": change, "sku_id": rec.sku_id},
        ).fetchone()
        if not stocked:
            sku = conn.execute("SELECT sku_code, on_hand_qty FROM skus WHERE id = %s", (rec.sku_id,)).fetchone()
            raise HTTPException(
                status_code=409,
                detail=(
                    f"{sku['sku_code']} has {sku['on_hand_qty']} on hand, but {change} would be deducted for "
                    f"{rec.sale_date.isoformat()}. Nothing was saved. Correct the number, or record the sale "
                    "without deducting stock."
                ),
            )
        conn.execute(
            "UPDATE sales_daily SET units_deducted = %s WHERE sale_date = %s AND sku_id = %s",
            (rec.units_sold, rec.sale_date, rec.sku_id),
        )
        _record_movement(
            conn,
            actor,
            rec.sku_id,
            "SALE_DEDUCTION" if change > 0 else "SALE_CORRECTION",
            -change,
            0,
            f"Sale on {rec.sale_date.isoformat()}",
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
                if await request.is_disconnected() or time.time() >= claims.exp:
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
