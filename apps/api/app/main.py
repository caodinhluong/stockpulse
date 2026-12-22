from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from app.db import get_conn, init_db, seed_demo_data
from app.engine.analytics import compute_abc_xyz_inventory_metrics, optimize_purchase_orders
from app.engine.forecast import forecast_sku_demand


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    seed_demo_data()
    yield


app = FastAPI(
    title="StockPulse — Inventory Intelligence, ABC-XYZ & Time-Series Forecasting API",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class OptimizePORequest(BaseModel):
    cash_budget_vnd: int = Field(..., ge=0, description="Available working-capital cash budget in VND")


class SaleIngestRequest(BaseModel):
    sku_id: int
    sale_date: date
    units_sold: int = Field(..., ge=0)


def _load_all_analytics() -> Dict[str, Any]:
    with get_conn() as conn:
        skus = conn.execute("SELECT * FROM skus ORDER BY id ASC").fetchall()
        sales = conn.execute(
            "SELECT sale_date, sku_id, units_sold FROM sales_daily ORDER BY sale_date ASC"
        ).fetchall()
    return compute_abc_xyz_inventory_metrics(skus, sales)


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

    return {
        "status": "ok",
        "database": "connected",
        "timescaledb": bool(ts_ok["ok"]) if ts_ok else False,
        "hypertable_sales_daily": bool(ht_ok["ok"]) if ht_ok else False,
        "skus_count": int(sku_cnt["cnt"]),
        "sales_rows_count": int(sales_cnt["cnt"]),
    }


@app.get("/v1/overview")
def get_overview(abc_xyz: Optional[str] = Query(default=None)) -> Dict[str, Any]:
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


@app.get("/v1/skus/{sku_id}/forecast")
def get_sku_forecast(
    sku_id: int,
    horizon: int = Query(default=30, ge=7, le=90),
) -> Dict[str, Any]:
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

    # Project daily on-hand inventory burn-down over the forecast horizon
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


@app.post("/v1/po/optimize")
def optimize_po(payload: OptimizePORequest) -> Dict[str, Any]:
    analytics = _load_all_analytics()
    return optimize_purchase_orders(analytics["skus"], payload.cash_budget_vnd)


@app.post("/v1/sales/ingest", status_code=201)
def ingest_sale(payload: SaleIngestRequest) -> Dict[str, Any]:
    with get_conn() as conn:
        exists = conn.execute("SELECT id FROM skus WHERE id = %s", (payload.sku_id,)).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail=f"SKU {payload.sku_id} not found")
        conn.execute(
            """
            INSERT INTO sales_daily (sale_date, sku_id, units_sold)
            VALUES (%s, %s, %s)
            ON CONFLICT (sale_date, sku_id)
            DO UPDATE SET units_sold = EXCLUDED.units_sold
            """,
            (payload.sale_date, payload.sku_id, payload.units_sold),
        )
    return {"status": "ingested", "sku_id": payload.sku_id, "sale_date": payload.sale_date.isoformat(), "units_sold": payload.units_sold}
