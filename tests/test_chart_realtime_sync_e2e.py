"""E2E regression tests for P0-1 reconciliation gate, P0-2 chart real-time sync, and P0-3 centralized routes_v2 risk."""
from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path

import pytest

from core.models import Bar


def _write_csv(path: Path, count: int = 120) -> int:
    t0 = int(datetime(2026, 7, 1, 8, 0, tzinfo=timezone.utc).timestamp())
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "open", "high", "low", "close", "volume"])
        px = 2650.0
        for i in range(count):
            o, c = px, px + (0.8 if i % 2 == 0 else -0.6)
            w.writerow([t0 + i * 900, o, max(o, c) + 0.5, min(o, c) - 0.5, c, 30.0])
            px = c
    return t0 + (count - 1) * 900


def test_p02_chart_realtime_bar_and_tick_sync_canonical_utc(tmp_path: Path):
    pytest.importorskip("fastapi")
    pytest.importorskip("aiogram")
    from fastapi.testclient import TestClient

    from api.auth_tma import create_session_jwt
    from api.server import create_app
    from config.settings import Settings

    csv_path = tmp_path / "xau_chart.csv"
    last_ts = _write_csv(csv_path, 120)
    sec = "c" * 32
    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "demo_chart.db"),
        TELEGRAM_ADMIN_ID="805602761",
        TELEGRAM_WEBHOOK_SECRET=sec,
    )
    tok = create_session_jwt(805602761, sec, ttl_sec=900)
    hdr = {"Authorization": f"Bearer {tok}"}

    app = create_app(cfg, csv_path=str(csv_path), enable_live_feed=False)
    with TestClient(app) as client:
        r0 = client.get("/api/candles?tf=15m&limit=100", headers=hdr)
        assert r0.status_code == 200
        bars0 = r0.json()["bars"]
        assert len(bars0) == 100
        times0 = [b["time"] for b in bars0]
        assert times0 == sorted(set(times0))

        # Inject duplicate + new closed bar via authoritative server callback
        dup_bar = Bar((last_ts) * 1000, 2660.0, 2662.0, 2659.0, 2661.0, 40.0, "15m")
        new_bar = Bar((last_ts + 900) * 1000, 2661.0, 2664.0, 2660.5, 2663.5, 45.0, "15m")
        client.portal.call(app.state.on_bar_closed, "XAUUSD", dup_bar)
        client.portal.call(app.state.on_bar_closed, "XAUUSD", new_bar)
        client.portal.call(app.state.on_bar_closed, "XAUUSD", new_bar)  # duplicate

        r1 = client.get("/api/candles?tf=15m&limit=100", headers=hdr)
        assert r1.status_code == 200
        bars1 = r1.json()["bars"]
        times1 = [b["time"] for b in bars1]
        assert times1 == sorted(set(times1))
        assert bars1[-1]["time"] == last_ts + 900
        assert bars1[-1]["close"] == pytest.approx(2663.5)


def test_p01_and_p03_wiring_in_adapter_and_routes_v2():
    root = Path(__file__).resolve().parents[1]
    ad_txt = (root / "brokers" / "ctrader_adapter.py").read_text(encoding="utf-8")
    assert "reconcile_hook" in ad_txt
    assert "cTrader handshake blocked by ExecutionCoordinator reconciliation" in ad_txt

    rv2_txt = (root / "api" / "routes_v2.py").read_text(encoding="utf-8")
    assert "evaluate_unified_order_risk" in rv2_txt
    assert "can_submit_new_entry" in rv2_txt
    assert "MIN_VOLUME_EXCEEDS_RISK_BUDGET" in rv2_txt

    srv_txt = (root / "api" / "server.py").read_text(encoding="utf-8")
    assert "reconcile_hook=" in srv_txt
    assert "coordinator.can_submit_new_entry()" in srv_txt


def test_p01_coordinator_quarantine_blocks_new_entry_even_if_fsm_enabled(tmp_path: Path):
    pytest.importorskip("fastapi")
    pytest.importorskip("aiogram")
    from fastapi.testclient import TestClient

    from api.auth_tma import create_session_jwt
    from api.server import create_app
    from config.settings import Settings

    csv_path = tmp_path / "xau_q.csv"
    _write_csv(csv_path, 60)
    sec = "q" * 32
    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "demo_q.db"),
        TELEGRAM_ADMIN_ID="805602761",
        TELEGRAM_WEBHOOK_SECRET=sec,
    )
    tok = create_session_jwt(805602761, sec, ttl_sec=900)
    hdr = {"Authorization": f"Bearer {tok}"}

    app = create_app(cfg, csv_path=str(csv_path), enable_live_feed=False)
    with TestClient(app) as client:
        from types import SimpleNamespace

        app.state.control_state["shadow"] = False
        app.state.adapter = SimpleNamespace(
            connected=True,
            reconciled=True,
            symbol_specs={"XAUUSD": SimpleNamespace(lot_size=10_000, step_volume=100, min_volume=100, max_volume=10_000_000, digits=2)},
            _last_prices={"XAUUSD": 2650.0},
            get_open_positions=lambda: [],
            get_pending_orders=lambda: [],
            get_equity=lambda: 5000.0,
        )
        app.state.fsm.mark_reconciled()
        coord = app.state.execution_coordinator
        assert coord is not None
        coord.quarantined_positions.add("pos-orphan-999")
        assert coord.can_submit_new_entry() == (False, "QUARANTINED_EXPOSURE")
        assert coord.can_submit_risk_reducing_action() is True
        pv = client.post(
            "/api/v2/trade-preview",
            headers=hdr,
            json={"symbol": "XAUUSD", "direction": "BUY", "sizing_mode": "RISK_PCT", "risk_pct": 0.25, "entry_price": 2650.0, "sl_price": 2640.0},
        )
        assert pv.status_code == 200
        tok_c = pv.json().get("confirm_token")
        # Quick order returns 503 QUARANTINED_EXPOSURE even when fsm.trading_enabled is True
        resp = client.post(
            "/api/v2/quick-order",
            headers=hdr,
            json={"symbol": "XAUUSD", "direction": "BUY", "sl_price": 2640.0, "risk_pct": 0.25, "confirm_token": tok_c},
        )
        assert resp.status_code == 503
        assert "QUARANTINED_EXPOSURE" in resp.text


def test_market_status_detects_new_year_holiday_and_stale_ticks():
    from api.server import _compute_market_status

    # 2027-01-01 00:34 UTC (2026-12-31 19:34 EST) -> New Year Holiday closed
    ny_eve = datetime(2027, 1, 1, 0, 34, tzinfo=timezone.utc)
    st_ny = _compute_market_status(ny_eve, last_tick_ts_ms=int((ny_eve.timestamp() - 16000) * 1000))
    assert st_ny["is_open"] is False
    assert st_ny["status"] == "HOLIDAY_CLOSED"

    # Regular weekday with stale ticks (> 5m) -> NO_LIVE_TICKS
    tue = datetime(2027, 1, 5, 14, 0, tzinfo=timezone.utc)
    st_stale = _compute_market_status(tue, last_tick_ts_ms=int((tue.timestamp() - 600) * 1000))
    assert st_stale["is_open"] is False
    assert st_stale["status"] == "NO_LIVE_TICKS"

    # Live tick override still marks OPEN even on stale schedule boundary
    st_live = _compute_market_status(ny_eve, last_tick_ts_ms=int((ny_eve.timestamp() - 5) * 1000))
    assert st_live["is_open"] is True
    assert st_live["status"] == "OPEN"
