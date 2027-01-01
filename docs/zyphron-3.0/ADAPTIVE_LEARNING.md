# Adaptive Learning & Model Governance
- `core/reward_engine.py`: Bounded `-100..+100` score, 5 risk modes (`PEAK_CONFIDENCE` 1.15x to `DEFENSIVE_RECOVERY` 0.50x), Anti-Revenge invariant, automatic mistake diagnosis (`MFE_GIVEBACK`, `WIDE_SPREAD_LOSS`, `IMMEDIATE_STOPOUT`, `REPEAT_HOUR_LOSS`), UTC hour quarantine.
- `core/model_governance.py`: 9-state lifecycle (`RESEARCH`..`ROLLED_BACK`) + `ChampionChallengerGate` requiring passing unit/integration/regression tests, minimum OOS trades, `1.5x` cost-stress PF threshold, beating champion, and explicit `authorized_by` before `ACTIVE`.
- `storage/migrations/010_experiment_registry.sql` + `storage/experiment_repo.py`: Persistent SQLite WAL registry linking every model version to its `experiment_id` and `dataset_hash`.
