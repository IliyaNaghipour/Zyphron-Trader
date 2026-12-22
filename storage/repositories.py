"""Minimal atomic CRUD on top of Database."""
from __future__ import annotations

import json
import sqlite3
import time
from typing import Any, Optional

from storage.db import Database


def _now_ms() -> int:
    return int(time.time() * 1000)


def set_state(db: Database, key: str, value: Any) -> None:
    with db.write() as c:
        c.execute(
            "INSERT INTO runtime_state(key,value_json,updated_ts_ms) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_ts_ms=excluded.updated_ts_ms",
            (key, json.dumps(value), _now_ms()),
        )


def get_state(db: Database, key: str, default: Any = None) -> Any:
    with db.read() as c:
        row = c.execute("SELECT value_json FROM runtime_state WHERE key=?", (key,)).fetchone()
    return json.loads(row["value_json"]) if row else default


def insert_position(db: Database, rec: dict[str, Any]) -> None:
    cols = ",".join(rec.keys())
    qs = ",".join("?" for _ in rec)
    with db.write() as c:
        c.execute(f"INSERT INTO positions({cols}) VALUES({qs})", tuple(rec.values()))


def get_position(db: Database, position_group_id: str) -> Optional[dict[str, Any]]:
    with db.read() as c:
        row = c.execute("SELECT * FROM positions WHERE position_group_id=?", (position_group_id,)).fetchone()
    return dict(row) if row else None


def insert_execution(db: Database, rec: dict[str, Any]) -> bool:
    """Idempotent on broker_deal_id. Returns True if a new row was inserted."""
    with db.write() as c:
        if rec.get("position_group_id"):
            parent = c.execute(
                "SELECT 1 FROM positions WHERE position_group_id = ?",
                (rec["position_group_id"],),
            ).fetchone()
            if parent is None:
                rec = dict(rec)
                rec["position_group_id"] = None
        cols = ",".join(rec.keys())
        qs = ",".join("?" for _ in rec)
        try:
            cur = c.execute(f"INSERT OR IGNORE INTO executions({cols}) VALUES({qs})", tuple(rec.values()))
            return cur.rowcount == 1
        except sqlite3.IntegrityError:
            if rec.get("position_group_id") is None:
                raise
            safe_rec = dict(rec)
            safe_rec["position_group_id"] = None
            cur = c.execute(f"INSERT OR IGNORE INTO executions({cols}) VALUES({qs})", tuple(safe_rec.values()))
            return cur.rowcount == 1


def upsert_oauth_tokens(db: Database, env: str, access: str, refresh: str, expires_at_utc: int) -> None:
    """Both tokens are replaced in one transaction (old pair is invalid after refresh)."""
    with db.write() as c:
        c.execute(
            "INSERT INTO oauth_tokens(env,access_token,refresh_token,expires_at_utc,updated_at_utc) "
            "VALUES(?,?,?,?,?) ON CONFLICT(env) DO UPDATE SET access_token=excluded.access_token, "
            "refresh_token=excluded.refresh_token, expires_at_utc=excluded.expires_at_utc, "
            "updated_at_utc=excluded.updated_at_utc",
            (env, access, refresh, expires_at_utc, int(time.time())),
        )


def get_oauth_tokens(db: Database, env: str) -> Optional[dict[str, Any]]:
    with db.read() as c:
        row = c.execute("SELECT * FROM oauth_tokens WHERE env=?", (env,)).fetchone()
    return dict(row) if row else None


def upsert_position_leg(db: Database, rec: dict[str, Any]) -> None:
    cols = ",".join(rec.keys())
    qs = ",".join("?" for _ in rec)
    updates = ",".join(f"{k}=excluded.{k}" for k in rec if k != "client_order_id")
    with db.write() as c:
        c.execute(
            f"INSERT INTO position_legs({cols}) VALUES({qs}) "
            f"ON CONFLICT(client_order_id) DO UPDATE SET {updates}",
            tuple(rec.values()),
        )


def get_open_positions_db(db: Database) -> list[dict[str, Any]]:
    with db.read() as c:
        rows = c.execute("SELECT * FROM positions WHERE fsm_state != 'POSITION_CLOSED'").fetchall()
    return [dict(r) for r in rows]


def update_position_fields(db: Database, position_group_id: str, fields: dict[str, Any]) -> None:
    if not fields:
        return
    assignments = ",".join(f"{k}=?" for k in fields)
    params = (*tuple(fields.values()), position_group_id)
    with db.write() as c:
        c.execute(f"UPDATE positions SET {assignments} WHERE position_group_id=?", params)


def get_recent_executions(
    db: Database,
    limit: int = 100,
    offset: int = 0,
    closing_only: bool = False,
) -> list[dict[str, Any]]:
    where = "WHERE is_closing = 1" if closing_only else ""
    with db.read() as c:
        rows = c.execute(
            f"SELECT * FROM executions {where} ORDER BY exec_ts_ms DESC LIMIT ? OFFSET ?",
            (int(limit), int(max(0, offset))),
        ).fetchall()
    return [dict(r) for r in rows]


def count_executions(db: Database, closing_only: bool = False) -> int:
    where = "WHERE is_closing = 1" if closing_only else ""
    with db.read() as c:
        row = c.execute(f"SELECT COUNT(*) AS cnt FROM executions {where}").fetchone()
    return int(row["cnt"] if row else 0)
