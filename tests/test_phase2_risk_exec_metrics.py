"""Phase 2 TDD (RED -> GREEN): RiskEngine, strict PropGuard %, server confirm_token, proposal expiry, rollback, rate limit, honest stats."""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.auth_tma import create_session_jwt
from api.server import create_app
from brokers.ctrader_adapter import CTraderAdapter, SymbolSpec
from config.settings import Settings
from core.execution_fsm import ExecutionFSM
from core.prop_guard import PropFirmCircuitBreaker
from storage import quant_repo, repositories as repo
from storage.db import Database


def _make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    kw: dict[str, Any] = dict(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "demo_p2.db"),
        TELEGRAM_ADMIN_ID="999000111",
        TELEGRAM_WEBHOOK_SECRET="sec-p2-test-32-bytes-minimum-key!",
        JWT_SECRET="jwt-p2-test-32-bytes-minimum-key!",
        BROKER_MASTER_KEY="brk-p2-test-32-bytes-minimum-key!",
        ALLOW_PUBLIC_USERS=True,
    )
    kw.update(overrides)
    return Settings(**kw)


def test_risk_engine_pct_caps_cost_gate_and_stale_quote() -> None:
    from core.risk_engine import RiskEngine

    re_eng = RiskEngine(max_auto_risk_pct=0.5, micro_live_risk_pct=0.25, max_cost_r=0.10, max_quote_age_sec=5.0)
    now = 1_700_000_000.0

    # Normal XAUUSD order within 0.5% risk, fresh quote, cost < 0.10R
    ok = re_eng.evaluate(
        symbol="XAUUSD",
        direction=1,
        entry_price=2650.0,
        sl_price=2635.0,
        equity=10_000.0,
        requested_risk_pct=0.5,
        spread_usd=0.30,
        commission_per_lot_usd=7.0,
        slippage_usd=0.10,
        quote_ts_ms=(now - 1.0) * 1000.0,
        now_sec=now,
    )
    assert ok.approved is True
    assert ok.effective_risk_pct <= 0.5

    # Micro-live caps risk at 0.25%
    ml = re_eng.evaluate(
        symbol="XAUUSD",
        direction=1,
        entry_price=2650.0,
        sl_price=2635.0,
        equity=10_000.0,
        requested_risk_pct=0.5,
        spread_usd=0.30,
        commission_per_lot_usd=7.0,
        slippage_usd=0.10,
        quote_ts_ms=(now - 1.0) * 1000.0,
        now_sec=now,
        is_micro_live=True,
    )
    assert ml.approved is True
    assert ml.effective_risk_pct == pytest.approx(0.25)

    # Cost > 0.10R rejected (SL=5.0, spread=1.20 + comm=0.07 + slip=0.10 = 1.37 -> 0.274R)
    hi_cost = re_eng.evaluate(
        symbol="XAUUSD",
        direction=1,
        entry_price=2650.0,
        sl_price=2645.0,
        equity=10_000.0,
        requested_risk_pct=0.5,
        spread_usd=1.20,
        commission_per_lot_usd=7.0,
        slippage_usd=0.10,
        quote_ts_ms=(now - 1.0) * 1000.0,
        now_sec=now,
    )
    assert hi_cost.approved is False
    assert hi_cost.reason == "COST_TOO_HIGH"

    # Stale quote > 5s rejected
    stale = re_eng.evaluate(
        symbol="XAUUSD",
        direction=1,
        entry_price=2650.0,
        sl_price=2635.0,
        equity=10_000.0,
        requested_risk_pct=0.5,
        spread_usd=0.30,
        quote_ts_ms=(now - 7.5) * 1000.0,
        now_sec=now,
    )
    assert stale.approved is False
    assert stale.reason == "STALE_QUOTE"


