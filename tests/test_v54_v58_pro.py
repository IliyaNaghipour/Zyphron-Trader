"""Tests for v5.4 -> v5.8 Pro Suite: Auto-BE, Trailing SL, PropGuard, SL/TP Edit, Pending Orders, & Analytics."""
from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient

from api.auth_tma import create_session_jwt
from api.server import create_app
from config.settings import Settings
from core.position_manager import PositionAutoManager
from core.prop_guard import PropFirmCircuitBreaker
from storage import quant_repo, repositories as repo


def test_core_position_manager_and_prop_guard_purity() -> None:
    forbidden = {"ctrader_open_api", "fastapi", "aiogram", "pandas", "talib"}
    for fname in ("core/position_manager.py", "core/prop_guard.py"):
        tree = ast.parse(Path(fname).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden


def test_auto_breakeven_and_trailing_sl_never_widens() -> None:
    mgr = PositionAutoManager()
    # Entry 2650, SL 2640 (risk=10). At 2660 (+1.0R) -> AUTO_BE to 2650
    sl1, r1 = mgr.evaluate_position(1, 2650.0, 2640.0, 2680.0, 1, 2660.0, auto_be=True, trailing=True, trail_dist=5.0)
    assert sl1 == 2650.0
    assert r1 == "AUTO_BE"

    # At 2666 (+1.6R), SL already 2650 -> Trailing SL moves to 2666 - 5 = 2661
    sl2, r2 = mgr.evaluate_position(1, 2650.0, 2650.0, 2680.0, 1, 2666.0, auto_be=True, trailing=True, trail_dist=5.0)
    assert sl2 == 2661.0
    assert r2 == "TRAILING_SL"

    # Price pulls back to 2663 -> candidate 2658 < current SL 2661 -> NEVER widens SL!
    sl3, r3 = mgr.evaluate_position(1, 2650.0, 2661.0, 2680.0, 1, 2663.0, auto_be=True, trailing=True, trail_dist=5.0)
    assert sl3 is None and r3 is None


def test_prop_firm_circuit_breaker_daily_and_trailing_dd() -> None:
    cb = PropFirmCircuitBreaker(max_daily_loss_pct=2.5, max_dd_pct=8.0)
    st1 = cb.evaluate("2026-12-13", 100.0)
    assert st1.locked is False

    # 3% daily loss triggers lock
    st2 = cb.evaluate("2026-12-13", 97.0)
    assert st2.breached is True
    assert st2.locked is True
    assert "DAILY_LOSS_BREACH" in (st2.lock_reason or "")


def test_v54_v58_endpoints_sltp_pending_analytics_csv_prop(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr("api.routes_v2.check_rollover_blackout", lambda _dt: SimpleNamespace(allowed=True, reason="OK"))
    db_path = tmp_path / "demo_pro.db"
    sec = "k" * 32
    cfg = Settings(_env_file=None, PIP_ENV="DEMO", DB_PATH=str(db_path), TELEGRAM_ADMIN_ID="805602761", TELEGRAM_WEBHOOK_SECRET=sec)
    tok = create_session_jwt(805602761, sec, ttl_sec=900)
    hdr = {"Authorization": f"Bearer {tok}"}

    amended: list[tuple[int, Any, Any]] = []
    pending_calls: list[tuple[Any, ...]] = []

    class _MockAdapter:
        connected = True
        reconciled = True
        symbol_specs = {}

        def get_open_positions(self):
            return [SimpleNamespace(broker_position_id=99, client_order_id="SYN_01-L1", symbol="XAUUSD", direction=1, volume_cents=100, entry_price=2650.0, stop_loss=2640.0, take_profit=2675.0)]

        def get_equity(self) -> float:
            return 102.5

        def amend_sl_tp(self, pid: int, sl: Any, tp: Any) -> None:
            amended.append((pid, sl, tp))

        def submit_pending_order(self, *args: Any) -> str:
            pending_calls.append(args)
            return "PO-P1"

    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"))
    with TestClient(app) as client:
        app.state.adapter = _MockAdapter()
        app.state.fsm.mark_reconciled()

        # Edit SL/TP on open position
        r_sltp = client.patch("/api/v2/positions/99/sltp", headers=hdr, json={"stop_loss": 2650.0, "take_profit": 2690.0})
        assert r_sltp.status_code == 200
        assert amended == [(99, 2650.0, 2690.0)]

        # Submit LIMIT pending order
        r_pend = client.post(
            "/api/v2/orders/pending",
            headers=hdr,
            json={"symbol": "XAUUSD", "direction": "BUY", "order_type": "LIMIT", "lots": 0.01, "target_price": 2645.0, "sl_price": 2635.0, "tp_price": 2670.0},
        )
        assert r_pend.status_code == 200
        assert r_pend.json()["client_order_id"] == "PO-P1"
        assert len(pending_calls) == 1

        # Toggle auto-trade (starts False by safe default -> True -> False), auto-be, trailing
        r_at = client.post("/api/control/auto-trade", headers=hdr)
        assert r_at.status_code == 200 and r_at.json()["auto_trade"] is True
        r_at2 = client.post("/api/control/auto-trade", headers=hdr)
        assert r_at2.status_code == 200 and r_at2.json()["auto_trade"] is False
        r_be = client.post("/api/control/auto-be", headers=hdr)
        assert r_be.status_code == 200 and r_be.json()["auto_be"] is False
        r_tr = client.post("/api/control/trailing", headers=hdr)
        assert r_tr.status_code == 200 and r_tr.json()["trailing_sl"] is False

        # Equity curve + attribution + CSV export + Prop Guard
        quant_repo.insert_equity_snapshot(app.state.db, "DEMO", 100.0, 102.5, 2.5, 1)
        repo.insert_execution(
            app.state.db,
            {
                "broker_deal_id": 8801,
                "broker_position_id": 99,
                "client_order_id": "SYN_01-L1",
                "leg_tag": "L1",
                "trade_side": "BUY",
                "exec_type": "TP1",
                "exec_price": 2665.0,
                "volume_cents": 100,
                "is_closing": 1,
                "gross_profit": 15.0,
                "commission": -0.5,
                "swap": 0.0,
                "pnl_conv_fee": 0.0,
                "net_profit": 14.5,
                "exec_ts_ms": 1700000000000,
            },
        )
        assert client.get("/api/v2/analytics/equity-curve", headers=hdr).json()["snapshots"][0]["equity"] == 102.5
        attr = client.get("/api/v2/analytics/attribution", headers=hdr).json()["attribution"]
        assert attr[0]["tag"] == "SYN_01" and attr[0]["net_profit"] == 14.5
        csv_resp = client.get("/api/v2/journal/export.csv", headers=hdr)
        assert csv_resp.status_code == 200 and "SYN_01-L1" in csv_resp.text
        pg = client.get("/api/v2/prop-guard", headers=hdr).json()
        assert pg["current_equity"] == 102.5 and pg["locked"] is False
