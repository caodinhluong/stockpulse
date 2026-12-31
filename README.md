# StockPulse — Enterprise Inventory Intelligence, Hybrid Forecasting & Row-Locked PO Lifecycle

**StockPulse** is a supply-chain analytics, demand forecasting, and replenishment execution platform powered by **Python 3.12 (FastAPI)**, **Polars + DuckDB** in memory, **TimescaleDB (PostgreSQL 16 Hypertables)**, **Live Server-Sent Events (SSE)**, and **React 19 + Apache ECharts**.

Instead of naive "low stock < 10" alerts, StockPulse runs **ABC-XYZ Pareto & volatility segmentation**, computes **lead-time + demand variance Safety Stock & Reorder Points**, forecasts SKU demand using **Additive Holt-Winters Seasonal Smoothing** and **Croston-SBA** with a 14-day out-of-sample backtest, executes **row-locked Purchase Orders** (`SUBMITTED -> APPROVED -> RECEIVED | CANCELLED`) within the stated budget, stress-tests port/demand disruptions via a **What-If Supply Shock Simulator**, and logs every governance action under **3-tier RBAC**.

---

## Core Engineering Highlights

1. **TimescaleDB Hypertable + Polars & DuckDB in Memory**
   - Daily demand telemetry (`sales_daily`) lives in a real **TimescaleDB Hypertable** (`create_hypertable('sales_daily', 'sale_date')`) auto-seeded with **12 diverse SKUs × 180 days (2,160 daily rows)** plus concurrent upsert ingestion (`POST /v1/sales/ingest`, `POST /v1/sales/batch`).
   - The API loads the sales into **Polars** and queries them with **DuckDB** to compute 30- and 180-day demand, revenue Pareto classes (a SKU is `A` while the SKUs before it make up less than 80% of revenue, `B` while less than 95%, else `C`), demand Coefficients of Variation (`X < 0.25`, `Y < 0.55`, `Z >= 0.55`), and **Dead-Stock capital traps** (`>= 120` days of cover and at most 15 sold in 30 days).
   - Days without a record count as nothing sold. A SKU not reported for up to 7 days is taken as not reported yet; its figures end on its last report.

2. **Adaptive Time-Series Demand Forecasting + Honest 14-Day Holdout Backtesting**
   - Automatically selects **Additive Holt-Winters Triple Exponential Smoothing** (`period = 7` weekly seasonality, trend damped in the projection) for continuous retail demand, or **Croston-SBA (Syntetos-Boylan Approximation)** for intermittent/lumpy SKUs (`zero_demand_ratio >= 35%`).
   - Leaves out the last 14 days, forecasts them, and reports forecast and sold totals, `MAE` and `WAPE (%)`. With less than 5 weeks of history, or where a percentage means nothing, it reports nothing instead of a zero.
   - Forecasts 14/30/60 days as **expected units with a `p10`–`p90` range that 8 of 10 days should fall in**. The range comes from the model's own errors; a test forecasts from past dates and counts how many days really fell inside (75-86% allowed). SKUs with less than 4 weeks of history get no range.
   - Sales can be reported late: the forecast and the stock projection start today all the same.

3. **Stochastic Safety Stock, Reorder Point (ROP) & What-If Supply Shock Simulator**
   - Accounts for **both demand variance ($\sigma_D^2$) and supplier lead-time variance ($\sigma_L^2$)**:
     $$SS = z_{\text{ABC}} \cdot \sqrt{L \cdot \sigma_D^2 + \bar{D}^2 \cdot \sigma_L^2}, \qquad ROP = \lceil \bar{D} \cdot L + SS \rceil$$
   - `POST /v1/simulate/shock` perturbs supplier lead-time and demand multipliers (`0.5x`–`3.0x`; the console offers `1.0x`–`2.5x`) in memory, orders on their way included, to quantify incremental stockouts, Safety Stock delta, and CFO working-capital cash shock without mutating production tables. It uses the same formulas as the live figures, so `1.0x / 1.0x` changes nothing.

