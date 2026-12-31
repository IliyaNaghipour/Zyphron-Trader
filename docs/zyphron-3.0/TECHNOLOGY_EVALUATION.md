# Technology Evaluation Registry
| Candidate | Status | Rationale |
|---|---|---|
| Python 3.12 + `uv` | `ACCEPTED` | Fast reproducible lockfiles, Hetzner 2 GB VPS compatible |
| SQLite WAL (single-writer lock) | `ACCEPTED` | Zero extra RAM overhead vs Postgres/Redis on 2 GB VPS |
| NumPy + pure-Python indicators | `ACCEPTED` | Exact TradingView math, zero pandas/TA-Lib in `core/` |
| `mplfinance` (`Agg` + `plt.close`) | `ACCEPTED` | Low-RAM snapshots without Chromium/Playwright |
| LightGBM / PyTorch / Deep RL | `REJECTED` | Exceeds 2 GB VPS budget; insufficient OOS sample size for Gold |
| PostgreSQL / Redis / Microservices | `DEFERRED` | Unnecessary operational complexity at current single-VPS scale |
| Sub-minute `10s/30s` live tick bars | `EXPERIMENTAL` | Zero-mock chart/analysis live; auto-trade `SHADOW` by default due to spread/SL cost ratio |
