"""Required acceptance unit tests for PIP Core 5.3 Quantitative & Execution Upgrade (Phases 0-4)."""
from __future__ import annotations

import math

from backtest.iterative_trainer_2020 import (
    HorizonPolicy,
    SimTrade,
    _diagnose_and_refine,
    _passes_dual_pf,
    _should_accept_candidate,
    _simulate_single_trade_causal,
    evaluate_graduation_gates,
    run_1000_monte_carlo_backtests,
)
from core.models import Bar
from core.position_manager import PositionAutoManager
from core.quant_brain.feature_engine import QuantFeatureBar, extract_quant_features
from core.quant_brain.meta_veto_filter import MetaVetoFilter, extract_meta_features
from core.quant_brain.online_learner import OnlineAdaptiveLearner, TradeMistakeFingerprint
from core.quant_brain.range_sweep_strategy import RangeSweepStrategy
from core.quant_brain.scalp_strategy import GoldScalpStrategy
from core.quant_brain.swing_strategy import GoldSwingStrategy
from core.quant_brain.unified_strategy import UnifiedConfluenceStrategy


def _feat(**ov) -> QuantFeatureBar:
    base = dict(
        idx=250,
        ts_ms=1_700_000_000_000,
        open=2500.0,
        high=2502.0,
        low=2499.0,
        close=2501.0,
        volume=100.0,
        utc_hour=14,
        day_of_week=2,
        session="NEWYORK",
        is_killzone=True,
        ema20=2500.0,
        ema50=2495.0,
        ema200=2485.0,
        ema_trend=1,
        rsi14=55.0,
        atr14=4.0,
        atr_pct=0.16,
        adx14=24.0,
        chop14=45.0,
        ker10=0.5,
        bb_pos=0.3,
        donchian_break=0,
        sweep_dir=0,
        bos_dir=0,
        fvg_dir=0,
        regime="TRENDING",
        htf_1h_trend=1,
        htf_4h_trend=1,
        htf_d1_trend=1,
        htf_1h_warm=True,
        htf_4h_warm=True,
        htf_d1_warm=True,
        range_pos=0.30,
        range_zone="DISCOUNT",
        is_mid_range=False,
        safe_sl_long=2496.0,
        safe_sl_short=2506.0,
    )
    base.update(ov)
    return QuantFeatureBar(**base)


def test_be_buffer_is_non_negative_in_simulator() -> None:
    # Bar 0: entry at 2500, SL 2495 (sl_dist=5.0)
    # Bar 1: pushes up to 2507 (+1.4R >= min_be_r=1.0R) -> activates BE at 2500 + be_buf
    # Bar 2: drops back to 2499 -> stops out at BE with net_r >= 0.0 and tag == "RISK_FREE"
    f0 = _feat(ts_ms=1000, high=2501.0, low=2499.0, close=2500.0)
    f1 = _feat(ts_ms=2000, high=2507.0, low=2499.5, close=2506.0)
    f2 = _feat(ts_ms=3000, high=2506.0, low=2499.0, close=2500.0)
    tr, _ = _simulate_single_trade_causal(
        [f0, f1, f2], 0, 1, 2500.0, 2495.0, 2508.0, 2512.0, 2516.0,
        min_be_r=1.0, cost_pts=0.40, max_hold_bars=10,
        session="NEWYORK", regime="TRENDING", range_zone="DISCOUNT",
        utc_hour=14, setup="TEST", partial_tp1_pct=0.0, be_buffer_mult=1.15, min_be_buffer_pts=0.30,
    )
    assert tr is not None
    assert tr.exit_reason == "RISK_FREE"
    assert tr.net_r >= 0.0


def test_partial_tp1_math_exactness() -> None:
    sl_dist = 5.0
    cost_pts = 0.40
    cost_r = cost_pts / sl_dist
    be_buf = max(0.30, cost_pts * 1.15)
    f0 = _feat(ts_ms=1000, high=2501.0, low=2499.0, close=2500.0)
    f1 = _feat(ts_ms=2000, high=2505.5, low=2499.5, close=2504.0)  # hits TP1=2505.0 (1.0R) & min_be_r=1.0
    f2 = _feat(ts_ms=3000, high=2504.0, low=2499.0, close=2500.0)  # stops remainder at BE
    tr, _ = _simulate_single_trade_causal(
        [f0, f1, f2], 0, 1, 2500.0, 2495.0, 2505.0, 2510.0, 2515.0,
        min_be_r=1.0, cost_pts=cost_pts, max_hold_bars=10,
        session="NEWYORK", regime="TRENDING", range_zone="DISCOUNT",
        utc_hour=14, setup="TEST", partial_tp1_pct=0.40, be_buffer_mult=1.15, min_be_buffer_pts=0.30,
    )
    assert tr is not None
    expected = round(0.40 * (1.0 - cost_r) + 0.60 * (be_buf / sl_dist - cost_r), 4)
    assert tr.exit_reason == "TP1_PARTIAL+RISK_FREE"
    assert abs(tr.net_r - expected) < 1e-4


def test_no_double_partial_in_hedging_mode() -> None:
    pm = PositionAutoManager()
    # Split leg (L2) MUST NOT trigger partial close even with partial_tp1=True
    act = pm.evaluate_position_v2(
        101, 2500.0, 2495.0, 2515.0, 1, 2509.0,
        volume_cents=200, min_volume=100, atr=3.0, be_buffer=0.35,
        auto_be=True, trailing=False, partial_tp1=True,
        tp1_price=2508.0, min_be_r=1.0, partial_close_ratio=0.40, is_split_leg=True,
    )
    assert act.close_half is False
    assert act.close_ratio == 0.0
    assert act.new_sl is not None  # Still moves SL to BE cleanly!

    # Single leg (S1) with sufficient volume DOES trigger exact partial ratio
    act_s = pm.evaluate_position_v2(
        102, 2500.0, 2495.0, 2515.0, 1, 2509.0,
        volume_cents=400, min_volume=100, atr=3.0, be_buffer=0.35,
        auto_be=True, trailing=False, partial_tp1=True,
        tp1_price=2508.0, min_be_r=1.0, partial_close_ratio=0.35, is_split_leg=False,
    )
    assert act_s.close_half is True
    assert abs(act_s.close_ratio - 0.35) < 1e-4


