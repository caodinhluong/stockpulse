# StockPulse — ABC-XYZ Inventory Intelligence, Time-Series Forecasting & PO Cash-Flow Optimizer

**StockPulse** is a supply-chain analytics and demand forecasting platform built with **Python 3.12 (FastAPI)**, **Polars + DuckDB** in-memory OLAP, **TimescaleDB (PostgreSQL 16 Hypertables)**, and **React 19 + Apache ECharts**.

Instead of static "low stock < 10" alerts, StockPulse runs vectorized **ABC-XYZ Pareto & volatility segmentation**, computes **lead-time + demand variance Safety Stock & Reorder Points**, forecasts 30-day SKU demand using **Additive Holt-Winters Seasonal Smoothing** and **Croston-SBA** with 14-day out-of-sample WAPE backtesting, detects **Dead-Stock capital traps**, and optimizes replenishment **Purchase Orders under a strict CFO working-capital ceiling**.

---

## Core Engineering Highlights (Beyond CRUD)

1. **TimescaleDB Hypertable + Polars & DuckDB Vectorized OLAP**
   - Daily demand telemetry (`sales_daily`) is stored in a real **TimescaleDB Hypertable** (`create_hypertable('sales_daily', 'sale_date')`) auto-seeded with **12 diverse SKUs × 180 days (2,160 daily rows)**.
   - **DuckDB** queries **Polars** Arrow DataFrames directly in memory to compute 30d/90d/180d rolling velocities, revenue Pareto shares (`A <= 80%`, `B <= 95%`, `C > 95%`), and demand Coefficients of Variation (`X < 0.25`, `Y < 0.55`, `Z >= 0.55`).

2. **Adaptive Time-Series Demand Forecasting + Honest Backtesting**
   - Automatically selects **Additive Holt-Winters Triple Exponential Smoothing** (`period = 7` weekly seasonality + damped trend) for continuous retail demand, or **Croston-SBA (Syntetos-Boylan Approximation)** for intermittent/lumpy SKUs (`zero_demand_ratio >= 35%`).
   - Runs a real **14-day holdout backtest** reporting `WAPE (%)` and `MAE`, then outputs 30-day forward forecasts with **90% prediction bands (`p10 / p50 / p90`)** visualized via **Apache ECharts**.

3. **Stochastic Safety Stock, Reorder Point (ROP) & Dead-Stock Detection**
   - Accounts for **both demand variance ($\sigma_D^2$) and supplier lead-time variance ($\sigma_L^2$)**:
     $$SS = z_{\text{ABC}} \cdot \sqrt{L \cdot \sigma_D^2 + \bar{D}^2 \cdot \sigma_L^2}, \qquad ROP = \lceil \bar{D} \cdot L + SS \rceil$$
   - Flags `STOCKOUT_IMMINENT` (`days_of_supply <= lead_time`), `REORDER_NOW`, and `DEAD_STOCK_TRAP` (`>= 120` days of cover tying up cash).

4. **Working-Capital Constrained Purchase Order Optimizer (`POST /v1/po/optimize`)**
   - Ranks replenishment candidates by `urgency * abc_weight * (1 + gross_margin_roi)` and allocates MOQ-aligned full or partial orders strictly within the CFO's cash cap to maximize **Gross Margin Protected per VND**.

---

## Architecture Overview

```mermaid
flowchart LR
    UI["React 19 + Apache ECharts Console"] --> API["Python 3.12 FastAPI"]
    API --> TS[("TimescaleDB Hypertable (sales_daily)")]
    API --> OLAP["Polars + DuckDB Arrow OLAP (ABC-XYZ + ROP)"]
    API --> FC["Holt-Winters (P=7) & Croston-SBA + 14d WAPE Backtest"]
    API --> OPT["Working-Capital PO Optimizer (MOQ + Margin ROI)"]
```

See [docs/architecture.md](docs/architecture.md) for mathematical formulations and OLAP pipeline details.

---

## Tech Stack

| Layer | Technology |
| :--- | :--- |
| **Backend & Analytics** | Python 3.12, FastAPI, **Polars**, **DuckDB**, `psycopg` 3 |
| **Time-Series Storage** | **TimescaleDB** (PostgreSQL 16 Hypertable) |
| **Frontend & Charts** | React 19, Vite 6, TypeScript, Tailwind CSS v4, **Apache ECharts** |
| **Testing & CI** | Pytest, TypeScript `tsc` + Vite build, GitHub Actions |
| **Infrastructure** | Docker Compose (`timescaledb:5441`, `api:8086`, `web:5178`) |

---

## Quickstart (One Command)

```bash
cp .env.example .env
docker compose up --build
```

- **Analytics & ECharts Forecast Console**: http://localhost:5178
- **FastAPI OpenAPI Docs**: http://localhost:8086/docs
- **Health & TimescaleDB Hypertable Check**: http://localhost:8086/health

---

## License

MIT
