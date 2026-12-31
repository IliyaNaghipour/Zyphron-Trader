-- Zyphron Trader 3.0: Experiment Registry & Model Lifecycle Governance (expand-migrate-contract)
CREATE TABLE IF NOT EXISTS experiment_registry (
    experiment_id TEXT PRIMARY KEY,
    git_commit TEXT NOT NULL,
    dataset_hash TEXT NOT NULL,
    strategy_id TEXT NOT NULL,
    strategy_version TEXT NOT NULL DEFAULT '5.3.0',
    timeframe TEXT NOT NULL,
    symbol TEXT NOT NULL DEFAULT 'XAUUSD',
    hypothesis TEXT NOT NULL,
    params_json TEXT NOT NULL,
    train_period TEXT NOT NULL,
    val_period TEXT NOT NULL,
    oos_period TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('ACCEPTED', 'REJECTED', 'SHADOW', 'PENDING')),
    rejection_reason TEXT,
    created_at_utc INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_exp_registry_strategy_tf
    ON experiment_registry(strategy_id, timeframe, created_at_utc DESC);

CREATE TABLE IF NOT EXISTS model_lifecycle_registry (
    model_id TEXT PRIMARY KEY,
    version TEXT NOT NULL,
    strategy_id TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN (
        'RESEARCH', 'TRAINING', 'VALIDATION', 'CHALLENGER',
        'SHADOW', 'APPROVED', 'ACTIVE', 'DEPRECATED', 'ROLLED_BACK'
    )),
    experiment_id TEXT,
    dataset_hash TEXT NOT NULL,
    feature_schema TEXT NOT NULL,
    params_json TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    rollback_ref TEXT,
    authorized_by TEXT,
    updated_at_utc INTEGER NOT NULL,
    FOREIGN KEY (experiment_id) REFERENCES experiment_registry(experiment_id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_model_lifecycle_state
    ON model_lifecycle_registry(strategy_id, timeframe, state);
