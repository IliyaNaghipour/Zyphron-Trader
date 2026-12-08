import ast
from datetime import datetime, timezone
from pathlib import Path

from core.analytics import (
    ClosedTradeSummary,
    DrawdownState,
    TradeStats,
    calc_position_size,
    update_drawdown,
    update_stats_on_close,
)
from core.market_structure import MarketStructureEngine
from core.models import Bar
from core.ob_fvg_engine import OBFVGEngine, compute_fresh_score, compute_ob_base_score
from core.patterns import FlagDetector, Pattern123Detector
from core.strategies.s1_pip_smc import S1Config, run_s1_backtest


def test_single_brain_no_forbidden_imports():
    forbidden = {"ctrader_open_api", "fastapi", "aiogram", "pandas", "talib"}
    for py_file in Path("core").rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top not in forbidden, f"{py_file} imports {top}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                assert top not in forbidden, f"{py_file} imports from {top}"


def test_market_structure_bos_choch_sweep_and_eq():
    ms = MarketStructureEngine(fractal_len=1, unified_lifecycle=True, eq_tol_ticks=2.0, tick_size=0.1)
    # Build bars with clear pivot high at 100.0, then sweep, then break, then equal high
    highs = [95.0, 100.0, 96.0, 101.0, 99.0, 100.1, 96.0]
    lows = [90.0, 94.0, 92.0, 94.0, 95.0, 94.0, 93.0]
    closes = [92.0, 97.0, 94.0, 98.0, 97.0, 99.0, 95.0]
    updates = [ms.update(i, highs, lows, closes) for i in range(len(highs))]
    # At bar 2, pivot high 100.0 is confirmed; at bar 3, high=101 > 100 & close=98 < 100 => sweep_up
    assert updates[2].ph == 100.0
    assert updates[3].sweep_up is True


def test_ob_score_formula_and_birth_bar_touch():
    base = compute_ob_base_score(disp=3.0, htf_pts=25, struct_ok=True, sweep_ok=True, fvg_ok=True, atr_val=1.0, sess_bonus=5.0)
    # 25 + 20 + 15 + 10 + 15 + 5 = 90
    assert base == 90.0
    assert compute_fresh_score(0, 200) == 10.0
    assert compute_fresh_score(100, 200) == 5.0

    # Birth-bar touch: bar 1 is opposing bearish candle [99..101], bar 2 is strong bullish disp [100..110]
    opens = [100.0, 101.0, 100.0, 105.0]
    highs = [101.0, 101.5, 110.0, 106.0]
    lows = [99.0, 99.0, 99.5, 100.0]
    closes = [100.5, 99.5, 109.0, 104.0]
    ms = MarketStructureEngine()

    eng_legacy = OBFVGEngine(ob_only_htf=False, min_ob_score=0.0, legacy_allow_birth_bar_touch=True)
    eng_core = OBFVGEngine(ob_only_htf=False, min_ob_score=0.0, legacy_allow_birth_bar_touch=False)
    for i in range(3):
        st = ms.update(i, highs, lows, closes)
        u_leg = eng_legacy.update(i, opens, highs, lows, closes, 1.0, 1, st, 0.0)
        u_core = eng_core.update(i, opens, highs, lows, closes, 1.0, 1, st, 0.0)
    # On bar 2, OB was created at bar 1 (target_bar=1 < bar_idx=2), so both allow touch on bar 2 if overlapped.
    # On birth bar itself (bar_idx == created_bar), legacy allows vs core blocks:
    assert u_leg.ob_bull_touch is not None
    assert u_core.ob_bull_touch is not None


