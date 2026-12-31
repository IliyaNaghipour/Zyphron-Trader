"""Tests for core/structure_analyzer.py: 1-2-3-4 legs, Anti-Mid-Range, S/R, Sweeps, Flags, Zero Lookahead."""
from __future__ import annotations

import math

from core.models import Bar
from core.patterns import FlagDetector
from core.structure_analyzer import (
    StructureAnalyzer,
    analyze_bars_structure,
    build_auto_analysis_overlays,
)


def _make_wave_bars(n: int = 120, start_price: float = 2000.0) -> list[Bar]:
    bars: list[Bar] = []
    t0 = 1_700_000_000_000
    for i in range(n):
        # Clean alternating wave structure producing confirmed HH/HL/LH/LL pivots
        mid = start_price + math.sin(i * 0.45) * 18.0 + i * 0.15
        o = mid - 1.2 if i % 2 == 0 else mid + 1.2
        c = mid + 1.5 if i % 2 == 0 else mid - 1.5
        h = max(o, c) + 2.5
        l = min(o, c) - 2.5
        bars.append(Bar(t0 + i * 900_000, o, h, l, c, 100.0 + i, "15m"))
    return bars


def test_structure_analyzer_anti_mid_range_and_zones() -> None:
    bars = _make_wave_bars(100)
    snaps, analyzer = analyze_bars_structure(bars, fractal_len=2, range_lookback=40)
    assert len(snaps) == len(bars)
    zones = {s.range_zone for s in snaps[30:]}
    assert "DISCOUNT" in zones
    assert "PREMIUM" in zones
    assert any(s.is_mid_range for s in snaps[30:])
    assert len(analyzer.swings) >= 4
    assert all(s.leg_num in (1, 2, 3, 4) for s in analyzer.swings)


def test_structure_analyzer_zero_lookahead() -> None:
    bars = _make_wave_bars(80)
    full_snaps, _ = analyze_bars_structure(bars, fractal_len=2, range_lookback=32)

    # Mutate future bars drastically after index 50
    mutated = list(bars)
    for i in range(51, len(mutated)):
        b = mutated[i]
        mutated[i] = Bar(b.ts_ms, b.open + 500, b.high + 500, b.low + 500, b.close + 500, b.volume, b.tf)
    mut_snaps, _ = analyze_bars_structure(mutated, fractal_len=2, range_lookback=32)

    # Every snapshot up to index 50 MUST be bit-for-bit identical
    for i in range(51):
        assert full_snaps[i].range_pos == mut_snaps[i].range_pos
        assert full_snaps[i].range_zone == mut_snaps[i].range_zone
        assert full_snaps[i].struct_bias == mut_snaps[i].struct_bias
        assert full_snaps[i].struct_leg_num == mut_snaps[i].struct_leg_num
        assert full_snaps[i].wick_sweep_dir == mut_snaps[i].wick_sweep_dir


def test_auto_analysis_overlays_real_bars_and_insufficient() -> None:
    tiny = _make_wave_bars(10)
    res_tiny = build_auto_analysis_overlays(tiny, "XAUUSD", "15m")
    assert res_tiny["available"] is False

    bars = _make_wave_bars(120)
    ov = build_auto_analysis_overlays(bars, "XAUUSD", "15m")
    assert ov["available"] is True
    assert ov["symbol"] == "XAUUSD"
    assert len(ov["legs_1234"]) >= 4
    assert ov["dealing_range"] is not None
    assert "eq_50" in ov["dealing_range"]
    assert ov["summary"] is not None
    assert ov["summary"]["bias"] in ("BULLISH", "BEARISH", "NEUTRAL")


