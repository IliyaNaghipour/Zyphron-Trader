"""Tests for HTTP 500 symbol fix, search ranking, pure-Python MTF context, and 400-bar parity."""
from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import types

from core.models import Bar
from core.mtf_context import PERIOD_1D_MS, PERIOD_1H_MS, PERIOD_4H_MS, compute_mtf_arrays, compute_mtf_snapshot
from core.quant_brain.feature_engine import QuantFeatureBar, extract_quant_features
from core.quant_brain.scalp_strategy import GoldScalpStrategy
from core.quant_brain.unified_strategy import UnifiedConfluenceStrategy


def _make_trend_bars(count: int, start_ts_ms: int, step_ms: int, start_px: float, drift: float, tf: str) -> list[Bar]:
    bars: list[Bar] = []
    px = start_px
    for i in range(count):
        ts = start_ts_ms + i * step_ms
        # Gentle deterministic oscillation around trend so EMA & pivots both form cleanly
        wave = 1.5 if (i % 6 < 3) else -1.0
        o = px
        c = px + drift + wave * 0.4
        hi = max(o, c) + 0.8
        lo = min(o, c) - 0.8
        bars.append(Bar(ts, round(o, 2), round(hi, 2), round(lo, 2), round(c, 2), 100.0, tf))
        px = c
    return bars


def _sample_feat(
    *,
    htf_1h_trend: int = 1,
    htf_4h_trend: int = 1,
    htf_d1_trend: int = 1,
    htf_1h_fractal: int = 1,
    htf_4h_fractal: int = 1,
    htf_d1_warm: bool = True,
    htf_4h_warm: bool = True,
    htf_1h_warm: bool = True,
    **overrides,
) -> tuple[QuantFeatureBar, QuantFeatureBar]:
    prev = QuantFeatureBar(
        idx=1, ts_ms=1797000000000, open=2600.0, high=2603.0, low=2598.0, close=2601.0, volume=100.0,
        utc_hour=9, day_of_week=2, session="LONDON", is_killzone=True,
        ema20=2600.0, ema50=2595.0, ema200=2580.0, ema_trend=1,
        rsi14=52.0, atr14=4.0, atr_pct=0.15, adx14=26.0, chop14=45.0, ker10=0.5,
        bb_pos=0.1, donchian_break=0, sweep_dir=0, bos_dir=0, fvg_dir=0,
        regime="TRENDING", htf_1h_trend=htf_1h_trend, htf_4h_trend=htf_4h_trend,
        htf_d1_trend=htf_d1_trend, htf_1h_fractal=htf_1h_fractal, htf_4h_fractal=htf_4h_fractal,
        htf_1h_warm=htf_1h_warm, htf_4h_warm=htf_4h_warm, htf_d1_warm=htf_d1_warm,
    )
    cur_kw = dict(
        idx=2, ts_ms=1797000900000, open=2601.0, high=2605.0, low=2600.5, close=2604.0, volume=120.0,
        utc_hour=9, day_of_week=2, session="LONDON", is_killzone=True,
        ema20=2601.0, ema50=2596.0, ema200=2581.0, ema_trend=1,
        rsi14=55.0, atr14=4.0, atr_pct=0.15, adx14=28.0, chop14=44.0, ker10=0.55,
        bb_pos=0.25, donchian_break=0, sweep_dir=1, bos_dir=1, fvg_dir=1, fvg_retest_dir=1,
        regime="TRENDING", htf_1h_trend=htf_1h_trend, htf_4h_trend=htf_4h_trend,
        macro_bias=20.0,
        htf_d1_trend=htf_d1_trend, htf_1h_fractal=htf_1h_fractal, htf_4h_fractal=htf_4h_fractal,
        htf_1h_warm=htf_1h_warm, htf_4h_warm=htf_4h_warm, htf_d1_warm=htf_d1_warm,
    )
    cur_kw.update(overrides)
    cur = QuantFeatureBar(**cur_kw)
    return cur, prev


