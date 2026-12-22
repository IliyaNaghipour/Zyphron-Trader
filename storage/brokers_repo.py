"""SQLite repository for multi-user profiles, encrypted broker connections, and isolated user state."""
from __future__ import annotations

import json
import time
import uuid
from typing import Any, Optional

from storage.crypto_vault import SecretVault, mask_secret
from storage.db import Database


def _now_sec() -> int:
    return int(time.time())


def _now_ms() -> int:
    return int(time.time() * 1000)


def upsert_user(
    db: Database,
    tg_user_id: int,
    username: str = "",
    first_name: str = "",
    role: str = "user",
    is_approved: bool = True,
) -> dict[str, Any]:
    now = _now_sec()
    approved_int = 1 if is_approved else 0
    with db.write() as c:
        existing = c.execute(
            "SELECT username, first_name, role, is_approved FROM users WHERE tg_user_id = ?",
            (tg_user_id,),
        ).fetchone()
        if existing is None:
            c.execute(
                "INSERT INTO users(tg_user_id, username, first_name, role, is_approved, active_connection_id, created_at_utc, last_seen_utc) "
                "VALUES(?,?,?,?,?,NULL,?,?)",
                (tg_user_id, username, first_name, role, approved_int, now, now),
            )
        else:
            ex_username, ex_first_name, ex_role, ex_approved = existing
            final_role = "admin" if role == "admin" else str(ex_role)
            final_approved = 1 if role == "admin" else int(ex_approved)
            c.execute(
                "UPDATE users SET username = ?, first_name = ?, role = ?, is_approved = ?, last_seen_utc = ? WHERE tg_user_id = ?",
                (username or ex_username, first_name or ex_first_name, final_role, final_approved, now, tg_user_id),
            )
    return get_user(db, tg_user_id) or {}


def get_user(db: Database, tg_user_id: int) -> Optional[dict[str, Any]]:
    with db.read() as c:
        row = c.execute("SELECT * FROM users WHERE tg_user_id = ?", (tg_user_id,)).fetchone()
    return dict(row) if row else None


def list_users(db: Database) -> list[dict[str, Any]]:
    with db.read() as c:
        rows = c.execute("SELECT * FROM users ORDER BY last_seen_utc DESC").fetchall()
    return [dict(r) for r in rows]


def _serialize_connection(row: Any, vault: SecretVault | None = None) -> dict[str, Any]:
    d = dict(row)
    creds_masked: dict[str, str] = {}
    has_tokens = bool(d.get("encrypted_tokens_json"))
    oauth_expires_at: Optional[int] = None
    oauth_days_remaining: Optional[float] = None

    if vault is not None:
        try:
            creds = vault.decrypt_json(d["encrypted_creds_json"])
            if creds.get("client_id"):
                creds_masked["client_id"] = mask_secret(str(creds["client_id"]), 6)
            if creds.get("client_secret"):
                creds_masked["client_secret"] = mask_secret(str(creds["client_secret"]), 4)
            if creds.get("api_key"):
                creds_masked["api_key"] = mask_secret(str(creds["api_key"]), 4)
            if creds.get("api_secret"):
                creds_masked["api_secret"] = mask_secret(str(creds["api_secret"]), 4)
        except Exception:
            creds_masked = {"error": "decrypt_failed"}

        if has_tokens and d.get("encrypted_tokens_json"):
            try:
                tok = vault.decrypt_json(str(d["encrypted_tokens_json"]))
                exp = int(tok.get("expires_at_utc", 0) or 0)
                if exp > 0:
                    oauth_expires_at = exp
                    oauth_days_remaining = round((exp - time.time()) / 86_400.0, 2)
            except Exception:
                pass

    return {
        "id": d["id"],
        "user_id": int(d["user_id"]),
        "broker_type": d["broker_type"],
        "env": d["env"],
        "label": d["label"],
        "account_mode": d["account_mode"],
        "market_type": d["market_type"],
        "account_id": d["account_id"] or "",
        "broker_title": d["broker_title"] or "",
        "masked_creds": creds_masked,
        "has_tokens": has_tokens,
        "oauth_expires_at_utc": oauth_expires_at,
        "oauth_days_remaining": oauth_days_remaining,
        "status": d["status"],
        "last_error": d["last_error"],
        "is_active": bool(d["is_active"]),
        "created_at_utc": int(d["created_at_utc"]),
        "updated_at_utc": int(d["updated_at_utc"]),
    }


def create_connection(
    db: Database,
    vault: SecretVault,
    *,
    user_id: int,
    broker_type: str,
    env: str,
    label: str,
    account_mode: str,
    market_type: str,
    creds: dict[str, Any],
    account_id: str = "",
    broker_title: str = "",
    status: str = "PENDING_AUTH",
    conn_id: str | None = None,
) -> dict[str, Any]:
    cid = conn_id or f"brk_{uuid.uuid4().hex[:16]}"
    now = _now_sec()
    enc_creds = vault.encrypt_json(creds)
    with db.write() as c:
        c.execute(
            "INSERT INTO broker_connections("
            "id, user_id, broker_type, env, label, account_mode, market_type, account_id, broker_title, "
            "encrypted_creds_json, encrypted_tokens_json, status, last_error, is_active, created_at_utc, updated_at_utc"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,NULL,?,NULL,0,?,?)",
            (
                cid,
                user_id,
                broker_type,
                env,
                label,
                account_mode,
                market_type,
                account_id,
                broker_title,
                enc_creds,
                status,
                now,
                now,
            ),
        )
    return get_connection_for_user(db, vault, cid, user_id) or {}


