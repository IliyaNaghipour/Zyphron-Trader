# Zyphron Trader 3.0 — System Architecture
- Baseline commit: `0a28f83` | Dataset hash: `sha256:44bc2ab62a217586` | Target runtime: Hetzner Ubuntu 24.04 (2 GB RAM, Python 3.12, SQLite WAL).
- Single coordinated platform flow (zero parallel duplicate engines):
  `api/market_data.py` -> `core/quant_brain/feature_engine.py` -> `core/regime_engine.py` -> `core/strategy_engine.py` & `core/quant_brain/` -> `core/adaptive_capital.py` + `core/risk_engine.py` + `core/portfolio_risk.py` + `core/prop_guard.py` -> `core/execution_fsm.py` (`ExecutionFSM` + `OrderLifecycleTracker`) -> `brokers/` -> `storage/db.py` (WAL single-writer) -> `api/server.py` / `api/routes_v2.py` / `bot/handlers.py` / `webapp/` / `android-app/`.
- Feature flags in `config/settings.py`: `ENABLE_ORDER_LIFECYCLE_TRACKER`, `ENABLE_MODEL_GOVERNANCE_GATE`, `ENABLE_EXPERIMENT_REGISTRY` (all reversible).
- `core/` and `fundamental/` maintain zero imports from `ctrader_open_api`, `fastapi`, `aiogram`, `pandas`, or `TA-Lib`.
- `LIVE` execution remains strictly disabled until explicitly authorized.