def test_subscribe_symbol_live_handles_list_target_symbols() -> None:
    from brokers.ctrader_adapter import CTraderAdapter

    ad = CTraderAdapter.__new__(CTraderAdapter)
    ad.target_symbols = ["XAUUSD", "EURUSD"]  # real type is list, NOT set
    ad.available_symbols = {"UKBRENT": {"symbol_id": 123, "description": "UK Brent", "enabled": True}}
    ad.symbol_id_to_name = {}
    ad.connected = False

    res1 = asyncio.run(ad.subscribe_symbol_live("UKBRENT"))
    res2 = asyncio.run(ad.subscribe_symbol_live("UKBRENT"))  # idempotent, no duplicates

    assert res1["ok"] is True
    assert res1["deferred"] is True
    assert res2["ok"] is True
    assert ad.target_symbols.count("UKBRENT") == 1


def test_mtf_context_zero_lookahead_and_400_bar_fix() -> None:
    # Build > 80 days of HTF bars so EMA50 on 1H, 4H, and D1 are all fully warmed up
    base_start = 1_700_000_000_000
    h1_bars = _make_trend_bars(300, base_start, PERIOD_1H_MS, 2000.0, 0.5, "1H")
    h4_bars = _make_trend_bars(150, base_start - 100 * PERIOD_4H_MS, PERIOD_4H_MS, 1900.0, 1.5, "4H")
    d1_bars = _make_trend_bars(90, base_start - 70 * PERIOD_1D_MS, PERIOD_1D_MS, 1800.0, 3.0, "1D")
    # Only 260 short 5m bars (previously caused 1H/4H/D1 to ALL be 0!)
    m5_start = h1_bars[-1].ts_ms - 260 * 300_000
    m5_bars = _make_trend_bars(260, m5_start, 300_000, 2140.0, 0.1, "5m")

    feats_without_htf = extract_quant_features(m5_bars)
    feats_with_htf = extract_quant_features(m5_bars, h1_bars=h1_bars, h4_bars=h4_bars, d1_bars=d1_bars)

    assert feats_without_htf and feats_with_htf
    # Without pre-aggregated HTF, 4H and D1 stay cold (0) on 260 x 5m bars
    assert feats_without_htf[-1].htf_4h_trend == 0
    assert feats_without_htf[-1].htf_d1_trend == 0
    # With pre-aggregated HTF, 1H, 4H, and D1 are all warmed up and bullish (+1)!
    assert feats_with_htf[-1].htf_1h_warm is True
    assert feats_with_htf[-1].htf_4h_warm is True
    assert feats_with_htf[-1].htf_d1_warm is True
    assert feats_with_htf[-1].htf_1h_trend == 1
    assert feats_with_htf[-1].htf_4h_trend == 1
    assert feats_with_htf[-1].htf_d1_trend == 1
    assert feats_with_htf[-1].adr14 > 0.0

    # Zero-lookahead check: mutate the unclosed last D1 bar drastically — output must NOT change
    d1_tampered = [Bar(b.ts_ms, b.open, b.high, b.low, b.close, b.volume, b.tf) for b in d1_bars]
    d1_tampered[-1].close = 100.0
    d1_tampered[-1].low = 50.0
    arr_orig = compute_mtf_arrays(m5_bars, h1_bars=h1_bars, h4_bars=h4_bars, d1_bars=d1_bars)
    arr_tamp = compute_mtf_arrays(m5_bars, h1_bars=h1_bars, h4_bars=h4_bars, d1_bars=d1_tampered)
    assert arr_orig["d1_ema"][-1] == arr_tamp["d1_ema"][-1]
    assert arr_orig["d1_frac"][-1] == arr_tamp["d1_frac"][-1]

    snap = compute_mtf_snapshot(m5_bars, h1_bars=h1_bars, h4_bars=h4_bars, d1_bars=d1_bars)
    assert snap.bias_label == "BULLISH"
    assert snap.d1_warm is True


