"""Zyphron 3.0 Phase 2: Backtest ledger grouping, daily equity returns & 1.5x/2.0x cost stress tests."""
from __future__ import annotations

import pytest

from backtest.integrity_and_stress import (
    compute_daily_equity_returns,
    evaluate_trades_with_cost_stress,
    group_closed_executions,
)


def test_group_closed_executions_never_double_counts_legs() -> None:
    execs = [
        {"position_group_id": "G1", "client_order_id": "G1-L1", "gross_profit": 10.0, "commission": -0.07, "net_profit": 9.93, "volume_lots": 0.01, "exec_ts_ms": 1000},
        {"position_group_id": "G1", "client_order_id": "G1-L2", "gross_profit": 20.0, "commission": -0.07, "net_profit": 19.93, "volume_lots": 0.01, "exec_ts_ms": 2000},
        {"client_order_id": "G2-S1", "gross_profit": -8.0, "commission": -0.07, "net_profit": -8.07, "volume_lots": 0.01, "exec_ts_ms": 3000},
    ]
    groups = group_closed_executions(execs)
    assert len(groups) == 2
    assert groups[0]["legs"] == 2
    assert groups[0]["net_profit"] == pytest.approx(29.86)
    assert groups[1]["legs"] == 1
    assert groups[1]["net_profit"] == pytest.approx(-8.07)


def test_daily_equity_returns_and_cost_stress_monotonicity() -> None:
    day_ms = 86_400_000
    t0 = 1_767_225_600_000  # 2026-01-01 UTC
    snaps = [
        (t0 + 1000, 1000.0),
        (t0 + 2000, 1010.0),  # same day close = 1010
        (t0 + day_ms + 1000, 1030.2),  # +2.0% daily return
        (t0 + 2 * day_ms + 1000, 1019.898),  # -1.0% daily return
    ]
    rets = compute_daily_equity_returns(snaps)
    assert len(rets) == 2
    assert rets[0] == pytest.approx(0.02, rel=1e-4)
    assert rets[1] == pytest.approx(-0.01, rel=1e-4)

    trades = [
        {"ts_ms": t0 + i * day_ms, "exit_ts_ms": t0 + i * day_ms + 3_600_000, "r": (1.8 if i % 2 == 0 else -1.0), "sl_dist": 4.0}
        for i in range(40)
    ]
    r1 = evaluate_trades_with_cost_stress(trades, start_equity=1000.0, cost_multiplier=1.0)
    r15 = evaluate_trades_with_cost_stress(trades, start_equity=1000.0, cost_multiplier=1.5)
    r2 = evaluate_trades_with_cost_stress(trades, start_equity=1000.0, cost_multiplier=2.0)

    assert r1.end_equity > r15.end_equity > r2.end_equity
    assert r1.profit_factor > r15.profit_factor > r2.profit_factor
    assert r1.trade_groups == 40
    assert r1.days_observed == 39  # 40 daily close snapshots produce 39 daily returns


def test_unified_strategy_zero_weight_disables_module_cleanly() -> None:
    from core.quant_brain.feature_engine import QuantFeatureBar
    from core.quant_brain.unified_strategy import UnifiedConfluenceStrategy

    base_kw = dict(
        idx=10,
        ts_ms=1_704_103_200_000,
        open=2050.0,
        high=2056.0,
        low=2049.0,
        close=2055.0,
        volume=100.0,
        utc_hour=13,
        day_of_week=1,
        session="NEWYORK",
        is_killzone=True,
        ema20=2051.0,
        ema50=2045.0,
        ema200=2030.0,
        ema_trend=1,
        rsi14=56.0,
        atr14=5.0,
        atr_pct=0.0024,
        adx14=24.0,
        chop14=45.0,
        ker10=0.6,
        bb_pos=0.35,
        donchian_break=0,
        sweep_dir=1,
        bos_dir=1,
        fvg_dir=0,
        regime="TRENDING",
        htf_1h_trend=1,
        htf_4h_trend=1,
        htf_d1_trend=1,
        htf_1h_warm=True,
        htf_4h_warm=True,
        htf_d1_warm=True,
        macro_bias=25.0,
        range_pos=0.25,
        range_zone="DISCOUNT",
        is_mid_range=False,
        flag_dir=1,
        near_sr_dir=1,
        safe_sl_long=2049.0,
    )
    prev = QuantFeatureBar(**{**base_kw, "idx": 9, "low": 2048.0, "close": 2050.0})
    curr = QuantFeatureBar(**base_kw)

    s_on = UnifiedConfluenceStrategy(min_confluence_score=50.0, min_confirmations=2)
    s_off = UnifiedConfluenceStrategy(
        min_confluence_score=50.0,
        min_confirmations=2,
        module_weights={"MACRO_BIAS": 0.0, "SMC_STRUCTURE": 0.0, "FLAG_CHANNEL": 0.0},
    )
    ev_on = s_on.evaluate(curr, prev, timeframe="15m", symbol="XAUUSD")
    ev_off = s_off.evaluate(curr, prev, timeframe="15m", symbol="XAUUSD")

    mods_on = {m.module: m for m in ev_on.modules}
    mods_off = {m.module: m for m in ev_off.modules}
    assert mods_on["MACRO_BIAS"].weight > 0.0
    assert mods_on["SMC_STRUCTURE"].weight > 0.0
    assert mods_on["FLAG_CHANNEL"].weight > 0.0
    assert mods_off["MACRO_BIAS"].weight == 0.0
    assert mods_off["MACRO_BIAS"].direction == 0
    assert mods_off["MACRO_BIAS"].detail == "Disabled"
    assert mods_off["SMC_STRUCTURE"].weight == 0.0
    assert mods_off["FLAG_CHANNEL"].weight == 0.0
    # Disabling 2 active technical modules (SMC_STRUCTURE + FLAG_CHANNEL) must reduce agreeing_modules by exactly 2
    assert ev_on.agreeing_modules - ev_off.agreeing_modules == 2