def test_fvg_retest_not_impulse() -> None:
    t0 = 1_700_000_000_000
    bars: list[Bar] = []
    # 215 flat warmup bars around 2000
    for i in range(215):
        bars.append(Bar(t0 + i * 900_000, 2000.0, 2001.5, 1998.5, 2000.5, 100.0, "15m"))
    # Impulse creates large bullish FVG: bar 214 high=2001.5, bar 216 low=2004.0
    bars.append(Bar(t0 + 215 * 900_000, 2001.0, 2005.5, 2000.5, 2005.0, 200.0, "15m"))
    bars.append(Bar(t0 + 216 * 900_000, 2005.0, 2008.0, 2004.0, 2007.5, 200.0, "15m"))
    # Retest bar pulls back into [2001.5, 2004.0] and closes bullish >= 2001.5
    bars.append(Bar(t0 + 217 * 900_000, 2004.0, 2006.0, 2002.5, 2005.5, 150.0, "15m"))

    feats = extract_quant_features(bars)
    by_ts = {f.ts_ms: f for f in feats}
    f_imp = by_ts[bars[216].ts_ms]
    f_ret = by_ts[bars[217].ts_ms]
    assert f_imp.fvg_dir == 1
    assert f_imp.fvg_retest_dir == 0  # MUST NOT fire on impulse creation bar!
    assert f_ret.fvg_retest_dir == 1  # MUST fire on genuine retest bar!


def test_session_breakout_fires_on_donchian_break() -> None:
    strat = UnifiedConfluenceStrategy()
    prev = _feat(close=2500.0, low=2499.0)
    cur = _feat(
        session="NEWYORK",
        donchian_break=1,
        htf_1h_trend=1,
        bb_pos=0.88,
        rsi14=62.0,
        adx14=24.0,
        chop14=46.0,
        open=2500.0,
        close=2502.5,
    )
    ev = strat.evaluate(cur, prev, timeframe="15m", symbol="XAUUSD")
    sb = next(m for m in ev.modules if m.module == "SESSION_BREAKOUT")
    assert sb.direction == 1


def test_stratified_monte_carlo_tiers() -> None:
    trades = [
        SimTrade(
            ts_ms=i * 1000, exit_ts_ms=(i + 1) * 1000, direction=1,
            entry=2500.0, sl=2495.0, sl_dist=5.0,
            exit_r=(1.8 if i % 2 == 0 else -1.0),
            net_r=(1.7 if i % 2 == 0 else -1.05),
            mae_r=-0.3, mfe_r=1.9, session="NEWYORK", regime="TRENDING",
            range_zone="DISCOUNT", utc_hour=14, setup="TEST", exit_reason="TP3",
        )
        for i in range(60)
    ]
    mc = run_1000_monte_carlo_backtests(trades, runs=150, max_single_risk_pct=3.0, risk_pct=1.0)
    tiers = mc["by_account_tier"]
    assert set(tiers.keys()) == {"$100", "$500", "$1000", "$5000"}
    assert tiers["$1000"]["skipped_overrisk_pct"] < 5.0
    assert tiers["$100"]["skipped_overrisk_pct"] > 50.0  # $5 SL = 5% > 3% cap on $100
    assert mc["min_recommended_capital_usd"] == 250.0  # 5.0 / 0.02


def test_online_learner_persistence_roundtrip() -> None:
    ol = OnlineAdaptiveLearner()
    # Populate 2 different sub-keys under same strategy|session|regime (3 losses each = 6 broad)
    for z in ("DISCOUNT", "PREMIUM"):
        for _ in range(3):
            ol.record_trade_fingerprint(
                TradeMistakeFingerprint("PIP_UNIFIED", "LONDON", "RANGING", z, "NORMAL", r_multiple=-0.8)
            )
    # Roundtrip persistence
    saved = ol.export_state()
    ol2 = OnlineAdaptiveLearner()
    ol2.load_state(saved)

    # Query unseen sub-key (MID_RANGE / HIGH spread) -> triggers BROAD fallback!
    ok, mult, reason = ol2.check_entry_veto("PIP_UNIFIED", "LONDON", "RANGING", "MID_RANGE", "HIGH")
    assert ok is False
    assert mult == 0.0
    assert reason is not None and "MISTAKE_MEMORY_BROAD_BLOCK" in reason


def test_range_sweep_strategy_and_meta_veto_passthrough() -> None:
    rs = RangeSweepStrategy()
    prev = _feat(open=2502.0, close=2499.0)
    cur = _feat(
        regime="RANGING", adx14=16.0, chop14=56.0,
        range_pos=0.15, range_zone="DISCOUNT", is_mid_range=False,
        bb_pos=-0.95, rsi14=32.0, sweep_dir=1, wick_sweep_dir=1,
        open=2499.0, close=2501.0, high=2501.5, low=2496.5,
        wick_ratio_lower=0.50, htf_4h_trend=0, htf_1h_trend=0,
    )
    ev = rs.evaluate(cur, prev, timeframe="15m", symbol="XAUUSD")
    assert ev.direction == 1
    assert ev.partial_tp1_pct == 0.70

    # MetaVetoFilter passthrough when disabled
    mv = MetaVetoFilter(enabled=False)
    x = extract_meta_features(cur, 1, 4.0, 2, 80.0)
    assert len(x) == 16
    assert mv.allow(x) == (True, 1.0)


def test_diagnose_and_refine_never_repeats_rejected_action() -> None:
    # Build losing train trades with payoff_ratio < 1.25 and multiple losing hours
    trades = [
        SimTrade(
            ts_ms=i * 3_600_000,
            exit_ts_ms=(i + 1) * 3_600_000,
            direction=1,
            entry=2500.0,
            sl=2495.0,
            sl_dist=5.0,
            exit_r=(0.8 if i % 4 == 0 else -1.0),
            net_r=(0.75 if i % 4 == 0 else -1.05),
            mae_r=-0.9,
            mfe_r=(1.1 if i % 3 == 0 else 0.4),
            session=("LONDON" if i % 2 == 0 else "NEWYORK"),
            regime="TRENDING",
            range_zone="DISCOUNT",
            utc_hour=(9 if i % 2 == 0 else 15),
            setup="TEST",
            exit_reason="SL",
        )
        for i in range(40)
    ]
    base = HorizonPolicy(
        "PIP_UNIFIED",
        sl_atr_mult=1.35,
        tp1_r=1.70,
        tp2_r=2.60,
        tp3_r=3.60,
        min_be_r=1.30,
        min_confluence=70.0,
        partial_tp1_pct=0.25,
        min_adx=0.0,
    )
    tried: set[str] = set()
    actions: list[str] = []
    # Simulate 9 consecutive REJECTED iterations (base policy stays unchanged)
    for it in range(1, 10):
        cand, act = _diagnose_and_refine(trades, base, it, tried_modes=tried, timeframe="15m")
        actions.append(act.split(": ", 1)[1])
        assert cand.to_dict() != base.to_dict()

    # Every single proposed refinement across 9 rejected iterations must be unique
    assert len(set(actions)) == 9
    assert any("min_confluence" in a for a in actions)
    assert any("UTC hour" in a for a in actions)
    assert any("partial_tp1_pct" in a for a in actions)
    assert any("min_adx" in a for a in actions)


