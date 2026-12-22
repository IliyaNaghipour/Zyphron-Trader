"""Telegram Mini App HMAC-SHA256 initData verification (Bot API 8.0+) and multi-user JWT session tokens."""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from urllib.parse import parse_qsl

import jwt


def verify_telegram_init_data(
    init_data: str,
    bot_token: str,
    admin_id: int,
    max_age_sec: int = 300,
    allow_public: bool = False,
) -> dict:
    """Validate Telegram WebApp initData.

    Bot API 8.0+ critical rule: pop ONLY 'hash' so 'signature' remains in data_check_string.
    When allow_public=False (default), only admin_id is permitted.
    When allow_public=True, any valid Telegram user is accepted with is_admin flag.
    """
    pairs = parse_qsl(init_data, keep_blank_values=True)
    data = dict(pairs)
    received_hash = data.pop("hash", None)
    if not received_hash:
        raise ValueError("Missing hash")

    auth_date = int(data.get("auth_date", "0"))
    if abs(time.time() - auth_date) > max_age_sec:
        raise ValueError("Expired initData")

    data_check_string = "\n".join(f"{k}={data[k]}" for k in sorted(data.keys()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    calc_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()

    if not hmac.compare_digest(calc_hash, received_hash):
        raise ValueError("Invalid HMAC signature")

    user = json.loads(data.get("user", "{}"))
    uid = int(user.get("id", 0) or 0)
    if uid <= 0:
        raise ValueError("Missing Telegram user id")
    is_admin = bool(admin_id and uid == admin_id)
    if not allow_public and not is_admin:
        raise PermissionError("Unauthorized Telegram user")
    user["is_admin"] = is_admin
    return user


def create_session_jwt(user_id: int, secret: str, ttl_sec: int = 900, role: str = "user") -> str:
    now = int(time.time())
    payload = {"sub": str(user_id), "role": role, "iat": now, "exp": now + ttl_sec}
    return str(jwt.encode(payload, secret, algorithm="HS256"))


def verify_session_jwt(token: str, secret: str, admin_id: int | None = None) -> dict:
    payload = jwt.decode(token, secret, algorithms=["HS256"])
    uid = int(payload.get("sub", 0) or 0)
    if uid <= 0:
        raise PermissionError("Invalid JWT subject")
    if admin_id is not None and uid != admin_id:
        raise PermissionError("Unauthorized JWT subject")
    out = dict(payload)
    out["user_id"] = uid
    out.setdefault("role", "admin" if (admin_id is not None and uid == admin_id) else "user")
    return out


def create_oauth_state_jwt(user_id: int, connection_id: str, secret: str, ttl_sec: int = 600) -> str:
    now = int(time.time())
    payload = {
        "purpose": "ctrader_oauth",
        "sub": str(user_id),
        "conn_id": connection_id,
        "iat": now,
        "exp": now + ttl_sec,
    }
    return str(jwt.encode(payload, secret, algorithm="HS256"))


def verify_oauth_state_jwt(state: str, secret: str) -> tuple[int, str]:
    payload = jwt.decode(state, secret, algorithms=["HS256"])
    if payload.get("purpose") != "ctrader_oauth":
        raise ValueError("Invalid OAuth state purpose")
    uid = int(payload.get("sub", 0) or 0)
    conn_id = str(payload.get("conn_id") or "")
    if uid <= 0 or not conn_id:
        raise ValueError("Invalid OAuth state claims")
    return uid, conn_id


def generate_opaque_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def generate_otp_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def hash_auth_secret(value: str, pepper: str) -> str:
    return hmac.new(pepper.encode("utf-8"), value.encode("utf-8"), hashlib.sha256).hexdigest()
