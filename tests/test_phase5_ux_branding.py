"""Phase 5 TDD (RED -> GREEN): Telegram unknown-text/command fallback, Zyphron Trader branding, risk warning & /api/v2/legal."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient

from api.auth_tma import create_session_jwt
from api.server import create_app
from bot.handlers import build_dispatcher
from config.settings import Settings


def test_telegram_fallback_handlers_and_zyphron_branding() -> None:
    dp = build_dispatcher(admin_id=999000111, webapp_url="https://zafroon.zyphron.ir")
    router = dp.sub_routers[0]
    handler_names = {h.callback.__name__: h.callback for h in router.message.handlers}

    # Unknown command and unknown text fallback handlers must exist
    assert "cmd_unknown_fallback" in handler_names
    assert "msg_unknown_text_fallback" in handler_names

    # Invoke both and verify Persian fallback with reply keyboard
    import asyncio

    answers: list[tuple[str, dict[str, Any]]] = []

    class _FakeMsg:
        def __init__(self, text: str) -> None:
            self.text = text
            self.from_user = SimpleNamespace(id=999000111)

        async def answer(self, text: str, **kw: Any) -> None:
            answers.append((text, kw))

    async def _run() -> None:
        await handler_names["cmd_unknown_fallback"](_FakeMsg("/foobar"))
        await handler_names["msg_unknown_text_fallback"](_FakeMsg("سلام"))
        await handler_names["cmd_start"](_FakeMsg("/start"))
        await handler_names["cmd_help"](_FakeMsg("/help"))

    asyncio.run(_run())
    assert "Zyphron Trader" in answers[0][0] and answers[0][1].get("reply_markup") is not None
    assert "Zyphron Trader" in answers[1][0] and answers[1][1].get("reply_markup") is not None
    assert "Zyphron Trader" in answers[2][0] and "ریسک" in answers[2][0]
    assert "Zyphron Trader" in answers[-1][0] and "ریسک" in answers[-1][0]


def test_legal_endpoint_and_default_one_click_off(tmp_path: Path) -> None:
    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "demo_p5.db"),
        TELEGRAM_ADMIN_ID="999000111",
        TELEGRAM_WEBHOOK_SECRET="sec-p5-test-32-bytes-minimum-key!",
        JWT_SECRET="jwt-p5-test-32-bytes-minimum-key!",
        BROKER_MASTER_KEY="brk-p5-test-32-bytes-minimum-key!",
    )
    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)
    tok = create_session_jwt(999000111, cfg.JWT_SECRET, role="admin")
    hdr = {"Authorization": f"Bearer {tok}"}

    with TestClient(app) as client:
        # GET /api/v2/legal returns structured FA + EN Risk Disclosure, Terms, Privacy & FAQ
        r_leg = client.get("/api/v2/legal")
        assert r_leg.status_code == 200
        body = r_leg.json()
        assert body["brand"] == "Zyphron Trader"
        assert "risk_disclosure" in body and "fa" in body["risk_disclosure"] and "en" in body["risk_disclosure"]
        assert "terms" in body and "privacy" in body
        assert isinstance(body.get("faq"), list) and len(body["faq"]) >= 3

        # Default one_click_enabled is strictly False
        r_pref = client.get("/api/v2/preferences", headers=hdr)
        assert r_pref.status_code == 200
        assert r_pref.json()["one_click_enabled"] is False
