# ADR-004: Measured Forecast Ranges, Arrival Dates and Numbered Migrations

- **Status:** Accepted
- **Date:** 2026-12-30
- **Scope:** `apps/api/app/engine/forecast.py`, `apps/api/app/engine/analytics.py`, `apps/api/app/db.py`, `apps/api/app/migrations`

## Context

The range labelled `p10` to `p90` should hold 80% of the days. Forecasting from past dates of simulated demand, it held 95 to 99%. Correcting the factor alone left 88 to 94%, because the range also grew too fast with the days ahead. Backtests reported 0% error when nothing had been compared. And a SKU with a delivery due tomorrow was shown as about to run out, like one with nothing ordered.

## Decisions

1. **Ranges come from observed errors and are measured.** Percentiles replace the normal distribution. The growth of 0.02 per day was chosen because five kinds of simulated demand (steady, wavy, volatile, Poisson, drifting) then have about 75 to 86% of days inside, which a test checks; without growth, drifting demand falls to 72%. All of these have 60 days of history or more. Below 28 days a range would be far too narrow, so there is none. It is one constant for all SKUs. Fitting it per SKU belongs with choosing models by their results.
2. **`expected` instead of `p50`.** The figure is an average. For a SKU that sells on one day in four, the median day is zero.
3. **No figure instead of a wrong one.** Backtest figures are `null` when there was no backtest or nothing to divide by, and WAPE is left out for intermittent SKUs in favour of totals.
4. **One arrival date per order, set at approval.** That is when the order goes out. It starts as the longest lead time among its lines, since the order comes as one delivery, and a planner can replace it. Partial deliveries need quantities per delivery and are a separate step.
5. **Risk follows time, quantities do not.** A delivery counts for the risk only if it comes before the shelf is empty, or today. The suggested quantity still counts everything on order, whatever its date: a late order is still coming, and ordering it again would leave the stock twice.
6. **An overdue delivery is not counted on.** Its date is known to be wrong. The SKU is flagged until someone enters a new one.
7. **Numbered SQL files instead of a migration framework.** The project has no ORM, so a tool would add a dependency to run the same SQL. The runner sets the business time zone for files that turn a moment into a day. It has no downgrades; going back means restoring a backup.

## Consequences

- API clients have to read `expected` instead of `p50` and accept `null` in ranges, backtest figures and the sales of days not reported yet.
- Orders approved before the upgrade get an estimated date, which can lie in the past and then show as overdue.
