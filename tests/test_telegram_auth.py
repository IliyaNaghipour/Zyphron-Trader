import hashlib
import hmac
import json
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

import pytest

from core.models import Bar


def _build_signed_init_data(bot_token: str, admin_id: int, auth_date: int) -> str:
    # Include Bot API 8.0+ 'signature' key AND special chars ('&' and '\/')
    payload = {
        "auth_date": str(auth_date),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "signature": "sig_v8_test_value_xyz",
        "user": json.dumps({"id": admin_id, "first_name": "Ali&Dev", "photo_url": "https://t.me\\/i\\/user.jpg"}, separators=(",", ":")),
    }
    dcs = "\n".join(f"{k}={payload[k]}" for k in sorted(payload.keys()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    payload["hash"] = hmac.new(secret_key, dcs.encode(), hashlib.sha256).hexdigest()
    return urlencode(payload)


def test_tma_init_data_and_jwt():
    pytest.importorskip("jwt")
    import jwt

    from api.auth_tma import create_session_jwt, verify_session_jwt, verify_telegram_init_data

    token = "123456:ABC-DEF_test_token"
    admin_id = 99887766
    now = int(time.time())

    valid_qs = _build_signed_init_data(token, admin_id, now)
    user = verify_telegram_init_data(valid_qs, token, admin_id)
    assert user["id"] == admin_id and user["first_name"] == "Ali&Dev"

    # Tampered hash -> ValueError
    with pytest.raises(ValueError):
        verify_telegram_init_data(valid_qs[:-4] + "0000", token, admin_id)

    # Missing hash -> ValueError
    with pytest.raises(ValueError):
        verify_telegram_init_data("auth_date=123&user={}", token, admin_id)

    # Expired auth_date -> ValueError
    old_qs = _build_signed_init_data(token, admin_id, now - 600)
    with pytest.raises(ValueError):
        verify_telegram_init_data(old_qs, token, admin_id, max_age_sec=300)

    # Unauthorized user -> PermissionError
    other_qs = _build_signed_init_data(token, 11111, now)
    with pytest.raises(PermissionError):
        verify_telegram_init_data(other_qs, token, admin_id)

    sec32 = "s" * 32
    jwt_tok = create_session_jwt(admin_id, sec32, ttl_sec=900)
    assert verify_session_jwt(jwt_tok, sec32, admin_id)["sub"] == str(admin_id)
    with pytest.raises(jwt.InvalidTokenError):
        verify_session_jwt(jwt_tok, "w" * 32, admin_id)


def test_two_step_confirm_and_fastapi_endpoints(tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("aiogram")
    from fastapi.testclient import TestClient

    from api.server import create_app
    from bot.handlers import TwoStepConfirmManager
    from config.settings import Settings

    mgr = TwoStepConfirmManager(ttl_sec=30.0)
    tok = mgr.create("FLATTEN_ALL", now=100.0)
    assert mgr.confirm(tok, now=131.0) is None  # expired after 30s

    tok2 = mgr.create("PAUSE_NEW_ENTRIES", now=100.0)
    assert mgr.confirm(tok2, now=110.0) == "PAUSE_NEW_ENTRIES"
    assert mgr.confirm(tok2, now=111.0) is None  # single-use

    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "demo_test.db"),
        TELEGRAM_ADMIN_ID="99887766",
        TELEGRAM_WEBHOOK_SECRET="whsec_123",
    )
    app = create_app(cfg)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/ready").status_code == 200
        r_bad = client.post("/tg/webhook", json={"update_id": 1}, headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"})
        assert r_bad.status_code == 403


def test_chart_snapshot_50_consecutive_renders_no_figure_leak():
    pytest.importorskip("mplfinance")
    import matplotlib.pyplot as plt

    from bot.chart_snapshot import render_chart_snapshot_png

    t0 = int(datetime(2026, 7, 15, 8, 0, tzinfo=timezone.utc).timestamp() * 1000)
    bars = [
        Bar(t0 + i * 900_000, 2400.0 + i * 0.2, 2402.0 + i * 0.2, 2399.0 + i * 0.2, 2401.0 + i * 0.2, 100.0, "15m")
        for i in range(40)
    ]
    for _ in range(50):
        png = render_chart_snapshot_png(bars, title="XAUUSD 15m", zones=[(2405.0, 2402.0, "OB+")])
        assert png.startswith(b"\x89PNG")
        assert plt.get_fignums() == []
