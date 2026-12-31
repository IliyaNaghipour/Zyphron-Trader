# Complete Technical Audit

- Repository inventory: 312+ source/config files, Python 3.12 target, LF line endings enforced.
- Key defects discovered and resolved across initial audit passes:
  1. Telegram manual execution (`bot/handlers.py`) bypassed `RiskEngine`, `AdaptiveCapital`, and `validate_and_normalize_sltp` — **fixed** by routing through the unified risk path.
  2. `TwoStepConfirmManager.create()` rejected `SET_DAILY_TARGET:<usd>:<mode>` causing `/dailytarget` crash — **fixed** (`5e43546`).
  3. `PropFirmCircuitBreaker` lacked an explicit opt-in micro floor on `$55` Gold — **fixed** via `adaptive_micro_floor=True` (`13d7b1a`).
  4. `MetaVetoFilter.from_dict()` allowed under-sampled serialized models (`5m` n=66, `1H` n=57) — **fixed** (`min_train_samples=120`).
  5. Sub-minute `10s`/`30s` charts silently fell back to `15m`, lacked `secondsVisible`, and did not seed from first live tick — **fixed** (`ce2bcec`, `2f2a84b`, `0a28f83`).
  6. 6 E2E tests failed inside live `16:45–18:30 ET` rollover window due to unmocked `api.server.check_rollover_blackout` — **fixed** in `feat/zyphron-3.0`.

## Independent Verification Mission Findings & Fixes (`feat/zyphron-3.0`)

Five concrete defects were uncovered in PR #1 (`e081fc1`) and remediated on `feat/zyphron-3.0`:

1. **Unwired Runtime Components & No-Op Feature Flags (HIGH)** — `OrderLifecycleTracker`, `plan_multileg_compensation`, `ChampionChallengerGate`, `experiment_repo`, and all three feature flags (`ENABLE_ORDER_LIFECYCLE_TRACKER`, `ENABLE_MODEL_GOVERNANCE_GATE`, `ENABLE_EXPERIMENT_REGISTRY`) had zero runtime callers in `api/`, `brokers/`, or `bot/`.
   - **Fix:** Wired all three feature flags into `api/server.py` (`lifespan` state + auto-trade RPC submission loop + partial-failure `plan_multileg_compensation`) and exposed additive `zyphron3_governance` telemetry via `/api/v2/brain/status` (`api/routes_v2.py`).
2. **`correlation_id` Not Persisted in SQLite (HIGH)** — `api/server.py` attached `correlation_id` to proposal dicts, but `trade_proposals` lacked the column and `storage/quant_repo.py` dropped it on insert.
   - **Fix:** Added backward-compatible `ALTER TABLE trade_proposals ADD COLUMN correlation_id TEXT` in `storage/db.py` (`init_schema`) and persisted/bound `correlation_id` in `storage/quant_repo.py`.
3. **Holdout 2025–2026 Leakage in Research Acceptance Script (HIGH)** — Original `scripts/run_zyphron3_research_cycles.py` lines 152 & 155 used `m_ho_15["profit_factor"]` and `m_ho_10["trade_groups"]` directly inside the `decision` rule.
   - **Fix:** Eliminated all `m_ho_*` references from decision/selection logic (now strictly Train 2020–2023 + Validation 2024). **Invalidated** the untouched quarantined status of the 2025–2026 Holdout (`INVALIDATED_PRIOR_LEAKAGE_REPORTING_ONLY`).
4. **Silent Risk Bypass in Telegram Manual Execution When Equity <= 0 (HIGH)** — `bot/handlers.py` fell back to `eff_lot = min_lot` whenever `get_equity()` returned `0.0`.
   - **Fix:** Changed to strict fail-closed rejection (`EQUITY_UNAVAILABLE`) before running `AdaptiveCapital` and `RiskEngine`.
5. **`OrderLifecycleTracker` Overfill & Out-of-Order ACK Bugs (MEDIUM-HIGH)** — Overfill (`0.05` on requested `0.03`) silently transitioned to `FILLED`, and late out-of-order `ACCEPTED` after `PARTIALLY_FILLED`/`FILLED` raised `RuntimeError`.
   - **Fix:** Overfill (`filled_volume > requested_volume + 1e-8`) now escalates to `RECONCILING` with `OVERFILL_DETECTED:<deal_id>` (including from `FILLED`), and stale out-of-order `ACCEPTED` ACKs are safely ignored.

- **Verified Safe:** `RiskEngine` rejected `NaN`, `Inf`, `-100.0`, `0.0` equity and `NaN` entry price with zero false approvals.
- **Final Independent Verdict:** **APPROVED FOR EXTENDED SHADOW** (`DEMO` forward fill validation remains `BLOCKED` until market reopens; `LIVE` strictly NOT authorized).