def update_connection(
    db: Database,
    vault: SecretVault,
    conn_id: str,
    user_id: int,
    *,
    label: str | None = None,
    env: str | None = None,
    account_mode: str | None = None,
    market_type: str | None = None,
    account_id: str | None = None,
    broker_title: str | None = None,
    creds: dict[str, Any] | None = None,
    status: str | None = None,
    last_error: str | None = "__KEEP__",
) -> Optional[dict[str, Any]]:
    now = _now_sec()
    with db.write() as c:
        row = c.execute("SELECT 1 FROM broker_connections WHERE id = ? AND user_id = ?", (conn_id, user_id)).fetchone()
        if row is None:
            return None
        updates: dict[str, Any] = {"updated_at_utc": now}
        if label is not None:
            updates["label"] = label
        if env is not None:
            updates["env"] = env
        if account_mode is not None:
            updates["account_mode"] = account_mode
        if market_type is not None:
            updates["market_type"] = market_type
        if account_id is not None:
            updates["account_id"] = account_id
        if broker_title is not None:
            updates["broker_title"] = broker_title
        if creds is not None:
            updates["encrypted_creds_json"] = vault.encrypt_json(creds)
        if status is not None:
            updates["status"] = status
        if last_error != "__KEEP__":
            updates["last_error"] = last_error

        assigns = ", ".join(f"{k} = ?" for k in updates)
        c.execute(
            f"UPDATE broker_connections SET {assigns} WHERE id = ? AND user_id = ?",
            (*updates.values(), conn_id, user_id),
        )
    return get_connection_for_user(db, vault, conn_id, user_id)


def save_ctrader_tokens(
    db: Database,
    vault: SecretVault,
    conn_id: str,
    user_id: int,
    access_token: str,
    refresh_token: str,
    expires_at_utc: int,
) -> bool:
    now = _now_sec()
    enc_tok = vault.encrypt_json({
        "access_token": access_token,
        "refresh_token": refresh_token,
        "expires_at_utc": int(expires_at_utc),
        "updated_at_utc": now,
    })
    with db.write() as c:
        cur = c.execute(
            "UPDATE broker_connections SET encrypted_tokens_json = ?, status = CASE WHEN status = 'PENDING_AUTH' THEN 'AUTHORIZED' ELSE status END, "
            "last_error = NULL, updated_at_utc = ? WHERE id = ? AND user_id = ?",
            (enc_tok, now, conn_id, user_id),
        )
        return cur.rowcount == 1


def load_connection_secrets(
    db: Database,
    vault: SecretVault,
    conn_id: str,
    user_id: int | None = None,
) -> Optional[dict[str, Any]]:
    with db.read() as c:
        if user_id is not None:
            row = c.execute("SELECT * FROM broker_connections WHERE id = ? AND user_id = ?", (conn_id, user_id)).fetchone()
        else:
            row = c.execute("SELECT * FROM broker_connections WHERE id = ?", (conn_id,)).fetchone()
    if row is None:
        return None
    d = dict(row)
    creds = vault.decrypt_json(d["encrypted_creds_json"])
    tokens = vault.decrypt_json(d["encrypted_tokens_json"]) if d.get("encrypted_tokens_json") else None
    return {
        "id": d["id"],
        "user_id": int(d["user_id"]),
        "broker_type": d["broker_type"],
        "env": d["env"],
        "label": d["label"],
        "account_mode": d["account_mode"],
        "market_type": d["market_type"],
        "account_id": d["account_id"] or "",
        "broker_title": d["broker_title"] or "",
        "status": d["status"],
        "is_active": bool(d["is_active"]),
        "creds": creds,
        "tokens": tokens,
    }


def get_connection_for_user(
    db: Database,
    vault: SecretVault,
    conn_id: str,
    user_id: int,
) -> Optional[dict[str, Any]]:
    with db.read() as c:
        row = c.execute("SELECT * FROM broker_connections WHERE id = ? AND user_id = ?", (conn_id, user_id)).fetchone()
    return _serialize_connection(row, vault) if row else None


def list_connections_for_user(db: Database, vault: SecretVault, user_id: int) -> list[dict[str, Any]]:
    with db.read() as c:
        rows = c.execute(
            "SELECT * FROM broker_connections WHERE user_id = ? ORDER BY is_active DESC, updated_at_utc DESC",
            (user_id,),
        ).fetchall()
    return [_serialize_connection(r, vault) for r in rows]


