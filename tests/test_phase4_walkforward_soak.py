"""Phase 4 TDD (RED -> GREEN): Honest Walk-Forward backtest & mandatory 8-12 week Shadow/Demo Soak evaluator."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from core.models import Bar
from core.readiness_gate import evaluate_live_readiness
from core.strategy_engine import TrendPullbackLimitStrategy

ROOT = Path(__file__).resolve().parent.parent


def _synthetic_xau_15m(n: int = 1600, base_px: float = 2650.0) -> list[Bar]:
    # Start Monday 2025-01-06 00:00 UTC
    t0 = 1_736_121_600_000
    bars: list[Bar] = []
    px = base_px
    for i in range(n):
        cycle = i % 96
        drift = 0.35 if cycle < 60 else -0.40
        shock = -1.6 if (i % 9 == 0) else (1.4 if (i % 13 == 0) else 0.0)
        o = px
        c = px + drift + shock
        h = max(o, c) + 1.4
        lo = min(o, c) - 1.4
        bars.append(Bar(t0 + i * 900_000, o, h, lo, c, 100.0, "15m"))
        px = max(1800.0, c)
    return bars


def test_honest_walkforward_friction_purge_holdout_baseline_and_ci() -> None:
    from backtest.honest_walkforward import CostModel, run_honest_walkforward

    bars = _synthetic_xau_15m(1400)
    rep_base = run_honest_walkforward(
        bars,
        TrendPullbackLimitStrategy(min_atr=0.5),
        cost_model=CostModel(spread_usd=1.20, commission_per_001_lot_usd=0.07, slippage_usd=0.10),
        n_folds=3,
        purge_bars=16,
        embargo_bars=8,
        holdout_bars=240,
        unlock_holdout=False,
        bootstrap_iters=200,
    )
    assert rep_base["holdout_locked"] is True
    assert rep_base["holdout_trades"] == 0
    assert rep_base["purge_bars"] == 16
    assert rep_base["embargo_bars"] == 8
    assert "cost_scenarios" in rep_base
    assert set(rep_base["cost_scenarios"].keys()) == {"raw_025", "base_120", "pessimistic_15x"}
    assert "random_baseline" in rep_base
    assert "expectancy_r_ci95" in rep_base and len(rep_base["expectancy_r_ci95"]) == 2
    assert "profit_factor_ci95" in rep_base and len(rep_base["profit_factor_ci95"]) == 2


def test_shadow_soak_evaluator_and_readiness_gate_integration() -> None:
    from core.shadow_soak import evaluate_shadow_soak

    # Pure Python AST check
    forbidden = {"ctrader_open_api", "fastapi", "aiogram", "pandas", "talib"}
    tree = ast.parse((ROOT / "core/shadow_soak.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                assert a.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden

    t_start = 1_700_000_000
    t_9w = t_start + int(9 * 7 * 86_400)

    # 1. Fail when fewer than 8 weeks
    short_rep = evaluate_shadow_soak(
        started_at_utc=t_start,
        now_utc=t_start + int(4 * 7 * 86_400),
        trade_rs=[1.0, -0.5] * 35,
        reconcile_errors=0,
    )
    assert short_rep["passed"] is False
    assert "SOAK_WEEKS_LT_8" in short_rep["failed_criteria"]

    # 2. Pass when >= 8 weeks, >= 60 trades, PF >= 1.20, expectancy > 0, DD <= 6%, reconcile_errors == 0
    good_rs = ([1.2, 1.0, -0.6] * 25)  # 75 trades, PF = (25*2.2)/(25*0.6)=3.67, DD=0.6R
    pass_rep = evaluate_shadow_soak(
        started_at_utc=t_start,
        now_utc=t_9w,
        trade_rs=good_rs,
        risk_pct_per_trade=0.5,
        reconcile_errors=0,
    )
    assert pass_rep["passed"] is True
    assert pass_rep["weeks_completed"] >= 9.0
    assert pass_rep["closed_trades"] == 75
    assert pass_rep["profit_factor"] >= 1.20
    assert pass_rep["expectancy_r"] > 0.0
    assert pass_rep["max_dd_pct"] <= 6.0

    # 3. Verify readiness_gate consumes shadow_soak_report fields accurately
    rg = evaluate_live_readiness(
        env_name="LIVE",
        orphan_cnt=0,
        dup_cids=0,
        closed_demo_trades=80,
        min_demo_trades=30,
        backup_cnt=2,
        upcoming_events=5,
        oauth_days_remaining=20.0,
        fred_active=True,
        wfe_val=0.65,
        calibrated=True,
        rss_mb=220.0,
        shadow_soak_weeks=pass_rep["weeks"],
        shadow_pf=pass_rep["profit_factor"],
        shadow_expectancy_r=pass_rep["expectancy_r"],
    )
    soak_gate = next(g for g in rg.gates if g["id"] == "shadow_soak_gate")
    assert soak_gate["passed"] is True
    assert rg.allowed is True
