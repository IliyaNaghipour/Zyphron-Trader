-- Migration 002: Chart Drawings, Drawing Alerts, UI Preferences, and Shadow Signals
-- Compatible with SQLite 3 (WAL Mode)

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS chart_drawings (
    id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    tool_type TEXT NOT NULL CHECK (
        tool_type IN (
            'trendline', 'hline', 'rectangle',
            'fib_retrace', 'fib_ext', 'text',
            'rr_long', 'rr_short'
        )
    ),
    label TEXT NOT NULL DEFAULT '',
    points_json TEXT NOT NULL,          -- JSON array: [{"time": 1733800000, "price": 3764.2}, ...]
    style_json TEXT NOT NULL,           -- JSON object: {"color":"#2962ff","width":2,"lineStyle":"solid","fillOpacity":0.15,"fontSize":12}
    visible INTEGER NOT NULL DEFAULT 1 CHECK (visible IN (0, 1)),
    locked INTEGER NOT NULL DEFAULT 0 CHECK (locked IN (0, 1)),
    alert_enabled INTEGER NOT NULL DEFAULT 0 CHECK (alert_enabled IN (0, 1)),
    alert_condition TEXT NOT NULL DEFAULT 'cross' CHECK (alert_condition IN ('cross', 'cross_up', 'cross_down')),
    alert_triggered INTEGER NOT NULL DEFAULT 0 CHECK (alert_triggered IN (0, 1)),
    alert_triggered_at_utc TEXT,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chart_drawings_symbol_vis
    ON chart_drawings (symbol, visible);

CREATE INDEX IF NOT EXISTS idx_chart_drawings_active_alerts
    ON chart_drawings (symbol, alert_enabled, alert_triggered)
    WHERE alert_enabled = 1 AND alert_triggered = 0;

CREATE TABLE IF NOT EXISTS drawing_alert_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    drawing_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    tool_type TEXT NOT NULL,
    condition TEXT NOT NULL,
    trigger_price REAL NOT NULL,
    line_price REAL NOT NULL,
    triggered_at_utc TEXT NOT NULL,
    telegram_sent INTEGER NOT NULL DEFAULT 0 CHECK (telegram_sent IN (0, 1)),
    FOREIGN KEY (drawing_id) REFERENCES chart_drawings(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS ui_preferences (
    user_id TEXT PRIMARY KEY,
    favorite_intervals_json TEXT NOT NULL DEFAULT '["1m","5m","15m","1h","4h","1d"]',
    favorite_objects_json TEXT NOT NULL DEFAULT '["trendline","hline","rectangle","fib_retrace","fib_ext","text","rr_long"]',
    chart_type TEXT NOT NULL DEFAULT 'candles' CHECK (
        chart_type IN ('candles', 'hollow_candles', 'bars', 'line', 'area', 'baseline', 'heikin_ashi')
    ),
    layout_config_json TEXT NOT NULL DEFAULT '{"panes":1,"mode":"single","sync":{"symbol":false,"interval":false,"crosshair":true}}',
    one_click_enabled INTEGER NOT NULL DEFAULT 0 CHECK (one_click_enabled IN (0, 1)),
    magnet_enabled INTEGER NOT NULL DEFAULT 1 CHECK (magnet_enabled IN (0, 1)),
    updated_at_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS shadow_signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    regime TEXT NOT NULL,
    direction INTEGER NOT NULL CHECK (direction IN (-1, 1)),
    entry_price REAL NOT NULL,
    sl_price REAL NOT NULL,
    tp1_price REAL NOT NULL,
    tp2_price REAL,
    confidence REAL NOT NULL DEFAULT 50.0,
    reason_code TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'TP1', 'TP2', 'SL', 'EXPIRED', 'CLOSED')),
    realized_r REAL,
    created_at_utc TEXT NOT NULL,
    closed_at_utc TEXT
);

CREATE INDEX IF NOT EXISTS idx_shadow_signals_strat_time
    ON shadow_signals (strategy_id, created_at_utc DESC);
