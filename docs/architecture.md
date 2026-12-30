# StockPulse Architecture & Mathematical Formulations

## 1. Polars + DuckDB Arrow OLAP Pipeline

Instead of slow row-by-row ORM loops, `app/engine/analytics.py` loads daily demand telemetry into **Polars** and registers the Arrow buffers zero-copy inside an embedded **DuckDB** SQL engine (`con.register("sales_tbl", sales_df)`). DuckDB computes 30- and 180-day demand, population standard deviation and revenue over the zero-filled series, and Polars computes cumulative Pareto revenue curves and Coefficients of Variation ($CV = \sigma / \mu$) to populate the 9-cell **ABC-XYZ Matrix**.

## 2. Forecasting Model Selection & Backtesting

- **Continuous / Seasonal SKUs (`zero_demand_ratio < 0.35`)**: Damped Additive Holt-Winters ($\alpha = 0.28, \beta = 0.06, \gamma = 0.22, \phi = 0.94, m = 7$) captures day-of-week retail surges without runaway linear trend blow-up.
- **Intermittent / Lumpy SKUs (`zero_demand_ratio >= 0.35`)**: **Croston-SBA** separately smooths non-zero demand size $z_t$ and inter-demand interval $p_t$, multiplying by $(1 - \alpha/2)$ to remove Croston's classic positive bias.
- **Honest Out-of-Sample Evaluation**: Every SKU reserves the final 14 days as a holdout test window to compute `WAPE = sum(|actual - pred|) / sum(actual)` before refitting on the full 180-day series.

## 3. Stochastic Safety Stock & Cash-Flow PO Optimization

Target Cycle Service Level $z$-scores scale by revenue class (`A: 98% (2.05)`, `B: 95% (1.65)`, `C: 90% (1.28)`):

$$SS = \left\lceil z_{\text{ABC}} \cdot \sqrt{L \cdot \sigma_D^2 + \bar{D}^2 \cdot \sigma_L^2} \right\rceil$$

Under a finite working-capital budget $B$, `optimize_purchase_orders` prioritizes urgent stockout risks weighted by gross-margin ROI per VND (`(price - cost) / cost`), ensuring every allocated quantity respects supplier MOQ multiples and never exceeds $B$.

The order-up-to level is $\bar{D} \cdot (L + 30) + SS$, compared with stock on hand plus on order. An order is suggested when that position is at or below the reorder point, or covers no more than $L + 10$ days. $\bar{D}$ blends 45% of the 180-day average with 55% of the 30-day average. `replenishment()` in `analytics.py` is the only place with these rules; the shock simulator calls it with changed inputs.

## 4. Writes

| Operation | Locks, in this order | Guarantee |
| :--- | :--- | :--- |
| Commit | idempotency key, then SKUs by id | Planned and checked under the lock; the same key never orders twice |
| Approve, receive, cancel | purchase order, then SKUs by id | One status change; stock cannot go below zero |
| Sales | SKUs by id | Stock moves by the new total minus what was already deducted for that day (`sales_daily.units_deducted`) |

Every change of `on_hand_qty` or `on_order_qty` writes an `inventory_movements` row in the same transaction, so the movements of a SKU add up to its stock. The sign-in limiter and the event broadcaster live in memory: run one API process.
