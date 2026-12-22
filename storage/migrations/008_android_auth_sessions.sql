-- Migration 008: Android standalone OTP login challenges & rotating 30-day refresh sessions.
-- Purely additive and idempotent for SQLite 3 WAL; zero impact on existing Telegram tables.

CREATE TABLE IF NOT EXISTS auth_otp_codes (
    challenge_id TEXT PRIMARY KEY,
    poll_secret_hash TEXT NOT NULL,
    code_hash TEXT,
    tg_user_id INTEGER,
    device_label TEXT NOT NULL DEFAULT '',
    attempts INTEGER NOT NULL DEFAULT 0,
    expires_at_utc INTEGER NOT NULL,
    consumed_at_utc INTEGER,
    created_at_utc INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_auth_otp_exp ON auth_otp_codes(expires_at_utc);

CREATE TABLE IF NOT EXISTS user_sessions (
    id TEXT PRIMARY KEY,
    family_id TEXT NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(tg_user_id) ON DELETE CASCADE,
    refresh_hash TEXT NOT NULL UNIQUE,
    device_label TEXT NOT NULL DEFAULT '',
    client_type TEXT NOT NULL DEFAULT 'android' CHECK (client_type IN ('android', 'web', 'tma')),
    expires_at_utc INTEGER NOT NULL,
    last_used_utc INTEGER NOT NULL,
    revoked_at_utc INTEGER,
    replaced_by_id TEXT,
    created_at_utc INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_user_sessions_user ON user_sessions(user_id, revoked_at_utc);
CREATE INDEX IF NOT EXISTS idx_user_sessions_family ON user_sessions(family_id);
