# System Dependency Map (Baseline `0a28f83`)
- `api` -> `backtest`, `bot`, `brokers`, `config`, `core`, `fundamental`, `predictive_engine`, `storage`
- `backtest` -> `config`, `core`, `storage`
- `bot` -> `api`, `brokers`, `core`, `fundamental`, `storage`
- `brokers` -> `bot`, `config`, `core`, `storage`
- `core` -> `fundamental` (zero circular dependencies)
- `predictive_engine` -> `backtest`, `core`, `fundamental`, `storage`
- Module 2-cycles detected: **0** (`MODULE_2_CYCLES: []`).
- Single SQLite writer: `storage/db.py` (`0` direct `sqlite3.connect()` calls outside `storage/db.py`).
