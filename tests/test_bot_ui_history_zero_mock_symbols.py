"""Tests for Telegram bot persistent UI/commands, >30 paginated history, zero-mock cleanup, and dynamic symbols."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from api.auth_tma import create_session_jwt
from api.routes_v2 import _DEFAULT_CATALOG
from api.server import create_app
from bot.handlers import build_main_reply_keyboard, configure_bot_ui, get_bot_commands
from config.settings import Settings
from core.risk_calculator import classify_symbol_category, get_symbol_meta
from storage import repositories as repo


def _make_cfg(tmp_path: Path) -> Settings:
    return Settings(
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "demo_ui.db"),
        TELEGRAM_ADMIN_ID="999000111",
        TELEGRAM_BOT_TOKEN="",
        TELEGRAM_WEBHOOK_SECRET="sec-test-32bytes-minimum-key-123456",
        CTRADER_CLIENT_ID="",
        CTRADER_CLIENT_SECRET="",
    )


def test_bot_menu_button_persistent_keyboard_and_commands() -> None:
    calls: dict[str, Any] = {}

    class _FakeBot:
        async def set_chat_menu_button(self, menu_button: Any) -> None:
            calls["menu_button"] = menu_button

        async def set_my_commands(self, commands: list[Any]) -> None:
            calls["commands"] = commands

        async def set_my_short_description(self, short_description: str) -> None:
            calls["short_desc"] = short_description

        async def set_my_description(self, description: str) -> None:
            calls["desc"] = description

    asyncio.run(configure_bot_ui(_FakeBot(), "https://zafroon.zyphron.ir"))
    assert calls["menu_button"].web_app.url == "https://zafroon.zyphron.ir"
    cmd_names = {c.command for c in calls["commands"]}
    assert {"start", "status", "risk", "stats", "chart", "mtf", "backtest", "brokers", "help"}.issubset(cmd_names)
    assert len(get_bot_commands()) >= 14

    kb = build_main_reply_keyboard("https://zafroon.zyphron.ir")
    assert kb.is_persistent is True
    assert kb.resize_keyboard is True
    assert kb.keyboard[0][0].web_app is not None
    assert kb.keyboard[0][0].web_app.url == "https://zafroon.zyphron.ir"


def test_symbol_metadata_and_categories_for_oil_indices_forex() -> None:
    assert classify_symbol_category("USOIL") == "Energy"
    assert classify_symbol_category("UKOIL") == "Energy"
    assert classify_symbol_category("US30") == "Indices"
    assert classify_symbol_category("NAS100") == "Indices"
    assert classify_symbol_category("SPX500") == "Indices"
    assert classify_symbol_category("GER40") == "Indices"
    assert classify_symbol_category("USDCAD") == "Forex"
    assert classify_symbol_category("XAUUSD") == "Metals"

    assert get_symbol_meta("USOIL").digits == 2
    assert get_symbol_meta("US30").digits == 1
    assert get_symbol_meta("NAS100").pip_size == 1.0
    assert get_symbol_meta("USDCAD").digits == 5


def test_zero_mock_defaults_and_paginated_history_over_30(tmp_path: Path) -> None:
    assert _DEFAULT_CATALOG["PIP_UNIFIED"]["wfe"] == 0.0
    assert _DEFAULT_CATALOG["PIP_UNIFIED"]["oos_trades"] == 0
    assert _DEFAULT_CATALOG["PIP_UNIFIED"]["mc95_dd_pct"] == 0.0

    cfg = _make_cfg(tmp_path)
    app = create_app(settings=cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)
    with TestClient(app) as client:
        tok = create_session_jwt(999000111, app.state.jwt_secret, role="admin")
        hdr = {"Authorization": f"Bearer {tok}"}

        # 1. Empty DB returns zero real trades, NEVER mock/CSV simulation
        st0 = client.get("/api/stats", headers=hdr).json()
        assert st0["source"] == "BROKER_LEDGER_EMPTY"
        assert st0["total_trades"] == 0

        j0 = client.get("/api/journal", headers=hdr).json()
        assert j0["source"] == "BROKER_LEDGER_EMPTY"
        assert j0["total"] == 0
        assert j0["trades"] == []

        # 2. Insert 120 real broker executions -> pagination serves > 30 cleanly
        for i in range(120):
            repo.insert_execution(
                app.state.db,
                {
                    "broker_deal_id": 1000 + i,
                    "position_group_id": None,
                    "broker_position_id": 2000 + i,
                    "client_order_id": f"AT{1000 + i}-S1",
                    "leg_tag": "SINGLE",
                    "trade_side": "BUY" if i % 2 == 0 else "SELL",
                    "exec_type": "TP1" if i % 2 == 0 else "ENTRY",
                    "exec_price": 2650.0 + i * 0.1,
                    "volume_cents": 100,
                    "is_closing": 1 if i % 2 == 0 else 0,
                    "gross_profit": 5.0 if i % 2 == 0 else 0.0,
                    "commission": -0.03,
                    "swap": 0.0,
                    "pnl_conv_fee": 0.0,
                    "net_profit": 4.97 if i % 2 == 0 else -0.03,
                    "exec_ts_ms": 1_700_000_000_000 + i * 60_000,
                    "is_orphan": 0,
                },
            )

        p1 = client.get("/api/journal?limit=50&offset=0&closing_only=false", headers=hdr).json()
        assert p1["total"] == 120
        assert len(p1["trades"]) == 50
        assert p1["has_more"] is True

        p3 = client.get("/api/journal?limit=50&offset=100&closing_only=false", headers=hdr).json()
        assert len(p3["trades"]) == 20
        assert p3["has_more"] is False

        pc = client.get("/api/journal?limit=100&offset=0&closing_only=true", headers=hdr).json()
        assert pc["total"] == 60
        assert len(pc["trades"]) == 60
        assert all(t["is_closing"] is True for t in pc["trades"])

        # 3. Dynamic broker symbol search / add / remove
        class _StubBroker:
            connected = True
            reconciled = True
            available_symbols = {
                "XAUUSD": {"symbol_id": 1, "symbol": "XAUUSD", "description": "Gold vs USD", "enabled": True},
                "USOIL": {"symbol_id": 50, "symbol": "USOIL", "description": "WTI Crude Oil", "enabled": True},
                "US30": {"symbol_id": 60, "symbol": "US30", "description": "Dow Jones 30", "enabled": True},
                "NAS100": {"symbol_id": 70, "symbol": "NAS100", "description": "Nasdaq 100", "enabled": True},
            }
            symbol_specs: dict[str, Any] = {}

            def get_open_positions(self) -> list[Any]:
                return []

            def get_pending_orders(self) -> list[Any]:
                return []

            def get_equity(self) -> float:
                return 500.0

            async def subscribe_symbol_live(self, symbol: str) -> dict[str, Any]:
                return {"ok": True, "symbol": symbol, "bars_loaded": 0}

        app.state.adapter = _StubBroker()
        sr = client.get("/api/v2/symbols/search?q=OIL", headers=hdr).json()
        assert sr["broker_connected"] is True
        assert any(s["symbol"] == "USOIL" and s["category"] == "Energy" for s in sr["symbols"])

        add_r = client.post("/api/v2/watchlist/symbols", headers=hdr, json={"symbol": "USOIL"})
        assert add_r.status_code == 200
        add_d = client.post("/api/v2/watchlist/symbols", headers=hdr, json={"symbol": "US30"})
        assert add_d.status_code == 200

        wl = client.get("/api/v2/watchlist", headers=hdr).json()
        all_wl = {it["symbol"]: it for g in wl["groups"] for it in g["items"]}
        assert "USOIL" in all_wl and all_wl["USOIL"]["is_custom"] is True
        assert "US30" in all_wl and all_wl["US30"]["is_custom"] is True
        # No live quote -> NEVER fake spread==0.0 / bid==ask
        assert all_wl["USOIL"]["has_live_quote"] is False
        assert all_wl["USOIL"]["spread"] is None

        del_r = client.delete("/api/v2/watchlist/symbols/USOIL", headers=hdr)
        assert del_r.status_code == 200
        wl2 = client.get("/api/v2/watchlist", headers=hdr).json()
        all_wl2 = {it["symbol"] for g in wl2["groups"] for it in g["items"]}
        assert "USOIL" not in all_wl2
        assert "US30" in all_wl2
