# ADR-001: Polars + DuckDB Arrow OLAP Pipeline & Hybrid Demand Forecasting on TimescaleDB Hypertables

- **Status:** Accepted
- **Date:** 2026-12-25; statements that did not match the code corrected on 2026-12-30
- **Scope:** `apps/api/app/db.py`, `apps/api/app/engine/analytics.py`, `apps/api/app/engine/forecast.py`

## Context

Inventory management applications typically rely on naive SQL `SUM`/`AVG` queries and static low-stock thresholds (`on_hand < 10`), which ignore demand seasonality, intermittent spare-parts profiles, and supplier lead-time volatility. At the same time, running heavy pandas/statsmodels loops per request degrades latency and bloats container footprints.

## Decision

1. **TimescaleDB Hypertable for Time-Series Telemetry**: Store daily SKU sales in a PostgreSQL 16 TimescaleDB hypertable (`sales_daily`, partitioned by `sale_date`) with a composite primary key `(sale_date, sku_id)` so daily POS ingestions and concurrent multi-SKU batch imports are idempotent upserts (`ON CONFLICT (sale_date, sku_id) DO UPDATE`).
2. **In-Memory OLAP (Polars + DuckDB)**: Hydrate SKUs and 180-day sales history into Polars DataFrames and query them with DuckDB SQL to compute 30- and 180-day demand, revenue Pareto classes (a SKU is `A` while the SKUs before it make up less than 80%, `B` while less than 95%, else `C`), demand Coefficients of Variation (`X < 0.25`, `Y < 0.55`, `Z >= 0.55`), stochastic Safety Stock ($SS = z_{\text{ABC}} \sqrt{L \sigma_D^2 + \bar{D}^2 \sigma_L^2}$), Reorder Points, and Dead-Stock traps (`>= 120` days of cover and at most 15 sold in 30 days).
3. **Adaptive Pure-Python Hybrid Forecaster**: Automatically select **Additive Holt-Winters Triple Exponential Smoothing** (`period = 7` weekly seasonality + damped trend) for continuous retail demand, or **Croston-SBA (Syntetos-Boylan Approximation)** for intermittent/lumpy SKUs (`zero_demand_ratio >= 35%`). Evaluate every SKU with an honest 14-day out-of-sample holdout backtest (`WAPE %` and `MAE`) before projecting forward. The ranges are described in ADR-004.

## Consequences

- No separate analytical warehouse is needed, but every request computes everything again. This has not been measured with a large catalogue.
- Deterministic, zero-native-BLAS pure-Python forecast engine with `99%` unit test coverage (`tests/test_engine.py`) and zero statsmodels/SciPy wheel bloat.
- Fresh POS sales ingested through `POST /v1/sales/ingest` or `POST /v1/sales/batch` immediately reflect in ABC-XYZ segmentation, ROP calculations, and ECharts forecasts.
