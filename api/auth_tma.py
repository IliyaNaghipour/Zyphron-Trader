"""Telegram Mini App HMAC-SHA256 initData verification (Bot API 8.0+) and JWT session tokens."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

import jwt


def verify_telegram_init_data(
    init_data: str,
    bot_token: str,
    admin_id: int,
    max_age_sec: int = 300,
) -> dict:
    """Validate Telegram WebApp initData.

    Bot API 8.0+ critical rule: pop ONLY 'hash' so 'signature' remains in data_check_string.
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
    if int(user.get("id", 0)) != admin_id:
        raise PermissionError("Unauthorized Telegram user")
    return user


def create_session_jwt(user_id: int, secret: str, ttl_sec: int = 900) -> str:
    now = int(time.time())
    payload = {"sub": str(user_id), "iat": now, "exp": now + ttl_sec}
    return str(jwt.encode(payload, secret, algorithm="HS256"))


def verify_session_jwt(token: str, secret: str, admin_id: int) -> dict:
    payload = jwt.decode(token, secret, algorithms=["HS256"])
    if int(payload.get("sub", 0)) != admin_id:
        raise PermissionError("Unauthorized JWT subject")
    return dict(payload)
