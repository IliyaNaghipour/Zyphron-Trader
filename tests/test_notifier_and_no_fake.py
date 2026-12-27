"""Tests for TelegramNotifier rate-limiting/deduplication and removal of fake SHADOW API success."""
from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from api.auth_tma import create_session_jwt
from api.server import create_app
from bot.notifier import TelegramNotifier
from config.settings import Settings


def test_notifier_dedupes_error_storm_and_reports_suppressed() -> None:
    bot = AsyncMock()
    notifier = TelegramNotifier(bot=bot, admin_id=12345, dedupe_window_sec=60.0, max_per_minute=20)

    async def _run() -> None:
        # Simulate 50 repeated cTrader order errors in a tight loop
        for i in range(50):
            await notifier.notify_health(f"⚠️ cTrader Order Error [SL_TOO_CLOSE]: bad SL #{i}")
        # Only 1 message should be sent!
        assert bot.send_message.await_count == 1
        assert len(notifier.sent_log) == 1

        # Critical trade fills must NOT be dropped by dedupe or non-critical rate limit
        await notifier.notify_broker_fill("G1", "ORDER_FILLED", 2650.5, 12.3)
        await notifier.notify_broker_fill("G2", "ORDER_FILLED", 2655.0, -4.1)
        assert bot.send_message.await_count == 3

        # Simulate cooldown expiry (ctrader_order_err cooldown is 300s) -> next error includes suppressed count
        notifier._last_sent_by_key["ctrader_order_err:SL_TOO_CLOSE"] -= 360.0
        await notifier.notify_health("⚠️ cTrader Order Error [SL_TOO_CLOSE]: bad SL final")
        assert bot.send_message.await_count == 4
        assert "49 پیام تکراری مشابه سرکوب شد" in notifier.sent_log[-1]

    asyncio.run(_run())


def test_notifier_global_flood_guard_limits_non_critical() -> None:
    bot = AsyncMock()
    notifier = TelegramNotifier(bot=bot, admin_id=12345, dedupe_window_sec=0.0, max_per_minute=3)

    async def _run() -> None:
        for i in range(10):
            await notifier.notify_health(f"distinct error category {chr(65 + i)}")
        assert bot.send_message.await_count == 3

        # Signals remain critical and still go through
        await notifier.notify_signal("PIP_UNIFIED", "XAUUSD", 1, 2650.0, 2645.0)
        assert bot.send_message.await_count == 4

    asyncio.run(_run())


def test_notifier_prop_guard_and_disconnect_dedupe() -> None:
    bot = AsyncMock()
    notifier = TelegramNotifier(bot=bot, admin_id=12345, dedupe_window_sec=300.0, max_per_minute=10)

    async def _run() -> None:
        for _ in range(10):
            await notifier.notify_health("CRITICAL PROP GUARD BREACH: Daily loss limit reached")
            await notifier.notify_health("cTrader disconnected: ConnectionLost")
        assert bot.send_message.await_count == 2

    asyncio.run(_run())


def test_position_endpoints_return_503_when_no_broker_connected(tmp_path: Path) -> None:
    cfg = Settings(
        PIP_ENV="SHADOW",
        DB_PATH=str(tmp_path / "no_fake.db"),
        TELEGRAM_ADMIN_ID="999",
        TELEGRAM_WEBHOOK_SECRET="test-secret-key-32-bytes-minimum!",
    )
    app = create_app(settings=cfg, enable_live_feed=False)
    jwt_secret = cfg.TELEGRAM_WEBHOOK_SECRET
    tok = create_session_jwt(999, jwt_secret, ttl_sec=600, role="admin")
    hdr = {"Authorization": f"Bearer {tok}"}

    with TestClient(app) as client:
        # Ensure test is isolated from any real .env broker adapter on server hosts
        app.state.adapter = None
        app.state.session_manager = None
        for method, path, body in [
            ("post", "/api/v2/positions/123/close-half", None),
            ("post", "/api/v2/positions/123/move-be", None),
            ("post", "/api/v2/positions/123/attach-tp-plan", None),
            ("post", "/api/v2/positions/123/close", None),
            ("patch", "/api/v2/positions/123/sltp", {"stop_loss": 2640.0}),
        ]:
            if method == "post":
                r = client.post(path, headers=hdr)
            else:
                r = client.patch(path, headers=hdr, json=body)
            assert r.status_code == 503, f"Expected 503 for {method.upper()} {path}, got {r.status_code}: {r.text}"

        # Catalog returns real registered strategies (PIP_UNIFIED + StrategyRegistry)
        r_strats = client.get("/api/v2/strategies", headers=hdr)
        assert r_strats.status_code == 200
        ids = {s["id"] for s in r_strats.json()["strategies"]}
        assert "PIP_UNIFIED" in ids
        # Verify S5 is no longer in hardcoded _DEFAULT_CATALOG fallback
        from api.routes_v2 import _DEFAULT_CATALOG
        assert "S5" not in _DEFAULT_CATALOG
