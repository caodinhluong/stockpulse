# StockPulse v2.0 — Enterprise Inventory Intelligence, Hybrid Forecasting & Row-Locked PO Lifecycle

**StockPulse v2.0** is a production-grade supply-chain analytics, demand forecasting, and replenishment execution platform powered by **Python 3.12 (FastAPI)**, **Polars + DuckDB** in-memory Arrow OLAP, **TimescaleDB (PostgreSQL 16 Hypertables)**, **Live Server-Sent Events (SSE)**, and **React 19 + Apache ECharts**.

Instead of naive "low stock < 10" alerts, StockPulse runs vectorized **ABC-XYZ Pareto & volatility segmentation**, computes **lead-time + demand variance Safety Stock & Reorder Points**, forecasts SKU demand using **Additive Holt-Winters Seasonal Smoothing** and **Croston-SBA** with 14-day out-of-sample WAPE backtesting, executes **row-locked Purchase Orders** (`SUBMITTED -> APPROVED -> RECEIVED | CANCELLED`) under a strict CFO working-capital ceiling, stress-tests port/demand disruptions via a **What-If Supply Shock Simulator**, and logs every governance action under **3-tier RBAC**.

---

## Core Engineering Highlights (v2.0)

1. **TimescaleDB Hypertable + Polars & DuckDB Vectorized Arrow OLAP**
   - Daily demand telemetry (`sales_daily`) lives in a real **TimescaleDB Hypertable** (`create_hypertable('sales_daily', 'sale_date')`) auto-seeded with **12 diverse SKUs × 180 days (2,160 daily rows)** plus concurrent upsert ingestion (`POST /v1/sales/ingest`, `POST /v1/sales/batch`).
   - **DuckDB** queries **Polars** Arrow DataFrames zero-copy in memory to compute 30d/90d/180d velocities, revenue Pareto shares (`A <= 80%`, `B <= 95%`, `C > 95%`), demand Coefficients of Variation (`X < 0.25`, `Y < 0.55`, `Z >= 0.55`), and **Dead-Stock capital traps** (`>= 120` days of cover).

2. **Adaptive Time-Series Demand Forecasting + Honest 14-Day Holdout Backtesting**
   - Automatically selects **Additive Holt-Winters Triple Exponential Smoothing** (`period = 7` weekly seasonality + damped trend) for continuous retail demand, or **Croston-SBA (Syntetos-Boylan Approximation)** for intermittent/lumpy SKUs (`zero_demand_ratio >= 35%`).
   - Runs a real **14-day holdout backtest** reporting `WAPE (%)` and `MAE`, then outputs 14/30/60-day forward forecasts with **90% prediction bands (`p10 / p50 / p90`)** visualized via **Apache ECharts**.

3. **Stochastic Safety Stock, Reorder Point (ROP) & What-If Supply Shock Simulator**
   - Accounts for **both demand variance ($\sigma_D^2$) and supplier lead-time variance ($\sigma_L^2$)**:
     $$SS = z_{\text{ABC}} \cdot \sqrt{L \cdot \sigma_D^2 + \bar{D}^2 \cdot \sigma_L^2}, \qquad ROP = \lceil \bar{D} \cdot L + SS \rceil$$
   - `POST /v1/simulate/shock` perturbs supplier lead-time (`1.0x–2.5x`) and demand surge (`1.0x–2.5x`) multipliers in memory to quantify incremental stockouts, Safety Stock delta, and CFO working-capital cash shock without mutating production tables.

4. **Row-Locked Purchase Order Lifecycle (`SELECT ... FOR UPDATE`), 3-Tier RBAC & Live SSE**
   - `POST /v1/po/optimize` maximizes **Gross Margin Protected per VND** within the CFO cash ceiling and supplier MOQs.
   - `POST /v1/po/commit`, `/approve`, `/receive`, and `/cancel` enforce strictly ordered row locks (`ORDER BY id FOR UPDATE`) and PostgreSQL `po_code_seq` sequences — guaranteeing **zero double-receipt inventory inflation** and **zero deadlocks** under concurrent storms.
   - Pure-Python PBKDF2-HMAC-SHA256 + HS256 JWT enforces **`VIEWER` < `PLANNER` < `SUPPLY_ADMIN`** separation, RFC 4180 formula-safe CSV exports (`/v1/skus/export.csv`, `/v1/po/export.csv`), governance `audit_logs`, and real-time **SSE** updates (`/v1/events/stream`).

---

## Architecture Overview

