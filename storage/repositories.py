"""Minimal atomic CRUD on top of Database."""
from __future__ import annotations

import json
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
    cols = ",".join(rec.keys())
    qs = ",".join("?" for _ in rec)
    with db.write() as c:
        cur = c.execute(f"INSERT OR IGNORE INTO executions({cols}) VALUES({qs})", tuple(rec.values()))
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
