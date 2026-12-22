-- Migration 007: Multi-User Accounts & Self-Service Broker Connections (cTrader / Binance / Bybit)
-- Idempotent for repeated Database.init_schema() runs on SQLite 3 WAL.

CREATE TABLE IF NOT EXISTS users (
    tg_user_id INTEGER PRIMARY KEY,
    username TEXT DEFAULT '',
    first_name TEXT DEFAULT '',
    role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('admin', 'user')),
    is_approved INTEGER NOT NULL DEFAULT 1 CHECK (is_approved IN (0, 1)),
    active_connection_id TEXT,
    created_at_utc INTEGER NOT NULL,
    last_seen_utc INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS broker_connections (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(tg_user_id) ON DELETE CASCADE,
    broker_type TEXT NOT NULL CHECK (broker_type IN ('CTRADER', 'BINANCE', 'BYBIT')),
    env TEXT NOT NULL CHECK (env IN ('DEMO', 'LIVE', 'TESTNET', 'MAINNET')),
    label TEXT NOT NULL,
    account_mode TEXT NOT NULL DEFAULT 'HEDGING' CHECK (account_mode IN ('HEDGING', 'NETTING', 'SPOT', 'FUTURES')),
    market_type TEXT NOT NULL DEFAULT 'FOREX' CHECK (market_type IN ('FOREX', 'SPOT', 'FUTURES')),
    account_id TEXT DEFAULT '',
    broker_title TEXT DEFAULT '',
    encrypted_creds_json TEXT NOT NULL,
    encrypted_tokens_json TEXT,
    status TEXT NOT NULL DEFAULT 'PENDING_AUTH' CHECK (
        status IN ('PENDING_AUTH', 'AUTHORIZED', 'CONNECTED', 'DISCONNECTED', 'ERROR')
    ),
    last_error TEXT,
    is_active INTEGER NOT NULL DEFAULT 0 CHECK (is_active IN (0, 1)),
    created_at_utc INTEGER NOT NULL,
    updated_at_utc INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_broker_conn_user ON broker_connections(user_id, is_active);

CREATE TABLE IF NOT EXISTS user_runtime_state (
    user_id INTEGER NOT NULL,
    key TEXT NOT NULL,
    value_json TEXT NOT NULL,
    updated_ts_ms INTEGER NOT NULL,
    PRIMARY KEY (user_id, key)
);

CREATE TABLE IF NOT EXISTS user_executions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    connection_id TEXT NOT NULL,
    broker_deal_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    trade_side TEXT NOT NULL,
    exec_type TEXT NOT NULL,
    exec_price REAL NOT NULL,
    volume REAL NOT NULL,
    is_closing INTEGER NOT NULL DEFAULT 0,
    gross_profit REAL DEFAULT 0.0,
    commission REAL DEFAULT 0.0,
    net_profit REAL DEFAULT 0.0,
    exec_ts_ms INTEGER NOT NULL,
    UNIQUE (user_id, connection_id, broker_deal_id)
);

CREATE INDEX IF NOT EXISTS idx_user_exec_ts ON user_executions(user_id, exec_ts_ms DESC);

CREATE TABLE IF NOT EXISTS user_equity_snapshots (
    user_id INTEGER NOT NULL,
    connection_id TEXT NOT NULL,
    ts_utc INTEGER NOT NULL,
    balance REAL NOT NULL,
    equity REAL NOT NULL,
    open_pnl REAL DEFAULT 0.0,
    open_positions INTEGER DEFAULT 0,
    PRIMARY KEY (user_id, connection_id, ts_utc)
);
