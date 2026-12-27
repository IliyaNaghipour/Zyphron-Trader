"""Wave 4 tests: USD exposure cap, per-user isolation (watchlists/drawings), and active sessions API."""
from __future__ import annotations

import ast
from pathlib import Path

from fastapi.testclient import TestClient

from api.auth_tma import create_session_jwt
from api.server import create_app
from config.settings import Settings
from core.models import Signal
from core.portfolio_risk import (
    OpenExposure,
    PortfolioRiskManager,
    compute_portfolio_risk_summary,
    compute_usd_exposure_pct,
    usd_directional_sign,
)
from storage import auth_sessions_repo, brokers_repo


def test_wave4_portfolio_risk_purity_and_usd_exposure_cap() -> None:
    forbidden = {"ctrader_open_api", "fastapi", "aiogram", "pandas", "talib"}
    tree = ast.parse(Path("core/portfolio_risk.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden

    assert usd_directional_sign("XAUUSD", 1) == -1
    assert usd_directional_sign("EURUSD", 1) == -1
    assert usd_directional_sign("USDJPY", 1) == 1
    assert usd_directional_sign("BTCUSDT", 1) == -1
    assert usd_directional_sign("PAXGUSDT", -1) == 1

    open_pos = [
        OpenExposure("XAUUSD", "PIP_UNIFIED", 1, 0.75),
        OpenExposure("EURUSD", "PIP_UNIFIED", 1, 0.75),
        OpenExposure("BTCUSDT", "PIP_UNIFIED", 1, 0.30),
    ]
    assert compute_usd_exposure_pct(open_pos) == -1.8
    summary = compute_portfolio_risk_summary(open_pos, max_portfolio_heat_pct=3.0, max_usd_exposure_pct=2.0)
    assert summary["unique_symbols"] == 3
    assert summary["usd_cap_breached"] is False

    prm = PortfolioRiskManager(max_portfolio_heat_pct=3.0, max_symbol_heat_pct=1.5, max_usd_exposure_pct=2.0)
    sig = Signal("PIP_UNIFIED", "GBPUSD", 1, "TEST", 1.25, 1.24, 1.27, 1.28, 1_700_000_000_000)
    dec_block = prm.evaluate(sig, 0.50, open_pos)
    assert dec_block.approved is False
    assert dec_block.reason == "MAX_USD_EXPOSURE_EXCEEDED"

    # Offsetting long-USD USDJPY trade passes USD exposure cap
    sig_offset = Signal("PIP_UNIFIED", "USDJPY", 1, "TEST", 150.0, 149.0, 152.0, 153.0, 1_700_000_000_000)
    dec_ok = prm.evaluate(sig_offset, 0.50, open_pos)
    assert dec_ok.approved is True


def test_per_user_isolation_and_active_devices_api(tmp_path: Path) -> None:
    sec = "u" * 32
    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "demo_iso.db"),
        TELEGRAM_ADMIN_ID="805602761",
        TELEGRAM_BOT_TOKEN="",
        TELEGRAM_WEBHOOK_SECRET=sec,
    )
    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)

    tok_admin = create_session_jwt(805602761, sec, ttl_sec=600, role="admin")
    tok_user2 = create_session_jwt(123456789, sec, ttl_sec=600, role="user")
    hdr_a = {"Authorization": f"Bearer {tok_admin}"}
    hdr_b = {"Authorization": f"Bearer {tok_user2}"}

    with TestClient(app) as client:
        # Ensure second user exists and is approved, and idempotent schema re-init passes
        brokers_repo.upsert_user(app.state.db, 805602761, "admin_u", "Admin", role="admin", is_approved=True)
        brokers_repo.upsert_user(app.state.db, 123456789, "user2", "User Two", role="user", is_approved=True)
        app.state.db.init_schema()

        # 1. Watchlist isolation
        assert client.post("/api/v2/watchlist/symbols", headers=hdr_a, json={"symbol": "USCRUDE"}).status_code == 200
        assert client.post("/api/v2/watchlist/symbols", headers=hdr_b, json={"symbol": "UKBRENT"}).status_code == 200
        wl_a = [it["symbol"] for g in client.get("/api/v2/watchlist", headers=hdr_a).json()["groups"] for it in g["items"]]
        wl_b = [it["symbol"] for g in client.get("/api/v2/watchlist", headers=hdr_b).json()["groups"] for it in g["items"]]
        assert "USCRUDE" in wl_a and "UKBRENT" not in wl_a
        assert "UKBRENT" in wl_b and "USCRUDE" not in wl_b

        # 2. Drawing isolation + ownership enforcement
        drw_payload = {
            "id": "drw_admin_only",
            "symbol": "XAUUSD",
            "timeframe": "15m",
            "tool_type": "hline",
            "label": "Admin line",
            "points": [{"time": 1700000000, "price": 2650.0}],
        }
        assert client.post("/api/v2/drawings", headers=hdr_a, json=drw_payload).status_code == 201
        assert len(client.get("/api/v2/drawings?symbol=XAUUSD", headers=hdr_a).json()["drawings"]) == 1
        assert len(client.get("/api/v2/drawings?symbol=XAUUSD", headers=hdr_b).json()["drawings"]) == 0
        assert client.delete("/api/v2/drawings/drw_admin_only", headers=hdr_b).status_code == 404
        assert client.post("/api/v2/drawings", headers=hdr_b, json=drw_payload).status_code == 403

        # 3. Active devices session list & scoped revocation
        s_a1 = auth_sessions_repo.create_session(app.state.db, 805602761, "h_a1", device_label="Phone A")
        s_b1 = auth_sessions_repo.create_session(app.state.db, 123456789, "h_b1", device_label="Phone B")
        sess_a = client.get("/api/auth/sessions", headers=hdr_a).json()["sessions"]
        assert len(sess_a) == 1 and sess_a[0]["id"] == s_a1["id"]
        # User A cannot revoke User B's session
        assert client.delete(f"/api/auth/sessions/{s_b1['id']}", headers=hdr_a).status_code == 404
        assert client.delete(f"/api/auth/sessions/{s_a1['id']}", headers=hdr_a).status_code == 200
        assert client.get("/api/auth/sessions", headers=hdr_a).json()["sessions"] == []
