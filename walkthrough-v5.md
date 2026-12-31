# PIP Core 5.3 — V5 Entry Engine & Optimized Auto-Chart Drawing Walkthrough

**Date:** 2026-12-28  
**Report JSON:** `logs/training_report_upgraded_v5_2020_2026.json`  
**Core Purity Check:** `PURITY_OK` (zero `sklearn`, `pickle`, `pandas`, `fastapi`, `aiogram`, `ctrader_open_api` imports in `core/` or `fundamental/`)

---

## 1. Summary of Implemented Architecture

### A. V5 Causal Structure & Dual-Path Entry Engine (`Zero-Regression`)
- **`core/quant_brain/structure_entry_engine.py`** (pure Python, `@dataclass(slots=True)`):
  - `CausalStructureTracker(lookback=120, left=3, right=2)`: strictly causal confirmed pivots (`confirmed_at_idx = pivot_idx + 2`), market structure state (`BULLISH`, `BEARISH`, `BULLISH_CHOCH`, `BEARISH_CHOCH`, `RANGING`), dynamic causal trendline break detection (`compute_dynamic_trendline_break`, with touch counting for chart quality), and `KeyZoneMap`.
  - `DualPathEntryEngine(ttl_bars=8, enable_entry3_rejection=False)`: Immediate S/R Clearance Guard (`< 0.60 * ATR` arms `ArmedSetup`), `ENTRY_1_PULLBACK` (MARKET confirmation), `ENTRY_2_BREAKOUT` (MARKET confirmation), locked `ENTRY_3_REJECTION` (default `False`), `snap_structural_tp` (hard `R:R >= 2.0` floor), and idempotent `consume_setup(setup_id)`.
- **`core/quant_brain/feature_engine.py`**: added 9 default-safe V5 fields to `QuantFeatureBar` without altering any V4 indicator or feature math.
- **`config/settings.py`**: added `ENABLE_V5_ENTRY_ENGINE=False`, `ENABLE_V5_FAST_5M_TRIGGER=True`, and `ENABLE_V5_ENTRY3_REJECTION=False`.
- **`backtest/iterative_trainer_2020.py` & `scripts/run_2020_iterative_training.py`**: added `enable_v5_entry_engine` flag on `HorizonPolicy`, `train_horizon_ab_v5(...)` with strict Auto-Fallback Lock, and `--ab-test-v5` CLI flag.
- **`api/server.py`**: wired V5 engine state, Fast `5m` Sniper Trigger consuming `15m`/`30m` `ArmedSetup`s idempotently under `_auto_trade_lock`, all 5 atomic pre-execution safety guards (Idempotency Lock, Live Spread & Slippage Guard, SQLite `MetaVetoFilter`, `atr_volatility_scale`, Portfolio Heat `<= 3.0%` & anti-hedge), and `/api/status` `v5_structure` telemetry.

### B. Optimized Automated Chart Drawing & Clean Mobile-First UX
- **`core/structure_analyzer.py` & `api/routes_v2.py`**:
  - Expanded analysis window to **`480` bars** (`range_lookback=96`).
  - Integrated `CausalStructureTracker` as single source of truth for up to **2 primary active trendlines + 1 recently broken trendline**, **2 most recent `CHoCH`/`BOS` break segments**, **de-duplicated S/R zones (merged `< 0.60 * ATR`, max `4`: 2 resistances above + 2 supports below)**, **1 latest sloped flag channel**, and live V5 **`armed_setup`** overlay passthrough.
- **`webapp/src/chart/autoStructurePrimitive.ts` [NEW]**:
  - Dedicated `lightweight-charts` canvas primitive rendering active/broken causal trendlines (projected right `+10` bars with anchor dots), true parallel sloped Flag channels, `CHoCH`/`BOS` dotted breaks, soft S/R zones (`9%` fill), V5 `ArmedSetup` levels (`RETEST`, `BRK LVL`, `INVAL`, `TP1*`), **vertical label collision avoidance** (`minGap = 16px`), and **zoom-aware density culling**.
- **`webapp/src/chart/ChartPane.tsx`, `MultiChartGrid.tsx`, `ChartScreen.tsx`, `AutoAnalysisBanner.tsx`, `App.tsx`, `theme.css`**:
  - Initial candle load raised `500 → 600` bars; initial framing widened to **`165` bars (desktop) / `115` bars (mobile)** with `rightOffset: 14` (22 when heatmap active) and one-tap **`Wide ⤢`** button.
  - `AutoAnalysisBanner` converted to a **26px single-row horizontally scrollable strip** (never wraps or squeezes chart height).
  - Clean `Layers ▾` toolbar (`role="toolbar"`, `aria-pressed`) with **`Auto`**, **`TL`**, **`Zones`**, **`CHoCH`**, **`Clean / Full`** density preset (default `Clean` hides noisy 1234/sweep arrows), and **`Wide ⤢`**.
- **`bot/chart_snapshot.py`**: added optional `trendlines` (`alines`) and wider `figsize=(10, 5.5)` while keeping `plt.close("all")` in `finally`.

---

## 2. A/B Benchmark Results — V4 (`OFF`) vs V5 (`ON`) on Real 2020–2026 Data

Run command:
```powershell
.\.venv\Scripts\python.exe -m scripts.run_2020_iterative_training --all-timeframes --skip-fetch --runs 1000 --max-iterations 12 --ab-test-v5 --out-json logs/training_report_upgraded_v5_2020_2026.json
```