def test_high_tf_skips_utc_hour_blocking() -> None:
    # All losing trades at UTC hour 0 (typical for 1D / 1W bars)
    trades = [
        SimTrade(
            ts_ms=i * 86_400_000,
            exit_ts_ms=(i + 1) * 86_400_000,
            direction=1,
            entry=2500.0,
            sl=2480.0,
            sl_dist=20.0,
            exit_r=-1.0,
            net_r=-1.02,
            mae_r=-1.0,
            mfe_r=0.2,
            session="ASIA",
            regime="TRENDING",
            range_zone="DISCOUNT",
            utc_hour=0,
            setup="TEST",
            exit_reason="SL",
        )
        for i in range(15)
    ]
    base = HorizonPolicy(
        "PIP_SWING",
        sl_atr_mult=1.55,
        tp1_r=2.0,
        tp2_r=3.0,
        tp3_r=4.2,
        min_be_r=1.35,
        min_confluence=70.0,
        partial_tp1_pct=0.25,
    )
    for tf in ("1D", "1W"):
        cand, act = _diagnose_and_refine(trades, base, 4, tried_modes=set(), timeframe=tf)
        assert 0 not in cand.blocked_hours
        assert "UTC hour" not in act


def test_mtf_15m_5m_causal_no_lookahead() -> None:
    t0 = 1_700_000_000_000
    base_bars: list[Bar] = []
    px = 2400.0
    for i in range(420):
        px += 0.15 if (i % 5 != 0) else -0.05
        base_bars.append(Bar(t0 + i * 60_000, px - 0.1, px + 0.4, px - 0.4, px, 100.0, "1m"))
    feats_a = extract_quant_features(base_bars)

    # Violently shock FUTURE bars (index >= 350)
    shocked = [Bar(b.ts_ms, b.open, b.high, b.low, b.close, b.volume, b.tf) for b in base_bars]
    for i in range(350, len(shocked)):
        shocked[i] = Bar(shocked[i].ts_ms, 1800.0, 1805.0, 1795.0, 1798.0, 999.0, "1m")
    feats_b = extract_quant_features(shocked)

    map_a = {f.ts_ms: f for f in feats_a}
    map_b = {f.ts_ms: f for f in feats_b}
    check_ts = base_bars[340].ts_ms
    assert map_a[check_ts].htf_5m_trend == map_b[check_ts].htf_5m_trend
    assert map_a[check_ts].htf_15m_trend == map_b[check_ts].htf_15m_trend
    assert map_a[check_ts].mtf_consensus_score == map_b[check_ts].mtf_consensus_score


def test_mtf_consensus_blocks_conflicting_scalp() -> None:
    sc = GoldScalpStrategy()
    prev = _feat(low=2499.0, close=2500.0)
    # Weak consensus (between -40 and +40) must block scalp entry
    cur = _feat(
        utc_hour=8, utc_minute=30, session="LONDON", regime="TRENDING",
        range_zone="DISCOUNT", range_pos=0.25, is_mid_range=False,
        flag_dir=1, htf_15m_trend=1, htf_1h_trend=1, htf_4h_trend=1, htf_d1_trend=1,
        htf_15m_warm=True, mtf_consensus_score=20.0, atr14=2.5,
        open=2500.0, close=2501.0, high=2501.5, low=2499.5,
    )
    ev = sc.evaluate(cur, prev, timeframe="5m", symbol="XAUUSD", spread_pts=0.10)
    assert ev.direction == 0
    assert ev.filter_reason is not None and (
        "MTF_CONSENSUS_WEAK" in ev.filter_reason or "NO_SCALP_SETUP" in ev.filter_reason
    )

    # Opposing 15m trend must block even if consensus score were high
    cur2 = _feat(
        utc_hour=8, utc_minute=30, session="LONDON", regime="TRENDING",
        range_zone="DISCOUNT", range_pos=0.25, is_mid_range=False,
        wick_sweep_dir=1, wick_ratio_lower=0.50,
        htf_15m_trend=-1, htf_15m_warm=True, htf_1h_trend=1, htf_4h_trend=1,
        mtf_consensus_score=80.0, atr14=2.5,
        open=2500.0, close=2501.0, high=2501.5, low=2498.0,
    )
    ev2 = sc.evaluate(cur2, prev, timeframe="5m", symbol="XAUUSD", spread_pts=0.10)
    assert ev2.direction == 0


def test_scalp_v3_allows_trending_london_and_market_entry() -> None:
    sc = GoldScalpStrategy()
    assert sc.block_trending_london is False
    assert sc.enable_bb_mr is False
    prev = _feat(low=2499.0, close=2500.0)
    cur = _feat(
        utc_hour=8, utc_minute=30, session="LONDON", regime="TRENDING",
        range_zone="DISCOUNT", range_pos=0.25, is_mid_range=False,
        ema_trend=1, htf_5m_trend=1, htf_5m_warm=True,
        htf_15m_trend=1, htf_15m_warm=True, htf_1h_trend=1, htf_4h_trend=1, htf_d1_trend=1,
        mtf_consensus_score=85.0, adx14=26.0, bb_pos=0.20, rsi14=54.0,
        dist_ema20_atr=0.40, atr14=2.5, open=2500.0, close=2501.0, high=2501.5, low=2499.5,
    )
    ev = sc.evaluate(cur, prev, timeframe="5m", symbol="XAUUSD", spread_pts=0.10)
    assert ev.direction == 1
    assert ev.order_type == "MARKET"
    assert ev.limit_price == 0.0
    assert ev.htf_15m_trend == 1
    assert ev.mtf_consensus_score == 85.0