def test_flag_detector_channel_endpoints() -> None:
    highs = [100.0] * 30
    lows = [99.0] * 30
    closes = [99.5] * 30
    vols = [100.0] * 30
    # Strong upward pole (idx 19..24)
    for k, px in enumerate([100.0, 102.0, 105.0, 108.0, 111.0, 114.0]):
        idx = 18 + k
        closes[idx] = px
        highs[idx] = px + 0.5
        lows[idx] = px - 0.5
    # Tight consolidation (idx 24..28)
    for idx in range(24, 29):
        closes[idx] = 113.0
        highs[idx] = 114.0
        lows[idx] = 112.0
    # Breakout bar (idx 29)
    closes[29] = 115.5
    highs[29] = 116.0
    lows[29] = 113.5
    vols[29] = 250.0

    det = FlagDetector(pole_atr=1.4, max_ret=0.5, flag_trade_enabled=True)
    sig = det.update(29, highs, lows, closes, vols, atr_val=2.0)
    assert sig.bull_flag is True
    assert sig.breakout_confirm is True
    assert sig.channel_top_start >= sig.channel_bot_start
    assert sig.channel_start_idx == 24


def test_auto_analysis_overlays_v5_trendlines_and_dedup_zones() -> None:
    bars = _make_wave_bars(240)
    armed = {
        "setup_id": "V5-XAUUSD-15m-+1-1700000",
        "symbol": "XAUUSD",
        "timeframe": "15m",
        "direction": 1,
        "created_time": int(bars[-2].ts_ms // 1000),
        "ttl_bars": 6,
        "retest_zone": 2005.0,
        "breakout_level": 2012.0,
        "invalidation_price": 2001.0,
        "tp1_structural": 2022.0,
        "tp2_structural": 2030.0,
        "confluence_score": 82.0,
        "status": "ARMED",
    }
    ov = build_auto_analysis_overlays(bars, "XAUUSD", "15m", armed_setup=armed)
    assert ov["available"] is True
    assert "trendlines" in ov
    assert "structure_breaks" in ov
    assert len(ov["sr_zones"]) <= 6
    assert len(ov["flags"]) <= 3
    assert len(ov["trendlines"]) <= 5
    assert ov["bars_analyzed"] == 240
    assert "fvg_zones" in ov
    assert "order_blocks" in ov
    assert "fib_ote" in ov
    assert ov["armed_setup"] == armed
    assert ov["summary"]["structure_state"] in ("BULLISH", "BEARISH", "BULLISH_CHOCH", "BEARISH_CHOCH", "RANGING")


def test_auto_analysis_trendlines_zero_lookahead() -> None:
    bars = _make_wave_bars(160)
    cut = 120
    ov_before = build_auto_analysis_overlays(bars[: cut + 1], "XAUUSD", "15m")
    mutated = list(bars[: cut + 1]) + [
        Bar(b.ts_ms, b.open + 500.0, b.high + 520.0, b.low + 480.0, b.close + 510.0, b.volume, b.tf)
        for b in bars[cut + 1 :]
    ]
    ov_mut_cut = build_auto_analysis_overlays(mutated[: cut + 1], "XAUUSD", "15m")
    assert ov_before["trendlines"] == ov_mut_cut["trendlines"]
    assert ov_before["structure_breaks"] == ov_mut_cut["structure_breaks"]
    assert ov_before["summary"]["structure_state"] == ov_mut_cut["summary"]["structure_state"]


def test_auto_analysis_1200_bars_v3_smc_layers() -> None:
    bars = _make_wave_bars(1200)
    ov = build_auto_analysis_overlays(bars, "XAUUSD", "15m")
    assert ov["available"] is True
    assert ov["bars_analyzed"] == 1200
    assert len(ov["legs_1234"]) > 12
    assert isinstance(ov["fvg_zones"], list)
    assert isinstance(ov["order_blocks"], list)
    assert isinstance(ov["fib_ote"], dict)
    assert ov["fib_ote"]["ote_618"] > 0 and ov["fib_ote"]["ote_786"] > 0
    assert ov["summary"]["fvg_count"] == len(ov["fvg_zones"])
    assert ov["summary"]["ob_count"] == len(ov["order_blocks"])
