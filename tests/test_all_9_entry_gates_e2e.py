"""Comprehensive E2E verification of all 9 PIP Core 5.3 entry gates."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.auth_tma import create_session_jwt
from api.server import create_app
from config.settings import Settings
from core.adaptive_capital import compute_adaptive_capital_profile
from core.microstructure import (
    check_opening_range_blackout,
    check_rollover_blackout,
    check_triple_swap_guard,
    check_weekend_guard,
)
from core.models import Bar, Signal
from core.portfolio_risk import OpenExposure, PortfolioRiskManager
from core.prop_guard import PropFirmCircuitBreaker
from core.quant_brain.feature_engine import QuantFeatureBar
from core.quant_brain.online_learner import OnlineAdaptiveLearner, TradeMistakeFingerprint
from core.quant_brain.unified_strategy import UnifiedConfluenceStrategy, UnifiedEvaluation
from core.reward_engine import RewardSelfCorrectionEngine
from core.risk_engine import RiskEngine
from storage import repositories as repo


def _make_feat(**kw: Any) -> QuantFeatureBar:
    base: dict[str, Any] = dict(
        idx=250,
        ts_ms=1760000000000,
        open=3999.0,
        high=4001.0,
        low=3998.5,
        close=4000.0,
        volume=100.0,
        utc_hour=8,
        utc_minute=30,
        day_of_week=2,
        session="LONDON",
        is_killzone=True,
        ema20=3999.0,
        ema50=3996.0,
        ema200=3988.0,
        ema_trend=1,
        rsi14=50.0,
        atr14=4.0,
        atr_pct=0.10,
        adx14=28.0,
        chop14=42.0,
        ker10=0.5,
        bb_pos=-0.2,
        donchian_break=0,
        sweep_dir=1,
        bos_dir=1,
        fvg_dir=0,
        fvg_retest_dir=1,
        regime="TRENDING",
        htf_1h_trend=1,
        htf_4h_trend=1,
        htf_d1_trend=1,
        htf_15m_trend=1,
        htf_1h_warm=True,
        htf_4h_warm=True,
        htf_d1_warm=True,
        htf_15m_warm=True,
        mtf_consensus_score=75.0,
        range_pos=0.20,
        range_zone="DISCOUNT",
        is_mid_range=False,
        near_sr_dir=1,
        wick_ratio_lower=0.45,
        safe_sl_long=3997.0,
        safe_sl_short=4003.0,
        structure_state="BULLISH",
        atr_avg_60=4.0,
    )
    base.update(kw)
    return QuantFeatureBar(**base)


def _fire_15m_and_wait(client: TestClient, app: Any, bar: Bar, timeout_s: float = 1.5) -> None:
    client.portal.call(app.state.on_bar_closed, "XAUUSD", bar)
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if app.state.last_auto_trade_skip_reason is not None:
            return
        time.sleep(0.03)


def _make_base_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> tuple[Any, str, dict[str, str]]:
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    sec = "g" * 32
    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        LICENSE_ENFORCE=False,
        DB_PATH=str(tmp_path / f"demo_{name}.db"),
        TELEGRAM_ADMIN_ID="805602761",
        TELEGRAM_BOT_TOKEN="",
        TELEGRAM_WEBHOOK_SECRET=sec,
        BROKER_MASTER_KEY="0123456789abcdef0123456789abcdef",
        JWT_SECRET=sec,
        CTRADER_CLIENT_ID="",
        CTRADER_CLIENT_SECRET="",
    )
    app = create_app(settings=cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)
    tok = create_session_jwt(805602761, sec, ttl_sec=900)
    return app, tok, {"Authorization": f"Bearer {tok}"}


def _load_warmed_xau_bars(app: Any) -> int:
    t0 = 1_760_000_000_000
    m15 = [Bar(t0 + i * 900_000, 3998.0 + (i % 4) * 0.2, 4001.0, 3997.0, 4000.0, 100.0, "15m") for i in range(240)]
    last_ts = m15[-1].ts_ms
    h4 = [Bar(last_ts - (60 - i) * 14_400_000, 3950.0 + i * 0.6, 3953.0 + i * 0.6, 3948.0 + i * 0.6, 3951.0 + i * 0.6, 500.0, "4H") for i in range(60)]
    d1 = [Bar(last_ts - (60 - i) * 86_400_000, 3800.0 + i * 2.5, 3805.0 + i * 2.5, 3798.0 + i * 2.5, 3802.0 + i * 2.5, 2000.0, "1D") for i in range(60)]
    app.state.market_data.load_bars_15m(m15, symbol="XAUUSD")
    app.state.market_data.load_bars_batch("XAUUSD", "4H", h4)
    app.state.market_data.load_bars_batch("XAUUSD", "1D", d1)
    return last_ts


def _patch_uni_pass(monkeypatch: pytest.MonkeyPatch, *, score: float = 84.0, sl_price: float = 3997.0) -> None:
    def _fake(self: Any, cur: Any, prev: Any, **kw: Any) -> UnifiedEvaluation:
        return UnifiedEvaluation(
            strategy_id="PIP_UNIFIED",
            symbol="XAUUSD",
            timeframe=kw.get("timeframe", "15m"),
            ts_ms=cur.ts_ms,
            direction=1,
            confluence_score=score,
            agreeing_modules=3,
            regime="TRENDING",
            session="LONDON",
            is_killzone=True,
            htf_1h_trend=1,
            htf_4h_trend=1,
            htf_d1_trend=1,
            macro_bias=10.0,
            news_guard_ok=True,
            entry_price=4000.0,
            sl_price=sl_price,
            tp1_price=4004.5,
            tp2_price=4006.6,
            tp3_price=4009.0,
            rr_ratio=3.0,
            filter_reason=None,
            reasons=["E2E Gate Test"],
            modules=[],
        )

    monkeypatch.setattr("core.quant_brain.unified_strategy.UnifiedConfluenceStrategy.evaluate", _fake)


def test_gates_1_2_3_server_control_adapter_strategy_and_htf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("api.server.check_rollover_blackout", lambda _dt: SimpleNamespace(allowed=True, reason="OK"))
    app, _tok, _hdr = _make_base_app(tmp_path, monkeypatch, "g123")
    _patch_uni_pass(monkeypatch)
    submitted: list[Any] = []

    class _MockAd:
        connected = True
        reconciled = True
        symbol_specs = {"XAUUSD": SimpleNamespace(lot_size=10_000, step_volume=100, min_volume=100, digits=2)}

        def get_open_positions(self) -> list[Any]:
            return []

        def get_equity(self) -> float:
            return 55.0

        def submit_two_leg_entry(self, *args: Any) -> list[str]:
            submitted.append(args)
            return ["AT-S1"]

    with TestClient(app) as client:
        # Gate 3b: HTF_NOT_WARMED_UP when only 240 x 15m bars loaded (no 4H/1D)
        t0 = 1_760_000_000_000
        m15_only = [Bar(t0 + i * 900_000, 3999.0, 4001.0, 3998.0, 4000.0, 100.0, "15m") for i in range(240)]
        app.state.market_data.load_bars_15m(m15_only, symbol="XAUUSD")
        app.state.adapter = _MockAd()
        app.state.fsm.mark_reconciled()
        repo.set_state(app.state.db, "strategy_modes", {"PIP_UNIFIED": "LIVE"})
        repo.set_state(app.state.db, "user_approved_live_tfs", ["15m"])
        repo.set_state(app.state.db, "iterative_training_report_2020", {})
        app.state.control_state.update({"auto_trade": True, "shadow": False, "paused": False})
        seq = 1
        app.state.last_auto_trade_skip_reason = None
        _fire_15m_and_wait(client, app, Bar(m15_only[-1].ts_ms + seq * 900_000, 3999.0, 4001.0, 3998.0, 4000.0, 50.0, "15m"))
        assert app.state.last_auto_trade_skip_reason == "HTF_NOT_WARMED_UP"

        # Now warm 4H/1D bars
        last_ts = _load_warmed_xau_bars(app)

        # Gate 1a: AUTO_TRADE_OFF
        seq += 1
        app.state.control_state.update({"auto_trade": False, "shadow": False, "paused": False})
        app.state.last_auto_trade_skip_reason = None
        _fire_15m_and_wait(client, app, Bar(last_ts + seq * 900_000, 3999.0, 4001.0, 3998.0, 4000.0, 50.0, "15m"))
        assert app.state.last_auto_trade_skip_reason == "AUTO_TRADE_OFF"

        # Gate 1b: PAUSED
        seq += 1
        app.state.control_state.update({"auto_trade": True, "shadow": False, "paused": True})
        app.state.last_auto_trade_skip_reason = None
        _fire_15m_and_wait(client, app, Bar(last_ts + seq * 900_000, 3999.0, 4001.0, 3998.0, 4000.0, 50.0, "15m"))
        assert app.state.last_auto_trade_skip_reason == "PAUSED"

        # Gate 1c: SHADOW_MODE
        seq += 1
        app.state.control_state.update({"auto_trade": True, "shadow": True, "paused": False})
        app.state.last_auto_trade_skip_reason = None
        _fire_15m_and_wait(client, app, Bar(last_ts + seq * 900_000, 3999.0, 4001.0, 3998.0, 4000.0, 50.0, "15m"))
        assert app.state.last_auto_trade_skip_reason == "SHADOW_MODE"

        # Gate 3a: STRATEGY_SHADOW
        seq += 1
        app.state.control_state.update({"auto_trade": True, "shadow": False, "paused": False})
        repo.set_state(app.state.db, "strategy_modes", {"PIP_UNIFIED": "SHADOW"})
        app.state.last_auto_trade_skip_reason = None
        _fire_15m_and_wait(client, app, Bar(last_ts + seq * 900_000, 3999.0, 4001.0, 3998.0, 4000.0, 50.0, "15m"))
        assert app.state.last_auto_trade_skip_reason == "STRATEGY_SHADOW"
        repo.set_state(app.state.db, "strategy_modes", {"PIP_UNIFIED": "LIVE"})

        # Gate 2a: NO_BROKER_ADAPTER
        seq += 1
        app.state.adapter = None
        app.state.last_auto_trade_skip_reason = None
        _fire_15m_and_wait(client, app, Bar(last_ts + seq * 900_000, 3999.0, 4001.0, 3998.0, 4000.0, 50.0, "15m"))
        assert app.state.last_auto_trade_skip_reason == "NO_BROKER_ADAPTER"

        # Gate 2b: NOT_RECONCILED
        seq += 1
        app.state.adapter = _MockAd()
        app.state.fsm.halt_trading()
        app.state.last_auto_trade_skip_reason = None
        _fire_15m_and_wait(client, app, Bar(last_ts + seq * 900_000, 3999.0, 4001.0, 3998.0, 4000.0, 50.0, "15m"))
        assert app.state.last_auto_trade_skip_reason == "NOT_RECONCILED"
        assert len(submitted) == 0


def test_gate_4_signal_quality_filters() -> None:
    uni = UnifiedConfluenceStrategy(blocked_sessions=("NEWYORK",), blocked_hours=(12,), min_confirmations=3, min_confluence_score=65.0)
    prev = _make_feat(low=3998.0)

    assert uni.evaluate(_make_feat(session="NEWYORK"), prev).filter_reason == "SESSION_BLOCKED:NEWYORK"
    assert uni.evaluate(_make_feat(utc_hour=12), prev).filter_reason == "BLOCKED_UTC_HOUR:12"
    assert uni.evaluate(_make_feat(is_mid_range=True, range_pos=0.50, sweep_dir=0, flag_dir=0), prev).filter_reason.startswith("MID_RANGE_BLOCKED")
    assert uni.evaluate(_make_feat(htf_d1_trend=-1, htf_4h_trend=1), prev).filter_reason.startswith("MTF_D1_4H_MISALIGNED")
    assert uni.evaluate(_make_feat(near_sr_dir=0, sweep_dir=0, fvg_retest_dir=0, bos_dir=0, structure_state="RANGING"), prev).filter_reason.startswith("LOW_CONFLUENCE_MODULES")
    assert uni.evaluate(_make_feat(near_sr_dir=0, ema_trend=0, sweep_dir=1, fvg_retest_dir=1, bos_dir=1), prev).filter_reason.startswith("SINGLE_FACTOR_CLUSTER")
    assert uni.evaluate(_make_feat(), prev, news_blocked=True, news_reason="NEWS_TIER1").filter_reason == "NEWS_TIER1"


def test_gate_5_market_time_microstructure_guards() -> None:
    # London open 08:00 Europe/London in winter == 08:00 UTC
    assert check_opening_range_blackout(datetime(2026, 1, 7, 8, 5, tzinfo=timezone.utc)).allowed is False
    # Rollover 17:00 ET in winter == 22:00 UTC
    assert check_rollover_blackout(datetime(2026, 1, 7, 22, 0, tzinfo=timezone.utc)).allowed is False
    # Triple swap Wed 16:00 ET (21:00 UTC) when triple cost > 15% of risk_money
    assert check_triple_swap_guard(datetime(2026, 1, 7, 21, 0, tzinfo=timezone.utc), 1, swap_long=-2.0, swap_short=0.0, rollover_3days_weekday=2, risk_money=3.0).allowed is False
    # Weekend Friday 20:00 UTC
    assert check_weekend_guard(datetime(2026, 1, 9, 20, 0, tzinfo=timezone.utc), "PIP_UNIFIED", is_new_entry=True).allowed is False


def test_gate_6_prop_guard_55_usd_daily_loss_max_dd_and_20_target() -> None:
    cb = PropFirmCircuitBreaker(max_daily_loss_pct=2.5, max_dd_pct=8.0, daily_profit_target_usd=20.0, daily_profit_target_mode="HARD_STOP")
    st0 = cb.evaluate("2026-12-31", 55.0)
    assert st0.effective_daily_limit_usd == pytest.approx(1.38, abs=0.01)
    assert st0.effective_dd_limit_usd == pytest.approx(4.40, abs=0.01)

    # Single -$3 loss breaches DAILY_LOSS ($1.38) immediately on $55
    st_dl = cb.evaluate("2026-12-31", 52.0)
    assert st_dl.locked is True and st_dl.breach_kind == "DAILY_LOSS"

    # Max DD breach
    cb_dd = PropFirmCircuitBreaker(max_daily_loss_pct=20.0, max_dd_pct=8.0)
    cb_dd.evaluate("2026-12-31", 55.0)
    st_dd = cb_dd.evaluate("2026-12-31", 50.0)
    assert st_dd.locked is True and st_dd.breach_kind == "MAX_DD"

    # Daily profit target $20 TRAIL_LOCK -> 0.5x risk_scale_multiplier
    cb_tp = PropFirmCircuitBreaker(max_daily_loss_pct=2.5, max_dd_pct=8.0, daily_profit_target_usd=20.0, daily_profit_target_mode="TRAIL_LOCK")
    cb_tp.evaluate("2026-12-31", 100.0)
    st_tp = cb_tp.evaluate("2026-12-31", 121.0)
    assert st_tp.daily_target_reached is True
    assert st_tp.risk_scale_multiplier == pytest.approx(0.5)


def test_gates_7_8_9_reward_mistake_capital_risk_and_concurrency() -> None:
    # Gate 7: Reward quarantined hour & Mistake Memory block
    rw = RewardSelfCorrectionEngine()
    for _ in range(3):
        rw.record_trade(strategy_id="PIP_UNIFIED", r_multiple=-0.9, mae_r=-0.9, mfe_r=0.1, entry_utc_hour=16)
    assert 16 in rw.get_adjustments().quarantined_hours
    assert rw.get_adjustments().confluence_offset > 0.0

    ol = OnlineAdaptiveLearner()
    for _ in range(3):
        ol.record_trade_fingerprint(TradeMistakeFingerprint("PIP_UNIFIED", "LONDON", "TRENDING", "DISCOUNT", "NORMAL", r_multiple=-1.0))
    ok_mm, mult_mm, rsn_mm = ol.check_entry_veto("PIP_UNIFIED", "LONDON", "TRENDING", "DISCOUNT", "NORMAL")
    assert ok_mm is False and mult_mm == 0.0 and rsn_mm is not None and "MISTAKE_MEMORY_BLOCK" in rsn_mm

    # Gate 8: $55 MICRO capital cap + RiskEngine stale quote & cost ratio
    acp_bad = compute_adaptive_capital_profile(equity=55.0, symbol="XAUUSD", sl_dist=6.0)
    assert acp_bad.allowed is False and "MICRO_SL_EXCEEDS_CAPITAL_CAP" in (acp_bad.reject_reason or "")
    acp_ok = compute_adaptive_capital_profile(equity=55.0, symbol="XAUUSD", sl_dist=3.0)
    assert acp_ok.allowed is True
    now_ms = time.time() * 1000.0
    rk_stale = RiskEngine(max_quote_age_sec=10.0, max_cost_r=acp_ok.max_cost_r).evaluate(
        symbol="XAUUSD", direction=1, entry_price=4000.0, sl_price=3997.0, equity=55.0,
        requested_risk_pct=acp_ok.est_risk_pct, spread_usd=0.25, quote_ts_ms=now_ms - 15_000.0, enforce_quote_age=True,
    )
    assert rk_stale.approved is False and rk_stale.reason == "STALE_QUOTE"
    rk_ok = RiskEngine(max_quote_age_sec=10.0, max_cost_r=acp_ok.max_cost_r).evaluate(
        symbol="XAUUSD", direction=1, entry_price=4000.0, sl_price=3997.0, equity=55.0,
        requested_risk_pct=acp_ok.est_risk_pct, spread_usd=0.25, quote_ts_ms=now_ms - 1_000.0, enforce_quote_age=True,
    )
    assert rk_ok.approved is True

    # Gate 9: Anti-hedge & Pyramid wait Risk-Free
    prm = PortfolioRiskManager(max_portfolio_heat_pct=3.0, max_symbol_heat_pct=1.5, max_usd_exposure_pct=2.0)
    sig_buy = Signal("PIP_UNIFIED", "XAUUSD", 1, "U", 4000.0, 3997.0, 4004.5, 4006.6, 1)
    assert prm.evaluate(sig_buy, 0.5, [OpenExposure("XAUUSD", "LIVE", -1, 0.5)]).reason == "NO_HEDGE_OPPOSITE_OPEN"
    assert prm.evaluate(sig_buy, 0.5, [OpenExposure("XAUUSD", "LIVE", 1, 0.5, is_risk_free=False)], require_risk_free_for_pyramid=True).reason == "PYRAMID_WAIT_RISK_FREE"
