# ADR-002: Row-Locked Purchase Order Lifecycle, 3-Tier RBAC, & What-If Supply Shock Simulator

- **Status:** Accepted
- **Date:** 2026-12-25; statements that did not match the code corrected on 2026-12-30; partial deliveries, rejection and closing short: see ADR-005
- **Scope:** `apps/api/app/purchase_orders.py`, `apps/api/app/engine/auth.py`, `apps/api/app/engine/simulator.py`, `apps/api/app/events.py`

## Context

StockPulse MVP calculated optimal working-capital Purchase Orders in memory (`POST /v1/po/optimize`) without persisting orders, tracking supplier approvals, updating warehouse stock upon goods receipt, enforcing role separation, or simulating port delays / demand spikes. Under concurrent warehouse usage, naive read-modify-write goods receipts risk double-counting `on_hand_qty` or triggering PostgreSQL deadlocks on multi-SKU POs.

## Decision

1. **Row-Locked PO Lifecycle (`SUBMITTED -> APPROVED -> RECEIVED | CANCELLED`)**:
   - `POST /v1/po/commit` converts optimized allocations into real supplier-grouped rows in `purchase_orders` + `purchase_order_items` using PostgreSQL `po_code_seq` (`PO-YYYY-NNNN`), locking target `skus` rows in strictly ascending `sku_id` order (`SELECT ... FROM skus WHERE id = ANY(...) ORDER BY id FOR UPDATE`) before atomically incrementing `on_order_qty` and writing `inventory_movements`.
   - `POST /v1/po/{id}/approve` restricts CFO/financial approval to `SUPPLY_ADMIN`.
   - `POST /v1/po/{id}/receive` locks the `purchase_orders` row `FOR UPDATE`, rejects non-`APPROVED` orders with `409 Conflict` (preventing double-receipt inventory inflation under 10-way concurrent clicks/API storms), locks affected SKUs in sorted `sku_id` order, transfers `on_order_qty -> on_hand_qty`, logs `PO_RECEIVED` movements, and broadcasts a Live SSE event.
   - `POST /v1/po/{id}/cancel` releases reserved `on_order_qty` cleanly inside the same row lock.
2. **3-Tier Supply Chain RBAC + Zero-Dependency Auth**: Pure-Python PBKDF2-HMAC-SHA256 password hashing + HS256 JWT tokens enforcing `VIEWER < PLANNER < SUPPLY_ADMIN` separation across read analytics, operational replenishment/receipts, and financial approval/governance audit trails.
3. **What-If Supply Shock Simulator & Thread-Safe SSE**: `POST /v1/simulate/shock` perturbs supplier lead-time and demand multipliers in memory to compute incremental Safety Stock, newly imminent stockouts, and CFO working-capital cash shock without mutating production tables. Mutations publish live updates via a thread-safe `EventBroadcaster` (`loop.call_soon_threadsafe`) so synchronous FastAPI psycopg handlers stream real-time SSE notifications to React clients.

## Consequences

- Verified zero inventory inflation under 10-way concurrent PO receipt storms (`1` HTTP `200`, `9` HTTP `409`) and zero deadlocks under 12-way multi-SKU batch sales & 10-way PO commit storms (`tests/test_stress.py`).
- Changes are recorded in `audit_logs` (readable by `SUPPLY_ADMIN`) and `inventory_movements` (shown per SKU since ADR-005). RFC 4180 formula-safe CSV exports (`/v1/skus/export.csv`, `/v1/po/export.csv`).
