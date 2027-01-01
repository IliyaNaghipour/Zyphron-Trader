"""Phase 5 & 6 acceptance tests: backtest integrity, cost stress without double-charge, block bootstrap & holdout isolation."""
from __future__ import annotations

import inspect

import pytest

from backtest.integrity_and_stress import (
    block_bootstrap_stats,
    evaluate_trades_with_cost_stress,
    group_closed_executions,
)
from backtest.research_protocol import (
    HOLDOUT_STATUS_TAG,
    CandidateSelectionEngine,
    run_locked_reporting_evaluation,
)


def test_phase5_group_closed_executions_dedup_and_swap():
    execs = [
        {"broker_deal_id": "100", "client_order_id": "G1-L1", "gross_profit": 10.0, "commission": -1.0, "swap": -0.2, "net_profit": 8.8, "volume_lots": 0.01, "exec_ts_ms": 1000},
        {"broker_deal_id": "100", "client_order_id": "G1-L1", "gross_profit": 10.0, "commission": -1.0, "swap": -0.2, "net_profit": 8.8, "volume_lots": 0.01, "exec_ts_ms": 1000},
        {"broker_deal_id": "101", "client_order_id": "G1-L2", "gross_profit": 15.0, "commission": -1.0, "swap": -0.3, "net_profit": 13.7, "volume_lots": 0.01, "exec_ts_ms": 2000},
        {"broker_deal_id": "102", "broker_position_id": 55, "gross_profit": -5.0, "commission": -0.5, "swap": 0.0, "net_profit": -5.5, "volume_lots": 0.01, "exec_ts_ms": 3000},
    ]
    groups = group_closed_executions(execs)
    assert len(groups) == 2
    g1 = groups[0]
    assert g1["legs"] == 2
    assert g1["commission"] == pytest.approx(-2.0)
    assert g1["swap"] == pytest.approx(-0.5)
    assert g1["net_profit"] == pytest.approx(22.5)


def test_phase5_cost_stress_uses_per_trade_cost_r_without_double_charging():
    trades = [
        {"ts_ms": 1700000000000 + i * 86400000, "exit_ts_ms": 1700003600000 + i * 86400000, "r": 1.0 if i % 2 == 0 else -1.0, "cost_r": 0.12, "sl_dist": 4.0}
        for i in range(10)
    ]
    m1 = evaluate_trades_with_cost_stress(trades, cost_multiplier=1.0, symbol="XAUUSD")
    m15 = evaluate_trades_with_cost_stress(trades, cost_multiplier=1.5, symbol="XAUUSD")
    m2 = evaluate_trades_with_cost_stress(trades, cost_multiplier=2.0, symbol="XAUUSD")
    assert m1.expectancy_r == pytest.approx(0.0, abs=1e-4)
    assert m15.expectancy_r == pytest.approx(-0.06, abs=1e-4)
    assert m2.expectancy_r == pytest.approx(-0.12, abs=1e-4)
    # Different instrument contract size (EURUSD 100_000 vs XAUUSD 100)
    m_fx = evaluate_trades_with_cost_stress(trades, cost_multiplier=1.0, symbol="EURUSD")
    assert m_fx.turnover_lots < m1.turnover_lots


def test_phase5_block_bootstrap_reproducibility():
    rs = [1.5, -1.0, 2.0, -1.0, 1.2, -0.8, 0.9, -1.0, 2.5, -1.0, 0.7, -1.0]
    b1 = block_bootstrap_stats(rs, block_size=3, n_boot=500, seed=42)
    b2 = block_bootstrap_stats(rs, block_size=3, n_boot=500, seed=42)
    assert b1 == b2
    assert b1["method"] == "moving_block_bootstrap"
    assert b1["sample_warning"] == "LOW_SAMPLE_N_LT_100"
    assert b1["pf_ci95"][0] <= b1["pf"] <= b1["pf_ci95"][1]


def test_phase6_selection_boundary_structurally_blocks_holdout():
    sig = inspect.signature(CandidateSelectionEngine.select)
    param_names = set(sig.parameters.keys())
    assert not any("ho" in p.lower() or "holdout" in p.lower() for p in param_names)
    rep = run_locked_reporting_evaluation(
        [{"ts_ms": 1735689600000 + i * 86400000, "r": 1.0 if i % 2 == 0 else -0.8, "cost_r": 0.05, "sl_dist": 4.0} for i in range(10)]
    )
    assert rep["holdout_status"] == HOLDOUT_STATUS_TAG
    assert "block_bootstrap" in rep
