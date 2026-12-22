"""Unit tests for deterministic zero-AI self-learning & small-account ($10-$100, RR 1:2-1:3) engine."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from core.self_learning import (
    CandidateSignal,
    LearnedPolicy,
    SmallAccountConfig,
    run_100_learning_rounds,
    run_500_validation_backtests,
    simulate_small_account,
)


def test_no_external_ai_or_forbidden_imports() -> None:
    src = Path("core/self_learning.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    forbidden = {"openai", "anthropic", "google", "langchain", "litellm", "pandas", "fastapi", "aiogram"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden


def test_small_account_capital_rr_and_mandatory_sl_guards() -> None:
    with pytest.raises(ValueError):
        SmallAccountConfig(initial_capital=500.0, rr_ratio=2.0)
    with pytest.raises(ValueError):
        SmallAccountConfig(initial_capital=50.0, rr_ratio=1.2)

    # Signals without SL (sl_dist <= 0) must be rejected
    no_sl = CandidateSignal(1, 1_700_000_000_000, "S1", 1, 2500.0, 0.0, 10, "TRENDING", 30.0, 40.0, 0.5, {2.0: 2.0})
    pol = LearnedPolicy(rr_ratio=2.0)
    res = simulate_small_account([no_sl], pol, SmallAccountConfig(initial_capital=25.0, rr_ratio=2.0))
    assert res.trades == 0
    assert res.final_equity == 25.0


def test_100_learning_rounds_and_500_validation_runs() -> None:
    # Build synthetic dataset with toxic UTC hour 21 and profitable TRENDING hours 9-14
    sigs: list[CandidateSignal] = []
    for i in range(180):
        is_toxic = i % 3 == 0
        hour = 21 if is_toxic else 10
        reg = "RANGING" if is_toxic else "TRENDING"
        outcomes = {rr: (-1.0 if is_toxic else rr) for rr in (2.0, 2.25, 2.5, 2.75, 3.0)}
        sigs.append(
            CandidateSignal(
                bar_idx=i * 10,
                ts_ms=1_700_000_000_000 + i * 3_600_000,
                strategy_id="S_SYNTH",
                direction=1,
                entry_price=2600.0,
                sl_dist=5.0,
                utc_hour=hour,
                regime=reg,
                adx=14.0 if is_toxic else 32.0,
                chop=65.0 if is_toxic else 35.0,
                atr_pct=0.4,
                outcomes_by_rr=outcomes,
            )
        )

    lr = run_100_learning_rounds("S_SYNTH", sigs, rounds=100, seed=42)
    assert lr.rounds_completed == 100
    assert (21 in lr.best_policy.blocked_hours) or ("RANGING" in lr.best_policy.blocked_regimes) or (lr.best_policy.min_adx > 0)

    vs = run_500_validation_backtests("S_SYNTH", sigs, lr.best_policy, runs=500, seed=1000)
    assert vs.runs == 500
    assert vs.survival_rate_pct == 100.0
    assert vs.mean_profit_factor > 1.5
    assert vs.promoted is True
