# ADR-003: Day Totals, Repeatable Orders and One Replenishment Rule

- **Status:** Accepted
- **Date:** 2026-12-30
- **Scope:** `apps/api/app/engine/analytics.py`, `apps/api/app/main.py`, `apps/api/app/db.py`, `apps/web/src`

## Context

Running 2.0 showed that ordering the suggested plan led to another suggestion for the same SKUs, without end; that five simultaneous commits ordered a plan five times; that correcting a day's sales from 12 to 5 took 17 out of stock; and that one sale dated next year set the 30-day demand of every other SKU to zero.

## Decisions

1. **One replenishment rule.** `replenishment()` is used by the live figures and the simulator. It looks at stock on hand plus on order. A SKU whose shelf runs out before a new order could arrive is still shown as `STOCKOUT_IMMINENT` when enough is on order, because orders have no arrival date yet (changed by ADR-004).
2. **A missing day is a day without sales, but not at the end.** Point-of-sale exports leave out days without sales, so gaps count as zero. The last days are different: a SKU without a record there may simply not have been entered yet. Up to 7 days are therefore left out, and only a longer silence counts as no demand. The price is that a SKU which really stops selling is noticed a week later.
3. **A sales record is the total of a day.** The alternative, adding up single sales, needs an identifier per sale that the form and the batch format do not have. `units_deducted` remembers what a day has already taken out of stock, so a repeated or corrected record moves stock by the difference. Selling more than is in stock is refused with `409` instead of being cut off at zero; the sale can still be recorded without touching stock.
4. **Two guards against ordering twice.** An `Idempotency-Key` covers one person repeating a request. `expected_on_order_qty` covers two people ordering the same plan: the second is told to look at the new plan. The web app sends exactly the plan on screen; when it gets no answer, it only offers to send the same order again.
5. **The budget is a limit on one order, stated by whoever places it.** It prevents mistakes. A budget per period that also holds across orders needs its own table and belongs with the approval step.
6. **No default secrets.** The API refuses to start with a missing, short or published signing key. Demo accounts and their sessions work only with `AUTO_SEED=true`. Accounts are created on the command line, as there is no user administration yet.
7. **Live events over `fetch`.** `EventSource` cannot send a header, which put the session token into addresses and logs.
8. **Sign-in limit per account and address only.** A limit per address would let a stranger lock out everyone behind the same proxy.

## Consequences

- Existing databases are upgraded once, on the first start, inside the schema statement in `db.py`. This is the last change to be made that way; further ones need a migration tool (added in ADR-004).
- API clients have to send `cash_budget_vnd` with every commit and may no longer pass the token in the address.