def test_meta_veto_fits_train_only_no_leakage() -> None:
    # Random noise labels -> must NOT find valid Val threshold -> stays disabled (passthrough)
    import random
    rng = random.Random(42)
    X_tr = [[rng.gauss(0, 1) for _ in range(16)] for _ in range(80)]
    r_tr = [1.5 if rng.random() > 0.5 else -1.0 for _ in range(80)]
    X_va = [[rng.gauss(0, 1) for _ in range(16)] for _ in range(40)]
    r_va = [-1.0 for _ in range(40)]  # Val PF = 0.0 -> impossible to reach >= 1.05
    X_ho = [[rng.gauss(0, 1) for _ in range(16)] for _ in range(40)]
    r_ho = [2.0 for _ in range(40)]   # Even perfect Holdout MUST NOT turn it on!
    mv = MetaVetoFilter(c_reg=0.5)
    rep = mv.fit_and_validate(X_tr, r_tr, X_va, r_va, X_ho, r_ho)
    assert mv.enabled is False
    assert rep["enabled"] is False
    assert mv.should_veto(X_ho[0]) == (False, 1.0)


def test_mc_applies_atr_volatility_scale() -> None:
    # Same losing/winning sequence: high volatility (vol_scale=0.60) MUST have strictly lower MC95 DD than 1.0
    def _mk(vs: float) -> list[SimTrade]:
        return [
            SimTrade(
                ts_ms=i * 1000, exit_ts_ms=(i + 1) * 1000, direction=1,
                entry=2500.0, sl=2495.0, sl_dist=5.0,
                exit_r=(1.8 if i % 3 == 0 else -1.0),
                net_r=(1.7 if i % 3 == 0 else -1.05),
                mae_r=-0.4, mfe_r=1.9, session="NEWYORK", regime="TRENDING",
                range_zone="DISCOUNT", utc_hour=14, setup="TEST", exit_reason="TP3",
                atr_vol_scale=vs,
            )
            for i in range(60)
        ]
    mc_full = run_1000_monte_carlo_backtests(_mk(1.0), runs=200, seed=77, risk_per_trade_pct=1.0)
    mc_scaled = run_1000_monte_carlo_backtests(_mk(0.60), runs=200, seed=77, risk_per_trade_pct=1.0)
    dd_full = mc_full["by_account_tier"]["$5000"]["mc95_dd_pct"]
    dd_scaled = mc_scaled["by_account_tier"]["$5000"]["mc95_dd_pct"]
    assert dd_scaled < dd_full


def test_1m_coverage_gate_blocks_short_history() -> None:
    strong_m = {"trades": 60, "payoff_ratio": 1.5, "profit_factor": 1.6, "expectancy_r": 0.35}
    ok, failed = evaluate_graduation_gates(
        timeframe="1m",
        coverage_days=124,      # only 4 months < 730 days!
        total_bars=529_781,
        holdout_metrics=strong_m,
        cost_15x_metrics={"profit_factor": 1.45},
        best_train_metrics={"profit_factor": 1.20},
        best_val_metrics={"profit_factor": 1.25},
        mc_1k={"mc95_dd_pct": 12.0},
    )
    assert ok is False
    assert "data_coverage" in failed

    ok2, failed2 = evaluate_graduation_gates(
        timeframe="1m",
        coverage_days=900,
        total_bars=800_000,
        holdout_metrics=strong_m,
        cost_15x_metrics={"profit_factor": 1.45},
        best_train_metrics={"profit_factor": 1.20},
        best_val_metrics={"profit_factor": 1.25},
        mc_1k={"mc95_dd_pct": 12.0},
    )
    assert ok2 is True
    assert failed2 == []


def test_scalp_v4_price_relative_atr_and_sl_floors() -> None:
    sc = GoldScalpStrategy()
    # At $1,800 gold: 5m ATR floor = 0.72, min SL = 1.35 -> atr14=0.80 must NOT trigger SCALP_LOW_ATR
    prev_18 = _feat(open=1800.0, high=1801.0, low=1799.2, close=1800.0, atr14=0.80)
    cur_18 = _feat(
        utc_hour=8, utc_minute=30, session="LONDON", regime="TRENDING",
        open=1800.0, high=1801.2, low=1799.6, close=1800.0, atr14=0.80,
        range_pos=0.25, range_zone="DISCOUNT", is_mid_range=False,
        ema20=1800.0, ema_trend=1, htf_15m_trend=1, htf_15m_warm=True,
        mtf_consensus_score=70.0, dist_ema20_atr=0.2, adx14=24.0, bb_pos=0.1, rsi14=52.0,
        safe_sl_long=1799.9,
    )
    ev_18 = sc.evaluate(cur_18, prev_18, timeframe="5m", symbol="XAUUSD", spread_pts=0.04)
    assert "SCALP_LOW_ATR" not in (ev_18.filter_reason or "")
    assert abs((ev_18.entry_price - ev_18.sl_price) - 1.35) < 0.05

    # At $4,000 gold: 5m ATR floor = 1.60, min SL = 3.00
    cur_40 = _feat(
        utc_hour=8, utc_minute=30, session="LONDON", regime="TRENDING",
        open=4000.0, high=4001.5, low=3999.0, close=4000.0, atr14=1.50,
        range_pos=0.25, range_zone="DISCOUNT", is_mid_range=False,
    )
    ev_40_low = sc.evaluate(cur_40, prev_18, timeframe="5m", symbol="XAUUSD")
    assert "SCALP_LOW_ATR" in (ev_40_low.filter_reason or "")

    cur_40_ok = _feat(
        utc_hour=8, utc_minute=30, session="LONDON", regime="TRENDING",
        open=4000.0, high=4002.0, low=3999.0, close=4000.0, atr14=1.80,
        range_pos=0.25, range_zone="DISCOUNT", is_mid_range=False,
        ema20=4000.0, ema_trend=1, htf_15m_trend=1, htf_15m_warm=True,
        mtf_consensus_score=70.0, dist_ema20_atr=0.2, adx14=24.0, bb_pos=0.1, rsi14=52.0,
        safe_sl_long=3999.5,
    )
    ev_40_ok = sc.evaluate(cur_40_ok, _feat(low=3999.0, close=4000.0), timeframe="5m", symbol="XAUUSD", spread_pts=0.10)
    assert abs((ev_40_ok.entry_price - ev_40_ok.sl_price) - 3.00) < 0.05


