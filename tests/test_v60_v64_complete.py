"""Gate 1-6 tests (v6.0 -> v6.4): slDistance, pending cancel, PDH/PDL, MAE/MFE, sessions, micro-live, nightly backup."""
from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient

from api.auth_tma import create_session_jwt
from api.server import create_app
from brokers.ctrader_adapter import CTraderAdapter, SymbolSpec
from config.settings import Settings
from core.execution_fsm import ExecutionFSM
from core.models import Bar
from core.position_manager import PositionAutoManager
from core.quant_brain.feature_engine import extract_quant_features
from scripts.nightly_maintenance import run_nightly_maintenance
from storage import quant_repo
from storage.db import Database


def test_all_core_and_fundamental_purity() -> None:
    forbidden = {"ctrader_open_api", "fastapi", "aiogram", "pandas", "talib"}
    root = Path(__file__).resolve().parent.parent
    for pkg in ("core", "fundamental"):
        for py in (root / pkg).rglob("*.py"):
            tree = ast.parse(py.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        assert alias.name.split(".")[0] not in forbidden, f"{py}: {alias.name}"
                elif isinstance(node, ast.ImportFrom) and node.module:
                    assert node.module.split(".")[0] not in forbidden, f"{py}: {node.module}"


def test_ctrader_sl_distance_and_pending_cancel(tmp_path: Path) -> None:
    cfg = Settings(_env_file=None, PIP_ENV="DEMO", DB_PATH=str(tmp_path / "demo_v6.db"), CTRADER_ACCOUNT_ID="123")
    db = Database(cfg.DB_PATH)
    db.init_schema()
    fsm = ExecutionFSM()
    fsm.mark_reconciled()
    sent: list[Any] = []

    class _Client:
        def send(self, msg: Any, **_kw: Any) -> None:
            sent.append(msg)

        def stopService(self) -> None:
            return None

    class _Reactor:
        def callFromThread(self, fn: Any, *args: Any, **kwargs: Any) -> None:
            fn(*args, **kwargs)

    adapter = CTraderAdapter(cfg, db, fsm, client_factory=lambda **_kw: _Client(), reactor_ref=_Reactor())
    adapter.connect()
    adapter.symbol_specs["XAUUSD"] = SymbolSpec(symbol_id=41, name="XAUUSD", digits=2, sl_distance=200, tick_size=0.01)
    # Minimum SL distance = 200 * 0.01 = 2.00; passing SL=2649.0 on 2650.0 BUY clamps to 2648.0
    adj = adapter._enforce_min_sl_distance("XAUUSD", 2650.0, 2649.0, 1)
    assert adj == 2648.0

    adapter._pending_broker_orders[501] = {"order_id": 501, "symbol": "XAUUSD", "order_type": "LIMIT"}
    assert len(adapter.get_pending_orders()) == 1
    adapter.cancel_pending_order(501)
    assert len(adapter.get_pending_orders()) == 0
    assert any(type(m).__name__ == "ProtoOACancelOrderReq" for m in sent)
    db.close()


def test_pdh_pdl_and_mae_mfe_excursion() -> None:
    # Build 2.5 days of 15m bars -> prior day PDH/PDL populated on day 2+
    bars = [
        Bar(1_700_000_000_000 + i * 900_000, 2600.0, 2605.0 + (i % 5), 2595.0 - (i % 3), 2601.0, 50.0, "15m")
        for i in range(300)
    ]
    feats = extract_quant_features(bars)
    assert any(f.pdh > 0 and f.pdl > 0 for f in feats)

    mgr = PositionAutoManager()
    mgr.evaluate_position(10, 2650.0, 2640.0, 2680.0, 1, 2645.0)  # -0.5R
    mgr.evaluate_position(10, 2650.0, 2640.0, 2680.0, 1, 2668.0)  # +1.8R
    mae, mfe = mgr.pop_excursion(10)
    assert mae == -0.5 and mfe == 1.8


def test_v6_audit_sessions_pending_and_micro_live_cap(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr("api.routes_v2.check_rollover_blackout", lambda _dt: SimpleNamespace(allowed=True, reason="OK"))
    db_path = tmp_path / "live_v6.db"
    sec = "v" * 32
    cfg = Settings(
        _env_file=None,
        PIP_ENV="LIVE",
        DB_PATH=str(db_path),
        TELEGRAM_ADMIN_ID="805602761",
        TELEGRAM_WEBHOOK_SECRET=sec,
        MICRO_LIVE_MAX_LOTS=0.01,
        MICRO_LIVE_TRADES_GATE=30,
    )
    tok = create_session_jwt(805602761, sec, ttl_sec=900)
    hdr = {"Authorization": f"Bearer {tok}"}

    cancelled: list[int] = []

    class _LiveMock:
        connected = True
        reconciled = True
        symbol_specs = {}

        def get_open_positions(self):
            return []

        def get_equity(self) -> float:
            return 100.0

        def get_pending_orders(self):
            return [{"order_id": 88, "symbol": "XAUUSD", "order_type": "LIMIT", "direction": 1, "target_price": 2640.0}]

        def cancel_pending_order(self, oid: int) -> None:
            cancelled.append(oid)

    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"))
    with TestClient(app) as client:
        app.state.adapter = _LiveMock()
        app.state.fsm.mark_reconciled()
        app.state.control_state["shadow"] = False

        # Graduation Gate + Micro-live safety cap block LIVE quick-order (0.05 lot when closed_trades < 30 / gates unmet)
        r_blk = client.post(
            "/api/v2/quick-order",
            headers=hdr,
            json={"symbol": "XAUUSD", "direction": "BUY", "sizing_mode": "LOTS", "lots": 0.05, "sl_price": 2640.0, "confirm_token": "ok"},
        )
        assert r_blk.status_code == 403
        assert "GRADUATION_GATE_LOCKED" in r_blk.text

        assert client.get("/api/v2/orders/pending", headers=hdr).json()["orders"][0]["order_id"] == 88
        assert client.delete("/api/v2/orders/pending/88", headers=hdr).status_code == 200
        assert cancelled == [88]

        quant_repo.insert_execution_telemetry(app.state.db, {"symbol": "XAUUSD", "mae_r": -0.4, "mfe_r": 2.1, "slippage_pts": 0.12, "session": "LONDON", "day_of_week": 1})
        sess = client.get("/api/v2/analytics/sessions", headers=hdr).json()
        assert sess["avg_mae_r"] == -0.4 and sess["avg_mfe_r"] == 2.1

        aud = client.get("/api/v2/audit/reconciliation", headers=hdr).json()
        assert aud["ok"] is True

        prof = client.get("/api/v2/account/profile", headers=hdr).json()
        assert prof["env"] == "LIVE" and prof["micro_live_cap_active"] is True

    rep = run_nightly_maintenance(db_path=db_path, backup_dir=tmp_path / "backups")
    assert Path(rep["backup_path"]).exists()
