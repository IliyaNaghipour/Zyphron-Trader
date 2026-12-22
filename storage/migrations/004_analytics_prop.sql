-- v5.6 & v5.8: Real Account Equity Curve Snapshots & Prop-Firm Daily Risk State

CREATE TABLE IF NOT EXISTS account_equity_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_utc INTEGER NOT NULL,
    env TEXT NOT NULL,
    balance REAL NOT NULL,
    equity REAL NOT NULL,
    open_pnl REAL NOT NULL DEFAULT 0.0,
    open_positions INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_eq_snap_ts ON account_equity_snapshots(env, ts_utc DESC);

CREATE TABLE IF NOT EXISTS daily_risk_state (
    day_utc TEXT PRIMARY KEY,
    start_equity REAL NOT NULL,
    peak_equity REAL NOT NULL,
    locked INTEGER NOT NULL DEFAULT 0,
    lock_reason TEXT
);
