# Complete Technical Audit
- Repository inventory: 312+ source/config files, Python 3.12 target, LF line endings enforced.
- Key defects discovered and resolved across audit passes:
  1. Telegram manual execution (`bot/handlers.py`) bypassed `RiskEngine`, `AdaptiveCapital`, and `validate_and_normalize_sltp` — **fixed** by routing through the unified risk path.
  2. `TwoStepConfirmManager.create()` rejected `SET_DAILY_TARGET:<usd>:<mode>` causing `/dailytarget` crash — **fixed** (`5e43546`).
  3. `PropFirmCircuitBreaker` lacked an explicit opt-in micro floor on `$55` Gold — **fixed** via `adaptive_micro_floor=True` (`13d7b1a`).
  4. `MetaVetoFilter.from_dict()` allowed under-sampled serialized models (`5m` n=66, `1H` n=57) — **fixed** (`min_train_samples=120`).
  5. Sub-minute `10s`/`30s` charts silently fell back to `15m`, lacked `secondsVisible`, and did not seed from first live tick — **fixed** (`ce2bcec`, `2f2a84b`, `0a28f83`).
  6. 6 E2E tests failed inside live `16:45–18:30 ET` rollover window due to unmocked `api.server.check_rollover_blackout` — **fixed** in `feat/zyphron-3.0`.