def set_active_connection(db: Database, user_id: int, conn_id: str | None) -> None:
    now = _now_sec()
    with db.write() as c:
        c.execute(
            "UPDATE broker_connections SET is_active = 0, status = CASE WHEN status = 'CONNECTED' THEN 'DISCONNECTED' ELSE status END, updated_at_utc = ? WHERE user_id = ?",
            (now, user_id),
        )
        if conn_id is not None:
            c.execute(
                "UPDATE broker_connections SET is_active = 1, updated_at_utc = ? WHERE id = ? AND user_id = ?",
                (now, conn_id, user_id),
            )
        c.execute("UPDATE users SET active_connection_id = ? WHERE tg_user_id = ?", (conn_id, user_id))


def list_active_connections(db: Database) -> list[dict[str, Any]]:
    with db.read() as c:
        rows = c.execute("SELECT id, user_id, broker_type, env FROM broker_connections WHERE is_active = 1").fetchall()
    return [dict(r) for r in rows]


def delete_connection(db: Database, conn_id: str, user_id: int) -> bool:
    with db.write() as c:
        row = c.execute("SELECT is_active FROM broker_connections WHERE id = ? AND user_id = ?", (conn_id, user_id)).fetchone()
        if row is None:
            return False
        if int(row[0]) == 1:
            c.execute("UPDATE users SET active_connection_id = NULL WHERE tg_user_id = ?", (user_id,))
        cur = c.execute("DELETE FROM broker_connections WHERE id = ? AND user_id = ?", (conn_id, user_id))
        return cur.rowcount == 1


def get_user_state(db: Database, user_id: int, key: str, default: Any = None) -> Any:
    with db.read() as c:
        row = c.execute("SELECT value_json FROM user_runtime_state WHERE user_id = ? AND key = ?", (user_id, key)).fetchone()
    return json.loads(row["value_json"]) if row else default


def set_user_state(db: Database, user_id: int, key: str, value: Any) -> None:
    with db.write() as c:
        c.execute(
            "INSERT INTO user_runtime_state(user_id, key, value_json, updated_ts_ms) VALUES(?,?,?,?) "
            "ON CONFLICT(user_id, key) DO UPDATE SET value_json=excluded.value_json, updated_ts_ms=excluded.updated_ts_ms",
            (user_id, key, json.dumps(value), _now_ms()),
        )


def insert_user_execution(db: Database, user_id: int, connection_id: str, rec: dict[str, Any]) -> bool:
    with db.write() as c:
        cur = c.execute(
            "INSERT OR IGNORE INTO user_executions("
            "user_id, connection_id, broker_deal_id, symbol, trade_side, exec_type, exec_price, volume, is_closing, gross_profit, commission, net_profit, exec_ts_ms"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                user_id,
                connection_id,
                str(rec["broker_deal_id"]),
                str(rec.get("symbol") or "XAUUSD"),
                str(rec.get("trade_side") or "BUY"),
                str(rec.get("exec_type") or "BROKER"),
                float(rec.get("exec_price") or 0.0),
                float(rec.get("volume") or 0.0),
                1 if rec.get("is_closing") else 0,
                float(rec.get("gross_profit") or 0.0),
                float(rec.get("commission") or 0.0),
                float(rec.get("net_profit") or 0.0),
                int(rec.get("exec_ts_ms") or _now_ms()),
            ),
        )
        return cur.rowcount == 1


def list_user_executions(
    db: Database,
    user_id: int,
    limit: int = 100,
    offset: int = 0,
    closing_only: bool = False,
) -> list[dict[str, Any]]:
    extra = " AND is_closing = 1" if closing_only else ""
    with db.read() as c:
        rows = c.execute(
            f"SELECT * FROM user_executions WHERE user_id = ?{extra} ORDER BY exec_ts_ms DESC LIMIT ? OFFSET ?",
            (user_id, int(limit), int(max(0, offset))),
        ).fetchall()
    return [dict(r) for r in rows]


def count_user_executions(db: Database, user_id: int, closing_only: bool = False) -> int:
    extra = " AND is_closing = 1" if closing_only else ""
    with db.read() as c:
        row = c.execute(
            f"SELECT COUNT(*) AS cnt FROM user_executions WHERE user_id = ?{extra}",
            (user_id,),
        ).fetchone()
    return int(row["cnt"] if row else 0)


def insert_user_equity_snapshot(
    db: Database,
    user_id: int,
    connection_id: str,
    balance: float,
    equity: float,
    open_pnl: float,
    open_positions: int,
) -> None:
    ts = _now_sec()
    with db.write() as c:
        c.execute(
            "INSERT OR REPLACE INTO user_equity_snapshots(user_id, connection_id, ts_utc, balance, equity, open_pnl, open_positions) "
            "VALUES(?,?,?,?,?,?,?)",
            (user_id, connection_id, ts, balance, equity, open_pnl, open_positions),
        )


def list_user_equity_snapshots(db: Database, user_id: int, limit: int = 200) -> list[dict[str, Any]]:
    with db.read() as c:
        rows = c.execute(
            "SELECT ts_utc, balance, equity, open_pnl, open_positions FROM user_equity_snapshots WHERE user_id = ? ORDER BY ts_utc DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    return [dict(r) for r in reversed(rows)]
