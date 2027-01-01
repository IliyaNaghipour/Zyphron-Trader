"""Tests for PropGuard small-account safety/unlock, Gold anti-chasing, and TP1->Risk-Free->TP2->TP3."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from api.auth_tma import create_session_jwt
from api.server import create_app
from config.settings import Settings
from core.models import Bar
from core.position_manager import PositionAutoManager
from core.prop_guard import PropFirmCircuitBreaker
from core.quant_brain.feature_engine import QuantFeatureBar
from core.quant_brain.unified_strategy import UnifiedConfluenceStrategy
from storage import quant_repo, repositories as repo


def _feat(**overrides) -> QuantFeatureBar:
    base = dict(
        idx=250,
        ts_ms=1_797_000_000_000,
        open=2650.0,
        high=2655.0,
        low=2649.0,
        close=2654.0,
        volume=100.0,
        utc_hour=14,
        day_of_week=1,
        session="NEWYORK",
        is_killzone=True,
        ema20=2651.0,
        ema50=2648.0,
        ema200=2640.0,
        ema_trend=1,
        rsi14=56.0,
        atr14=4.0,
        atr_pct=0.15,
        adx14=24.0,
        chop14=45.0,
        ker10=0.4,
        bb_pos=0.25,
        donchian_break=0,
        sweep_dir=1,
        bos_dir=0,
        fvg_dir=1,
        fvg_retest_dir=1,
        regime="TRENDING",
        htf_1h_trend=1,
        htf_4h_trend=1,
        macro_bias=20.0,
        pdh=2665.0,
        pdl=2635.0,
        near_pdh_pdl=0,
    )
    base.update(overrides)
    return QuantFeatureBar(**base)


def test_prop_guard_small_account_floor_and_unlock() -> None:
    cb = PropFirmCircuitBreaker(
        max_daily_loss_pct=2.5,
        max_dd_pct=8.0,
        min_daily_loss_usd=15.0,
        min_max_dd_usd=25.0,
        small_account_threshold_usd=600.0,
    )
    st0 = cb.evaluate("2026-12-17", 71.85)
    assert st0.locked is False
    # Phase 2 strict percentage-only limit: 2.5% of $71.85 = $1.80 (no $15 USD floor override)
    assert st0.effective_daily_limit_usd == 1.8

    # >= 2.5% loss ($2.43 on $71.85) triggers DAILY_LOSS breach immediately
    st1 = cb.evaluate("2026-12-17", 69.42)
    assert st1.locked is True
    assert st1.breached is True
    assert st1.breach_kind == "DAILY_LOSS"

    # Unlock re-anchors start_equity and clears daily lock
    st3 = cb.unlock("2026-12-17", 69.42)
    assert st3.locked is False
    assert st3.start_equity == 69.42


def test_prop_guard_unlock_endpoint(tmp_path: Path) -> None:
    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "demo_pg_unlock.db"),
        TELEGRAM_ADMIN_ID="805602761",
        TELEGRAM_WEBHOOK_SECRET="u" * 32,
    )
    tok = create_session_jwt(805602761, "u" * 32, ttl_sec=600)
    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)

    class _Ad:
        connected = True
        reconciled = True
        symbol_specs = {}

        def get_equity(self) -> float:
            return 70.0

        def get_open_positions(self):
            return []

    with TestClient(app) as client:
        app.state.adapter = _Ad()
        app.state.prop_breaker.load_state("2026-12-17", 85.0, 85.0, locked=True, lock_reason="DAILY_LOSS_BREACH:test")
        # Without force_peak_reset, MAX_DD breach (70 vs peak 85 = -17.6%) stays safely locked
        r_keep = client.post("/api/v2/prop-guard/unlock", headers={"Authorization": f"Bearer {tok}"}, json={"reason": "Manual review completed"})
        assert r_keep.status_code == 200
        assert r_keep.json()["locked"] is True

        # With explicit force_peak_reset=True, admin intentionally re-anchors peak_equity
        r = client.post(
            "/api/v2/prop-guard/unlock",
            headers={"Authorization": f"Bearer {tok}"},
            json={"reason": "Manual reset after deposit adjustment", "force_peak_reset": True},
        )
        assert r.status_code == 200
        j = r.json()
        assert j["ok"] is True
        assert j["locked"] is False
        assert j["start_equity"] == 70.0
        assert app.state.fsm.trading_enabled is True


def test_position_manager_no_premature_be_before_tp1_then_tp1_rf_tp2_lock() -> None:
    pm = PositionAutoManager()
    # Entry 3700, SL 3692 (risk=8), TP1=3709.6 (1.2R), TP2=3716 (2.0R), TP3=3724 (3.0R)
    # At +0.5R (3704.0 < min_be_r=1.0): MUST NOT move SL to BE prematurely!
    act_05r = pm.evaluate_position_v2(
        10, 3700.0, 3692.0, 3724.0, 1, 3704.0,
        volume_cents=100, min_volume=100, be_buffer=0.25,
        auto_be=True, trailing=False, partial_tp1=True,
        tp1_price=3709.6, tp2_price=3716.0, tp3_price=3724.0,
    )
    assert act_05r.new_sl is None
    assert act_05r.close_half is False

    # At +1.0R (3708.0 >= min_be_r=1.0, matching backtest parity): MUST move SL to Risk-Free (3700.25)
    act_tp1 = pm.evaluate_position_v2(
        10, 3700.0, 3692.0, 3724.0, 1, 3708.0,
        volume_cents=100, min_volume=100, be_buffer=0.25,
        auto_be=True, trailing=False, partial_tp1=True,
        tp1_price=3709.6, tp2_price=3716.0, tp3_price=3724.0,
    )
    assert act_tp1.new_sl == 3700.25
    assert act_tp1.reason == "TP1_RISK_FREE"

    # Once TP2 is touched (3716.2 >= 3716.0): MUST lock SL up to TP1 (3709.6)
    act_tp2 = pm.evaluate_position_v2(
        10, 3700.0, 3700.25, 3724.0, 1, 3716.2,
        volume_cents=100, min_volume=100, be_buffer=0.25,
        auto_be=True, trailing=False, partial_tp1=True,
        tp1_price=3709.6, tp2_price=3716.0, tp3_price=3724.0,
    )
    assert act_tp2.new_sl == 3709.6
    assert act_tp2.reason == "TP2_LOCK_TP1"


def test_gold_anti_chasing_blocks_tops_and_emits_tp3() -> None:
    strat = UnifiedConfluenceStrategy()
    prev = _feat(low=2649.5, close=2650.5)

    # Valid non-extended FVG+Sweep+HTF setup passes and sets tp1 < tp2 < tp3
    ev_ok = strat.evaluate(_feat(), prev, news_blocked=False, timeframe="5m", symbol="XAUUSD")
    assert ev_ok.direction == 1
    assert ev_ok.entry_price < ev_ok.tp1_price < ev_ok.tp2_price < ev_ok.tp3_price

    # Extended top breakout candle (bb_pos=+0.95, rsi14=74, huge body=7.0 > 1.15*ATR) MUST be blocked!
    ev_top = strat.evaluate(
        _feat(open=2650.0, close=2657.0, high=2657.5, bb_pos=0.95, rsi14=74.0, bos_dir=1, fvg_dir=0, sweep_dir=0, donchian_break=1),
        prev,
        news_blocked=False,
        timeframe="15m",
        symbol="XAUUSD",
    )
    assert ev_top.direction == 0


def test_single_lot_auto_trade_targets_tp3_on_5m_xauusd(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr("api.server.check_rollover_blackout", lambda _dt: SimpleNamespace(allowed=True, reason="OK"))
    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        LICENSE_ENFORCE=False,
        DB_PATH=str(tmp_path / "demo_tp3.db"),
        TELEGRAM_ADMIN_ID="805602761",
        TELEGRAM_BOT_TOKEN="",
        TELEGRAM_WEBHOOK_SECRET="s" * 32,
        BROKER_MASTER_KEY="test-master-key-32-bytes-minimum!",
        JWT_SECRET="test-jwt-secret-32-bytes-minimum!",
        AUTO_TRADE_LOT_SIZE=0.01,
        AUTO_TRADE_TIMEFRAMES=("5m", "15m"),
        CTRADER_ACCOUNT_MODE="HEDGING",
    )
    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)

    submitted_reqs: list[SimpleNamespace] = []

    class _MockRpcAd:
        connected = True
        reconciled = True
        symbol_specs = {"XAUUSD": SimpleNamespace(lot_size=10_000, step_volume=100, min_volume=100, digits=2)}

        def get_open_positions(self):
            return []

        def get_equity(self) -> float:
            return 1000.0

        async def submit_market_order_rpc(self, req):
            submitted_reqs.append(req)
            return {"ok": True}

    def _fake_eval(self, cur, prev, **kwargs):
        from core.quant_brain.unified_strategy import UnifiedEvaluation

        return UnifiedEvaluation(
            strategy_id="PIP_UNIFIED",
            symbol="XAUUSD",
            timeframe=kwargs.get("timeframe", "5m"),
            ts_ms=cur.ts_ms,
            direction=1,
            confluence_score=86.0,
            agreeing_modules=3,
            regime="TRENDING",
            session="NEWYORK",
            is_killzone=True,
            htf_1h_trend=1,
            htf_4h_trend=1,
            macro_bias=10.0,
            news_guard_ok=True,
            entry_price=3700.0,
            sl_price=3692.0,
            tp1_price=3709.6,
            tp2_price=3716.0,
            tp3_price=3724.0,
            rr_ratio=3.0,
            filter_reason=None,
            reasons=["Test 5m setup"],
            modules=[],
        )

    monkeypatch.setattr("core.quant_brain.unified_strategy.UnifiedConfluenceStrategy.evaluate", _fake_eval)

    t0 = 1_797_100_000_000
    bars_5m = [Bar(t0 + i * 300_000, 3700.0, 3702.0, 3698.0, 3700.5, 50.0, "5m") for i in range(240)]
    with TestClient(app) as client:
        app.state.adapter = _MockRpcAd()
        app.state.fsm.mark_reconciled()
        app.state.control_state["shadow"] = False
        app.state.control_state["auto_trade"] = True
        app.state.market_data.load_bars_batch("XAUUSD", "5m", bars_5m)
        repo.set_state(app.state.db, "strategy_modes", {"PIP_UNIFIED": "LIVE"})
        repo.set_state(app.state.db, "user_approved_live_tfs", ["5m"])

        client.portal.call(app.state.on_bar_closed, "XAUUSD", Bar(bars_5m[-1].ts_ms + 300_000, 3700.0, 3701.0, 3699.0, 3700.5, 40.0, "5m"))
        import time

        for _ in range(30):
            if submitted_reqs:
                break
            time.sleep(0.05)

        assert len(submitted_reqs) == 1
        req = submitted_reqs[0]
        assert req.symbol == "XAUUSD"
        assert req.take_profit == 3724.0  # 0.01 lot MUST target TP3, not TP1!
        assert req.leg_tag == "SINGLE"
        props = quant_repo.list_trade_proposals(app.state.db, limit=5)
        assert props[0]["tp3_price"] == 3724.0
