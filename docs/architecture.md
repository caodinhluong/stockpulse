# StockPulse Architecture & Mathematical Formulations

## 1. Polars + DuckDB Pipeline

`app/engine/analytics.py` loads the daily sales into **Polars** and registers the frames in an embedded **DuckDB** (`con.register("sales_tbl", sales_df)`). Each request that needs the figures reads the whole sales history again. DuckDB computes 30- and 180-day demand, population standard deviation and revenue over the zero-filled series, and Polars computes cumulative Pareto revenue curves and Coefficients of Variation ($CV = \sigma / \mu$) to populate the 9-cell **ABC-XYZ Matrix**.

## 2. Forecasting Model Selection & Backtesting

- **Continuous / Seasonal SKUs (`zero_demand_ratio < 0.35`)**: Additive Holt-Winters ($\alpha = 0.28, \beta = 0.06, \gamma = 0.22, \phi = 0.94, m = 7$) captures the day of the week. While fitting, the trend is limited to 3% of the level per day; $\phi$ dampens it in the projection.
- **Intermittent / Lumpy SKUs (`zero_demand_ratio >= 0.35`)**: **Croston-SBA** separately smooths non-zero demand size $z_t$ and inter-demand interval $p_t$, multiplying by $(1 - \alpha/2)$ to remove Croston's classic positive bias.
- **Backtest**: The last 14 days are left out (7 with 5 to 6 weeks of history, none with less), the model is chosen and fitted on the rest, and its forecast is compared with what was sold: totals, `MAE`, and `WAPE = sum(|actual - expected|) / sum(actual)`. WAPE is `null` if nothing was sold and for intermittent SKUs, where an average is far off every single day by nature.
- **Range (`p10` to `p90`)**: For Holt-Winters, the 10th and 90th percentile of the one-day-ahead errors, widened by $\sqrt{1 + 0.02h}$ at $h$ days ahead and always including `expected`. For intermittent SKUs, the percentiles of past days themselves; their `expected` is an average and can lie above `p90` when more than 9 of 10 days sell nothing. With less than 28 days of history there is no range.
- **Start**: The horizon starts today, or tomorrow if today's sales are in, however old the last report is, because the stock projection starts from what is on hand now.

## 3. Stochastic Safety Stock & Cash-Flow PO Optimization

Target Cycle Service Level $z$-scores scale by revenue class (`A: 98% (2.05)`, `B: 95% (1.65)`, `C: 90% (1.28)`):

$$SS = \left\lceil z_{\text{ABC}} \cdot \sqrt{L \cdot \sigma_D^2 + \bar{D}^2 \cdot \sigma_L^2} \right\rceil$$

Under a finite working-capital budget $B$, `optimize_purchase_orders` prioritizes urgent stockout risks weighted by gross-margin ROI per VND (`(price - cost) / cost`), ensuring every allocated quantity respects supplier MOQ multiples and never exceeds $B$.

The order-up-to level is $\bar{D} \cdot (L + 30) + SS$, compared with stock on hand plus on order. An order is suggested when that position is at or below the reorder point, or covers no more than $L + 10$ days. $\bar{D}$ blends 45% of the 180-day average with 55% of the 30-day average. `replenishment()` in `analytics.py` is the only place with these rules; the shock simulator calls it with changed inputs.

The risk looks at time instead: $on\_hand / \bar{D}$ days of cover, extended by what is still to come of each approved order that arrives before the shelf is empty, or today. `STOCKOUT_IMMINENT` means that this is no more than $L$ days. An unapproved order cannot help, as it would arrive after $L$ days at best, and an overdue one is left out until someone enters a new date.

## 4. Writes

| Operation | Locks, in this order | Guarantee |
| :--- | :--- | :--- |
| Commit | idempotency key, then SKUs by id | Planned and checked under the lock; the same key never orders twice |
| Approve | purchase order, then the budget of the month | The orders approved in a month stay within its budget |
| Receive, reject, cancel, change the arrival date | purchase order, then SKUs by id if stock changes | One status change, and a delivery counts once: it states what had arrived before; stock cannot go below zero |
| Stock count | SKU | Refused if stock has moved since it was compared with the count |
| Sales | SKUs by id | Stock moves by the new total minus what was already deducted for that day (`sales_daily.units_deducted`) |

Every change of `on_hand_qty` or `on_order_qty` writes an `inventory_movements` row in the same transaction, so the movements of a SKU add up to its stock. What is on order also equals the units still to come of all open orders. `GET /v1/stock/check` compares the three. The sign-in limiter and the event broadcaster live in memory: run one API process.

## 5. Schema Changes

`app/migrations/*.sql` run in order of their number at startup, each once, all in one transaction and one process at a time; `schema_migrations` lists the ones applied. `001_baseline.sql` also upgrades databases from before that list existed. A released file is never edited: a change gets a new number.