| TF | Strategy | Selected | Mode | V4 Trades | V4 Holdout WR | V4 Holdout PF | V4 1.5× PF | V4 Net R | V4 MC95 DD $1k | V5 Trades | V5 Holdout WR | V5 Holdout PF | V5 1.5× PF | V5 Net R | V5 MC95 DD $1k | V5 Path Breakdown (`DIRECT / PB / BO`) | Decision Reason |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| **`5m`** | `PIP_SCALP` | **V4** | `LIVE` | 54 | 55.56% | 1.652 | 1.654 | +16.76R | 9.70% | 49 | 42.86% | 0.716 | 0.550 | -8.58R | 18.30% | `34 / 3 / 12` | Auto-Fallback (V5 failed gates) — user `5m` preserved |
| **`15m`** | `PIP_UNIFIED` | **V4** | `LIVE` | 140 | 50.00% | 1.668 | 1.576 | +49.72R | 13.21% | 64 | 43.75% | 1.392 | 1.323 | +15.11R | 19.23% | `37 / 17 / 10` | Auto-Fallback (Quality Guard; V5 passed all 8 gates) |
| **`30m`** | `PIP_UNIFIED` | **V4** | `LIVE` | 73 | 50.68% | 1.478 | 1.398 | +17.90R | 16.82% | 65 | 50.77% | 1.567 | 1.516 | +19.00R | 15.55% | `37 / 15 / 13` | Auto-Fallback (Train PF 1.15 < 1.561; V5 beat Holdout PF & DD) |
| **`1H`** | `PIP_UNIFIED` | **V4** | `LIVE` | 26 | 46.15% | 1.951 | 1.901 | +13.76R | 16.35% | 48 | 45.83% | 1.786 | 1.740 | +21.09R | 24.59% | `31 / 9 / 8` | Auto-Fallback (V5 failed Train/Val/DD gates) |
| **`4H`** | `PIP_SWING` | **V5** | **`LIVE`** | 59 | 47.46% | 1.828 | 1.804 | +26.14R | 20.23% | **25** | **52.00%** | **2.462** | **2.438** | **+16.33R** | **5.88%** | `13 / 9 / 3` | **V5 GRADUATED (`V4` failed Train PF 0.895 & DD 20.23%)** |
| `1m` | `PIP_SCALP` | V4 | `SHADOW` | 360 | 42.78% | 0.916 | 0.798 | -18.86R | 27.25% | 327 | 41.28% | 1.005 | 0.879 | +0.99R | 28.95% | `220 / 57 / 50` | Both SHADOW (V5 flipped holdout Net R positive) |
| `1D` | `PIP_SWING` | V4 | `SHADOW` | 17 | 35.29% | 0.694 | 0.689 | -3.40R | 6.51% | 16 | 37.50% | 0.735 | 0.729 | -2.68R | 6.59% | `11 / 4 / 1` | Both SHADOW (`holdout_trades<20`) |
| `1W` | `PIP_SWING` | V4 | `SHADOW` | 6 | 16.67% | 0.000 | 0.000 | -3.37R | 100.0% | 6 | 16.67% | 0.000 | 0.000 | -3.37R | 100.0% | `6 / 0 / 0` | Both SHADOW (`holdout_trades<20`) |

### Key Takeaway
- **Zero-Regression Guarantee Proven:** Every existing `LIVE` timeframe (`5m`, `15m`, `30m`, `1H`) kept its proven V4 policy untouched, while **`4H` (`PIP_SWING`) graduated from `SHADOW` to `LIVE` under V5**, cutting `MC95 DD $1k` from **`20.23%` → `5.88%`** and raising `Holdout PF` from **`1.828` → `2.462`**.
- **Noteworthy Observation on `30m`:** V5 passed all 8 gates on `30m` and improved Holdout WR (`50.68% → 50.77%`), Holdout PF (`1.478 → 1.567`), `1.5× PF` (`1.398 → 1.516`), Net R (`+17.90R → +19.00R`), and MC95 DD (`16.82% → 15.55%`), though the strict `Train PF` non-regression guard kept `V4` active.

---

## 3. Verification Results

- **Core Purity:** `PURITY_OK`
- **V5 & Structure Unit Tests:**
  - `tests/test_pip_core_53_upgrade.py`: **27/27 passed** (including all 6 new V5 tests)
  - `tests/test_structure_analyzer.py`, `tests/test_iterative_trainer_2020.py`, `tests/test_api_and_bot.py`: **11/11 passed**
- **Full `pytest -q`:** **294 passed, 2 pre-existing failures unrelated to V5/chart changes:**
  - `tests/test_all_timeframes_1m_dynamic.py::test_scalp_strategy_allows_1m_with_scaled_atr` (pre-existing fixture `atr14=0.55` below price-relative floor at `$3,700`)
  - `tests/test_bot_ui_history_zero_mock_symbols.py::test_zero_mock_defaults_and_paginated_history_over_30` (pre-existing assertion expecting `120` instead of `60` closing executions)
- **WebApp Build & Tests:**
  - `npm.cmd run build` (`tsc --noEmit && vite build`): **PASSED** in 11.31s
  - `npx.cmd vitest run`: **8/8 files, 39/39 tests PASSED**
