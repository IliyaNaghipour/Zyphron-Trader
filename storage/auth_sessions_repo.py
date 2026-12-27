"""SQLite repository for Telegram-linked OTP challenges and rotating 30-day user sessions.

All mutations go through Database.write() (single-writer lock). Only HMAC-SHA256 digests of
codes, poll secrets, and refresh tokens are persisted — never plaintext secrets.
"""
from __future__ import annotations

import hmac
import time
import uuid
from typing import Any, Optional

from storage.db import Database


def _now_sec(now: int | None = None) -> int:
    return int(time.time()) if now is None else int(now)


def create_otp_challenge(
    db: Database,
    challenge_id: str,
    poll_secret_hash: str,
    ttl_sec: int = 300,
    device_label: str = "",
    now: int | None = None,
) -> dict[str, Any]:
    ts = _now_sec(now)
    exp = ts + int(ttl_sec)
    label = (device_label or "")[:80]
    with db.write() as c:
        c.execute(
            "INSERT INTO auth_otp_codes("
            "challenge_id, poll_secret_hash, code_hash, tg_user_id, device_label, "
            "attempts, expires_at_utc, consumed_at_utc, created_at_utc"
            ") VALUES(?,?,NULL,NULL,?,0,?,NULL,?)",
            (challenge_id, poll_secret_hash, label, exp, ts),
        )
    return {"challenge_id": challenge_id, "expires_at_utc": exp}


def bind_otp_code(
    db: Database,
    challenge_id: str,
    tg_user_id: int,
    code_hash: str,
    now: int | None = None,
) -> tuple[bool, str]:
    """Attach a Telegram user id and hashed 6-digit OTP to an active, unconsumed challenge."""
    ts = _now_sec(now)
    with db.write() as c:
        row = c.execute(
            "SELECT expires_at_utc, consumed_at_utc FROM auth_otp_codes WHERE challenge_id = ?",
            (challenge_id,),
        ).fetchone()
        if row is None:
            return False, "NOT_FOUND"
        expires_at, consumed_at = row
        if consumed_at is not None:
            return False, "CONSUMED"
        if int(expires_at) <= ts:
            return False, "EXPIRED"
        c.execute(
            "UPDATE auth_otp_codes SET tg_user_id = ?, code_hash = ?, attempts = 0 "
            "WHERE challenge_id = ? AND consumed_at_utc IS NULL",
            (int(tg_user_id), code_hash, challenge_id),
        )
    return True, "OK"


def verify_and_consume_otp(
    db: Database,
    challenge_id: str,
    poll_secret_hash: str,
    code_hash: str,
    max_attempts: int = 5,
    now: int | None = None,
) -> tuple[Optional[int], str]:
    """Atomically validate poll_secret + OTP code, enforcing TTL, attempt cap, and single-use."""
    ts = _now_sec(now)
    with db.write() as c:
        row = c.execute(
            "SELECT poll_secret_hash, code_hash, tg_user_id, attempts, expires_at_utc, consumed_at_utc "
            "FROM auth_otp_codes WHERE challenge_id = ?",
            (challenge_id,),
        ).fetchone()
        if row is None:
            return None, "NOT_FOUND"
        stored_poll_hash, stored_code_hash, tg_uid, attempts, expires_at, consumed_at = row
        if consumed_at is not None:
            return None, "CONSUMED"
        if int(expires_at) <= ts:
            return None, "EXPIRED"
        if not hmac.compare_digest(str(stored_poll_hash), str(poll_secret_hash)):
            return None, "INVALID_SECRET"
        if int(attempts) >= int(max_attempts):
            return None, "TOO_MANY_ATTEMPTS"
        if not stored_code_hash or tg_uid is None:
            return None, "PENDING_BOT"
        if not hmac.compare_digest(str(stored_code_hash), str(code_hash)):
            next_attempts = int(attempts) + 1
            if next_attempts >= int(max_attempts):
                c.execute(
                    "UPDATE auth_otp_codes SET attempts = ?, consumed_at_utc = ? WHERE challenge_id = ?",
                    (next_attempts, ts, challenge_id),
                )
            else:
                c.execute(
                    "UPDATE auth_otp_codes SET attempts = ? WHERE challenge_id = ?",
                    (next_attempts, challenge_id),
                )
            return None, "INVALID_CODE"
        c.execute(
            "UPDATE auth_otp_codes SET consumed_at_utc = ? WHERE challenge_id = ?",
            (ts, challenge_id),
        )
        return int(tg_uid), "OK"