def test_unified_mtf_strict_soft_and_legacy_modes() -> None:
    # Counter-D1 signal must be blocked in STRICT mode, allowed in LEGACY mode
    cur_bad, prev_bad = _sample_feat(
        htf_1h_trend=1, htf_4h_trend=1, htf_d1_trend=-1,
        htf_1h_fractal=-1, htf_4h_fractal=-1,
        range_pos=0.25, range_zone="DISCOUNT", is_mid_range=False,
    )
    ev_strict = UnifiedConfluenceStrategy(min_confluence_score=65.0, mtf_mode="STRICT").evaluate(cur_bad, prev_bad)
    ev_soft = UnifiedConfluenceStrategy(min_confluence_score=65.0, mtf_mode="SOFT_VOTE").evaluate(cur_bad, prev_bad)
    ev_legacy = UnifiedConfluenceStrategy(min_confluence_score=65.0, mtf_mode="LEGACY").evaluate(cur_bad, prev_bad)

    assert ev_strict.direction == 0
    assert ev_strict.filter_reason is not None and "MTF_D1_4H_MISALIGNED" in ev_strict.filter_reason
    assert ev_soft.direction == 0
    assert ev_soft.filter_reason is not None and "MTF_SOFT_VOTE_LOW" in ev_soft.filter_reason
    assert ev_legacy.direction == 1

    # Aligned D1 + 4H + 1H must PASS STRICT mode
    cur_ok, prev_ok = _sample_feat(
        htf_1h_trend=1, htf_4h_trend=1, htf_d1_trend=1,
        range_pos=0.25, range_zone="DISCOUNT", is_mid_range=False,
    )
    ev_ok = UnifiedConfluenceStrategy(min_confluence_score=65.0, mtf_mode="STRICT").evaluate(cur_ok, prev_ok)
    assert ev_ok.direction == 1
    assert ev_ok.htf_d1_trend == 1


def test_scalp_blocks_counter_d1_when_warm() -> None:
    cur, prev = _sample_feat(
        htf_1h_trend=1, htf_4h_trend=1, htf_d1_trend=-1, htf_d1_warm=True,
        htf_15m_trend=1, htf_15m_warm=True, mtf_consensus_score=55.0,
        range_pos=0.25, range_zone="DISCOUNT", is_mid_range=False,
        dist_ema20_atr=0.40,
    )
    sc = GoldScalpStrategy().evaluate(cur, prev, timeframe="5m", symbol="XAUUSD")
    assert sc.direction == 0
    assert sc.filter_reason is not None and (
        "MTF_D1_MISALIGNED" in sc.filter_reason or "NO_SCALP_SETUP" in sc.filter_reason
    )


def test_mtf_context_zero_forbidden_imports() -> None:
    txt = Path("core/mtf_context.py").read_text(encoding="utf-8")
    for banned in ("ctrader_open_api", "fastapi", "aiogram", "pandas", "talib"):
        assert banned not in txt


def test_platt_zero_bias_centering_prevents_76pct_bull_lock() -> None:
    import numpy as np
    from predictive_engine.calibrator import PlattCalibrator

    coef = 2.3681707
    cal_fixed = PlattCalibrator(coef=coef, intercept=-0.5 * coef)
    p_mid = float(cal_fixed.predict(np.asarray([0.5], dtype=np.float32))[0])
    assert abs(p_mid - 0.5) < 1e-4

    # Slight negative logit must yield < 0.5 (bearish), slight positive > 0.5 (bullish)
    p_bear = float(cal_fixed.predict(np.asarray([0.48], dtype=np.float32))[0])
    p_bull = float(cal_fixed.predict(np.asarray([0.52], dtype=np.float32))[0])
    assert p_bear < 0.5 < p_bull


def test_already_subscribed_does_not_fire_order_error() -> None:
    from brokers.ctrader_adapter import CTraderAdapter

    errors_seen: list[str] = []
    ad = CTraderAdapter.__new__(CTraderAdapter)
    ad._pending_broker_orders = {}
    ad._pending_rpc = {}
    ad.on_order_error = lambda code, _desc: errors_seen.append(code)
    ad.notifier = None

    class ProtoOAErrorRes:
        errorCode = "ALREADY_SUBSCRIBED"
        description = "Try to subscribe to Trendbar twice"
        orderId = 0

    ad._extract_payload = lambda msg: (None, msg)  # type: ignore[method-assign]
    asyncio.run(ad._dispatch_message(ProtoOAErrorRes()))
    assert errors_seen == []