def test_optimizer_prioritizes_dual_pf_passing_candidate() -> None:
    dual_tr = {"profit_factor": 1.06, "trades": 60}
    dual_va = {"profit_factor": 1.20, "trades": 25}
    non_dual_tr = {"profit_factor": 1.20, "trades": 60}
    non_dual_va = {"profit_factor": 0.98, "trades": 25}

    assert _passes_dual_pf(dual_tr, dual_va) is True
    assert _passes_dual_pf(non_dual_tr, non_dual_va) is False
    # Dual-PF candidate MUST beat non-dual even with lower joint score
    assert _should_accept_candidate(
        dual_tr, dual_va, 40.0, non_dual_tr, non_dual_va, 80.0, 20, 10
    ) is True
    # Non-dual candidate MUST NEVER replace a dual-PF best even with higher joint score
    assert _should_accept_candidate(
        non_dual_tr, non_dual_va, 99.0, dual_tr, dual_va, 40.0, 20, 10
    ) is False


def test_swing_4h_min_adx_filter_blocks_low_adx() -> None:
    sw = GoldSwingStrategy(min_adx=16.0)
    prev = _feat(open=2500.0, close=2501.0, low=2499.0)
    cur = _feat(
        adx14=12.0, flag_dir=1, ema_trend=1, struct_bias=1,
        htf_d1_warm=True, htf_d1_trend=1, macro_bias=10.0, oil_macro_bias=0.0,
        open=2500.0, close=2502.0, high=2503.0, low=2499.5,
        range_pos=0.30, range_zone="DISCOUNT", is_mid_range=False,
    )
    ev_4h = sw.evaluate(cur, prev, timeframe="4H", symbol="XAUUSD")
    assert ev_4h.direction == 0
    assert ev_4h.filter_reason is not None and "SWING_LOW_ADX" in ev_4h.filter_reason

    # 1D must NOT be blocked by min_adx
    ev_1d = sw.evaluate(cur, prev, timeframe="1D", symbol="XAUUSD")
    assert ev_1d.direction == 1


def test_seed_v4_policy_roundtrip(tmp_path) -> None:
    from pathlib import Path
    from scripts.seed_v4_policy import seed_policy_into_db

    pol_path = Path("config/calibrated_v4_policy.json")
    assert pol_path.exists()
    db_file = tmp_path / "demo_seed_test.db"
    res = seed_policy_into_db(db_file, pol_path, create_backup=False)
    assert res["ok"] is True
    assert set(res["live_tfs"]) == {"5m", "15m", "30m", "1H"}
    assert set(res["meta_veto_active"]) == {"5m", "15m", "30m", "1H"}
    assert "4H" in res["shadow_tfs"]
    assert "1m" in res["shadow_tfs"]


def test_brain_insights_uses_ukbrent_and_returns_bull_bear_index(tmp_path) -> None:
    from fastapi.testclient import TestClient
    from api.auth_tma import create_session_jwt
    from api.server import create_app
    from config.settings import Settings
    from core.models import Bar

    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "demo_bb.db"),
        TELEGRAM_ADMIN_ID="999",
        TELEGRAM_WEBHOOK_SECRET="test-webhook-secret-32-bytes-min!",
        JWT_SECRET="test-jwt-secret-32-bytes-minimum!",
        BROKER_MASTER_KEY="test-broker-master-key-32-bytes!",
    )
    tok = create_session_jwt(999, cfg.JWT_SECRET, ttl_sec=600)
    app = create_app(settings=cfg, enable_live_feed=False)
    t0 = 1_797_000_000_000
    gold_15m = [Bar(t0 + i * 900_000, 3500.0 + i * 0.2, 3501.0 + i * 0.2, 3499.0 + i * 0.2, 3500.5 + i * 0.2, 100.0, "15m") for i in range(250)]
    brent_1h = [Bar(t0 + i * 3_600_000, 74.0 + i * 0.05, 74.4 + i * 0.05, 73.7 + i * 0.05, 74.2 + i * 0.05, 50.0, "1H") for i in range(60)]
    with TestClient(app) as client:
        app.state.market_data.load_bars_batch("XAUUSD", "15m", gold_15m)
        app.state.market_data.load_bars_batch("UKBRENT", "1H", brent_1h)
        r = client.get("/api/v2/brain/insights", headers={"Authorization": f"Bearer {tok}"})
        assert r.status_code == 200
        body = r.json()
        assert body["oil_gold_macro"]["available"] is True
        assert body["oil_gold_macro"]["source"] == "UKBRENT"
        bb = body["bull_bear_index"]
        assert bb["available"] is True
        assert 0.0 <= bb["score"] <= 100.0
        assert bb["label"] in ("Strong Bear", "Bear", "Mild Bear", "Mild Bull", "Bull")


# --- V5 Structural Trend & Dual-Path Entry Engine Tests ---


def _make_v5_wave_bars(n: int = 260, base: float = 3500.0) -> list[Bar]:
    bars: list[Bar] = []
    t0 = 1_797_000_000_000
    for i in range(n):
        mid = base + math.sin(i * 0.42) * 14.0 + i * 0.08
        o = mid - 1.0 if i % 2 == 0 else mid + 1.0
        c = mid + 1.2 if i % 2 == 0 else mid - 1.2
        h = max(o, c) + 2.0
        l = min(o, c) - 2.0
        bars.append(Bar(t0 + i * 900_000, o, h, l, c, 100.0, "15m"))
    return bars


def test_v5_pivots_and_trendline_strictly_causal_no_lookahead() -> None:
    from core.quant_brain.structure_entry_engine import CausalStructureTracker

    bars = _make_v5_wave_bars(100)
    mutated = list(bars)
    for i in range(61, len(mutated)):
        b = mutated[i]
        mutated[i] = Bar(b.ts_ms, b.open + 400.0, b.high + 450.0, b.low + 350.0, b.close + 420.0, b.volume, b.tf)

    def _run(seq: list[Bar]):
        tr = CausalStructureTracker(lookback=120, left=3, right=2)
        op = [b.open for b in seq]
        hi = [b.high for b in seq]
        lo = [b.low for b in seq]
        cl = [b.close for b in seq]
        ts = [b.ts_ms for b in seq]
        return [tr.update(i, op, hi, lo, cl, ts, 4.0, ema20=cl[i]) for i in range(len(seq))]

    s_full = _run(bars)
    s_mut = _run(mutated)
    for i in range(61):
        assert s_full[i].structure_state == s_mut[i].structure_state
        assert s_full[i].trendline_break_dir == s_mut[i].trendline_break_dir
        assert s_full[i].zones.immediate_resistance == s_mut[i].zones.immediate_resistance
        assert s_full[i].zones.immediate_support == s_mut[i].zones.immediate_support


