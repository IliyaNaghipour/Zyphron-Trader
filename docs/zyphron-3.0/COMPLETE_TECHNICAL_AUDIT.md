# Complete Technical Audit

- Repository inventory: 312+ source/config files, Python 3.12 target, LF line endings enforced.
- All prior audit fixes preserved (`5e43546`, `13d7b1a`, `ce2bcec`, `2f2a84b`, `0a28f83`, `e081fc1`, `4077750`).

## Critical Remediation Summary (Phases 1–6)

1. **Phase 1 — Normalized Broker Events & Durable Order Lifecycle Storage:**
   - Added `BrokerExecutionEventType`, `BrokerExecutionEvent`, `DealFillRecord.swap`, `apply_event()`, `has_real_exposure`, `to_record()`, `from_record()` to `core/execution_fsm.py` (including safe handling of out-of-order `SENT`/`ACCEPTED` and overfill -> `RECONCILING`).
   - Added SQLite migration `storage/migrations/011_order_lifecycle.sql` (`order_lifecycle`, `order_lifecycle_deals`, `compensation_actions`) and `storage/order_lifecycle_repo.py`.
   - Built pure-Python `core/execution_coordinator.py` (`ExecutionCoordinator`) and wired it into `brokers/ctrader_adapter.py` (`on_execution_event` on `_handle_execution_event` and `_handle_disconnect`) and `api/server.py` (restores persisted trackers on startup).
2. **Phase 2 — Real Startup & Reconnect Reconciliation Gate:**
   - Implemented `ExecutionCoordinator.reconcile_with_broker(...)` (fail-closed on unavailable broker, missing local orders, orphan broker positions, or volume mismatch; replays deals idempotently; unlocks `fsm.mark_reconciled()` only when clean; keeps risk-reducing actions available while halted).
3. **Phase 3 — Executable & Verified Multi-Leg Compensation:**
   - Replaced plan-only logging in `api/server.py` with `await coordinator.execute_multileg_compensation(...)` (idempotent guard, refuses blind close when any leg is `UNKNOWN`, cancels pending unfilled legs, executes opposite-side close with bounded retries, verifies broker exposure dropped, persists every action to `compensation_actions`, and fires critical alerts on failure).
4. **Phase 4 — Unified Authoritative Risk Execution Service:**
   - Created `core/risk_service.py` (`UnifiedRiskRequest`, `UnifiedRiskDecision`, `evaluate_unified_order_risk`) enforcing strict quote freshness (`MISSING_QUOTE`/`STALE_QUOTE`), strict multi-currency FX conversion (`MISSING_FX_CONVERSION`), conservative floor-based lot normalization (`MIN_VOLUME_EXCEEDS_RISK_BUDGET`), real spread/slippage/commission, and zero cap lifting.
   - Removed all `max(0.25, acp_*.max_single_trade_risk_pct)` occurrences across `api/server.py` and `bot/handlers.py`, and replaced `enforce_quote_age=False` in Telegram manual proposal execution with live quote evaluation.
5. **Phase 5 — Backtest Integrity, Cost Modeling & Block Bootstrap:**
   - Upgraded `backtest/integrity_and_stress.py`: deal-ID deduplication, collision-free fallback grouping, explicit `swap` accumulation, instrument-specific `contract_size`, per-trade `cost_r` scaling (no double-charging at `1.0x`), explicit Balsara RoR assumptions, and reproducible `block_bootstrap_stats(method="moving_block_bootstrap", block_size=5, n_boot=2000, seed=42)`.
6. **Phase 6 — Structural Holdout Isolation & Regenerated Evidence:**
   - Created `backtest/research_protocol.py` (`CandidateSelectionEngine.select()` structurally cannot accept Holdout parameters; `run_locked_reporting_evaluation()` runs only after all decisions are finalized).
   - Regenerated `docs/zyphron-3.0/research_results.json` (`sha256:44bc2ab62a217586`): **9/10 `REJECTED`, 1/10 `SHADOW` (`Z3-EXP-008`, `1H`)**.

## Final Mandate Remediation (P0-1, P0-2, P0-3)

- **P0-1 — Operational Reconciliation Readiness Gate:** Added `reconcile_hook` to `CTraderAdapter.__init__` and invoked it in `_run_handshake()` before `self.reconciled = True; self.fsm.mark_reconciled()`. Wired `reconcile_hook` and `coordinator.can_submit_new_entry()` across `api/server.py` (unified & scalp gates) and `api/routes_v2.py` (`/orders/quick` & `/proposals/{id}/execute`).
- **P0-2 — Chart Engine & Real-Time Data Synchronization:** Added `mergeAndDedupeBars` & `upsertClosedBar` to `webapp/src/chart/liveCandleSync.ts`; fixed `webapp/src/App.tsx` (clear `liveBar` on sym/tf switch, guard WS `bar` events strictly to active sym/tf, debounced `resyncCandles()` on bar close so indicators/zones/structure refresh live); fixed `webapp/src/chart/ChartPane.tsx` (empty `bars` cleanup, canonical dedup/sort before `series.setData`, `heikin_ashi` visibility-resume flush). Added Vitest and backend E2E tests (`test_chart_realtime_sync_e2e.py`).
- **P0-3 — Centralized Risk Enforcement in `api/routes_v2.py`:** Routed `/orders/quick` and `/proposals/{id}/execute` through `evaluate_unified_order_risk(...)`, replacing ad-hoc `RiskEngine` calls and removing the fallback that forced `vol_cents = min_vol` when below minimum volume.

- **Conditional Merge Gate Status:** **`MERGE HELD`** (`PR #1` NOT merged to `main` because live Demo fill validation requires open market ticks and `Z3-EXP-008` requires `n >= 100` forward Shadow trades).
- **Final Verdict:** **`APPROVED FOR EXTENDED SHADOW`** (`DEMO` fill validation `BLOCKED` until market reopens; `LIVE` strictly disabled).
