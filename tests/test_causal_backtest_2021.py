"""Tests for strict causal combined backtest, empirical gating, and chunked date helper."""
from __future__ import annotations

from datetime import datetime, timezone

from backtest.real_spot_backtest import _simulate_combined_causal, build_empirical_gating_profile
from core.models import Bar
from core.quant_brain.feature_engine import extract_quant_features
from scripts.fetch_2022_now_gold import _month_chunks


def _make_bars(n: int = 360, tf: str = "5m", step_ms: int = 300_000) -> list[Bar]:
    t0 = 1_704_067_200_000  # 2024-01-01T00:00:00Z
    px = 2050.0
    out: list[Bar] = []
    for i in range(n):
        wave = 1.6 if (i // 30) % 2 == 0 else -1.5
        o = px
        c = px + wave * 0.45
        h = max(o, c) + 0.9
        l = min(o, c) - 0.9
        out.append(Bar(t0 + i * step_ms, round(o, 2), round(h, 2), round(l, 2), round(c, 2), 100.0, tf))
        px = c
    return out


def test_combined_causal_backtest_has_zero_opposite_overlaps() -> None:
    b5 = _make_bars(900, "5m", 300_000)
    b15 = _make_bars(300, "15m", 900_000)
    f5 = extract_quant_features(b5)
    f15 = extract_quant_features(b15)
    events, meta = _simulate_combined_causal(
        b15,
        b5,
        f15,
        f5,
        enforce_anti_hedge=True,
        require_rf_pyramid=True,
        start_equity=200.0,
    )
    assert meta["opposite_overlaps"] == 0
    assert isinstance(events, list)


def test_empirical_gating_demotes_unprofitable_segment_to_auto_shadow() -> None:
    ev_bad = [
        {"engine": "SCALP_5M", "session": "ASIA", "regime": "RANGING", "r": -0.8}
        for _ in range(30)
    ]
    ev_good = [
        {"engine": "NORMAL_15M", "session": "LONDON", "regime": "TRENDING", "r": 1.2}
        for _ in range(30)
    ]
    prof = build_empirical_gating_profile(ev_bad + ev_good, min_trades=25)
    assert "SCALP_5M|ASIA|RANGING" in prof["auto_shadow_keys"]
    assert "NORMAL_15M|LONDON|TRENDING" not in prof["auto_shadow_keys"]


def test_month_chunks_cover_2021_to_now_without_gaps() -> None:
    s = datetime(2021, 1, 1, tzinfo=timezone.utc)
    e = datetime(2026, 12, 1, tzinfo=timezone.utc)
    chunks = _month_chunks(s, e, chunk_days=90)
    assert len(chunks) >= 20
    assert chunks[0][0] == s
    assert chunks[-1][1] == e
    for i in range(1, len(chunks)):
        assert chunks[i][0] == chunks[i - 1][1]
