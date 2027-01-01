"""SQLite repository for Genesis License Authority grants and node heartbeats."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any

from storage.db import Database


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def create_grant(
    db: Database,
    *,
    license_id: str,
    licensee: str,
    tier: str,
    allowed_hosts: list[str] | tuple[str, ...],
    max_nodes: int,
    issued_at_utc: str,
    expires_at_utc: str | None,
    token_sha256_hex: str,
    notes: str = "",
) -> dict[str, Any]:
    hosts_json = json.dumps(list(allowed_hosts), ensure_ascii=True)
    with db.write() as conn:
        conn.execute(
            """
            INSERT INTO license_grants (
                license_id, licensee, tier, status, allowed_hosts_json,
                max_nodes, issued_at_utc, expires_at_utc, token_sha256, notes
            ) VALUES (?, ?, ?, 'ACTIVE', ?, ?, ?, ?, ?, ?)
            """,
            (
                license_id,
                licensee,
                tier,
                hosts_json,
                int(max_nodes),
                issued_at_utc,
                expires_at_utc,
                token_sha256_hex,
                notes,
            ),
        )
    return get_grant(db, license_id) or {}


def _row_to_grant(row: Any) -> dict[str, Any]:
    try:
        hosts = json.loads(row["allowed_hosts_json"] or "[]")
    except (TypeError, json.JSONDecodeError):
        hosts = []
    return {
        "license_id": row["license_id"],
        "licensee": row["licensee"],
        "tier": row["tier"],
        "status": row["status"],
        "allowed_hosts": hosts if isinstance(hosts, list) else [],
        "max_nodes": int(row["max_nodes"]),
        "issued_at_utc": row["issued_at_utc"],
        "expires_at_utc": row["expires_at_utc"],
        "token_sha256": row["token_sha256"],
        "notes": row["notes"],
        "revoked_at_utc": row["revoked_at_utc"],
        "revoke_reason": row["revoke_reason"],
    }


def get_grant(db: Database, license_id: str) -> dict[str, Any] | None:
    with db.read() as conn:
        row = conn.execute(
            "SELECT * FROM license_grants WHERE license_id = ?",
            (license_id,),
        ).fetchone()
    return _row_to_grant(row) if row is not None else None


def revoke_grant(db: Database, license_id: str, reason: str = "REVOKED_BY_OPERATOR") -> bool:
    with db.write() as conn:
        cur = conn.execute(
            """
            UPDATE license_grants
               SET status = 'REVOKED',
                   revoked_at_utc = ?,
                   revoke_reason = ?
             WHERE license_id = ?
            """,
            (_now_iso(), reason.strip() or "REVOKED_BY_OPERATOR", license_id),
        )
    return cur.rowcount > 0


def reinstate_grant(db: Database, license_id: str) -> bool:
    with db.write() as conn:
        cur = conn.execute(
            """
            UPDATE license_grants
               SET status = 'ACTIVE',
                   revoked_at_utc = NULL,
                   revoke_reason = NULL
             WHERE license_id = ?
            """,
            (license_id,),
        )
    return cur.rowcount > 0


def count_distinct_nodes(db: Database, license_id: str) -> int:
    with db.read() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM license_heartbeats WHERE license_id = ?",
            (license_id,),
        ).fetchone()
    return int(row["cnt"]) if row is not None else 0


def has_node(db: Database, license_id: str, node_id: str) -> bool:
    with db.read() as conn:
        row = conn.execute(
            "SELECT 1 FROM license_heartbeats WHERE license_id = ? AND node_id = ?",
            (license_id, node_id),
        ).fetchone()
    return row is not None


def record_heartbeat(
    db: Database,
    *,
    license_id: str,
    node_id: str,
    hostname: str = "",
    app_domain: str = "",
    pip_env: str = "",
    app_version: str = "",
    client_ip: str = "",
    last_status: str = "AUTHORIZED",
) -> None:
    now = _now_iso()
    with db.write() as conn:
        conn.execute(
            """
            INSERT INTO license_heartbeats (
                license_id, node_id, hostname, app_domain, pip_env,
                app_version, client_ip, first_seen_utc, last_seen_utc,
                heartbeat_count, last_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
            ON CONFLICT(license_id, node_id) DO UPDATE SET
                hostname = excluded.hostname,
                app_domain = excluded.app_domain,
                pip_env = excluded.pip_env,
                app_version = excluded.app_version,
                client_ip = excluded.client_ip,
                last_seen_utc = excluded.last_seen_utc,
                heartbeat_count = license_heartbeats.heartbeat_count + 1,
                last_status = excluded.last_status
            """,
            (
                license_id,
                node_id[:64],
                hostname[:128],
                app_domain[:192],
                pip_env[:32],
                app_version[:32],
                client_ip[:64],
                now,
                now,
                last_status[:64],
            ),
        )


def list_grants_with_nodes(db: Database) -> list[dict[str, Any]]:
    with db.read() as conn:
        grant_rows = conn.execute(
            "SELECT * FROM license_grants ORDER BY issued_at_utc DESC"
        ).fetchall()
        hb_rows = conn.execute(
            "SELECT * FROM license_heartbeats ORDER BY last_seen_utc DESC"
        ).fetchall()

    by_lic: dict[str, list[dict[str, Any]]] = {}
    for hb in hb_rows:
        by_lic.setdefault(hb["license_id"], []).append(
            {
                "node_id": hb["node_id"],
                "hostname": hb["hostname"],
                "app_domain": hb["app_domain"],
                "pip_env": hb["pip_env"],
                "app_version": hb["app_version"],
                "client_ip": hb["client_ip"],
                "first_seen_utc": hb["first_seen_utc"],
                "last_seen_utc": hb["last_seen_utc"],
                "heartbeat_count": int(hb["heartbeat_count"]),
                "last_status": hb["last_status"],
            }
        )

    out: list[dict[str, Any]] = []
    for gr in grant_rows:
        item = _row_to_grant(gr)
        nodes = by_lic.get(item["license_id"], [])
        item["active_nodes_count"] = len(nodes)
        item["nodes"] = nodes
        out.append(item)
    return out
