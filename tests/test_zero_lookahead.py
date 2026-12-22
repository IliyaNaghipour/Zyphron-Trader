"""Exit Gate 1: Zero-Lookahead tests for feature extraction, PIT news/macro, and triple-barrier labels."""
from __future__ import annotations

import ast
import math
from pathlib import Path

import numpy as np

from core.models import Bar
from fundamental.models import EconomicEvent
from predictive_engine.feature_extractor import FEATURE_NAMES, extract_features, filter_pit_events
from predictive_engine.labeling import NUM_PRICE_BINS, build_labels


def _make_synthetic_bars(count: int = 360) -> list[Bar]:
    bars: list[Bar] = []
    t0 = 1_640_995_200_000  # 2022-01-01 00:00 UTC
    px = 1850.0
    for i in range(count):
        drift = 0.06 * i + 9.0 * math.sin(i / 14.0) + 4.0 * math.cos(i / 5.0)
        c = px + drift
        o = c - 1.5 * math.sin(i / 3.0)
        h = max(o, c) + 2.8 + (i % 4) * 0.4
        l = min(o, c) - 2.6 - (i % 3) * 0.5
        bars.append(Bar(t0 + i * 900_000, round(o, 2), round(h, 2), round(l, 2), round(c, 2), 120.0 + i % 25, "15m"))
    return bars


def test_predictive_engine_purity() -> None:
    forbidden = {"ctrader_open_api", "fastapi", "aiogram", "pandas", "talib"}
    pdir = Path(__file__).resolve().parent.parent / "predictive_engine"
    for py in pdir.glob("*.py"):
        tree = ast.parse(py.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden, f"{py.name} imports {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden, f"{py.name} imports {node.module}"


def test_zero_lookahead_bit_for_bit_prefix_invariance() -> None:
    bars = _make_synthetic_bars(360)
    t_base = bars[0].ts_ms // 1000
    events = [
        EconomicEvent(
            event_uid="ev-early",
            source="fc",
            name="US CPI",
            country="US",
            currency="USD",
            impact="HIGH",
            tier=1,
            release_at_utc=t_base + 250 * 900,
            available_at_utc=t_base + 230 * 900,
        ),
        EconomicEvent(
            event_uid="ev-future-leaked",
            source="fc",
            name="FOMC",
            country="US",
            currency="USD",
            impact="HIGH",
            tier=1,
            release_at_utc=t_base + 300 * 900,
            available_at_utc=t_base + 300 * 900,
        ),
    ]
    macro_series = [
        {"ts_utc": t_base + 210 * 900, "macro_score": 18.0, "dxy_intraday_pct": -0.3, "dfii10_chg_5d": -0.05, "dgs2_chg_5d": -0.02},
        {"ts_utc": t_base + 290 * 900, "macro_score": -42.0, "dxy_intraday_pct": 0.8, "dfii10_chg_5d": 0.12, "dgs2_chg_5d": 0.08},
    ]

    full = extract_features(bars, symbol="XAUUSD", events=events, macro_series=macro_series)
    assert full.X.dtype == np.float32
    assert full.X.shape[1] == len(FEATURE_NAMES)
    assert len(full.bar_indices) == 360 - 205

    # Test multiple cut points across sessions, HTF boundaries, and event releases
    cut_points = [215, 235, 249, 250, 255, 289, 290, 320, 359]
    max_diff = 0.0
    for t in cut_points:
        truncated = extract_features(bars[: t + 1], symbol="XAUUSD", events=events, macro_series=macro_series)
        row_matches = np.flatnonzero(full.bar_indices == t)
        assert len(row_matches) == 1
        full_row = full.X[row_matches[0]]
        trunc_row = truncated.X[-1]
        diff = float(np.max(np.abs(full_row - trunc_row)))
        max_diff = max(max_diff, diff)
        assert diff == 0.0, f"Lookahead mismatch at bar {t}: max_diff={diff}"
        assert np.array_equal(full_row, trunc_row)
    assert max_diff == 0.0

    # Fast last_bar_only path must be bit-for-bit identical to full path's last row
    fast_last = extract_features(bars, symbol="XAUUSD", events=events, macro_series=macro_series, last_bar_only=True)
    assert fast_last.X.shape == (1, len(FEATURE_NAMES))
    assert np.array_equal(fast_last.X[0], full.X[-1])


def test_pit_events_and_macro_never_leak_future() -> None:
    bars = _make_synthetic_bars(240)
    t_bar = bars[225].ts_ms // 1000
    future_ev = EconomicEvent(
        event_uid="future-only",
        source="fc",
        name="NFP",
        country="US",
        currency="USD",
        impact="HIGH",
        tier=1,
        release_at_utc=t_bar + 600,
        available_at_utc=t_bar + 600,  # NOT available at t_bar!
    )
    assert filter_pit_events([future_ev], t_bar) == []

    f_without = extract_features(bars[:226], symbol="XAUUSD", events=[])
    f_with_future = extract_features(bars[:226], symbol="XAUUSD", events=[future_ev])
    assert np.array_equal(f_without.X, f_with_future.X)


def test_labeling_triple_barrier_and_price_bins() -> None:
    bars = _make_synthetic_bars(320)
    frame = extract_features(bars, symbol="XAUUSD")
    ds = build_labels(bars, frame, tb_horizon=16, tp_atr=1.5, sl_atr=1.0)
    assert len(ds.y_dir) > 50
    assert set(np.unique(ds.y_dir)).issubset({-1, 0, 1})
    assert ds.y_bins.shape == (len(ds.y_dir), 6)
    assert int(ds.y_bins.min()) >= 0 and int(ds.y_bins.max()) < NUM_PRICE_BINS
    assert np.all(ds.label_end_pos >= ds.bar_indices + 1)
    assert np.all(ds.label_end_pos <= ds.bar_indices + 16)
