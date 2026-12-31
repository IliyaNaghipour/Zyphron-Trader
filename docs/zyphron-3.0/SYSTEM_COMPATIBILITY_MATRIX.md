# System Compatibility Matrix
| Module | Depends On | API/DB Impact | Status |
|---|---|---|---|
| `core/execution_fsm.py` | `core/models.py` | Backward-compatible additive tracker | `COMPATIBLE` |
| `core/execution_service.py` | stdlib only | Additive `make_correlation_id` | `COMPATIBLE` |
| `core/model_governance.py` | stdlib only | New pure governance gate | `COMPATIBLE` |
| `storage/migrations/010_experiment_registry.sql` | `storage/db.py` | `CREATE TABLE IF NOT EXISTS` (idempotent) | `COMPATIBLE` |
| `bot/handlers.py` | `core/risk_engine.py`, `core/adaptive_capital.py` | Stricter safety on manual TG execute | `COMPATIBLE` |
| `api/server.py` | `core/execution_service.py` | Additive `correlation_id` in proposal payload | `COMPATIBLE` |
| `webapp/` & `android-app/` | `/api/*`, `/api/v2/*` | Zero breaking field changes | `COMPATIBLE` |