4. **Row-Locked Purchase Order Lifecycle (`SELECT ... FOR UPDATE`), 3-Tier RBAC & Live SSE**
   - Replenishment counts stock on hand **and on order**, so a plan that has been ordered is not suggested again. `POST /v1/po/optimize` spreads a budget over the suggestions by priority (urgency, ABC class, margin), in whole MOQ lots.
   - An approved order has an **expected arrival date**: the supplier's usual lead time, until someone enters the confirmed date (`POST /v1/po/{id}/expected-arrival`). `STOCKOUT_IMMINENT` means the shelf runs out before a new order could arrive, counting only deliveries that come in time. An overdue delivery is not counted on until it gets a new date.
   - `POST /v1/po/commit` always states its budget and refuses an order that exceeds it, breaks an MOQ lot, or was planned before someone else ordered the same SKUs. With an `Idempotency-Key` header, repeating a request returns the first answer instead of ordering twice.
   - An order can **arrive in parts**: `POST /v1/po/{id}/receive` takes the quantities of one delivery, and the rest stays on order. What is not coming any more is cancelled, and the order is then `CLOSED_SHORT`. Orders that should not be placed are rejected with a reason.
   - **Monthly budgets** (`/v1/budgets`) limit what can be approved. Two approvals at the same time cannot both take the last of a budget.
   - Every SKU has a **stock ledger** (`GET /v1/skus/{id}/movements`). A stock count (`POST /v1/skus/{id}/count`) corrects the stock and records why. Enter the sales made before the count first, because sales entered later are deducted from it. `GET /v1/stock/check` compares stock, ledger and open orders.
   - A sales record is **the total of one day**: sending it again or correcting it moves stock by the difference only. `inventory_movements` always adds up to the stock of a SKU.
   - `POST /v1/po/commit`, `/approve`, `/reject`, `/receive`, and `/cancel` enforce strictly ordered row locks (`ORDER BY id FOR UPDATE`) and PostgreSQL `po_code_seq` sequences — guaranteeing **zero double-receipt inventory inflation** and **zero deadlocks** under concurrent storms.
   - Pure-Python PBKDF2-HMAC-SHA256 + HS256 JWT enforces **`VIEWER` < `PLANNER` < `SUPPLY_ADMIN`** separation, RFC 4180 formula-safe CSV exports (`/v1/skus/export.csv`, `/v1/po/export.csv`), governance `audit_logs`, and real-time **SSE** updates (`/v1/events/stream`).

---

## Architecture Overview

```mermaid
flowchart LR
    UI["React 19 + ECharts Console (4 Tabs + AuthGate)"] -->|Bearer JWT / SSE| API["Python 3.12 FastAPI v2"]
    API -->|Hypertable + FOR UPDATE Locks| TS[("TimescaleDB PG16 (sales_daily, skus, purchase_orders, audit_logs)")]
    API --> OLAP["Polars + DuckDB (ABC-XYZ + Stochastic ROP)"]
    API --> FC["Holt-Winters (P=7) & Croston-SBA + 14d Backtest"]
    API --> SIM["Working-Capital PO Optimizer & Supply Shock Simulator"]
    API -.->|Thread-Safe EventBroadcaster| UI
```

Architecture Decision Records:
- [ADR-001: Polars + DuckDB Arrow OLAP Pipeline & Hybrid Demand Forecasting](docs/adr/001-polars-duckdb-hypertable-pipeline-and-hybrid-forecasting.md)
- [ADR-002: Row-Locked Purchase Order Lifecycle, 3-Tier RBAC, & What-If Shock Simulator](docs/adr/002-row-locked-po-lifecycle-rbac-and-what-if-shock-simulator.md)
- [ADR-003: Day Totals, Repeatable Orders and One Replenishment Rule](docs/adr/003-day-totals-repeatable-orders-and-one-replenishment-rule.md)
- [ADR-004: Measured Forecast Ranges, Arrival Dates and Numbered Migrations](docs/adr/004-measured-forecast-ranges-arrival-dates-and-migrations.md)

---

## Quickstart

With demo data (Docker and `openssl` are needed):

```bash
make demo
```

- **Analytics & Supply Chain Console**: http://localhost:5178
- **FastAPI OpenAPI Docs**: http://localhost:8086/docs
- **Health & TimescaleDB Hypertable Check**: http://localhost:8086/health

`make demo` creates `.env` with a random signing key if there is none. `make down` stops the containers and keeps the data; `make reset` deletes it.

### Demo Accounts

Their passwords are public, so they only work while demo data is on (`AUTO_SEED=true`, which `make demo` sets).

| Role | Email | Password | Capabilities |
| :--- | :--- | :--- | :--- |
| **`SUPPLY_ADMIN`** (CFO / VP Supply) | `admin@stockpulse.dev` | `Admin@2026` | Full access: SKU creation (API), PO commit, CFO approval or rejection, monthly budgets, goods receipt, cancellation, stock counts, Governance Audit Trail |
| **`PLANNER`** (Supply Planner) | `planner@stockpulse.dev` | `Planner@2026` | POS sales ingestion, PO optimization & commit, approved PO warehouse receipt, stock counts, Shock Simulator |
| **`VIEWER`** (Executive Read-Only) | `viewer@stockpulse.dev` | `Viewer@2026` | Read-only analytics, ECharts forecasts, Shock Simulator, CSV exports (mutations return `403`) |

