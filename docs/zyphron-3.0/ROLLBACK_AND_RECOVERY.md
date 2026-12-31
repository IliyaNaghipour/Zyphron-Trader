# Rollback & Recovery Procedure
1. Code rollback: `git checkout <previous_tag_or_commit>` (all Zyphron 3.0 work lives on isolated branch `feat/zyphron-3.0`, leaving `main` at `0a28f83` intact).
2. Feature-flag rollback (no code deploy needed): set `ENABLE_ORDER_LIFECYCLE_TRACKER=False`, `ENABLE_MODEL_GOVERNANCE_GATE=False`, or `ENABLE_EXPERIMENT_REGISTRY=False`.
3. Database recovery: stop `pip-core.service`, restore latest atomic backup from `/root/pip-core-53/data/backups/*_pre_deploy_*.db`, restart `pip-core.service`, verify `Startup Reconciliation` completes before enabling entries.
4. Model rollback: call `transition_model_state(db, model_id, 'ROLLED_BACK')` and restore `rollback_ref` champion.