def test_v5_clearance_guard_arms_setup_instead_of_buying_into_resistance() -> None:
    from core.quant_brain.structure_entry_engine import DualPathEntryEngine

    eng = DualPathEntryEngine(ttl_bars=8)
    prev = _feat(idx=249, ts_ms=1_700_000_000_000, close=3600.0, low=3598.0, high=3601.0)
    # Price is 0.3 * ATR (1.2) below immediate_res=3602.0 (ATR=4.0)
    cur = _feat(
        idx=250,
        ts_ms=1_700_000_900_000,
        close=3600.8,
        open=3599.8,
        high=3601.2,
        low=3599.5,
        atr14=4.0,
        immediate_res=3602.0,
        retest_zone_buy=3595.0,
        next_supply_tp1=3615.0,
    )
    dec = eng.check_clearance_and_arm(cur, prev, 1, 80.0, symbol="XAUUSD", timeframe="15m", sl_dist=4.0)
    assert dec.action == "ARMED"
    assert dec.armed_setup is not None
    assert dec.armed_setup.breakout_level == 3602.0
    assert dec.armed_setup.retest_zone == 3595.0
    assert dec.armed_setup.expires_bar_idx == 258


def test_v5_dual_path_triggers_pullback_or_breakout_once() -> None:
    from core.quant_brain.structure_entry_engine import DualPathEntryEngine

    # Case A: Pullback confirmation
    eng_pb = DualPathEntryEngine(ttl_bars=8)
    prev = _feat(idx=249, ts_ms=1_000, open=3600.0, close=3600.5, high=3601.0, low=3599.0, atr14=4.0)
    arm_bar = _feat(
        idx=250, ts_ms=2_000, open=3599.5, close=3600.8, high=3601.2, low=3599.0,
        atr14=4.0, immediate_res=3602.0, retest_zone_buy=3596.0, next_supply_tp1=3618.0,
    )
    st_pb = eng_pb.check_clearance_and_arm(arm_bar, prev, 1, 82.0, symbol="XAUUSD", timeframe="15m", sl_dist=4.0).armed_setup
    assert st_pb is not None
    pb_bar = _feat(
        idx=252, ts_ms=4_000, open=3596.8, high=3599.2, low=3595.8, close=3598.8,
        atr14=4.0, wick_ratio_lower=0.40, wick_ratio_upper=0.10,
    )
    d1 = eng_pb.evaluate_armed_on_bar(st_pb, pb_bar, prev, current_bar_idx=252)
    assert d1.action == "TRIGGER"
    assert d1.entry_path == "ENTRY_1_PULLBACK"
    # Second evaluation MUST NOT re-fire
    d2 = eng_pb.evaluate_armed_on_bar(st_pb, pb_bar, prev, current_bar_idx=253)
    assert d2.action == "NONE"

    # Case B: Strong Breakout close
    eng_bo = DualPathEntryEngine(ttl_bars=8)
    st_bo = eng_bo.check_clearance_and_arm(arm_bar, prev, 1, 82.0, symbol="XAUUSD", timeframe="15m", sl_dist=4.0).armed_setup
    assert st_bo is not None
    bo_bar = _feat(
        idx=252, ts_ms=4_000, open=3601.0, high=3604.2, low=3600.8, close=3604.0,
        atr14=4.0, wick_ratio_lower=0.06, wick_ratio_upper=0.06,
    )
    db1 = eng_bo.evaluate_armed_on_bar(st_bo, bo_bar, prev, current_bar_idx=252)
    assert db1.action == "TRIGGER"
    assert db1.entry_path == "ENTRY_2_BREAKOUT"
    db2 = eng_bo.evaluate_armed_on_bar(st_bo, bo_bar, prev, current_bar_idx=253)
    assert db2.action == "NONE"


def test_v5_fast_5m_trigger_consumes_15m_armed_setup_idempotently() -> None:
    from core.quant_brain.structure_entry_engine import DualPathEntryEngine

    eng = DualPathEntryEngine(ttl_bars=8)
    prev = _feat(idx=249, ts_ms=1_000, open=3600.0, close=3600.5, high=3601.0, low=3599.0, atr14=4.0)
    arm_15m = _feat(
        idx=250, ts_ms=2_000, open=3599.5, close=3600.8, high=3601.2, low=3599.0,
        atr14=4.0, immediate_res=3602.0, retest_zone_buy=3596.0,
    )
    setup = eng.check_clearance_and_arm(arm_15m, prev, 1, 80.0, symbol="XAUUSD", timeframe="15m", sl_dist=4.0).armed_setup
    assert setup is not None

    # Fast 5m candle fires breakout on the 15m setup
    bar_5m = _feat(
        idx=1001, ts_ms=2_300, open=3601.0, high=3604.0, low=3600.8, close=3603.8,
        atr14=4.0, wick_ratio_lower=0.06, wick_ratio_upper=0.06,
    )
    t_5m = eng.evaluate_armed_on_bar(setup, bar_5m, prev, current_bar_idx=setup.created_bar_idx + 1)
    assert t_5m.action == "TRIGGER"
    assert setup.status == "CONSUMED"
    assert eng.is_consumed(setup.setup_id)

    # Subsequent 15m candle close MUST NOT duplicate the trade
    t_15m = eng.evaluate_armed_on_bar(setup, bar_5m, prev, current_bar_idx=setup.created_bar_idx + 1)
    assert t_15m.action == "NONE"


def test_v5_structural_tp_snap_respects_min_rr_2() -> None:
    from core.quant_brain.structure_entry_engine import snap_structural_tp

    # Buy at 3600, sl_dist=4.0, atr=4.0 (0.15*ATR=0.60)
    # next_supply_tp1=3607.2 -> snapped=3606.6 (1.65R in [1.5, 1.9])
    # major_res_tp2=3612.0 -> snapped=3611.4 (2.85R >= 2.0R)
    tp1, tp2, tp3 = snap_structural_tp(
        1, 3600.0, 4.0, tp1_r=1.9, tp2_r=2.8, tp3_r=3.9,
        atr_safe=4.0, next_zone_tp1=3607.2, major_zone_tp2=3612.0, min_rr=2.0, digits=2,
    )
    assert tp1 == 3606.6
    assert tp2 == 3611.4
    assert (tp2 - 3600.0) / 4.0 >= 2.0
    assert tp3 > tp2

    # Structural zone too close (< 1.5R / < 2.0R) MUST fall back to policy targets
    tp1_f, tp2_f, _ = snap_structural_tp(
        1, 3600.0, 4.0, tp1_r=1.9, tp2_r=2.8, tp3_r=3.9,
        atr_safe=4.0, next_zone_tp1=3604.0, major_zone_tp2=3606.0, min_rr=2.0, digits=2,
    )
    assert tp1_f == round(3600.0 + 4.0 * 1.9, 2)
    assert tp2_f == round(3600.0 + 4.0 * 2.8, 2)


