CREATE TABLE IF NOT EXISTS positions (
    position_group_id TEXT PRIMARY KEY,      -- e.g. P53-S1-000001
    strategy_id TEXT NOT NULL,               -- S1_SMC | S2_SESSION | S3_MR | S4_TREND
    symbol TEXT NOT NULL,
    direction INTEGER NOT NULL,              -- 1=LONG, -1=SHORT
    setup_source TEXT NOT NULL,              -- OB+ | OB- | 123 | ASIAN_BO | LDN_BO | MR | TREND
    fsm_state TEXT NOT NULL,                 -- IDLE|ENTRY_PENDING|POSITION_OPEN|EXIT_PENDING|POSITION_CLOSED
    planned_entry REAL NOT NULL,
    actual_entry REAL,
    stop_loss REAL NOT NULL,
    tp1_price REAL NOT NULL,
    tp2_price REAL,
    planned_qty_cents INTEGER NOT NULL,
    actual_qty_cents INTEGER DEFAULT 0,
    closed_qty_cents INTEGER DEFAULT 0,
    planned_risk_acct REAL NOT NULL,
    initial_risk_acct REAL,                  -- قفل‌شده یک‌بار پس از actual_entry
    risk_locked INTEGER DEFAULT 0,
    counted_today INTEGER DEFAULT 0,         -- فقط پس از Fill واقعی و تطابق روز
    submit_ts_ms INTEGER NOT NULL,
    entry_ts_ms INTEGER,
    exit_ts_ms INTEGER,
    holding_minutes REAL DEFAULT 0.0,
    tp1_executed INTEGER DEFAULT 0,
    tp1_actual_price REAL,
    tp2_executed INTEGER DEFAULT 0,
    tp2_actual_price REAL,
    sl_executed INTEGER DEFAULT 0,
    sl_actual_price REAL,
    weighted_avg_exit REAL,
    gross_pl REAL DEFAULT 0.0,
    total_commission REAL DEFAULT 0.0,
    total_swap REAL DEFAULT 0.0,
    pnl_conv_fee REAL DEFAULT 0.0,
    net_pl REAL DEFAULT 0.0,                 -- مبنای انحصاری WinRate / PF / Expectancy / R
    final_r_multiple REAL,
    final_result TEXT DEFAULT 'OPEN',        -- OPEN | WIN | LOSS | BE
    exit_reason TEXT DEFAULT '',             -- TP1+TP2 | TP1+SL | SL | MAXHOLD | KILL_SWITCH
    mae_r REAL DEFAULT 0.0,
    mfe_r REAL DEFAULT 0.0,
    regime_at_entry TEXT,
    chop_at_entry REAL,
    adx_at_entry REAL,
    session_name TEXT,
    weekday_utc INTEGER,                     -- 0=Mon..6=Sun
    macro_bias_score REAL,
    mins_to_tier1_news INTEGER,
    spread_at_entry REAL,
    entry_slippage_pts REAL,
    ob_score REAL,
    fvg_confluence INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS position_legs (
    client_order_id TEXT PRIMARY KEY,        -- max 50 chars: P53-S1-000001-L1
    position_group_id TEXT NOT NULL REFERENCES positions(position_group_id),
    leg_tag TEXT NOT NULL,                   -- L1_TP1 | L2_TP2 | SINGLE
    broker_order_id INTEGER,
    broker_position_id INTEGER,
    target_qty_cents INTEGER NOT NULL,
    filled_qty_cents INTEGER DEFAULT 0,
    target_tp REAL,
    target_sl REAL NOT NULL,
    status TEXT NOT NULL,                    -- SUBMITTED|OPEN|CLOSED|REJECTED|CANCELLED
    reject_reason TEXT
);

CREATE TABLE IF NOT EXISTS executions (
    broker_deal_id INTEGER PRIMARY KEY,      -- ProtoOADeal.dealId (ضدتکرار قطعی)
    position_group_id TEXT REFERENCES positions(position_group_id),
    broker_position_id INTEGER,
    client_order_id TEXT,
    leg_tag TEXT,
    trade_side TEXT NOT NULL,                -- BUY | SELL
    exec_type TEXT NOT NULL,                 -- ENTRY | TP1 | TP2 | SL | MAXHOLD | MANUAL
    exec_price REAL NOT NULL,
    volume_cents INTEGER NOT NULL,
    is_closing INTEGER NOT NULL,             -- 0 | 1
    gross_profit REAL DEFAULT 0.0,
    commission REAL DEFAULT 0.0,
    swap REAL DEFAULT 0.0,
    pnl_conv_fee REAL DEFAULT 0.0,
    net_profit REAL DEFAULT 0.0,
    exec_ts_ms INTEGER NOT NULL,
    is_orphan INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS active_zones (
    zone_id TEXT PRIMARY KEY,
    zone_type TEXT NOT NULL,                 -- OB | FVG | HTF_FVG | SWING | EQ_LIQ
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    direction INTEGER NOT NULL,
    top REAL NOT NULL,
    bottom REAL NOT NULL,
    state TEXT NOT NULL,                     -- CREATED|ACTIVE|MITIGATED|SWEPT|BROKEN|INVALIDATED|EXPIRED
    meta_json TEXT NOT NULL,
    created_bar_ts INTEGER NOT NULL,
    updated_bar_ts INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS economic_events (
    event_uid TEXT PRIMARY KEY,
    source TEXT NOT NULL,                    -- financecalendar | forexfactory | sifting | archive
    name TEXT NOT NULL,
    series_code TEXT,
    country TEXT NOT NULL,
    currency TEXT NOT NULL,
    impact TEXT NOT NULL,                    -- HIGH | MEDIUM | LOW
    tier INTEGER NOT NULL,                   -- 1 | 2 | 3
    release_at_utc INTEGER NOT NULL,
    available_at_utc INTEGER NOT NULL,       -- قفل ضدLookahead
    forecast REAL,
    previous REAL,
    revised_previous REAL,
    actual REAL,
    surprise_z REAL,
    unit TEXT
);

CREATE TABLE IF NOT EXISTS macro_observations (
    series_id TEXT NOT NULL,                 -- DFII10 | DFII5 | DGS10 | DGS2 | T10YIE | FEDFUNDS | DXY
    observation_date TEXT NOT NULL,          -- YYYY-MM-DD
    vintage_date TEXT NOT NULL,              -- YYYY-MM-DD (ALFRED)
    available_at_utc INTEGER NOT NULL,       -- قفل ضدLookahead: <= tick_utc
    value REAL NOT NULL,
    PRIMARY KEY (series_id, observation_date, vintage_date)
);

CREATE TABLE IF NOT EXISTS oauth_tokens (
    env TEXT PRIMARY KEY,                    -- DEMO | LIVE
    access_token TEXT NOT NULL,
    refresh_token TEXT NOT NULL,
    expires_at_utc INTEGER NOT NULL,
    updated_at_utc INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS runtime_state (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_ts_ms INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS equity_snapshots (
    ts_ms INTEGER PRIMARY KEY,
    balance REAL NOT NULL,
    equity REAL NOT NULL,
    peak_equity REAL NOT NULL,
    cur_abs_dd REAL NOT NULL,
    cur_pct_dd REAL NOT NULL,
    portfolio_heat_pct REAL NOT NULL,
    regime TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_exec_group ON executions(position_group_id);
CREATE INDEX IF NOT EXISTS idx_econ_release ON economic_events(release_at_utc, currency, tier);
CREATE INDEX IF NOT EXISTS idx_macro_avail ON macro_observations(series_id, available_at_utc);
