-- What has arrived of each line, so that an order can be delivered in parts.
ALTER TABLE purchase_order_items
    ADD COLUMN received_qty INT NOT NULL DEFAULT 0 CHECK (received_qty BETWEEN 0 AND ordered_qty);

UPDATE purchase_order_items i SET received_qty = i.ordered_qty
FROM purchase_orders po
WHERE po.id = i.po_id AND po.status = 'RECEIVED';

-- CLOSED_SHORT: some of it arrived, and the rest is not coming any more.
-- closed_by and close_reason belong to REJECTED, CANCELLED and CLOSED_SHORT; cancelled_at is when that was.
ALTER TABLE purchase_orders
    DROP CONSTRAINT IF EXISTS purchase_orders_status_check,
    ADD CONSTRAINT purchase_orders_status_check CHECK (status IN (
        'SUBMITTED', 'APPROVED', 'PARTIALLY_RECEIVED', 'RECEIVED', 'REJECTED', 'CANCELLED', 'CLOSED_SHORT'
    )),
    ADD COLUMN closed_by TEXT,
    ADD COLUMN close_reason TEXT NOT NULL DEFAULT '';

-- The most that may be approved in a month. A month without a row has no limit.
CREATE TABLE budgets (
    month DATE PRIMARY KEY CHECK (EXTRACT(DAY FROM month) = 1),
    limit_vnd BIGINT NOT NULL CHECK (limit_vnd >= 0),
    set_by TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE inventory_movements ADD CONSTRAINT inventory_movements_type_check CHECK (movement_type IN (
    'OPENING_BALANCE', 'PO_COMMITTED', 'PO_RECEIVED', 'PO_REJECTED', 'PO_CANCELLED',
    'SALE_DEDUCTION', 'SALE_CORRECTION', 'STOCK_COUNT'
));
CREATE INDEX idx_inventory_movements_sku ON inventory_movements (sku_id, id);
