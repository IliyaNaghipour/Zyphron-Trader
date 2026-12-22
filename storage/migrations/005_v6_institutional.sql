-- v6.0 & v6.3: Execution Telemetry (Slippage, MAE/MFE, Session) & Nightly Reports

CREATE TABLE IF NOT EXISTS execution_telemetry (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    broker_deal_id INTEGER,
    symbol TEXT NOT NULL,
    strategy_id TEXT,
    planned_price REAL,
    fill_price REAL,
    slippage_pts REAL,
    spread_at_entry REAL,
    mae_r REAL,
    mfe_r REAL,
    session TEXT,
    day_of_week INTEGER,
    ts_utc INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_exec_tel_ts ON execution_telemetry(ts_utc DESC);

CREATE TABLE IF NOT EXISTS nightly_reports (
    day_utc TEXT PRIMARY KEY,
    trades INTEGER NOT NULL DEFAULT 0,
    net_pl REAL NOT NULL DEFAULT 0.0,
    max_dd_pct REAL NOT NULL DEFAULT 0.0,
    backup_path TEXT,
    sent_at_utc INTEGER NOT NULL
);