def test_v5_flag_off_preserves_v4_exact_parity() -> None:
    from backtest.iterative_trainer_2020 import HorizonPolicy, simulate_horizon

    bars = _make_v5_wave_bars(280)
    feats = extract_quant_features(bars)
    pol_default = HorizonPolicy("PIP_UNIFIED", sl_atr_mult=1.35, tp1_r=1.7, tp2_r=2.6, tp3_r=3.6)
    pol_off = HorizonPolicy("PIP_UNIFIED", sl_atr_mult=1.35, tp1_r=1.7, tp2_r=2.6, tp3_r=3.6, enable_v5_entry_engine=False)
    assert pol_default.enable_v5_entry_engine is False
    t_def = simulate_horizon(feats, pol_default, symbol="XAUUSD", timeframe="15m")
    t_off = simulate_horizon(feats, pol_off, symbol="XAUUSD", timeframe="15m")
    assert len(t_def) == len(t_off)
    for a, b in zip(t_def, t_off):
        assert a.ts_ms == b.ts_ms
        assert a.direction == b.direction
        assert a.entry == b.entry
        assert a.sl == b.sl
        assert a.net_r == b.net_r


# --- V5.1 Architectural Fix Tests ---


def test_v51_micro_pivot_does_not_block_5m_or_15m_v4_direct() -> None:
    from core.quant_brain.structure_entry_engine import DualPathEntryEngine, get_v5_profile

    for tf in ("5m", "15m"):
        prof = get_v5_profile(tf)
        assert prof.mode == "ADDITIVE"
        assert prof.min_zone_touches == 2
        eng = DualPathEntryEngine(ttl_bars=8, profile=prof)
        prev = _feat(idx=249, ts_ms=1_000, close=3600.0, low=3598.5, high=3601.0, atr14=4.0)
        # Single-touch micro pivot (touches=1, is_htf=False) at 0.30*ATR above close MUST NOT block V4_DIRECT
        cur = _feat(
            idx=250,
            ts_ms=2_000,
            open=3599.5,
            close=3600.8,
            high=3601.0,
            low=3599.0,
            atr14=4.0,
            immediate_res=3602.0,
            major_immediate_res=3602.0,
            major_res_touches=1,
            major_res_is_htf=False,
        )
        dec = eng.check_clearance_and_arm(cur, prev, 1, 80.0, symbol="XAUUSD", timeframe=tf, sl_dist=4.0)
        assert dec.action == "TRIGGER"
        assert dec.entry_path == "V4_DIRECT"


def test_v51_major_confirmed_zone_or_htf_wall_triggers_clearance_guard() -> None:
    from core.quant_brain.structure_entry_engine import DualPathEntryEngine, get_v5_profile

    for tf in ("5m", "15m"):
        eng = DualPathEntryEngine(ttl_bars=8, profile=get_v5_profile(tf))
        prev = _feat(idx=249, ts_ms=1_000, close=3600.0, low=3598.5, high=3601.0, atr14=4.0)

        # Case 1: confirmed local zone (touches >= 2) at 0.30 * ATR above close -> ARMED
        cur_t2 = _feat(
            idx=250, ts_ms=2_000, open=3599.5, close=3600.8, high=3601.0, low=3599.0,
            atr14=4.0, immediate_res=3602.0, major_immediate_res=3602.0,
            major_res_touches=2, major_res_is_htf=False, retest_zone_buy=3596.0,
        )
        d_t2 = eng.check_clearance_and_arm(cur_t2, prev, 1, 80.0, symbol="XAUUSD", timeframe=tf, sl_dist=4.0)
        assert d_t2.action == "ARMED"
        assert d_t2.armed_setup is not None and d_t2.armed_setup.is_blocking_wall is True

        # Case 2: HTF wall (is_htf=True) at 0.30 * ATR above close -> ARMED
        eng2 = DualPathEntryEngine(ttl_bars=8, profile=get_v5_profile(tf))
        cur_htf = _feat(
            idx=250, ts_ms=3_000, open=3599.5, close=3600.8, high=3601.0, low=3599.0,
            atr14=4.0, immediate_res=3602.0, major_immediate_res=3602.0,
            major_res_touches=1, major_res_is_htf=True, retest_zone_buy=3596.0,
        )
        d_htf = eng2.check_clearance_and_arm(cur_htf, prev, 1, 80.0, symbol="XAUUSD", timeframe=tf, sl_dist=4.0)
        assert d_htf.action == "ARMED"
        assert d_htf.armed_setup is not None and d_htf.armed_setup.is_blocking_wall is True


def test_v51_4h_preserves_v5_exact_profile_parity() -> None:
    from core.quant_brain.structure_entry_engine import CausalStructureTracker, get_v5_profile

    p4h = get_v5_profile("4H")
    assert p4h.pivot_left == 3
    assert p4h.pivot_right == 2
    assert p4h.min_zone_touches == 1
    assert p4h.clearance_atr_mult == 0.60
    assert p4h.mode == "GUARDED"
    assert p4h.min_breakout_adx == 0.0
    assert p4h.use_htf_sr_wall is False

    # Tracker with 4H profile produces bit-for-bit identical output to V5 default CausalStructureTracker(120, 3, 2)
    bars = _make_v5_wave_bars(100)
    op = [b.open for b in bars]
    hi = [b.high for b in bars]
    lo = [b.low for b in bars]
    cl = [b.close for b in bars]
    ts = [b.ts_ms for b in bars]
    t_old = CausalStructureTracker(lookback=120, left=3, right=2)
    t_new = CausalStructureTracker(profile=p4h)
    for i in range(len(bars)):
        a = t_old.update(i, op, hi, lo, cl, ts, 4.0, ema20=cl[i])
        b = t_new.update(i, op, hi, lo, cl, ts, 4.0, ema20=cl[i])
        assert a.structure_state == b.structure_state
        assert a.trendline_break_dir == b.trendline_break_dir
        assert a.zones.immediate_resistance == b.zones.immediate_resistance
        assert a.zones.immediate_support == b.zones.immediate_support


