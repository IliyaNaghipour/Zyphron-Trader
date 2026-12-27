-- Migration 009: Per-user isolation for custom watchlists (idempotent).
-- Note: chart_drawings.owner_user_id is added idempotently via PRAGMA table_info in storage/db.py.

CREATE TABLE IF NOT EXISTS user_watchlist_symbols (
    user_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    added_at_utc INTEGER NOT NULL,
    PRIMARY KEY (user_id, symbol)
);

CREATE INDEX IF NOT EXISTS idx_user_watchlist_user ON user_watchlist_symbols(user_id, added_at_utc ASC);
