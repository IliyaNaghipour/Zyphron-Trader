# Integration Contracts
- `core/execution_fsm.py`: Backward-compatible `ExecutionFSM` + new 10-state `OrderLifecycleTracker` (`CREATED..RECONCILING`), idempotent `DealFillRecord` dedup, timeout -> `UNKNOWN`, and `plan_multileg_compensation`.
- `core/execution_service.py`: Pure bidirectional BID/ASK pricing, `validate_and_normalize_sltp` (never flips wrong-side SL), and deterministic `make_correlation_id(symbol, tf, bar_ts_ms, strategy_id)`.
- `storage/migrations/010_experiment_registry.sql`: Expand-migrate-contract tables `experiment_registry` and `model_lifecycle_registry`.
- `storage/experiment_repo.py`: Single-writer WAL repository (`record_experiment`, `list_experiments`, `upsert_model_version`, `get_champion_model`, `transition_model_state`).
- `core/model_governance.py`: `ModelLifecycleState` + `ChampionChallengerGate` preventing unvalidated online learning or unauthorized live promotions.
