"""Tests for PIP_UNIFIED high-confluence master strategy and core purity."""
from __future__ import annotations

import ast
from pathlib import Path

from core.quant_brain.feature_engine import QuantFeatureBar
from core.quant_brain.unified_strategy import UnifiedConfluenceStrategy


def _make_feat(**overrides) -> QuantFeatureBar:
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
        rsi14=58.0,
        atr14=4.0,
        atr_pct=0.15,
        adx14=24.0,
        chop14=45.0,
        ker10=0.4,
        bb_pos=0.4,
        donchian_break=1,
        sweep_dir=1,
        bos_dir=1,
        fvg_dir=1,
        regime="TRENDING",
        htf_1h_trend=1,
        htf_4h_trend=1,
        macro_bias=25.0,
        pdh=2660.0,
        pdl=2640.0,
        near_pdh_pdl=0,
    )
    base.update(overrides)
    return QuantFeatureBar(**base)


def test_unified_strategy_core_purity() -> None:
    src = Path("core/quant_brain/unified_strategy.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    forbidden = {"ctrader_open_api", "fastapi", "aiogram", "pandas", "talib"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden


def test_unified_strategy_triggers_on_high_confluence() -> None:
    strat = UnifiedConfluenceStrategy()
    prev = _make_feat(low=2649.5, close=2650.5)
    cur = _make_feat()
    ev = strat.evaluate(cur, prev, news_blocked=False, timeframe="15m")
    assert ev.strategy_id == "PIP_UNIFIED"
    assert ev.direction == 1
    assert ev.confluence_score >= 70.0
    assert ev.agreeing_modules >= 2
    assert ev.sl_price < ev.entry_price < ev.tp1_price < ev.tp2_price
    assert ev.filter_reason is None


def test_unified_strategy_blocks_news_and_single_module_and_macro_veto() -> None:
    strat = UnifiedConfluenceStrategy()
    prev = _make_feat()
    cur = _make_feat()

    # News blocked
    ev_news = strat.evaluate(cur, prev, news_blocked=True, news_reason="TIER1_WINDOW:CPI")
    assert ev_news.direction == 0
    assert ev_news.filter_reason == "TIER1_WINDOW:CPI"

    # Strong opposing macro veto
    cur_macro_veto = _make_feat(macro_bias=-60.0)
    ev_macro = strat.evaluate(cur_macro_veto, prev, news_blocked=False)
    assert ev_macro.direction == 0
    assert ev_macro.filter_reason is not None and "MACRO_VETO" in ev_macro.filter_reason

    # Only 1 weak module (not enough confluence)
    cur_weak = _make_feat(
        is_killzone=False,
        bos_dir=0,
        fvg_dir=0,
        sweep_dir=0,
        donchian_break=0,
        ema_trend=0,
        htf_1h_trend=0,
        htf_4h_trend=0,
    )
    ev_weak = strat.evaluate(cur_weak, prev, news_blocked=False)
    assert ev_weak.direction == 0
    assert ev_weak.filter_reason is not None
