# Backtest Validation & Stress Methodology
- Module: `backtest/integrity_and_stress.py`.
- Closed-trade grouping (`group_closed_executions`): Groups multi-leg/partial broker executions into single trade groups (2 legs = 1 trade group).
- Daily equity returns (`compute_daily_equity_returns`): Computed strictly from chronological daily account equity snapshots (never bootstrapping trade returns as daily returns).
- Cost stress scenarios: Deterministic `1.0x`, `1.5x`, and `2.0x` transaction-cost multipliers reporting Net Profit, PF, Expectancy, WR, Payoff, Sharpe, Sortino, Calmar, Max DD, Recovery Factor, CVaR 95%, Risk of Ruin, and Turnover.
- Verified in `tests/test_zyphron3_backtest_integrity.py`.
