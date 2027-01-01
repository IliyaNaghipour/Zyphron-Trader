-- Genesis License Authority registry & node heartbeat telemetry (ZyphronTrade 3.5)

CREATE TABLE IF NOT EXISTS license_grants (
    license_id TEXT PRIMARY KEY,
    licensee TEXT NOT NULL,
    tier TEXT NOT NULL DEFAULT 'STANDARD',
    status TEXT NOT NULL DEFAULT 'ACTIVE',
    allowed_hosts_json TEXT NOT NULL DEFAULT '[]',
    max_nodes INTEGER NOT NULL DEFAULT 1,
    issued_at_utc TEXT NOT NULL,
    expires_at_utc TEXT,
    token_sha256 TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    revoked_at_utc TEXT,
    revoke_reason TEXT
);

CREATE TABLE IF NOT EXISTS license_heartbeats (
    license_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    hostname TEXT NOT NULL DEFAULT '',
    app_domain TEXT NOT NULL DEFAULT '',
    pip_env TEXT NOT NULL DEFAULT '',
    app_version TEXT NOT NULL DEFAULT '',
    client_ip TEXT NOT NULL DEFAULT '',
    first_seen_utc TEXT NOT NULL,
    last_seen_utc TEXT NOT NULL,
    heartbeat_count INTEGER NOT NULL DEFAULT 1,
    last_status TEXT NOT NULL DEFAULT 'AUTHORIZED',
    PRIMARY KEY (license_id, node_id),
    FOREIGN KEY (license_id) REFERENCES license_grants(license_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_license_grants_status ON license_grants(status);
CREATE INDEX IF NOT EXISTS idx_license_heartbeats_last_seen ON license_heartbeats(last_seen_utc);
