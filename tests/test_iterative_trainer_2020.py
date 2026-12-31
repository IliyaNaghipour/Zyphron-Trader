"""Tests for backtest/iterative_trainer_2020.py: max-10-iteration loop, holdout separation & MC 1000."""
from __future__ import annotations

import math

from backtest.iterative_trainer_2020 import (
    HorizonPolicy,
    SimTrade,
    resample_ohlcv_bars,
    run_1000_monte_carlo_backtests,
    train_horizon_iterative,
)
from core.models import Bar


def _make_bars(n: int = 600) -> list[Bar]:
    bars: list[Bar] = []
    t0 = 1_600_000_000_000
    for i in range(n):
        trend = i * 0.25
        wave = math.sin(i * 0.35) * 14.0
        px = 1900.0 + trend + wave
        o = px - 1.5 if (i % 3 == 0) else px + 1.0
        c = px + 1.8 if (i % 3 == 0) else px - 0.8
        bars.append(Bar(t0 + i * 900_000, o, max(o, c) + 2.8, min(o, c) - 2.8, c, 150.0, "15m"))
    return bars


def test_monte_carlo_1000_respects_strict_small_account_skip() -> None:
    trades = [
        SimTrade(
            ts_ms=i * 1000, exit_ts_ms=(i + 1) * 1000, direction=1,
            entry=2500.0, sl=2490.0, sl_dist=10.0, exit_r=(2.0 if i % 2 == 0 else -1.0),
            net_r=(1.95 if i % 2 == 0 else -1.05), mae_r=-0.4, mfe_r=2.1,
            session="NEWYORK", regime="TRENDING", range_zone="DISCOUNT",
            utc_hour=14, setup="TEST", exit_reason="TP1",
        )
        for i in range(40)
    ]
    mc = run_1000_monte_carlo_backtests(trades, runs=200, max_single_risk_pct=3.0, strict_skip_small_acct=True)
    assert mc["runs"] == 200
    assert mc["survival_rate_pct"] == 100.0
    # Stratified MC: $1000 tier executes cleanly (0% skipped), $100 tier skips $10 SL trades (>3% cap)
    assert mc["by_account_tier"]["$1000"]["skipped_overrisk_pct"] == 0.0
    assert mc["by_account_tier"]["$100"]["skipped_overrisk_pct"] > 50.0


def test_iterative_trainer_caps_at_10_iterations_and_locks_holdout() -> None:
    bars = _make_bars(550)
    res = train_horizon_iterative("PIP_UNIFIED", bars, runs=100, max_iterations=10, spread_usd=0.25)
    assert res["status"] == "COMPLETED"
    assert res["iterations_run"] <= 10
    assert "locked_holdout" in res
    assert "monte_carlo_1000" in res
    assert res["mode_recommendation"] in ("LIVE", "SHADOW")


def test_resample_ohlcv_bars_all_higher_tfs() -> None:
    bars_15m = _make_bars(2400)  # ~25 days
    b30 = resample_ohlcv_bars(bars_15m, "30m")
    b1d = resample_ohlcv_bars(bars_15m, "1D")
    b1w = resample_ohlcv_bars(b1d, "1W")
    b1M = resample_ohlcv_bars(b1d, "1M")
    assert len(b30) in (len(bars_15m) // 2, len(bars_15m) // 2 + 1)
    assert len(b1d) >= 20
    assert len(b1w) >= 3
    assert len(b1M) >= 1
    assert all(b.tf == "30m" for b in b30)
    assert all(b.tf == "1D" for b in b1d)
    assert all(b.tf == "1W" for b in b1w)
    assert all(b.tf == "1M" for b in b1M)
    # Volume conservation check
    assert abs(sum(b.volume for b in b30) - sum(b.volume for b in bars_15m)) < 1e-6
    assert abs(sum(b.volume for b in b1d) - sum(b.volume for b in bars_15m)) < 1e-6

