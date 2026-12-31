-- Zyphron 3.0 Durable Order Lifecycle, Deal Deduplication & Compensation Audit Storage

CREATE TABLE IF NOT EXISTS order_lifecycle (
    client_order_id TEXT PRIMARY KEY,
    correlation_id TEXT NOT NULL DEFAULT '',
    position_group_id TEXT NOT NULL DEFAULT '',
    broker_order_id TEXT,
    symbol TEXT NOT NULL DEFAULT '',
    side INTEGER NOT NULL DEFAULT 0,
    requested_volume REAL NOT NULL,
    filled_volume REAL NOT NULL DEFAULT 0.0,
    avg_fill_price REAL NOT NULL DEFAULT 0.0,
    actual_commission REAL NOT NULL DEFAULT 0.0,
    actual_swap REAL NOT NULL DEFAULT 0.0,
    state TEXT NOT NULL,
    reconciliation_status TEXT NOT NULL DEFAULT 'NONE',
    history_json TEXT NOT NULL DEFAULT '[]',
    updated_at_utc INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS order_lifecycle_deals (
    deal_id TEXT PRIMARY KEY,
    client_order_id TEXT NOT NULL REFERENCES order_lifecycle(client_order_id),
    volume REAL NOT NULL,
    fill_price REAL NOT NULL,
    commission REAL NOT NULL DEFAULT 0.0,
    swap REAL NOT NULL DEFAULT 0.0,
    ts_utc INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS compensation_actions (
    compensation_id TEXT PRIMARY KEY,
    position_group_id TEXT NOT NULL,
    action TEXT NOT NULL,
    status TEXT NOT NULL,
    cancelled_orders_json TEXT NOT NULL DEFAULT '[]',
    flattened_volume REAL NOT NULL DEFAULT 0.0,
    opposite_side INTEGER NOT NULL DEFAULT 0,
    verified INTEGER NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0,
    reason TEXT NOT NULL DEFAULT '',
    updated_at_utc INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_order_lifecycle_group ON order_lifecycle(position_group_id);
CREATE INDEX IF NOT EXISTS idx_order_lifecycle_state ON order_lifecycle(state);
CREATE INDEX IF NOT EXISTS idx_order_deals_cid ON order_lifecycle_deals(client_order_id);
CREATE INDEX IF NOT EXISTS idx_comp_group ON compensation_actions(position_group_id);
