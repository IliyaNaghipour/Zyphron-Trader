# Security Audit
- Secrets: Fail-fast `validate_production_secrets()`, zero hardcoded fallback keys in `storage/crypto_vault.py`, zero committed `.env` or SSH keys.
- SQL injection: Parameterized `?` placeholders across all `storage/*.py`; single-writer lock in `storage/db.py`.
- Auth & CORS: 101 backend routes; zero `allow_origins=['*']`; JWT required on all non-public endpoints; admin & approved-user middleware in Telegram bot.
- ML safety: Zero `pickle` / `joblib` deserialization (`np.load(..., allow_pickle=False)`).
- Order safety: `clientOrderId <= 50` chars, server-side `relativeStopLoss`, `TwoStepConfirmManager` with strict regex validation on `/dailytarget`.