def create_session(
    db: Database,
    user_id: int,
    refresh_hash: str,
    ttl_sec: int = 2_592_000,
    device_label: str = "",
    client_type: str = "android",
    family_id: str | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    ts = _now_sec(now)
    sid = uuid.uuid4().hex
    fam = family_id or uuid.uuid4().hex
    exp = ts + int(ttl_sec)
    ctype = client_type if client_type in ("android", "web", "tma") else "android"
    label = (device_label or "")[:80]
    with db.write() as c:
        c.execute(
            "INSERT INTO user_sessions("
            "id, family_id, user_id, refresh_hash, device_label, client_type, "
            "expires_at_utc, last_used_utc, revoked_at_utc, replaced_by_id, created_at_utc"
            ") VALUES(?,?,?,?,?,?,?,?,NULL,NULL,?)",
            (sid, fam, int(user_id), refresh_hash, label, ctype, exp, ts, ts),
        )
    return {
        "id": sid,
        "family_id": fam,
        "user_id": int(user_id),
        "expires_at_utc": exp,
        "client_type": ctype,
        "device_label": label,
    }


def rotate_session(
    db: Database,
    old_refresh_hash: str,
    new_refresh_hash: str,
    ttl_sec: int = 2_592_000,
    now: int | None = None,
) -> tuple[Optional[dict[str, Any]], str]:
    """Rotate an opaque refresh token atomically with token-family reuse detection."""
    ts = _now_sec(now)
    with db.write() as c:
        row = c.execute(
            "SELECT id, family_id, user_id, device_label, client_type, expires_at_utc, revoked_at_utc, replaced_by_id "
            "FROM user_sessions WHERE refresh_hash = ?",
            (old_refresh_hash,),
        ).fetchone()
        if row is None:
            return None, "NOT_FOUND"
        sid, fam, uid, label, ctype, expires_at, revoked_at, replaced_by = row
        # Reuse detection: an already-rotated token was replayed -> revoke entire family.
        if replaced_by is not None or revoked_at is not None:
            c.execute(
                "UPDATE user_sessions SET revoked_at_utc = COALESCE(revoked_at_utc, ?) WHERE family_id = ?",
                (ts, fam),
            )
            return None, "TOKEN_REUSED"
        if int(expires_at) <= ts:
            c.execute(
                "UPDATE user_sessions SET revoked_at_utc = ? WHERE id = ?",
                (ts, sid),
            )
            return None, "EXPIRED"
        new_sid = uuid.uuid4().hex
        new_exp = ts + int(ttl_sec)
        c.execute(
            "UPDATE user_sessions SET replaced_by_id = ?, revoked_at_utc = ?, last_used_utc = ? WHERE id = ?",
            (new_sid, ts, ts, sid),
        )
        c.execute(
            "INSERT INTO user_sessions("
            "id, family_id, user_id, refresh_hash, device_label, client_type, "
            "expires_at_utc, last_used_utc, revoked_at_utc, replaced_by_id, created_at_utc"
            ") VALUES(?,?,?,?,?,?,?,?,NULL,NULL,?)",
            (new_sid, fam, int(uid), new_refresh_hash, label, ctype, new_exp, ts, ts),
        )
        return (
            {
                "id": new_sid,
                "family_id": fam,
                "user_id": int(uid),
                "device_label": str(label),
                "client_type": str(ctype),
                "expires_at_utc": new_exp,
            },
            "OK",
        )


def revoke_session_by_hash(db: Database, refresh_hash: str, now: int | None = None) -> bool:
    ts = _now_sec(now)
    with db.write() as c:
        row = c.execute(
            "SELECT family_id FROM user_sessions WHERE refresh_hash = ?",
            (refresh_hash,),
        ).fetchone()
        if row is None:
            return False
        fam = row[0]
        cur = c.execute(
            "UPDATE user_sessions SET revoked_at_utc = COALESCE(revoked_at_utc, ?) WHERE family_id = ?",
            (ts, fam),
        )
        return int(cur.rowcount or 0) > 0


def revoke_all_user_sessions(db: Database, user_id: int, now: int | None = None) -> int:
    ts = _now_sec(now)
    with db.write() as c:
        cur = c.execute(
            "UPDATE user_sessions SET revoked_at_utc = COALESCE(revoked_at_utc, ?) WHERE user_id = ? AND revoked_at_utc IS NULL",
            (ts, int(user_id)),
        )
        return int(cur.rowcount or 0)


def list_active_user_sessions(db: Database, user_id: int, now: int | None = None) -> list[dict[str, Any]]:
    ts = _now_sec(now)
    with db.read() as c:
        rows = c.execute(
            "SELECT id, family_id, device_label, client_type, last_used_utc, expires_at_utc, created_at_utc "
            "FROM user_sessions "
            "WHERE user_id = ? AND revoked_at_utc IS NULL AND expires_at_utc > ? "
            "ORDER BY last_used_utc DESC, created_at_utc DESC",
            (int(user_id), ts),
        ).fetchall()
    return [dict(r) for r in rows]


def revoke_user_session_by_id(db: Database, user_id: int, session_id: str, now: int | None = None) -> bool:
    ts = _now_sec(now)
    with db.write() as c:
        row = c.execute(
            "SELECT family_id FROM user_sessions WHERE id = ? AND user_id = ?",
            (session_id, int(user_id)),
        ).fetchone()
        if row is None:
            return False
        fam = row[0]
        cur = c.execute(
            "UPDATE user_sessions SET revoked_at_utc = COALESCE(revoked_at_utc, ?) "
            "WHERE family_id = ? AND user_id = ? AND revoked_at_utc IS NULL",
            (ts, fam, int(user_id)),
        )
        return int(cur.rowcount or 0) > 0


def cleanup_expired_auth_rows(db: Database, now: int | None = None) -> dict[str, int]:
    ts = _now_sec(now)
    otp_cutoff = ts - 3600
    sess_cutoff = ts - 86_400 * 7
    with db.write() as c:
        cur_otp = c.execute(
            "DELETE FROM auth_otp_codes WHERE expires_at_utc < ? OR (consumed_at_utc IS NOT NULL AND consumed_at_utc < ?)",
            (otp_cutoff, otp_cutoff),
        )
        cur_sess = c.execute(
            "DELETE FROM user_sessions WHERE expires_at_utc < ? OR (revoked_at_utc IS NOT NULL AND revoked_at_utc < ?)",
            (sess_cutoff, sess_cutoff),
        )
    return {
        "otp_deleted": int(cur_otp.rowcount or 0),
        "sessions_deleted": int(cur_sess.rowcount or 0),
    }