### Without Demo Data

```bash
make up
docker compose exec api python -m app.create_user you@example.com SUPPLY_ADMIN "Your Name"
```

The command asks for the password (at least 12 characters). SKUs are registered with `POST /v1/skus`.

| Setting in `.env` | Meaning |
| :--- | :--- |
| `JWT_SECRET` | Signs the sessions. Required, private, at least 32 bytes; the API does not start otherwise. |
| `AUTO_SEED` | `true` adds demo data and lets the demo accounts sign in. Default `false`. |
| `BUSINESS_TIMEZONE` | Decides which day "today" is. Default `Asia/Ho_Chi_Minh`. |
| `CORS_ORIGINS` | Addresses the web app is opened from. Default: localhost. |

The API is published without TLS on port 8086. Put a reverse proxy with HTTPS in front of it before using it over a network, and start uvicorn with `--forwarded-allow-ips` set to that proxy so that sign-in limits see the real addresses.

### Upgrading from 2.2

The first start adds what has arrived per order line (everything, for orders already received), the reason an order ended, and monthly budgets. No month has a limit until someone sets one. API clients: an order can also be `PARTIALLY_RECEIVED`, `REJECTED` or `CLOSED_SHORT`, and the order CSV has three new last columns.

### Upgrading from 2.1

This step comes on top of the one above.

The first start adds `expected_arrival_date` to `purchase_orders` and gives orders already approved the usual lead time from their approval. Check those dates: ones in the past show as overdue. API clients: in a forecast, `p50` is now `expected`, `p10` and `p90` are closer together, and `p10`, `p90`, backtest figures and the `units_sold` of unreported days can be `null`. The order CSV has a new last column, and lines end with CRLF.

### Upgrading from 2.0

These steps come on top of the ones above.

1. Back up the database. The first start adds `units_deducted` to `sales_daily` and an opening balance per SKU to `inventory_movements`; 2.0 does not maintain them, so do not go back to it on the same database.
2. Run `make env`. It replaces a missing or published `JWT_SECRET`; everyone signs in again.
3. If the demo accounts were in use, create real ones with `create_user`. Demo accounts stop working unless `AUTO_SEED=true`.
4. Count the stock of any SKU that has reached zero. 2.0 cut stock off at zero but noted the full sale, so correcting such an old day downwards gives back too much.
5. API clients: `cash_budget_vnd` is now required by `/v1/po/commit`; quantities must be whole MOQ lots; `units_sold` is a day's total; dates after today are refused; `?token=` is no longer accepted.

---

## 5-Layer Automated Verification Suite

| Layer | Suite | What it covers |
| :--- | :--- | :--- |
| **1. Backend unit + coverage** | `test_engine.py`, `test_login_limiter.py` | 44 tests, 99% of `app/engine`: hand-calculated safety stock and order quantities, gaps in the data, forecasts, simulator, tokens, sign-in limits |
| **2. Web unit + types + build** | `stockpulse.test.ts`, `tsc`, `vite build` | 10 tests |
| **3. Integration on TimescaleDB** | `test_integration.py`, `test_write_safety.py`, `test_purchasing.py` | 85 tests: roles, PO lifecycle, partial deliveries, arrival dates, monthly budgets, MOQ rules, stock ledger and counts, repeated and simultaneous requests, day totals, upgrades from 2.0, 2.1 and 2.2, access rules, live events |
| **4. Races** | `test_stress.py` | 3 tests: 10 receipts of one PO, 12 overlapping sales batches, 10 commits |
| **5. Browser journeys** | `stockpulse.e2e.ts` | 4 journeys in real Chromium on a new demo database |

Layers 3 and 4 cannot be skipped: without a database they fail. After every one of these tests, the ledger of every SKU must add up to its stock. They wipe their database, so they refuse any whose name does not end in `_test`.

```bash
make test-unit         # Layer 1 (Python with apps/api/requirements.txt)
make test-web          # Layer 2
make test-integration  # Layer 3, on a separate database stockpulse_test
make test-stress       # Layer 4, same database
make test-e2e          # Layer 5, needs "make demo" on a new database
```

---

## License

[MIT](LICENSE)
