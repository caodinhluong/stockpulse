# StockPulse Architecture & Mathematical Formulations

## 1. Polars + DuckDB Arrow OLAP Pipeline

Instead of slow row-by-row ORM loops, `app/engine/analytics.py` loads daily demand telemetry into **Polars** and registers the Arrow buffers zero-copy inside an embedded **DuckDB** SQL engine (`con.register("sales_tbl", sales_df)`). DuckDB computes multi-horizon demand aggregates (`30d`, `90d`, `180d`, population standard deviation, revenue totals), and Polars computes cumulative Pareto revenue curves and Coefficients of Variation ($CV = \sigma / \mu$) to populate the 9-cell **ABC-XYZ Matrix**.

## 2. Forecasting Model Selection & Backtesting

- **Continuous / Seasonal SKUs (`zero_demand_ratio < 0.35`)**: Damped Additive Holt-Winters ($\alpha = 0.28, \beta = 0.06, \gamma = 0.22, \phi = 0.94, m = 7$) captures day-of-week retail surges without runaway linear trend blow-up.
- **Intermittent / Lumpy SKUs (`zero_demand_ratio >= 0.35`)**: **Croston-SBA** separately smooths non-zero demand size $z_t$ and inter-demand interval $p_t$, multiplying by $(1 - \alpha/2)$ to remove Croston's classic positive bias.
- **Honest Out-of-Sample Evaluation**: Every SKU reserves the final 14 days as a holdout test window to compute `WAPE = sum(|actual - pred|) / sum(actual)` before refitting on the full 180-day series.

## 3. Stochastic Safety Stock & Cash-Flow PO Optimization

Target Cycle Service Level $z$-scores scale by revenue class (`A: 98% (2.05)`, `B: 95% (1.65)`, `C: 90% (1.28)`):

$$SS = \left\lceil z_{\text{ABC}} \cdot \sqrt{L \cdot \sigma_D^2 + \bar{D}^2 \cdot \sigma_L^2} \right\rceil$$

Under a finite working-capital budget $B$, `optimize_purchase_orders` prioritizes urgent stockout risks weighted by gross-margin ROI per VND (`(price - cost) / cost`), ensuring every approved quantity respects supplier MOQ multiples and never exceeds $B$.
