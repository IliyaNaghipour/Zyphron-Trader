"""WO-03 Exit Gate tests: Migration 002, Drawings CRUD, DrawingAlertEngine, API v2 Auth/409/403, WS sync."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.auth_tma import create_session_jwt
from api.server import create_app
from config.settings import Settings
from core.drawing_alert_engine import DrawingAlertEngine, DrawingAlertSpec
from storage.db import Database
from storage.drawings_repo import AnchorPoint, DrawingCreate, DrawingsRepository


def _make_app(tmp_path: Path):
    db_path = tmp_path / "demo_v2.db"
    sec = "z" * 32
    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(db_path),
        TELEGRAM_ADMIN_ID="805602761",
        TELEGRAM_WEBHOOK_SECRET=sec,
    )
    tok = create_session_jwt(805602761, sec, ttl_sec=900)
    return create_app(cfg, csv_path=str(tmp_path / "missing.csv")), tok, {"Authorization": f"Bearer {tok}"}


def test_migration_002_idempotent_and_repo_crud(tmp_path: Path) -> None:
    db = Database(tmp_path / "m002.db")
    db.init_schema()
    db.init_schema()  # Must be idempotent
    drepo = DrawingsRepository(db)

    created = drepo.upsert(
        DrawingCreate(
            id="drw_test1",
            symbol="XAUUSD",
            timeframe="15m",
            tool_type="trendline",
            label="M15 Trendline",
            points=[AnchorPoint(time=1000, price=2600.0), AnchorPoint(time=2000, price=2620.0)],
            alert_enabled=True,
        )
    )
    assert created.id == "drw_test1"
    assert len(drepo.list_by_symbol("XAUUSD")) == 1
    assert len(drepo.list_active_alerts("XAUUSD")) == 1

    # Validation: trendline requires >=2 points
    with pytest.raises(ValueError):
        DrawingCreate(symbol="XAUUSD", timeframe="15m", tool_type="trendline", points=[AnchorPoint(time=1000, price=2600.0)])

    assert drepo.delete("drw_test1") is True
    assert drepo.list_by_symbol("XAUUSD") == []
    db.close()


def test_drawing_alert_engine_hline_and_sloped_trendline() -> None:
    engine = DrawingAlertEngine()
    specs = [
        DrawingAlertSpec(
            id="h1",
            symbol="XAUUSD",
            tool_type="hline",
            label="Res 2650",
            points=((1000, 2650.0),),
            visible=True,
            alert_enabled=True,
            alert_condition="cross_up",
        ),
        DrawingAlertSpec(
            id="t1",
            symbol="XAUUSD",
            tool_type="trendline",
            label="Up TL",
            # At t=1000 -> 2600, at t=2000 -> 2620; at t=1500 -> 2610.0
            points=((1000, 2600.0), (2000, 2620.0)),
            visible=True,
            alert_enabled=True,
            alert_condition="cross_down",
        ),
    ]
    # Cross up 2650
    t_up = engine.evaluate_price_move("XAUUSD", 2649.5, 2650.5, 1500, specs)
    assert [t.drawing_id for t in t_up] == ["h1"]

    # Cross down trendline at t=1500 (line_price = 2610.0)
    t_dn = engine.evaluate_price_move("XAUUSD", 2611.0, 2609.5, 1500, specs)
    assert len(t_dn) == 1
    assert t_dn[0].drawing_id == "t1"
    assert t_dn[0].line_price == pytest.approx(2610.0)


def test_api_v2_auth_401_crud_409_403_and_ws_sync(tmp_path: Path) -> None:
    app, tok, hdr = _make_app(tmp_path)
    with TestClient(app) as client:
        # 401 Unauthorized on /api/v2/* without token
        for method, path in [
            ("GET", "/api/v2/watchlist"),
            ("GET", "/api/v2/drawings"),
            ("GET", "/api/v2/preferences"),
            ("GET", "/api/v2/strategies"),
            ("GET", "/api/v2/positions"),
        ]:
            assert client.request(method, path).status_code == 401

        # Watchlist Metals + Forex with digits
        wl = client.get("/api/v2/watchlist", headers=hdr)
        assert wl.status_code == 200
        assert [g["name"] for g in wl.json()["groups"]] == ["Metals", "Forex"]
        assert wl.json()["groups"][0]["items"][0]["digits"] == 2

        # Candles timeframe normalization (1h -> 1H, 4h -> 4H, 1d -> 1D) & symbol param
        rc = client.get("/api/candles?tf=1h&symbol=XAUUSD", headers=hdr)
        assert rc.status_code == 200
        assert rc.json()["symbol"] == "XAUUSD"

        # Two WebSocket clients receive drawing_upsert & drawing_delete
        with client.websocket_connect(f"/ws/live?token={tok}") as ws1, client.websocket_connect(
            f"/ws/live?token={tok}"
        ) as ws2:
            assert ws1.receive_json()["type"] == "hello"
            assert ws2.receive_json()["type"] == "hello"

            r_post = client.post(
                "/api/v2/drawings",
                headers=hdr,
                json={
                    "id": "drw_ws_1",
                    "symbol": "XAUUSD",
                    "timeframe": "15m",
                    "tool_type": "hline",
                    "label": "Support",
                    "points": [{"time": 1733800000, "price": 2640.0}],
                    "alert_enabled": True,
                },
            )
            assert r_post.status_code == 201
            ev1 = ws1.receive_json()
            ev2 = ws2.receive_json()
            assert ev1["type"] == "drawing_upsert" and ev1["payload"]["drawing"]["id"] == "drw_ws_1"
            assert ev2["type"] == "drawing_upsert" and ev2["payload"]["drawing"]["id"] == "drw_ws_1"

            r_del = client.delete("/api/v2/drawings/drw_ws_1", headers=hdr)
            assert r_del.status_code == 200
            d1 = ws1.receive_json()
            d2 = ws2.receive_json()
            assert d1["type"] == "drawing_delete" and d2["type"] == "drawing_delete"

        # Strategy promotion guard -> 409 Conflict for SHADOW strategy with WFE < 0.50
        r_409 = client.patch("/api/v2/strategies/S5", headers=hdr, json={"mode": "LIVE"})
        assert r_409.status_code == 409

        # Quick-order blocked by News Blackout -> 403 Forbidden
        now_sec = int(datetime.now(timezone.utc).timestamp())
        with app.state.db.write() as c:
            c.execute(
                "INSERT INTO economic_events(event_uid,source,name,country,currency,impact,tier,release_at_utc,available_at_utc) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                ("ev_block", "fc", "US CPI", "US", "USD", "HIGH", 1, now_sec + 300, now_sec - 60),
            )
        r_403 = client.post(
            "/api/v2/quick-order",
            headers=hdr,
            json={"symbol": "XAUUSD", "direction": "BUY", "risk_pct": 0.25, "sl_price": 2630.0, "confirm_token": "ok"},
        )
        assert r_403.status_code == 403


def test_quick_order_executes_via_adapter_and_respects_fsm_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr("api.routes_v2.check_rollover_blackout", lambda _dt: SimpleNamespace(allowed=True, reason="OK"))
    app, _tok, hdr = _make_app(tmp_path)
    submitted: list[tuple[Any, ...]] = []

    class _MockAdapter:
        def get_open_positions(self):
            return []

        def get_equity(self) -> float:
            return 10_000.0

        def submit_two_leg_entry(self, *args: Any) -> list[str]:
            submitted.append(args)
            return ["MC-L1", "MC-L2"]

    with TestClient(app) as client:
        app.state.adapter = _MockAdapter()
        app.state.control_state["shadow"] = False
        app.state.fsm.halt_trading()

        tok_503 = client.post(
            "/api/v2/trade-preview",
            headers=hdr,
            json={"symbol": "XAUUSD", "direction": "BUY", "sizing_mode": "RISK_PCT", "risk_pct": 0.25, "entry_price": 2650.0, "sl_price": 2630.0},
        ).json()["confirm_token"]
        r_503 = client.post(
            "/api/v2/quick-order",
            headers=hdr,
            json={"symbol": "XAUUSD", "direction": "BUY", "risk_pct": 0.25, "sl_price": 2630.0, "confirm_token": tok_503},
        )
        assert r_503.status_code == 503

        app.state.fsm.mark_reconciled()
        tok_ok = client.post(
            "/api/v2/trade-preview",
            headers=hdr,
            json={"symbol": "XAUUSD", "direction": "BUY", "sizing_mode": "RISK_PCT", "risk_pct": 0.25, "entry_price": 2650.0, "sl_price": 2630.0},
        ).json()["confirm_token"]
        r_ok = client.post(
            "/api/v2/quick-order",
            headers=hdr,
            json={"symbol": "XAUUSD", "direction": "BUY", "risk_pct": 0.25, "sl_price": 2630.0, "confirm_token": tok_ok},
        )
        assert r_ok.status_code == 200
        body = r_ok.json()
        assert body["status"] == "SUBMITTED"
        assert body["client_order_ids"] == ["MC-L1", "MC-L2"]
        assert len(submitted) == 1


def test_no_mock_fallbacks_and_multisymbol_candles(tmp_path: Path) -> None:
    from core.models import Bar

    app, _tok, hdr = _make_app(tmp_path)
    with TestClient(app) as client:
        # Watchlist returns None (no fake prices) when no live quotes/bars exist
        wl = client.get("/api/v2/watchlist", headers=hdr)
        assert wl.status_code == 200
        xau = wl.json()["groups"][0]["items"][0]
        assert xau["symbol"] == "XAUUSD"
        assert xau["bid"] is None
        assert xau["ask"] is None

        # Positions returns equity=None when no adapter is attached
        pos = client.get("/api/v2/positions", headers=hdr)
        assert pos.status_code == 200
        assert pos.json()["equity"] is None

        # Multi-symbol MarketDataService keeps EURUSD separate from XAUUSD
        mds = app.state.market_data
        mds.on_live_closed_bar("XAUUSD", Bar(1733800000_000, 2650.0, 2652.0, 2649.0, 2651.0, 100.0, "15m"))
        mds.on_live_closed_bar("EURUSD", Bar(1733800000_000, 1.0850, 1.0860, 1.0840, 1.0855, 200.0, "15m"))
        mds.on_live_spot("EURUSD", 1.0854, 1.0856, 1733800010_000)

        c_eur = client.get("/api/candles?tf=15m&symbol=EURUSD", headers=hdr)
        assert c_eur.status_code == 200
        assert c_eur.json()["symbol"] == "EURUSD"
        assert len(c_eur.json()["bars"]) == 1
        assert c_eur.json()["bars"][0]["close"] == pytest.approx(1.0855)
        assert c_eur.json()["zones"] == []

        wl2 = client.get("/api/v2/watchlist", headers=hdr)
        eur_item = next(it for g in wl2.json()["groups"] for it in g["items"] if it["symbol"] == "EURUSD")
        assert eur_item["bid"] == pytest.approx(1.0854)
        assert eur_item["ask"] == pytest.approx(1.0856)
        assert eur_item["has_live_quote"] is True