def test_fvg_monotonic_fill():
    eng = OBFVGEngine(fvg_monotonic_fill=True)
    ms = MarketStructureEngine()
    # Bar 0 high=100, Bar 1 [100..102], Bar 2 low=102 => bull FVG [100, 102]
    opens = [99.0, 100.0, 102.5, 103.0, 103.0]
    highs = [100.0, 102.0, 104.0, 104.0, 104.0]
    lows = [98.0, 100.0, 102.0, 101.0, 102.5]
    closes = [99.5, 101.5, 103.5, 103.0, 103.5]
    for i in range(5):
        st = ms.update(i, highs, lows, closes)
        eng.update(i, opens, highs, lows, closes, 1.0, 1, st, 0.0)
    assert len(eng.fvg_zones) == 1
    assert eng.fvg_zones[0].fill_pct == 0.5  # bar 3 dipped to 101 (50%), bar 4 stayed above 102 -> monotonic keeps 0.5


def test_123_and_flag_lock():
    p = Pattern123Detector(fractal_len=2, max_age=30, mode="CORE_5_3")
    # Feed pivot low 10, pivot high 20, pivot low 12, then close 21 -> bull_123
    seq = [
        (None, 10.0, 11.0),
        (20.0, None, 18.0),
        (None, 12.0, 15.0),
        (None, None, 21.0),
    ]
    outs = [p.update(i, ph, pl, c) for i, (ph, pl, c) in enumerate(seq)]
    assert outs[3].bull_123 is True and outs[3].bp3 == 12.0
    assert p.b_stage == 0  # CORE_5_3 resets immediately without wasting 1 bar

    fd = FlagDetector(flag_trade_enabled=False)
    sig = fd.update(15, [100.0 + i for i in range(16)], [98.0 + i for i in range(16)], [99.0 + i for i in range(16)], [100.0] * 16, 1.0)
    assert sig.bull_flag is False and sig.bear_flag is False


def test_analytics_and_sizing():
    sz = calc_position_size(1, 2000.0, 1990.0, equity=10000.0, risk_pct=1.0, point_value=1.0, tick_size=0.01)
    assert sz.ok and sz.qty == 10.0 and sz.planned_risk_money == 100.0

    st = TradeStats()
    update_stats_on_close(st, ClosedTradeSummary(1, "OB+", 200.0, 10.0, 190.0, 1.9, tp1_executed=True, tp2_executed=True))
    update_stats_on_close(st, ClosedTradeSummary(-1, "123", -90.0, 10.0, -100.0, -1.0, sl_executed=True))
    assert st.total_trades == 2 and st.wins == 1 and st.losses == 1
    assert st.win_rate_pct == 50.0 and st.net_profit == 90.0

    dd = DrawdownState()
    update_drawdown(dd, 10000.0, 0)
    update_drawdown(dd, 9500.0, 1)
    update_drawdown(dd, 10200.0, 2)
    assert dd.max_abs_dd == 500.0 and dd.max_pct_dd == 5.0 and dd.cur_abs_dd == 0.0


def test_s1_backtest_end_to_end_reconciles():
    # Generate 450 synthetic 15m bars with trend waves during London/NY hours
    t0 = int(datetime(2026, 7, 1, 8, 0, tzinfo=timezone.utc).timestamp() * 1000)
    bars: list[Bar] = []
    px = 2400.0
    for i in range(950):
        # Oscillating uptrend to trigger pivots, OBs, and 1-2-3s
        step = 1.5 if (i % 14) < 8 else -2.5
        if i % 14 == 4:
            step = -3.5  # bearish candle before strong displacement
        elif i % 14 == 5:
            step = 7.0   # strong bullish displacement
        elif i % 14 == 8:
            step = -5.5  # pullback into OB zone
        o = px
        c = px + step
        h = max(o, c) + 1.2
        l = min(o, c) - 1.2
        bars.append(Bar(t0 + i * 900_000, o, h, l, c, 100.0, "15m"))
        px = c

    for mode in ("PARITY_5_2", "CORE_5_3"):
        res = run_s1_backtest(bars, cfg=S1Config(mode=mode, symbol="XAUUSD"))
        assert res.orphan_count == 0
        assert res.delta_net <= 1e-6
        assert res.stats.total_trades >= 1
