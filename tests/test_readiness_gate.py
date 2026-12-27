"""Phase 1 TDD (RED -> GREEN): Server-side Graduation Gate blocks ALL LIVE orders until ready."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from api.auth_tma import create_session_jwt
from api.server import create_app
from config.settings import Settings
from storage import quant_repo


class _DummyLiveAdapter:
    connected = True
    reconciled = True
    env_name = "LIVE"
    symbol_specs: dict = {}
    _last_prices = {"XAUUSD": 2650.0}

    def get_equity(self) -> float:
        return 1000.0

    def get_open_positions(self) -> list:
        return []

    def get_pending_orders(self) -> list:
        return []


def test_pure_readiness_gate_blocks_incomplete_live() -> None:
    from core.readiness_gate import evaluate_live_readiness

    res = evaluate_live_readiness(
        env_name="LIVE",
        orphan_cnt=0,
        dup_cids=0,
        closed_demo_trades=12,
        min_demo_trades=30,
        backup_cnt=0,
        upcoming_events=5,
        oauth_days_remaining=20.0,
        fred_active=True,
        wfe_val=0.0,
        calibrated=False,
        rss_mb=150.0,
        shadow_soak_weeks=0.0,
        min_shadow_soak_weeks=8,
    )
    assert res.ready_for_micro_live is False
    assert res.allowed is False
    failed = {g["id"] for g in res.gates if not g["passed"]}
    assert "demo_trades_gate" in failed
    assert "unified_calibrated" in failed
    assert "nightly_backup_verified" in failed
    assert "shadow_soak_gate" in failed

    demo_res = evaluate_live_readiness(
        env_name="DEMO",
        orphan_cnt=0,
        dup_cids=0,
        closed_demo_trades=0,
        min_demo_trades=30,
        backup_cnt=0,
        upcoming_events=0,
        oauth_days_remaining=None,
        fred_active=False,
        wfe_val=0.0,
        calibrated=False,
        rss_mb=150.0,
        shadow_soak_weeks=0.0,
        min_shadow_soak_weeks=8,
    )
    assert demo_res.allowed is True


def test_all_live_execution_endpoints_blocked_until_graduation(tmp_path: Path) -> None:
    cfg = Settings(
        _env_file=None,
        PIP_ENV="LIVE",
        DB_PATH=str(tmp_path / "live_gate.db"),
        TELEGRAM_ADMIN_ID="999",
        TELEGRAM_WEBHOOK_SECRET="test-webhook-secret-32-bytes-min!",
        JWT_SECRET="test-jwt-secret-32-bytes-minimum!",
        BROKER_MASTER_KEY="test-broker-master-key-32-bytes!",
    )
    app = create_app(settings=cfg, enable_live_feed=False)
    tok = create_session_jwt(999, cfg.JWT_SECRET, ttl_sec=600, role="admin")
    hdr = {"Authorization": f"Bearer {tok}"}

    with TestClient(app) as client:
        app.state.adapter = _DummyLiveAdapter()
        app.state.fsm = SimpleNamespace(trading_enabled=True)
        app.state.control_state["shadow"] = False
        app.state.session_manager = None

        prop_id = "prop_gate_test_1"
        quant_repo.insert_trade_proposal(
            app.state.db,
            {
                "proposal_id": prop_id,
                "symbol": "XAUUSD",
                "timeframe": "15m",
                "strategy_id": "PIP_UNIFIED",
                "direction": 1,
                "entry_price": 2650.0,
                "sl_price": 2642.0,
                "tp1_price": 2662.0,
                "tp2_price": 2674.0,
                "rr_ratio": 3.0,
                "confidence": 75.0,
                "macro_bias": 0.0,
                "news_guard_ok": True,
                "reasons": ["test"],
                "status": "PENDING",
                "created_at_utc": 1700000000,
                "expires_at_utc": 2000000000,
            },
        )

        # 1. Manual LIVE quick-order must be blocked by Graduation Gate
        r_qo = client.post(
            "/api/v2/quick-order",
            headers=hdr,
            json={
                "symbol": "XAUUSD",
                "direction": "BUY",
                "sizing_mode": "LOTS",
                "lots": 0.01,
                "sl_price": 2642.0,
                "tp1_price": 2662.0,
                "confirm_token": "tok_ok_1234",
            },
        )
        assert r_qo.status_code == 403, r_qo.text
        assert "GRADUATION_GATE_LOCKED" in r_qo.text

        # 2. Manual LIVE pending order must be blocked by Graduation Gate
        r_po = client.post(
            "/api/v2/orders/pending",
            headers=hdr,
            json={
                "symbol": "XAUUSD",
                "direction": "BUY",
                "order_type": "LIMIT",
                "lots": 0.01,
                "target_price": 2648.0,
                "sl_price": 2640.0,
                "tp_price": 2664.0,
            },
        )
        assert r_po.status_code == 403, r_po.text
        assert "GRADUATION_GATE_LOCKED" in r_po.text

        # 3. LIVE execute-proposal must be blocked by Graduation Gate
        r_pr = client.post(
            f"/api/v2/proposals/{prop_id}/execute",
            headers=hdr,
            json={"lots": 0.01},
        )
        assert r_pr.status_code == 403, r_pr.text
        assert "GRADUATION_GATE_LOCKED" in r_pr.text