```mermaid
flowchart LR
    UI["React 19 + ECharts Console (4 Tabs + AuthGate)"] -->|Bearer JWT / SSE| API["Python 3.12 FastAPI v2"]
    API -->|Hypertable + FOR UPDATE Locks| TS[("TimescaleDB PG16 (sales_daily, skus, purchase_orders, audit_logs)")]
    API --> OLAP["Polars + DuckDB Arrow OLAP (ABC-XYZ + Stochastic ROP)"]
    API --> FC["Holt-Winters (P=7) & Croston-SBA + 14d WAPE Backtest"]
    API --> SIM["Working-Capital PO Optimizer & Supply Shock Simulator"]
    API -.->|Thread-Safe EventBroadcaster| UI
```

Architecture Decision Records:
- [ADR-001: Polars + DuckDB Arrow OLAP Pipeline & Hybrid Demand Forecasting](docs/adr/001-polars-duckdb-hypertable-pipeline-and-hybrid-forecasting.md)
- [ADR-002: Row-Locked Purchase Order Lifecycle, 3-Tier RBAC, & What-If Shock Simulator](docs/adr/002-row-locked-po-lifecycle-rbac-and-what-if-shock-simulator.md)

---

## Demo Accounts (Seeded Automatically)

| Role | Email | Password | Capabilities |
| :--- | :--- | :--- | :--- |
| **`SUPPLY_ADMIN`** (CFO / VP Supply) | `admin@stockpulse.dev` | `Admin@2026` | Full access: SKU creation, PO commit, CFO approval, goods receipt, cancellation, Governance Audit Trail |
| **`PLANNER`** (Supply Planner) | `planner@stockpulse.dev` | `Planner@2026` | POS sales ingestion, PO optimization & commit, approved PO warehouse receipt, Shock Simulator |
| **`VIEWER`** (Executive Read-Only) | `viewer@stockpulse.dev` | `Viewer@2026` | Read-only analytics, ECharts forecasts, Shock Simulator, CSV exports (mutations return `403`) |

---

## 5-Layer Automated Verification Suite

All 5 verification layers run cleanly against real TimescaleDB PG16 and real headless Chromium:

| Layer | Suite | Verified Result |
| :--- | :--- | :--- |
| **Layer 1: Backend Unit + Coverage** | `apps/api/tests/test_engine.py` | **8 / 8 PASSED** (`1.77s`), **`98%` stmt coverage** across `app/engine` (`analytics` 100%, `csv_export` 100%, `forecast` 99%, `simulator` 98%, `auth` 94%) |
| **Layer 2: Frontend Unit + Typecheck + Build** | `apps/web/src/lib/__tests__/stockpulse.test.ts` + `tsc --noEmit` + `vite build` | **3 / 3 PASSED** (`699ms`), **0 TypeScript errors**, production bundle built cleanly |
| **Layer 3: Real TimescaleDB Integration** | `apps/api/tests/test_integration.py` | **4 / 4 PASSED** (`24.19s`) — hypertable health, 3-tier RBAC, full PO lifecycle & rollback, batch sales, shock sim, RFC 4180 CSV & live uvicorn SSE |
| **Layer 4: Concurrency Race & Stress** | `apps/api/tests/test_stress.py` | **3 / 3 PASSED** (`7.14s`) — 10-way PO receive race (`1×200`, `9×409`, exact stock `320 → 360`), 12-way batch hypertable storm (`0` deadlocks), 10-way PO commit storm (`10` unique codes) |
| **Layer 5: Full-Stack Real Chromium E2E** | `apps/web/tests/stockpulse.e2e.ts` | **3 / 3 PASSED** (`8.6s`) — RBAC AuthGate + LIVE SSE, POS ingest + PO commit/approve/receive (`320 → 360`), Supply Shock Simulator + Governance Audit Trail |

---

## Quickstart (One Command)

```bash
cp .env.example .env
make up
```

- **Analytics & Supply Chain Console**: http://localhost:5178
- **FastAPI OpenAPI Docs**: http://localhost:8086/docs
- **Health & TimescaleDB Hypertable Check**: http://localhost:8086/health

Run test layers via `Makefile`:

```bash
make test-unit         # Layer 1: Python engine unit tests + coverage gate (>= 85%)
make test-web          # Layer 2: Vitest + tsc + Vite build
make test-integration  # Layer 3: Real TimescaleDB integration tests
make test-stress       # Layer 4: Concurrency race & deadlock stress tests
make test-e2e          # Layer 5: Playwright real Chromium E2E
```

---

## License

MIT