def test_prop_guard_strict_percentage_no_usd_floor_and_unlock_peak() -> None:
    cb = PropFirmCircuitBreaker(
        max_daily_loss_pct=2.5,
        max_dd_pct=8.0,
        min_daily_loss_usd=15.0,
        min_max_dd_usd=25.0,
        small_account_threshold_usd=600.0,
    )
    st0 = cb.evaluate("2026-12-27", 100.0)
    # Strict percentage: 2.5% of $100 = $2.50 (NO $15 USD floor override)
    assert st0.effective_daily_limit_usd == pytest.approx(2.50)
    assert st0.effective_dd_limit_usd == pytest.approx(8.00)

    # $3.00 loss (>= 2.5%) breaches even on a $100 account
    st1 = cb.evaluate("2026-12-27", 97.0)
    assert st1.locked is True
    assert st1.breach_kind == "DAILY_LOSS"

    # MAX_DD breach + unlock without reset_peak preserves peak_equity
    cb2 = PropFirmCircuitBreaker(max_daily_loss_pct=20.0, max_dd_pct=8.0)
    cb2.evaluate("2026-12-27", 1000.0)
    st_dd = cb2.evaluate("2026-12-27", 910.0)
    assert st_dd.locked is True and st_dd.breach_kind == "MAX_DD"
    cb2.unlock("2026-12-27", 910.0)
    assert cb2.peak_equity == pytest.approx(1000.0)


def test_confirm_token_proposal_expiry_unlock_guard_rate_limit_and_honest_stats(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("api.routes_v2.check_rollover_blackout", lambda _dt: SimpleNamespace(allowed=True, reason="OK"))
    cfg = _make_settings(tmp_path)
    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)

    class _StubAd:
        connected = True
        reconciled = True
        symbol_specs = {
            "XAUUSD": SymbolSpec(symbol_id=41, name="XAUUSD", digits=2, lot_size=10_000, min_volume=100, step_volume=100)
        }
        _last_prices = {"XAUUSD": 2650.0}

        def get_open_positions(self):
            return []

        def get_pending_orders(self):
            return []

        def get_equity(self) -> float:
            return 10_000.0

        def submit_two_leg_entry(self, *args):
            return ["T2-L1", "T2-L2"]

    with TestClient(app) as client:
        adm_tok = create_session_jwt(999000111, cfg.JWT_SECRET, role="admin")
        usr_tok = create_session_jwt(222333444, cfg.JWT_SECRET, role="user")
        hdr = {"Authorization": f"Bearer {adm_tok}"}
        hdr_u = {"Authorization": f"Bearer {usr_tok}"}
        app.state.adapter = _StubAd()
        app.state.fsm.mark_reconciled()
        app.state.control_state["shadow"] = False
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        app.state.market_data.on_live_spot("XAUUSD", 2649.8, 2650.2, now_ms)

        # 1. Hardcoded "ok" confirm_token rejected with 400
        r_forged = client.post(
            "/api/v2/quick-order",
            headers=hdr,
            json={"symbol": "XAUUSD", "direction": "BUY", "risk_pct": 0.25, "sl_price": 2635.0, "confirm_token": "ok"},
        )
        assert r_forged.status_code == 400

        # 2. Server-issued single-use confirm_token from trade-preview succeeds once, replay fails 400
        r_prev = client.post(
            "/api/v2/trade-preview",
            headers=hdr,
            json={"symbol": "XAUUSD", "direction": "BUY", "sizing_mode": "RISK_PCT", "risk_pct": 0.25, "sl_price": 2635.0},
        )
        assert r_prev.status_code == 200
        tok_order = r_prev.json().get("confirm_token")
        assert isinstance(tok_order, str) and len(tok_order) >= 16

        r_ok = client.post(
            "/api/v2/quick-order",
            headers=hdr,
            json={"symbol": "XAUUSD", "direction": "BUY", "risk_pct": 0.25, "sl_price": 2635.0, "confirm_token": tok_order},
        )
        assert r_ok.status_code == 200, r_ok.text
        r_replay = client.post(
            "/api/v2/quick-order",
            headers=hdr,
            json={"symbol": "XAUUSD", "direction": "BUY", "risk_pct": 0.25, "sl_price": 2635.0, "confirm_token": tok_order},
        )
        assert r_replay.status_code == 400

        # 3. Expired proposal rejected with 410
        now_s = int(time.time())
        quant_repo.insert_trade_proposal(
            app.state.db,
            {
                "proposal_id": "PROP-EXP-1",
                "symbol": "XAUUSD",
                "timeframe": "15m",
                "strategy_id": "TREND_PULLBACK_LIMIT",
                "direction": 1,
                "entry_price": 2650.0,
                "sl_price": 2635.0,
                "tp1_price": 2680.0,
                "tp2_price": 2690.0,
                "rr_ratio": 2.0,
                "confidence": 80.0,
                "macro_bias": 0.0,
                "news_guard_ok": True,
                "reasons": ["Expired test"],
                "status": "PENDING",
                "created_at_utc": now_s - 3600,
                "expires_at_utc": now_s - 60,
            },
        )
        r_exp = client.post("/api/v2/proposals/PROP-EXP-1/execute", headers=hdr)
        assert r_exp.status_code == 410

        # 4. prop-guard/unlock requires admin + non-empty reason
        assert client.post("/api/v2/prop-guard/unlock", headers=hdr_u, json={"reason": "test"}).status_code == 403
        assert client.post("/api/v2/prop-guard/unlock", headers=hdr, json={}).status_code == 400

        # 5. Per-user rate limit returns 429 on burst abuse
        statuses = []
        for _ in range(12):
            statuses.append(
                client.post(
                    "/api/v2/quick-order",
                    headers=hdr,
                    json={"symbol": "XAUUSD", "direction": "BUY", "risk_pct": 0.25, "sl_price": 2635.0, "confirm_token": "bad"},
                ).status_code
            )
        assert 429 in statuses

        # 6. Honest /api/stats (grouped split-legs + real max DD) & /api/journal includes symbol
        from api.server import _compute_ledger_stats

        exec_rows = [
            {"client_order_id": "G1-L1", "position_group_id": "G1", "net_profit": 20.0, "commission": -0.5, "exec_ts_ms": 1000},
            {"client_order_id": "G1-L2", "position_group_id": "G1", "net_profit": 30.0, "commission": -0.5, "exec_ts_ms": 1001},
            {"client_order_id": "G2-L1", "position_group_id": "G2", "net_profit": -25.0, "commission": -0.5, "exec_ts_ms": 2000},
        ]
        st = _compute_ledger_stats(exec_rows, starting_equity=1000.0)
        assert st["total_trades"] == 2
        assert st["wins"] == 1
        assert st["losses"] == 1
        assert st["profit_factor"] == pytest.approx(2.0)
        assert st["max_abs_dd"] == pytest.approx(25.0)
        assert st["max_pct_dd"] == pytest.approx(2.38, abs=0.05)


