"""WO-02 Exit Gate tests: 34-Strategy Registry, FeatureCache (<15ms/bar), Zero-Lookahead, NaN safety, Promoter."""
from __future__ import annotations

import time
from datetime import datetime, timezone

import pytest

import core.strategies.catalog  # noqa: F401
from backtest.walk_forward import run_walk_forward
from core.feature_cache import FeatureCache, FeatureSnapshot
from core.models import Bar
from core.portfolio_promoter import WalkForwardReport, evaluate_promotion
from core.strategies.base import MarketContext
from core.strategies.registry import StrategyRegistry

UTC = timezone.utc


def _make_bars(n: int = 260) -> list[Bar]:
    t0 = int(datetime(2026, 7, 1, 0, 0, tzinfo=UTC).timestamp() * 1000)
    px = 2500.0
    out: list[Bar] = []
    for i in range(n):
        step = 1.6 if (i % 11) < 7 else -2.1
        o = px
        c = px + step
        h = max(o, c) + 1.2
        lo = min(o, c) - 1.2
        out.append(Bar(t0 + i * 900_000, o, h, lo, c, 100.0 + (i % 25), "15m"))
        px = c
    return out


def test_all_34_strategies_registered_and_default_shadow() -> None:
    ids = StrategyRegistry.all_ids()
    assert len(ids) == 34
    assert ids == [f"S{i}" for i in range(1, 35)]

    metas = {m.strategy_id: m for m in StrategyRegistry.all_meta()}
    for i in range(1, 5):
        assert metas[f"S{i}"].default_mode == "LIVE"
    for i in range(5, 35):
        assert metas[f"S{i}"].default_mode == "SHADOW"


def test_nan_short_history_and_sl_tp_direction_safety() -> None:
    strategies = StrategyRegistry.create_all()
    ctx = MarketContext(symbol="XAUUSD", h4_trend=1, h1_trend=1)

    # Empty / NaN / zero-ATR snapshots must never crash
    nan_snap = FeatureSnapshot(
        symbol="XAUUSD", tf="15m", bar_time=1700000000000,
        open=2500.0, high=2501.0, low=2499.0, close=2500.5, volume=10.0,
        prev_open=2500.0, prev_high=2501.0, prev_low=2499.0, prev_close=2500.0,
        atr14=float("nan"),
    )
    zero_atr_snap = FeatureSnapshot(
        symbol="XAUUSD", tf="15m", bar_time=1700000000000,
        open=2500.0, high=2500.0, low=2500.0, close=2500.0, volume=0.0,
        prev_open=2500.0, prev_high=2500.0, prev_low=2500.0, prev_close=2500.0,
        atr14=0.0,
    )
    for sid, strat in strategies.items():
        assert strat.evaluate(nan_snap, ctx) is None, f"{sid} failed on NaN ATR"
        assert strat.evaluate(zero_atr_snap, ctx) is None, f"{sid} failed on zero ATR"

    # Evaluate across 260 bars and validate every emitted signal's SL/TP geometry
    fc = FeatureCache()
    bars = _make_bars(260)
    for idx, b in enumerate(bars):
        snap = fc.update(
            "XAUUSD",
            b,
            htf_trend=1 if idx % 2 == 0 else -1,
            extra={
                "macro_bias": 0.75,
                "dxy_last_swing": 1,
                "xag_ratio_zscore": -2.4,
                "dgs2_delta_1h": -0.06,
                "minutes_since_high_impact_news": 25.0,
                "last_high_impact_zscore": -1.8,
                "news_impulse_hi": b.high + 5.0,
                "news_impulse_lo": b.low - 5.0,
            },
        )
        for sid, strat in strategies.items():
            sig = strat.evaluate(snap, ctx)
            if sig is not None:
                assert sig.direction in (1, -1)
                if sig.direction == 1:
                    assert sig.sl_price < sig.entry_price < sig.tp1_price, f"{sid} invalid LONG SL/TP"
                    if sig.tp2_price is not None:
                        assert sig.tp2_price >= sig.tp1_price
                else:
                    assert sig.sl_price > sig.entry_price > sig.tp1_price, f"{sid} invalid SHORT SL/TP"
                    if sig.tp2_price is not None:
                        assert sig.tp2_price <= sig.tp1_price


def test_zero_lookahead_feature_cache() -> None:
    bars = _make_bars(220)
    fc_prefix = FeatureCache()
    fc_full = FeatureCache()

    for b in bars[:150]:
        snap_p = fc_prefix.update("XAUUSD", b, htf_trend=1)
    for b in bars:
        fc_full.update("XAUUSD", b, htf_trend=1)

    snap_f = fc_full.get("XAUUSD", "15m", bars[149].ts_ms)
    assert snap_f is not None
    assert snap_p == snap_f


def test_benchmark_34_strategies_under_15ms_per_bar() -> None:
    bars = _make_bars(320)
    fc = FeatureCache()
    strategies = list(StrategyRegistry.create_all().values())
    ctx = MarketContext(symbol="XAUUSD", h4_trend=1, h1_trend=1)

    # Warm up 220 bars
    for b in bars[:220]:
        fc.update("XAUUSD", b, htf_trend=1)

    t0 = time.perf_counter()
    for b in bars[220:]:
        snap = fc.update("XAUUSD", b, htf_trend=1)
        for strat in strategies:
            strat.evaluate(snap, ctx)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    avg_ms = elapsed_ms / 100.0
    assert avg_ms < 15.0, f"Benchmark too slow: {avg_ms:.2f}ms/bar"


def test_portfolio_promoter_and_locked_walk_forward() -> None:
    live_mat = {"S1": [0.01, -0.01, 0.01, -0.01] * 5}
    good = evaluate_promotion("S5", WalkForwardReport(0.62, 1200.0, 9.4, 54), live_mat, candidate_returns=[0.01, 0.01, -0.01, -0.01] * 5, active_live_count=4)
    assert good.approved is True

    bad_wfe = evaluate_promotion("S5", WalkForwardReport(0.45, 1200.0, 9.4, 54), live_mat, active_live_count=4)
    assert bad_wfe.approved is False

    bad_cap = evaluate_promotion("S5", WalkForwardReport(0.62, 1200.0, 9.4, 54), live_mat, active_live_count=8)
    assert bad_cap.approved is False

    wf_res = run_walk_forward(_make_bars(400), symbol="XAUUSD", n_windows=4, unlock_final_holdout=False)
    assert wf_res.holdout_locked is True
