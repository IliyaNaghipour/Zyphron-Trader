-- Predictive Heatmap & 100-Episode Walk-Forward Learning tables

CREATE TABLE IF NOT EXISTS predictive_training_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL DEFAULT 'XAUUSD',
    timeframe TEXT NOT NULL DEFAULT '15m',
    dataset TEXT NOT NULL,
    total_bars INTEGER NOT NULL DEFAULT 0,
    usable_samples INTEGER NOT NULL DEFAULT 0,
    episodes INTEGER NOT NULL DEFAULT 0,
    oos_brier REAL NOT NULL DEFAULT 0.25,
    baseline_brier REAL NOT NULL DEFAULT 0.25,
    oos_ece REAL NOT NULL DEFAULT 0.0,
    oos_accuracy REAL NOT NULL DEFAULT 0.0,
    oos_expectancy_r REAL NOT NULL DEFAULT 0.0,
    accepted INTEGER NOT NULL DEFAULT 0,
    reject_reason TEXT,
    model_path TEXT,
    peak_rss_mb REAL NOT NULL DEFAULT 0.0,
    episode_curve_json TEXT,
    created_at_utc INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pred_runs_sym ON predictive_training_runs(symbol, created_at_utc DESC);

CREATE TABLE IF NOT EXISTS predictive_shadow_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    proposal_id TEXT,
    bar_ts_ms INTEGER NOT NULL,
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    unified_direction INTEGER NOT NULL DEFAULT 0,
    unified_score REAL NOT NULL DEFAULT 0.0,
    pred_p_bull REAL NOT NULL DEFAULT 0.5,
    pred_p_bear REAL NOT NULL DEFAULT 0.5,
    path_a_dir INTEGER NOT NULL DEFAULT 0,
    path_a_prob REAL NOT NULL DEFAULT 0.5,
    oos_brier REAL NOT NULL DEFAULT 0.25,
    news_damped INTEGER NOT NULL DEFAULT 0,
    autotrade_active INTEGER NOT NULL DEFAULT 0,
    vetoed INTEGER NOT NULL DEFAULT 0,
    boosted INTEGER NOT NULL DEFAULT 0,
    outcome_r REAL,
    created_at_utc INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pred_shadow_sym ON predictive_shadow_logs(symbol, bar_ts_ms DESC);