def test_ctrader_two_leg_rollback_when_leg2_fails(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = _make_settings(tmp_path)
        db = Database(cfg.DB_PATH)
        db.init_schema()
        fsm = ExecutionFSM()
        fsm.mark_reconciled()
        ad = CTraderAdapter(settings=cfg, db=db, fsm=fsm)
        ad.symbol_specs["XAUUSD"] = SymbolSpec(symbol_id=41, name="XAUUSD", digits=2, lot_size=10_000, min_volume=100, step_volume=100)
        ad._last_prices["XAUUSD"] = 2650.0

        calls: list[str] = []

        async def _fake_submit(req, **_kw):
            calls.append(f"OPEN:{req.leg_tag}")
            if req.leg_tag == "L1":
                return {"ok": True, "position_id": 777, "client_order_id": req.client_order_id}
            return {"ok": False, "error_code": "INSUFFICIENT_MARGIN", "description": "no margin"}

        async def _fake_close(pid, volume_cents=None):
            calls.append(f"ROLLBACK:{pid}")
            return {"ok": True}

        ad.submit_market_order_rpc = _fake_submit  # type: ignore[method-assign]
        ad.close_position_rpc = _fake_close  # type: ignore[method-assign]

        res = await ad.submit_two_leg_entry_rpc("GRP1", "TREND_PULLBACK_LIMIT", "XAUUSD", 1, 200, 2635.0, 2665.0, 2680.0)
        assert res["ok"] is False
        assert res["rolled_back"] is True
        assert calls == ["OPEN:L1", "OPEN:L2", "ROLLBACK:777"]
        db.close()

    asyncio.run(_run())
