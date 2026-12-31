"""Zyphron 3.0 Phase 2: Backtest ledger grouping, daily equity returns & 1.5x/2.0x cost stress tests."""
from __future__ import annotations

import pytest

from backtest.integrity_and_stress import (
    compute_daily_equity_returns,
    evaluate_trades_with_cost_stress,
    group_closed_executions,
)


def test_group_closed_executions_never_double_counts_legs() -> None:
    execs = [
        {"position_group_id": "G1", "client_order_id": "G1-L1", "gross_profit": 10.0, "commission": -0.07, "net_profit": 9.93, "volume_lots": 0.01, "exec_ts_ms": 1000},
        {"position_group_id": "G1", "client_order_id": "G1-L2", "gross_profit": 20.0, "commission": -0.07, "net_profit": 19.93, "volume_lots": 0.01, "exec_ts_ms": 2000},
        {"client_order_id": "G2-S1", "gross_profit": -8.0, "commission": -0.07, "net_profit": -8.07, "volume_lots": 0.01, "exec_ts_ms": 3000},
    ]
    groups = group_closed_executions(execs)
    assert len(groups) == 2
    assert groups[0]["legs"] == 2
    assert groups[0]["net_profit"] == pytest.approx(29.86)
    assert groups[1]["legs"] == 1
    assert groups[1]["net_profit"] == pytest.approx(-8.07)


def test_daily_equity_returns_and_cost_stress_monotonicity() -> None:
    day_ms = 86_400_000
    t0 = 1_767_225_600_000  # 2026-01-01 UTC
    snaps = [
        (t0 + 1000, 1000.0),
        (t0 + 2000, 1010.0),  # same day close = 1010
        (t0 + day_ms + 1000, 1030.2),  # +2.0% daily return
        (t0 + 2 * day_ms + 1000, 1019.898),  # -1.0% daily return
    ]
    rets = compute_daily_equity_returns(snaps)
    assert len(rets) == 2
    assert rets[0] == pytest.approx(0.02, rel=1e-4)
    assert rets[1] == pytest.approx(-0.01, rel=1e-4)

    trades = [
        {"ts_ms": t0 + i * day_ms, "exit_ts_ms": t0 + i * day_ms + 3_600_000, "r": (1.8 if i % 2 == 0 else -1.0), "sl_dist": 4.0}
        for i in range(40)
    ]
    r1 = evaluate_trades_with_cost_stress(trades, start_equity=1000.0, cost_multiplier=1.0)
    r15 = evaluate_trades_with_cost_stress(trades, start_equity=1000.0, cost_multiplier=1.5)
    r2 = evaluate_trades_with_cost_stress(trades, start_equity=1000.0, cost_multiplier=2.0)

    assert r1.end_equity > r15.end_equity > r2.end_equity
    assert r1.profit_factor > r15.profit_factor > r2.profit_factor
    assert r1.trade_groups == 40
    assert r1.days_observed == 39  # 40 daily close snapshots produce 39 daily returns