def test_v51_ab_selector_uses_oos_metrics_not_train_pf() -> None:
    from backtest.iterative_trainer_2020 import _select_ab_winner

    # Exact 30m scenario: both pass all 9 gates; V5 has LOWER Train PF but superior OOS metrics -> MUST pick V5
    v4_30m = {
        "status": "LIVE",
        "failed_gates": [],
        "train": {"profit_factor": 1.561},
        "val": {"profit_factor": 1.096},
        "holdout": {"trades": 73, "profit_factor": 1.478, "net_r": 17.896, "max_drawdown_r": 10.68},
        "holdout_cost_1_5x": {"profit_factor": 1.398},
        "mc_1000": {"dd_95_pct": 16.82},
    }
    v5_30m = {
        "status": "LIVE",
        "failed_gates": [],
        "train": {"profit_factor": 1.150},
        "val": {"profit_factor": 1.330},
        "holdout": {"trades": 65, "profit_factor": 1.567, "net_r": 18.995, "max_drawdown_r": 6.35},
        "holdout_cost_1_5x": {"profit_factor": 1.516},
        "mc_1000": {"dd_95_pct": 15.55},
    }
    winner_30m, reason_30m = _select_ab_winner(v4_30m, v5_30m)
    assert winner_30m == "V5", f"Expected V5 on 30m OOS superiority, got {winner_30m} ({reason_30m})"
    assert "v5_oos_superior" in reason_30m

    # Trade starvation scenario (like old 15m): V5 trades < 75% of V4 -> MUST stay on V4
    v4_15m = {
        "status": "LIVE",
        "failed_gates": [],
        "train": {"profit_factor": 1.518},
        "val": {"profit_factor": 1.554},
        "holdout": {"trades": 140, "profit_factor": 1.668, "net_r": 49.718, "max_drawdown_r": 7.85},
        "holdout_cost_1_5x": {"profit_factor": 1.576},
        "mc_1000": {"dd_95_pct": 13.21},
    }
    v5_15m_starved = {
        "status": "LIVE",
        "failed_gates": [],
        "train": {"profit_factor": 2.465},
        "val": {"profit_factor": 1.904},
        "holdout": {"trades": 64, "profit_factor": 1.75, "net_r": 20.0, "max_drawdown_r": 5.0},
        "holdout_cost_1_5x": {"profit_factor": 1.65},
        "mc_1000": {"dd_95_pct": 10.0},
    }
    winner_15m, reason_15m = _select_ab_winner(v4_15m, v5_15m_starved)
    assert winner_15m == "V4"
    assert "trade_starvation" in reason_15m


def test_v51_equity_floor_guard_routes_4h_to_shadow_under_2000() -> None:
    from api.server import evaluate_tf_equity_viability
    from config.settings import Settings

    cfg = Settings(_env_file=None)
    mins = cfg.TF_MIN_LIVE_EQUITY_USD
    assert mins["4H"] == 2000.0
    assert mins["5m"] == 500.0
    assert mins["15m"] == 500.0

    # At $1,000 equity: 4H -> SHADOW_EQUITY_GUARD; 5m & 15m -> LIVE
    ok_4h, mode_4h, req_4h = evaluate_tf_equity_viability("4H", 1000.0, True, mins)
    assert ok_4h is False and mode_4h == "SHADOW_EQUITY_GUARD" and req_4h == 2000.0

    ok_5m, mode_5m, _ = evaluate_tf_equity_viability("5m", 1000.0, True, mins)
    ok_15m, mode_15m, _ = evaluate_tf_equity_viability("15m", 1000.0, True, mins)
    assert ok_5m is True and mode_5m == "LIVE"
    assert ok_15m is True and mode_15m == "LIVE"

    # At $2,500 equity: 4H -> LIVE
    ok_4h_hi, mode_4h_hi, _ = evaluate_tf_equity_viability("4H", 2500.0, True, mins)
    assert ok_4h_hi is True and mode_4h_hi == "LIVE"


def test_v51_full_system_e2e_sync_policy_status_and_chart_overlays(tmp_path) -> None:
    from fastapi.testclient import TestClient
    from api.auth_tma import create_session_jwt
    from api.server import create_app
    from config.settings import Settings
    from storage import repositories as repo

    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "demo_v51_sync.db"),
        TELEGRAM_ADMIN_ID="999",
        TELEGRAM_WEBHOOK_SECRET="test-webhook-secret-32-bytes-min!",
        JWT_SECRET="test-jwt-secret-32-bytes-minimum!",
        BROKER_MASTER_KEY="test-broker-master-key-32-bytes!",
    )
    tok = create_session_jwt(999, cfg.JWT_SECRET, ttl_sec=600)
    hdr = {"Authorization": f"Bearer {tok}"}
    app = create_app(settings=cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)
    bars_15m = _make_v5_wave_bars(260)

    with TestClient(app) as client:
        pol = repo.get_state(app.state.db, "iterative_training_report_2020", None)
        assert isinstance(pol, dict)
        assert pol.get("schema_version") == "zyphron_3_5_shadow_2027"
        assert pol.get("protocol_tag") == "2027_FORWARD_SHADOW_ONLY"
        tfs = pol["timeframes"]
        assert pol["live_graduated_tfs"] == []
        assert set(tfs.keys()) == {"15m", "1H"}
        assert tfs["15m"]["champion_id"] == "T35-011"
        assert tfs["1H"]["champion_id"] == "T35-047"
        assert tfs["1H"]["best_policy"]["blocked_regimes"] == ["TRENDING"]

        app.state.market_data.load_bars_batch("XAUUSD", "15m", bars_15m)

        st_r = client.get("/api/status", headers=hdr)
        assert st_r.status_code == 200
        st = st_r.json()
        assert "v5_structure" in st
        assert st["tf_equity_guards"]["4H"]["min_live_equity_usd"] == 2000.0
        assert st["tf_equity_guards"]["5m"]["min_live_equity_usd"] == 500.0

        ov_r = client.get("/api/v2/chart/auto-analysis?symbol=XAUUSD&tf=15m", headers=hdr)
        assert ov_r.status_code == 200
        ov = ov_r.json()
        assert ov["available"] is True
        assert isinstance(ov["trendlines"], list)
        assert isinstance(ov["structure_breaks"], list)
        assert len(ov["sr_zones"]) <= 6
        assert len(ov["flags"]) <= 3
        assert len(ov["trendlines"]) <= 5
        assert ov["bars_analyzed"] == 260
        assert "fvg_zones" in ov
        assert "order_blocks" in ov
        assert "fib_ote" in ov
        assert ov["summary"]["structure_state"] in (
            "BULLISH", "BEARISH", "BULLISH_CHOCH", "BEARISH_CHOCH", "RANGING"
        )
