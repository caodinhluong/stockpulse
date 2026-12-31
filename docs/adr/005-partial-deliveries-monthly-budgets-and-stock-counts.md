# ADR-005: Partial Deliveries, Monthly Budgets and Stock Counts

- **Status:** Accepted
- **Date:** 2026-12-31
- **Scope:** `apps/api/app/purchase_orders.py`, `apps/api/app/budgets.py`, `apps/api/app/stock.py`, `apps/api/app/migrations/003_deliveries_budgets_and_ledger.sql`

## Context

An order could only arrive complete. If 30 of 40 units came, the planner had to book either all or nothing, and stock was wrong either way. An order the CFO did not want could only be cancelled, without a trace of why. The "budget ceiling" was a number the planner typed for one plan, so nothing limited what was approved in total. And stock that was wrong for any other reason, such as damage, could not be corrected at all, although every movement was recorded.

## Decisions

1. **`received_qty` per order line.** What is still to come is `ordered_qty - received_qty`, and only that counts as on order and as a delivery. The status follows from it: `PARTIALLY_RECEIVED` while something is open, `RECEIVED` when nothing is. The deliveries themselves are the `PO_RECEIVED` rows of the ledger, so there is no separate table for them.
2. **A delivery states what had arrived before it.** The status no longer protects against booking a delivery twice, since the second one would be just another delivery. Each line therefore carries `already_received_qty`, and the request is refused if that has changed. A plain `POST /receive` still means that everything has arrived.
3. **More than ordered is refused.** Book what was ordered and add the surplus with a stock count, which asks for a reason.
4. **Three ways to end early.** `REJECTED` before approval, which needs a reason. `CANCELLED` if nothing has arrived. `CLOSED_SHORT` if something has: those goods stay in stock and are paid for, so calling the order cancelled would hide them.
5. **A budget belongs to a calendar month, and an order to the month of its approval.** That is when the money is committed. Approval locks the row of the budget, so two approvals cannot both take the last of it. A cancelled order gives its amount back to its month; one closed short keeps what arrived. A month without a budget has no limit, so an upgrade blocks nobody. Lowering a budget below what is approved is allowed and shows as overdrawn.
6. **Counts, not corrections.** The planner enters what is on the shelf, and the server works out the difference. The request carries the stock the count was compared with, so a sale in between is not overwritten, and repeating a correction is refused because the stock has moved. Repeating a count that found nothing wrong only records it again.
7. **The check only reports.** `GET /v1/stock/check` compares stock, ledger and open orders. A difference means a defect or a change made by hand in the database, and deserves a look rather than a silent repair.

## Consequences

- Sales are day totals, so a count does not know which of them it already includes. Sales entered after a count are deducted from it: those made before it have to be entered first, which the form says. Correcting an older day after a count moves stock as well.
- API clients meet three new statuses, and `items` with `received_qty`.
- An order has one arrival date. After a partial delivery it applies to the rest, which becomes overdue if nobody changes it.
- The same person may still create and approve an order. Separating the two belongs with user administration.
