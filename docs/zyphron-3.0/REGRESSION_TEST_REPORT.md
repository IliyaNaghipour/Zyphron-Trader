# Regression Test Report
- New suites added in Zyphron 3.0:
  - `tests/test_zyphron3_financial_execution.py` (min-lot cap, FX conversion, volume rounding, 10-state partial fills, duplicate deals, timeout -> UNKNOWN, multi-leg compensation, SL validation, reconciliation gate).
  - `tests/test_zyphron3_backtest_integrity.py` (multi-leg grouping, daily equity returns, `1.0x/1.5x/2.0x` cost stress monotonicity).
  - `tests/test_zyphron3_governance.py` (migration 010 idempotency, experiment registry CRUD, champion/challenger gate & authorization).
  - `tests/test_zyphron3_scalability.py` (11 reference tiers + `$50->$300/mo` mathematical ruin assessment).
- Clock-independent CI fixes applied to 6 E2E tests (`api.server.check_rollover_blackout` mocked in test scope only; production rollover guard untouched) + polling wait in `test_auto_trade_end_to_end_live_vs_shadow_and_disabled`.
