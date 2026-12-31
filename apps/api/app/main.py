from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import date, timedelta
import json
import logging
import os
import time
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
import psycopg
from pydantic import BaseModel, Field, field_validator, model_validator

from app.budgets import router as budgets
from app.business_day import business_timezone, business_today
from app.db import DEMO_USERS, auto_seed_enabled, get_conn, init_db, seed_demo_data
from app.engine.analytics import daily_series
from app.engine.auth import (
    UNKNOWN_USER_HASH,
    AuthClaims,
    get_jwt_secret,
    hash_password,
    needs_rehash,
    sign_jwt,
    verify_password,
)
from app.engine.csv_export import export_skus_csv
from app.engine.forecast import forecast_sku_demand
from app.engine.simulator import simulate_supply_shock
from app.login_limiter import LoginLimiter
from app.purchase_orders import router as purchase_orders
from app.shared import MAX_QTY, MAX_VND, broadcaster, load_analytics, record_audit, record_movement, require_auth
from app.stock import router as stock

login_limiter = LoginLimiter()

# Older days no longer count towards anything; a date this far back is a typing error.
MAX_SALE_AGE_DAYS = 3 * 365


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
    version="2.3.0",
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

app.include_router(purchase_orders)
app.include_router(budgets)
app.include_router(stock)


@app.exception_handler(psycopg.errors.CheckViolation)
def on_check_violation(_request: Request, _err: Exception) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": "This would make a stock quantity negative."})


@app.exception_handler(psycopg.DataError)
@app.exception_handler(UnicodeEncodeError)
def on_unstorable_text(_request: Request, err: Exception) -> JSONResponse:
    if isinstance(err, psycopg.DataError) and err.sqlstate:
        raise err  # From the database, so not a matter of what was typed
    return JSONResponse(status_code=422, content={"detail": "The text contains a character that cannot be stored."})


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
        "version": "2.3.0",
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
    claims = require_auth(request, "VIEWER")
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
    require_auth(request, "VIEWER")
    data = load_analytics()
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
    actor = require_auth(request, "SUPPLY_ADMIN")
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
            record_movement(conn, actor, row["id"], "OPENING_BALANCE", payload.on_hand_qty, 0, "Stock at registration")
        record_audit(conn, actor, "SKU_CREATED", code, f"Registered SKU {code} ({payload.name.strip()})")

    broadcaster.publish("SKU_CREATED", f"Registered new SKU {code}", actor.email, code)
    return {"sku": dict(row)}


@app.get("/v1/skus/export.csv")
def export_skus(request: Request) -> PlainTextResponse:
    require_auth(request, "VIEWER")
    data = load_analytics()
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
    require_auth(request, "VIEWER")
    analytics = load_analytics()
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
        record_movement(
            conn,
            actor,
            rec.sku_id,
            "SALE_DEDUCTION" if change > 0 else "SALE_CORRECTION",
            -change,
            0,
            f"Sale on {rec.sale_date.isoformat()}",
        )

    record_audit(
        conn,
        actor,
        "SALES_INGESTED",
        f"BATCH-{len(sorted_recs)}",
        f"Ingested {len(sorted_recs)} daily sale record(s) into TimescaleDB hypertable",
    )
    return len(sorted_recs)


@app.post("/v1/sales/ingest", status_code=201)
def ingest_sale(request: Request, payload: SaleIngestRequest) -> Dict[str, Any]:
    actor = require_auth(request, "PLANNER")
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
    actor = require_auth(request, "PLANNER")
    with get_conn() as conn:
        count = _upsert_sales_batch(conn, actor, payload.records)
    broadcaster.publish("SALES_INGESTED", f"Batch ingested {count} POS records", actor.email, f"BATCH-{count}")
    return {"status": "ingested", "ingested_count": count}


@app.post("/v1/simulate/shock")
def simulate_shock(request: Request, payload: ShockSimulationRequest) -> Dict[str, Any]:
    require_auth(request, "VIEWER")
    analytics = load_analytics()
    return simulate_supply_shock(
        analytics["skus"],
        lead_time_multiplier=payload.lead_time_multiplier,
        demand_multiplier=payload.demand_multiplier,
        cash_budget_vnd=payload.cash_budget_vnd,
    )


@app.get("/v1/audit-logs")
def list_audit_logs(request: Request) -> Dict[str, Any]:
    require_auth(request, "SUPPLY_ADMIN")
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
    claims = require_auth(request, "VIEWER")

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
