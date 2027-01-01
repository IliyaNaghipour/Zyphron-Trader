# Execution & Broker Audit
- `clientOrderId`: Enforced `<= 50` characters in both `core/execution_fsm.py` and `brokers/ctrader_adapter.py`.
- Reconciliation gate: `ExecutionFSM.trading_enabled` defaults to `False` until startup reconciliation completes.
- Partial fills & timeouts: `OrderLifecycleTracker` deduplicates fills by `deal_id`, computes weighted average fill price & actual commissions, and treats timeouts as `UNKNOWN` (never unfilled).
- Multi-leg failures: `plan_multileg_compensation` returns `RECONCILE_SINGLE_LEG` for unknown legs and `FLATTEN_ORPHAN_LEG` for confirmed partial-group failures.
- Server-side protection: `relativeStopLoss` attached on live cTrader entries; PnL evaluated on executable exit side (BID for BUY, ASK for SELL).
