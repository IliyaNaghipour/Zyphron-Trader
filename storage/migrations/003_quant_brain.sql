-- Phase A/B: Autonomous Quant Brain, Synthesized Strategies, Trade Proposals & Macro Snapshots

CREATE TABLE IF NOT EXISTS synthesized_strategies (
    strategy_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    symbol TEXT NOT NULL DEFAULT 'XAUUSD',
    timeframe TEXT NOT NULL DEFAULT '15m',
    genome_json TEXT NOT NULL,
    wfe REAL NOT NULL DEFAULT 0.0,
    profit_factor REAL NOT NULL DEFAULT 0.0,
    win_rate_pct REAL NOT NULL DEFAULT 0.0,
    mc95_dd_pct REAL NOT NULL DEFAULT 0.0,
    survival_rate_pct REAL NOT NULL DEFAULT 0.0,
    oos_trades INTEGER NOT NULL DEFAULT 0,
    oos_return_pct REAL NOT NULL DEFAULT 0.0,
    mode TEXT NOT NULL DEFAULT 'SHADOW',
    promoted INTEGER NOT NULL DEFAULT 0,
    created_at_utc INTEGER NOT NULL,
    updated_at_utc INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS trade_proposals (
    proposal_id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    strategy_id TEXT NOT NULL,
    direction INTEGER NOT NULL,
    entry_price REAL NOT NULL,
    sl_price REAL NOT NULL,
    tp1_price REAL NOT NULL,
    tp2_price REAL,
    tp3_price REAL,
    rr_ratio REAL NOT NULL,
    confidence REAL NOT NULL,
    macro_bias REAL NOT NULL DEFAULT 0.0,
    news_guard_ok INTEGER NOT NULL DEFAULT 1,
    reasons_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'PENDING',
    created_at_utc INTEGER NOT NULL,
    expires_at_utc INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_proposals_status ON trade_proposals(status, created_at_utc DESC);

CREATE TABLE IF NOT EXISTS macro_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_utc INTEGER NOT NULL,
    symbol TEXT NOT NULL DEFAULT 'XAUUSD',
    macro_score REAL NOT NULL,
    shock_tone REAL,
    dxy_proxy REAL,
    mins_to_tier1 INTEGER,
    news_blocked INTEGER NOT NULL DEFAULT 0,
    reason TEXT,
    fed_headlines_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_macro_ts ON macro_snapshots(symbol, ts_utc DESC);
