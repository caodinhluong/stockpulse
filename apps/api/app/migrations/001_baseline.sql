-- Creates a new database, and brings one of release 2.0 or 2.1 to the same state. Those have no record of
-- what was applied to them, so everything here can be repeated.

CREATE SEQUENCE IF NOT EXISTS po_code_seq START WITH 1000 INCREMENT BY 1;

CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    full_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('VIEWER', 'PLANNER', 'SUPPLY_ADMIN')),
    password_hash TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS skus (
    id SERIAL PRIMARY KEY,
    sku_code TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    category TEXT NOT NULL,
    supplier_name TEXT NOT NULL,
    unit_cost_vnd BIGINT NOT NULL,
    unit_price_vnd BIGINT NOT NULL,
    on_hand_qty INT NOT NULL DEFAULT 0 CHECK (on_hand_qty >= 0),
    on_order_qty INT NOT NULL DEFAULT 0 CHECK (on_order_qty >= 0),
    moq INT NOT NULL DEFAULT 10,
    lead_time_days REAL NOT NULL DEFAULT 7.0,
    lead_time_std_days REAL NOT NULL DEFAULT 1.5,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS sales_daily (
    sale_date DATE NOT NULL,
    sku_id INT NOT NULL REFERENCES skus(id) ON DELETE CASCADE,
    units_sold INT NOT NULL CHECK (units_sold >= 0),
    PRIMARY KEY (sale_date, sku_id)
);

SELECT create_hypertable('sales_daily', 'sale_date', if_not_exists => TRUE);
CREATE INDEX IF NOT EXISTS idx_sales_daily_sku_date ON sales_daily (sku_id, sale_date DESC);

CREATE TABLE IF NOT EXISTS purchase_orders (
    id SERIAL PRIMARY KEY,
    po_code TEXT UNIQUE NOT NULL,
    supplier_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'SUBMITTED' CHECK (status IN ('SUBMITTED', 'APPROVED', 'RECEIVED', 'CANCELLED')),
    total_units INT NOT NULL DEFAULT 0,
    total_cost_vnd BIGINT NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL,
    approved_by TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    approved_at TIMESTAMPTZ,
    received_at TIMESTAMPTZ,
    cancelled_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS purchase_order_items (
    id SERIAL PRIMARY KEY,
    po_id INT NOT NULL REFERENCES purchase_orders(id) ON DELETE CASCADE,
    sku_id INT NOT NULL REFERENCES skus(id) ON DELETE RESTRICT,
    sku_code TEXT NOT NULL,
    sku_name TEXT NOT NULL,
    ordered_qty INT NOT NULL CHECK (ordered_qty > 0),
    unit_cost_vnd BIGINT NOT NULL,
    subtotal_vnd BIGINT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_po_items_po_id ON purchase_order_items(po_id);

CREATE TABLE IF NOT EXISTS inventory_movements (
    id SERIAL PRIMARY KEY,
    sku_id INT NOT NULL REFERENCES skus(id) ON DELETE CASCADE,
    po_id INT REFERENCES purchase_orders(id) ON DELETE SET NULL,
    movement_type TEXT NOT NULL,
    delta_on_hand INT NOT NULL DEFAULT 0,
    delta_on_order INT NOT NULL DEFAULT 0,
    actor_email TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id SERIAL PRIMARY KEY,
    actor_email TEXT NOT NULL,
    actor_role TEXT NOT NULL,
    action TEXT NOT NULL,
    entity_id TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_audit_logs_created_at ON audit_logs(created_at DESC);

-- ponytail: keys are never purged; one small row per commit. Delete old rows here if it ever matters.
CREATE TABLE IF NOT EXISTS idempotency_keys (
    actor_email TEXT NOT NULL,
    key TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    response JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (actor_email, key)
);

-- units_deducted is how much of a day's sales has been taken out of stock, so that sending a day
-- again or correcting it moves stock by the difference only. Runs once, on the first start after an upgrade.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema() AND table_name = 'sales_daily' AND column_name = 'units_deducted'
    ) THEN
        RETURN;
    END IF;

    ALTER TABLE sales_daily ADD COLUMN units_deducted INT NOT NULL DEFAULT 0;

    -- Earlier deductions are only known from the note of their movement. A day deducted twice gets its
    -- surplus back when it is next sent. Where stock was cut off at zero the note overstates what was
    -- taken, which nothing recorded: correcting such a day downwards gives back too much.
    UPDATE sales_daily d
    SET units_deducted = m.units
    FROM (
        SELECT sku_id, notes, -SUM(delta_on_hand) AS units
        FROM inventory_movements
        WHERE movement_type = 'SALE_DEDUCTION'
        GROUP BY sku_id, notes
    ) m
    WHERE m.sku_id = d.sku_id AND m.notes = 'Sale on ' || to_char(d.sale_date, 'YYYY-MM-DD');

    -- The ledger had no starting balance and could differ from stock; from here on it adds up.
    INSERT INTO inventory_movements (sku_id, movement_type, delta_on_hand, delta_on_order, actor_email, notes)
    SELECT s.id, 'OPENING_BALANCE', s.on_hand_qty - m.on_hand, s.on_order_qty - m.on_order, 'system',
           'Brings the ledger in line with stock'
    FROM skus s
    CROSS JOIN LATERAL (
        SELECT COALESCE(SUM(delta_on_hand), 0) AS on_hand, COALESCE(SUM(delta_on_order), 0) AS on_order
        FROM inventory_movements WHERE sku_id = s.id
    ) m
    WHERE s.on_hand_qty <> m.on_hand OR s.on_order_qty <> m.on_order;
END $$;
