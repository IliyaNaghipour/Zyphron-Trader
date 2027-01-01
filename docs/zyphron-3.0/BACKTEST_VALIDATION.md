# Backtest Validation & Stress Methodology

- Module: `backtest/integrity_and_stress.py`.
- Closed-trade grouping (`group_closed_executions`): Groups multi-leg/partial broker executions into single trade groups (2 legs = 1 trade group).
- Daily equity returns (`compute_daily_equity_returns`): Computed strictly from chronological daily account equity snapshots (never bootstrapping trade returns as daily returns).
- Cost stress scenarios: Deterministic `1.0x`, `1.5x`, and `2.0x` transaction-cost multipliers reporting Net Profit, PF, Expectancy, WR, Payoff, Sharpe, Sortino, Calmar, Max DD, Recovery Factor, CVaR 95%, Risk of Ruin, and Turnover.
- Dataset integrity verified independently: `data/xauusd_15m_2020_now.csv` `sha256:44bc2ab62a217586` (`match=True`).

## Holdout Contamination Disclosure & New Forward Protocol

- **Prior leakage identified (`e081fc1`):** `scripts/run_zyphron3_research_cycles.py` lines 152 & 155 directly inspected `m_ho_15["profit_factor"]` and `m_ho_10["trade_groups"]` when assigning `ACCEPTED` / `SHADOW` / `REJECTED`.
- **Status:** The `2025–2026` Holdout is therefore **invalidated** as an untouched quarantined holdout and reclassified as **`INVALIDATED_PRIOR_LEAKAGE_REPORTING_ONLY`**.
- **Remediation:** `scripts/run_zyphron3_research_cycles.py` now enforces strict Train (`2020–2023`) + Validation (`2024`) selection only (verified by AST static check in `tests/test_zyphron3_independent_audit.py`).
- **New chronological evaluation protocol:** `2027_FORWARD_SHADOW_ONLY` — zero parameter tuning against live forward Shadow trades until a minimum statistically powered sample (`n >= 100` closed trade groups per timeframe) accumulates.

## Independent Bootstrap Uncertainty (`B=2000`, `seed=42`, Unweighted R-multiples)

| Strategy / Split | Trades `n` | PF (R-space) | 95% CI (PF) | E[R] | 95% CI (E[R]) | PF drop top-1 | PF drop top-3 | `P(PF > 1)` |
| --- | ---: | ---: | --- | ---: | --- | ---: | ---: | ---: |
| `1H` Train+Val (2020–2024) | 40 | 1.650 | `[0.664, 3.304]` | +0.3484 | `[-0.2229, +0.9280]` | 1.484 | 1.153 | 88.7% |
| `1H` 2025–2026 (reporting only) | 21 | 1.963 | `[0.672, 4.809]` | +0.5791 | `[-0.2473, +1.4581]` | 1.681 | 1.119 | 89.5% |
| `15m` Train+Val (2020–2024) | 152 | 0.856 | `[0.555, 1.270]` | -0.0918 | `[-0.3197, +0.1511]` | 0.832 | 0.783 | 20.4% |
| `15m` 2025–2026 (reporting only) | 69 | 1.582 | `[0.903, 2.651]` | +0.3128 | `[-0.0619, +0.6900]` | 1.518 | 1.391 | 95.0% |

Note: Minor differences vs equity-compounded USD PF (`1.59`/`1.91`/`0.84`/`1.58`) are expected because compounding scales dollar risk by equity whereas the bootstrap operates on unweighted R-multiples.
