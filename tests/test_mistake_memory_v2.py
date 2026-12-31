"""Tests for Active Mistake-Memory Gate, PositionAutoManager v3 min_be_r & Scalp v2 payoff ratio."""
from __future__ import annotations

from core.position_manager import PositionAutoManager
from core.quant_brain.feature_engine import QuantFeatureBar
from core.quant_brain.online_learner import OnlineAdaptiveLearner, TradeMistakeFingerprint
from core.quant_brain.scalp_strategy import GoldScalpStrategy


def test_active_mistake_memory_blocks_repeating_loss_and_resets() -> None:
    ol = OnlineAdaptiveLearner()
    for _ in range(3):
        ol.record_trade_fingerprint(
            TradeMistakeFingerprint(
                strategy_id="PIP_SCALP",
                session="LONDON",
                regime="RANGING",
                range_zone="MID_RANGE",
                spread_bucket="HIGH",
                mae_r=-1.0,
                mfe_r=1.3,
                r_multiple=-0.9,
            )
        )
    allowed, mult, reason = ol.check_entry_veto("PIP_SCALP", "LONDON", "RANGING", "MID_RANGE", "HIGH")
    assert allowed is False
    assert mult == 0.0
    assert reason is not None and "MISTAKE_MEMORY_BLOCK" in reason

    insights = ol.get_mistake_insights()
    assert len(insights["blocked_patterns"]) == 1
    assert any("EARLY_EXIT_LEAK" in ls for ls in insights["lessons"])

    # Export/load preserves memory
    ol2 = OnlineAdaptiveLearner()
    ol2.load_state(ol.export_state())
    allowed2, _, _ = ol2.check_entry_veto("PIP_SCALP", "LONDON", "RANGING", "MID_RANGE", "HIGH")
    assert allowed2 is False

    # Reset restores entry permission
    assert ol2.reset_mistake_memory() >= 1
    allowed3, mult3, _ = ol2.check_entry_veto("PIP_SCALP", "LONDON", "RANGING", "MID_RANGE", "HIGH")
    assert allowed3 is True and mult3 == 1.0


def test_position_manager_no_premature_be_before_1r() -> None:
    pm = PositionAutoManager()
    # Entry 2500, SL 2495 (1R = 5.0). At 2501 (+0.2R), MUST NOT move SL to BE!
    act_early = pm.evaluate_position_v2(
        1, 2500.0, 2495.0, 2515.0, 1, 2501.0,
        volume_cents=100, min_volume=100, atr=3.0, be_buffer=0.35,
        auto_be=True, trailing=True, partial_tp1=True, tp1_price=2508.0, min_be_r=1.0,
    )
    assert act_early.new_sl is None

    # At 2505.5 (+1.1R >= min_be_r=1.0, before TP1 2508.0), BE activates to match backtest parity (no premature partial close!)
    act_mid = pm.evaluate_position_v2(
        1, 2500.0, 2495.0, 2515.0, 1, 2505.5,
        volume_cents=100, min_volume=100, atr=3.0, be_buffer=0.35,
        auto_be=True, trailing=True, partial_tp1=True, tp1_price=2508.0, min_be_r=1.0,
    )
    assert act_mid.new_sl == 2500.35
    assert act_mid.close_half is False

    # Once TP1 (2508.0) is hit, SL stays >= BE cleanly!
    act_be = pm.evaluate_position_v2(
        1, 2500.0, 2500.35, 2515.0, 1, 2508.2,
        volume_cents=100, min_volume=100, atr=3.0, be_buffer=0.35,
        auto_be=True, trailing=True, partial_tp1=True, tp1_price=2508.0, min_be_r=1.0,
    )
    assert act_be.new_sl is None or act_be.new_sl >= 2500.35


def _sample_feat(**overrides) -> QuantFeatureBar:
    base = dict(
        idx=250, ts_ms=1_700_000_000_000, open=2500.0, high=2502.0, low=2499.0, close=2501.5, volume=100.0,
        utc_hour=14, day_of_week=2, session="NEWYORK", is_killzone=True,
        ema20=2500.0, ema50=2495.0, ema200=2485.0, ema_trend=1,
        rsi14=52.0, atr14=3.0, atr_pct=0.12, adx14=24.0, chop14=45.0, ker10=0.5,
        bb_pos=0.1, donchian_break=0, sweep_dir=1, bos_dir=0, fvg_dir=0,
        regime="TRENDING", htf_1h_trend=1, htf_4h_trend=1,
        range_pos=0.50, range_zone="MID_RANGE", is_mid_range=True,
        wick_sweep_dir=1, safe_sl_long=2497.5, safe_sl_short=2504.0,
        wick_ratio_lower=0.50, htf_15m_trend=1, htf_15m_warm=True, mtf_consensus_score=80.0,
    )
    base.update(overrides)
    return QuantFeatureBar(**base)


def test_scalp_v2_blocks_mid_range_and_enforces_positive_payoff() -> None:
    strat = GoldScalpStrategy()
    prev = _sample_feat(low=2499.0, close=2500.0)
    mid_feat = _sample_feat(range_pos=0.50, range_zone="MID_RANGE", is_mid_range=True, near_sr_dir=0)
    ev_mid = strat.evaluate(mid_feat, prev, spread_pts=0.10)
    assert ev_mid.direction == 0
    assert "MID_RANGE_BLOCKED" in (ev_mid.filter_reason or "")

    disc_feat = _sample_feat(range_pos=0.20, range_zone="DISCOUNT", is_mid_range=False, near_sr_dir=1)
    ev_ok = strat.evaluate(disc_feat, prev, spread_pts=0.10)
    assert ev_ok.direction == 1
    sl_d = ev_ok.entry_price - ev_ok.sl_price
    tp1_d = ev_ok.tp1_price - ev_ok.entry_price
    assert sl_d > 0
    assert tp1_d / sl_d >= 1.55  # Fixed payoff ratio (was 0.65R!)
