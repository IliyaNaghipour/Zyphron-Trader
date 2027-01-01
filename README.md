<div align="center">

<img src="./docs/assets/zyphron-hero-banner.jpg" alt="ZyphronTrade 3.5 Hero Banner" width="100%" />

<p><img src="./webapp/public/icon.svg" alt="ZyphronTrade Logo" width="76" height="76" /></p>

# ⚡ ZyphronTrade 3.5

**Unified Autonomous 6-Module Algorithmic Trading Platform, Adaptive Capital Router & TradingView Obsidian Terminal**

*Built on the pure-Python Single-Brain PIP Core 5.3 engine — engineered for zero-contradiction orchestration, fail-closed risk governance, and low-footprint Linux deployment (2 GB RAM VPS).*

[![CI](https://github.com/IliyaNaghipour/Zyphron-Trader/actions/workflows/ci.yml/badge.svg)](https://github.com/IliyaNaghipour/Zyphron-Trader/actions/workflows/ci.yml)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/Backend-FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![React 19](https://img.shields.io/badge/WebApp-React%2019%20%2B%20TypeScript-61DAFB?logo=react&logoColor=black)](https://react.dev/)
[![Lightweight Charts](https://img.shields.io/badge/Charts-Lightweight%20Charts%20v5-131722?logo=tradingview&logoColor=white)](https://www.tradingview.com/lightweight-charts/)
[![Android APK](https://img.shields.io/badge/Android-v2.3.0%20Signed-22C55E?logo=android&logoColor=white)](https://github.com/IliyaNaghipour/Zyphron-Trader/releases/latest)
[![Tests](https://img.shields.io/badge/Tests-411%2B%20Pytest%20%7C%2042%20Vitest-22C55E)](#quantitative-research--revalidation)
[![Protocol](https://img.shields.io/badge/Protocol-2027__FORWARD__SHADOW__ONLY-2962FF)](#quantitative-research--revalidation)
[![Genesis Gate](https://img.shields.io/badge/Runtime-Genesis%20Authority%20Required-F23645)](#genesis-control-plane--anti-ai-policy)
[![License: Proprietary](https://img.shields.io/badge/License-Proprietary%20%7C%20All%20Rights%20Reserved-red.svg)](./LICENSE)
[![No AI Training](https://img.shields.io/badge/AI%20%2F%20LLM-Training%20%26%20Scraping%20Prohibited-111827.svg)](./AI_POLICY.md)
[![Execution](https://img.shields.io/badge/Mode-DEMO--First%20%7C%20LIVE%20Gated-orange.svg)](#legal--financial-risk-disclaimer)

[**Live Terminal**](https://zafroon.zyphron.ir) · [**Download APK (v2.3.0)**](https://github.com/IliyaNaghipour/Zyphron-Trader/releases/latest) · [**Architecture**](#system-architecture) · [**Visual Showcase**](#system-visual-showcase) · [**Quant Revalidation**](#quantitative-research--revalidation) · [**Audit Docs**](./docs/zyphron-3.0/COMPLETE_TECHNICAL_AUDIT.md) · [**Security**](./SECURITY.md)

</div>

---

## Executive Overview

**ZyphronTrade 3.5** unifies broker execution, institutional risk controls, real-time multi-timeframe charting, causal quantitative research, and multi-user client delivery into a single zero-contradiction platform — with **zero duplicate strategy, risk, execution, or database engines**.

- **6-Module Zero-Contradiction Orchestrator (`core/orchestrator.py`):** Coordinates `KillSwitch > SyncSupervisor > NewsMacroGuardian > CapitalRouter > DecisionArbiter > PredictiveMetaAnalyst > QuantMathEngine` over an immutable `MarketCycleSnapshot` with anti-hedge enforcement, dynamic heat cap (`<= 2.5%`), and HTF-over-LTF priority.
- **Universal Capital Router v2 (`core/capital_router.py`):** Scales cleanly across **any equity (`$10–$100,000+`) × any leverage (`1:10–1:1000`)** using two-constraint sizing (Risk Cap **AND** Leverage/Margin Cap), **Stop-Out Shield** (`post_sl_margin_level >= stop_out_level + 50%`), dynamic concurrency, and cent/micro Gold CFD priority (`XAUUSDC`, `XAUUSDM`).
- **Backend:** FastAPI + WebSocket Hub + `cTrader Open API` + single-writer `SQLite WAL` (`uv`, Python 3.12).
- **TradingView Obsidian WebApp:** React 19 + TypeScript + Vite + Lightweight Charts v5 featuring the new **ZyphronTrade** vector identity, frosted-glass bilingual RTL/LTR login terminal, live 6-module orchestrator grid, locked `2027_FORWARD_SHADOW_ONLY` card, and searchable **22-Venue Brokers & Exchanges Hub** (9 `DIRECT LIVE`, 13 `BRIDGE / API`).
- **Android App (`v2.3.0` Signed):** Native release (`ir.zyphron.trader`) with the new adaptive candlestick launcher icon, TradingView Obsidian theme, squircle splash screen, updated glance widget, biometric lock, and OTA `InAppUpdater`.
- **Telegram Control Plane:** `aiogram v3` bot with two-step confirmations for risk changes and `FLATTEN_ALL`, plus headless `mplfinance` (`Agg`) chart snapshots.

---

## System Visual Showcase

All visuals below are generated directly from **Zyphron Trader 3.0's own engines and real `2020–2026 XAUUSD` market data** (`sha256:44bc2ab62a217586`).

<table>
  <tr>
    <td width="50%" align="center">
      <img src="./docs/assets/real-xauusd-snapshot.png" alt="Real XAUUSD 15m Headless Snapshot Engine" width="100%" />
      <br />
      <sub><b>Headless Chart Snapshot Engine</b> — <code>bot/chart_snapshot.py</code> (<code>mplfinance Agg</code>) rendering real <code>XAUUSD 15m</code> candles with computed OB support/resistance zones for Telegram delivery.</sub>
    </td>
    <td width="50%" align="center">
      <img src="./docs/assets/quant-revalidation-dashboard.png" alt="Quantitative Revalidation & 11-Tier Scalability Dashboard" width="100%" />
      <br />
      <sub><b>Isolated Quant Revalidation &amp; 11-Tier Scalability</b> — Generated directly from <code>docs/zyphron-3.0/research_results.json</code> (moving-block bootstrap, <code>B=2000, b=5</code>).</sub>
    </td>
  </tr>
</table>

---

## System Architecture

```mermaid
flowchart LR
    MKT["cTrader Open API / Feeds"] --> MDS["MarketDataService (10s–1M, UTC)"]
    FUND["Macro & Calendar (PIT)"] --> FE["Causal Feature Engine"]
    MDS --> FE
    FE --> SE["Single-Brain Strategy Engine"]
    SE --> RS["Unified Risk Service (11 Tiers)"]
    RS --> EC["Execution Coordinator (10-State FSM)"]
    EC <--> BR["Broker Adapter & Reconciliation Gate"]
    BR --> DB["SQLite WAL (Single-Writer Lock)"]
    EC --> DB
    DB --> LAB["Isolated Research Lab & Governance"]
    DB --> API["FastAPI + WebSocket Hub"]
    API --> WA["React 19 WebApp"]
    API --> AND["Android App (v3.0.0 Signed)"]
    API --> TG["Telegram Bot (aiogram v3)"]
```

### 10-State Durable Order Lifecycle FSM

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> SENT: submit
    CREATED --> REJECTED
    CREATED --> CANCELLED
    SENT --> ACCEPTED: broker ACK
    SENT --> PARTIALLY_FILLED: deal
    SENT --> FILLED: deal
    SENT --> UNKNOWN: timeout / disconnect
    SENT --> REJECTED
    ACCEPTED --> PARTIALLY_FILLED: deal
    ACCEPTED --> FILLED: deal
    ACCEPTED --> CANCELLED
    ACCEPTED --> EXPIRED
    ACCEPTED --> UNKNOWN: disconnect
    PARTIALLY_FILLED --> PARTIALLY_FILLED: deal
    PARTIALLY_FILLED --> FILLED: final deal
    PARTIALLY_FILLED --> CANCELLED: preserves filled exposure
    PARTIALLY_FILLED --> RECONCILING: overfill detected
    FILLED --> RECONCILING: late overfill deal
    UNKNOWN --> RECONCILING: broker snapshot
    RECONCILING --> ACCEPTED
    RECONCILING --> PARTIALLY_FILLED
    RECONCILING --> FILLED
    RECONCILING --> CANCELLED
    RECONCILING --> REJECTED
```

---

## Technical Deep-Dives

| Subsystem | Authoritative Module(s) | Key Guarantees & Engineering Invariants |
| --- | --- | --- |
| **6-Module Orchestrator** | `core/orchestrator.py` | Strict authority hierarchy (`KillSwitch > SyncSupervisor > NewsMacroGuardian > CapitalRouter > DecisionArbiter > PredictiveMetaAnalyst > QuantMathEngine`) over immutable `MarketCycleSnapshot`; live status exposed at `/api/v2/brain/status` (`unified_orchestrator_6m`). |
| **Universal Capital Router v2** | `core/capital_router.py`, `core/adaptive_capital.py` | Supports `$10–$100,000+` equity × `1:10–1:1000` leverage with two-constraint sizing (Risk Cap + Margin Cap), **Stop-Out Shield** (`post_sl_margin_level >= stop_out_level + 50%`), dynamic concurrency, and cent/micro Gold CFD (`XAUUSDC`/`XAUUSDM`) priority. |
| **Universal 22-Venue Hub** | `webapp/src/screens/BrokersScreen.tsx` | Searchable, filterable directory covering 9 `DIRECT LIVE` presets (IC Markets, Pepperstone, FTMO, Funding Pips, FxPro, TopFX, Binance, Bybit, etc.) and 13 `BRIDGE / API` venues (OKX, KuCoin, Bitget, Gate.io, MEXC, BingX, Coinbase, Kraken, MT5, MT4, TradeLocker, Match-Trader, Interactive Brokers). |
| **Single-Brain Purity** | `core/`, `fundamental/` | Zero imports from `ctrader_open_api`, `fastapi`, `aiogram`, `pandas`, or `TA-Lib`. Enforced automatically on every GitHub Actions CI run. TradingView-exact math (`tv_tr`, `tv_rma`, `tv_ema`, `tv_pivothigh`, `tv_pivotlow`) evaluated on closed bars only. |
| **Point-in-Time Macro** | `fundamental/` | Strict anti-lookahead guard (`available_at_utc <= current_event_utc`) across all economic releases and macro proxies; missing data is marked unavailable rather than fabricated. |
| **Execution Coordinator** | `core/execution_coordinator.py`, `core/execution_fsm.py`, `storage/order_lifecycle_repo.py` | Normalized `BrokerExecutionEvent` contract, idempotent `deal_id` deduplication, weighted average fill price, commission/swap accumulation, overfill escalation (`-> RECONCILING`), out-of-order `SENT`/`ACCEPTED` safety, and full crash/restart reconstruction from SQLite (`011_order_lifecycle.sql`). |
| **Reconciliation Gate** | `brokers/ctrader_adapter.py`, `api/server.py`, `api/routes_v2.py` | `reconcile_hook` runs inside `CTraderAdapter._run_handshake()` before unlocking `fsm.mark_reconciled()`. Discrepancies or orphan broker positions quarantine new entries (`503 QUARANTINED_EXPOSURE`) while keeping risk-reducing closes active. Multi-user isolation enforces checks strictly against the caller's own FSM. |
| **Multi-Leg Compensation** | `core/execution_coordinator.py` | Executable, idempotent `execute_multileg_compensation()` cancels unfilled pending legs, refuses blind closes on `UNKNOWN` legs, executes opposite-side closes with bounded retries, verifies actual broker exposure reduction, and audits every action in `compensation_actions`. |
| **Unified Risk Service** | `core/risk_service.py`, `core/adaptive_capital.py`, `core/risk_calculator.py` | Single contract across automated strategies, Telegram execution, Quick Order, and Proposals. Strict quote freshness (`MISSING_QUOTE`/`STALE_QUOTE`), multi-currency FX conversion (never silent `1.0`), conservative `floor` volume normalization (`MIN_VOLUME_EXCEEDS_RISK_BUDGET`), real spread/slippage/commission costs, and **zero upward cap lifting** (`max(0.25, ...)` removed system-wide). |
| **Real-Time Chart Engine** | `webapp/src/chart/liveCandleSync.ts`, `ChartPane.tsx`, `App.tsx` | Canonical UTC sorting & deduplication (`mergeAndDedupeBars`, `upsertClosedBar`), active symbol/TF WS isolation, debounced indicator/zone resync on candle close, `heikin_ashi` visibility-resume flush, causal `10s`/`30s` live-tick bar building, and real-time `HOLIDAY_CLOSED` / `WEEKEND_CLOSED` / `ROLLOVER` / `NO_LIVE_TICKS` detection shared between `/api/status` and `/api/v2/market/guardrails`. |
| **Model Governance** | `core/model_governance.py`, `storage/experiment_repo.py` | `ChampionChallengerGate` prevents unvalidated online learning from overwriting `ACTIVE` models. Live feature flags (`ENABLE_ORDER_LIFECYCLE_TRACKER`, `ENABLE_MODEL_GOVERNANCE_GATE`, `ENABLE_EXPERIMENT_REGISTRY`) surfaced directly in `/api/v2/brain/status` and the Hub UI. |

---

## Quantitative Research & Revalidation

All backtests enforce **chronological separation**, **deal-ID trade grouping**, **instrument-specific `contract_size`**, **per-trade `cost_r` stress scaling (`1.0x` / `1.5x` / `2.0x`) without double-charging**, and **moving-block bootstrap** (`block_size=5`, `n_boot=2000`, `seed=42`).

> **Holdout Contamination Transparency:** An earlier commit (`e081fc1`) referenced `2025–2026` metrics inside selection logic. That boundary was fixed structurally in [`backtest/research_protocol.py`](./backtest/research_protocol.py): `CandidateSelectionEngine.select()` **cannot accept Holdout parameters in its type signature**, and `2025–2026` is permanently stamped **`INVALIDATED_PRIOR_LEAKAGE_REPORTING_ONLY`**.

| Exp ID | TF | Decision (`Train+Val` Only) | TR PF (2020–23) | VAL PF (2024, 1x / 1.5x, `n`) | TV PF / DD | 2025–26 Reporting-Only BB-PF (95% CI, `n`) |
| --- | --- | --- | ---: | --- | --- | --- |
| `Z3-EXP-001` | `15m` | `REJECTED` | 0.95 | 0.30 / 0.27 (`n=31`) | 0.79 / 23.6% | 2.11 `[1.161, 3.493]` (`n=73`) |
| `Z3-EXP-002` | `15m` | `REJECTED` | 0.94 | 0.49 / 0.45 (`n=31`) | 0.84 / 22.8% | 1.58 `[0.840, 2.725]` (`n=69`) |
| `Z3-EXP-003` | `15m` | `REJECTED` | 0.91 | 0.49 / 0.45 (`n=31`) | 0.82 / 24.6% | 1.65 `[0.879, 2.795]` (`n=69`) |
| `Z3-EXP-004` | `15m` | `REJECTED` | 0.99 | 0.39 / 0.36 (`n=31`) | 0.85 / 20.2% | 1.61 `[0.827, 2.839]` (`n=69`) |
| `Z3-EXP-005` | `15m` | `REJECTED` | 0.92 | 0.66 / 0.61 (`n=30`) | 0.86 / 26.1% | 1.93 `[0.972, 3.406]` (`n=69`) |
| `Z3-EXP-006` | `15m` | `REJECTED` | 0.82 | 0.74 / 0.68 (`n=52`) | 0.81 / 34.0% | 1.03 `[0.616, 1.688]` (`n=107`) |
| `Z3-EXP-007` | `15m` | `REJECTED` (`n=14<15`) | 1.21 | 1.71 / 1.61 (`n=14`) | 1.32 / 9.7% | 1.06 `[0.509, 1.868]` (`n=42`) |
| **`Z3-EXP-008`** | **`1H`** | **`SHADOW`** | **1.68** | **1.31 / 1.27** (`n=8`) | **1.59 / 4.8%** | **1.96 `[0.835, 4.124]` (`n=21`)** |
| `Z3-EXP-009` | `1H` | `REJECTED` | 1.60 | 0.63 / 0.61 (`n=8`) | 1.37 / 8.1% | 2.56 `[0.988, 6.407]` (`n=21`) |
| `Z3-EXP-010` | `1H` | `REJECTED` | 1.95 | 0.95 / 0.91 (`n=8`) | 1.70 / 4.4% | 1.41 `[0.598, 2.959]` (`n=21`) |

**Key honest finding:** Even rejected `15m` baseline `Z3-EXP-001` jumped from `TV PF = 0.79` (`2020–2024`) to `BB-PF = 2.11` (`2025–2026`), demonstrating that the `2025–2026` uplift is dominated by a Gold macro trend regime tailwind rather than proven all-regime edge. Forward protocol `2027_FORWARD_SHADOW_ONLY` requires `n >= 100` closed trade groups per timeframe before promoting any candidate.

### Zyphron 3.5 — 1,230-Evaluation Unified Tournament & Cross-Asset Validation

Evaluated **82 structured candidates × 5 Purged Walk-Forward folds × 3 cost stress levels = 1,230 causal evaluations** via pickle-free `backtest/feature_store.py` and `backtest/unified_tournament.py` (strictly future-bar fills `bars[i+1..i+4]`, scale-invariant breakeven buffer `max(sd * 0.02, cost * 1.15)`).

| Engine / Symbol | Config | Fold% | Train+Val (`2020–2024`) | `2025–26` Reporting-Only | Verdict |
| --- | --- | ---: | --- | --- | --- |
| **`PIP_UNIFIED` `15m` (XAUUSD)** | `T35-010` (`TP2`) | **100%** | `n=113`, `PF=1.81`, `DD=5.3%` | `BB-PF=1.86` `[1.138, 2.810]` | **CHAMPION (`SHADOW`)** |
| **`PIP_UNIFIED` `15m` (XAUUSD)** | `T35-011` (`SPLIT_TP2_TP3`) | **100%** | `n=112`, `PF=1.82`, `DD=5.7%` | `BB-PF=2.04` `[1.219, 3.344]` | **RUNNER-UP (`SHADOW`)** |
| **`PIP_UNIFIED` `1H` (XAUUSD)** | `T35-047` (`TP3`, no `TRENDING`) | **100%** | `n=41`, `PF=2.09`, `DD=3.2%` | `BB-PF=2.37` `[0.662, 6.717]` | **CHAMPION (`SHADOW`)** |
| `PIP_UNIFIED` `30m` / `RANGE_SWEEP` / `S2` / `S4` | Various (causal fill) | 20–60% | `PF 0.64–1.14` | `PF 0.57–1.28` | **REJECTED (Disabled)** |
| `PAXGUSDT` Spot (`0.12%` fee, zero retuning) | `T35-010/011/047` | — | `PF 0.38–0.43` | `PF 0.29–0.47` | Use Cent CFD (`XAUUSDC`) |
| `EURUSD` (`1.0 pip`, zero retuning) | `T35-047` (`1H`) | — | `PF=1.16` | `1x=1.42 / 1.5x=1.37 / 2x=1.31` | Positive across splits |
| `GBPUSD` (`1.3 pip`, zero retuning) | `T35-010/011/047` | — | `PF 0.72–0.80` | `PF 0.55–0.62` | Needs FX-specific tuning |

Full evidence: [UNIFIED_TOURNAMENT_REPORT.md](./docs/zyphron-3.0/UNIFIED_TOURNAMENT_REPORT.md) · [MULTISYMBOL_TOURNAMENT_REPORT.md](./docs/zyphron-3.0/MULTISYMBOL_TOURNAMENT_REPORT.md) · [`config/shadow_2027_protocol.json`](./config/shadow_2027_protocol.json) (`params_sha256: 4a873b26749c...1c1f`).

---

<details>
<summary><b>Project Structure &amp; Module Map</b> (click to expand)</summary>

```text
.
├── api/                 # FastAPI server, REST v2 routes, WebSocket hub, MarketDataService, TMA/OTP auth
├── android-app/         # Native Android wrapper (Kotlin, Gradle 8.11, signed OTA InAppUpdater)
├── backtest/            # Cost stress suite, moving-block bootstrap, feature store & unified tournament
├── bot/                 # aiogram v3 Telegram control bot, 2-step confirms, mplfinance (Agg) snapshots
├── brokers/             # cTrader Open API, Binance Paper, Crypto adapters & session manager
├── config/              # Pydantic settings, strategy YAML & frozen shadow_2027_protocol.json
├── core/                # Pure-Python Single Brain (orchestrator, capital_router, risk_service)
├── docs/
│   ├── assets/          # Hero banner, real mplfinance snapshot & quant revalidation dashboard
│   └── zyphron-3.0/     # Institutional audits, 1,230-eval tournament & multi-symbol reports + JSON evidence
├── fundamental/         # Point-in-time economic calendar & macro scoring
├── predictive_engine/   # Shadow/diagnostic predictive heatmap & inference integration
├── scripts/             # Server deploy, 10x full-core verifier, shadow monitor & tournament runners
├── storage/             # Single-writer SQLite WAL DB, migrations (002–011) & repositories
├── tests/               # 411+ pytest + 42 vitest automated unit, integration, risk & E2E tests
└── webapp/              # React 19 + TypeScript + Vite + TradingView Obsidian terminal (22-venue hub)
```

</details>

<details>
<summary><b>Quick Start (Development, Testing &amp; Build)</b> (click to expand)</summary>

```bash
# 1. Backend setup (Python 3.12 + uv)
uv sync
uv run pytest -q -k "not test_mplfinance_memory_stability"

# 2. WebApp build & unit tests (Node.js 20+)
cd webapp
npm ci --no-audit --no-fund
npm run build
npm test

# 3. Environment configuration
cp .env.demo.example .env
# Populate BROKER_MASTER_KEY (>=16 chars), JWT_SECRET (>=16 chars), Telegram & cTrader credentials.
```

</details>

<details>
<summary><b>Complete Documentation Index (docs/zyphron-3.0/)</b> (click to expand)</summary>

- [Unified Tournament (1,230 Evals)](./docs/zyphron-3.0/UNIFIED_TOURNAMENT_REPORT.md) · [Multi-Symbol Validation](./docs/zyphron-3.0/MULTISYMBOL_TOURNAMENT_REPORT.md) · [Shadow 2027 Protocol](./config/shadow_2027_protocol.json)
- [System Architecture](./docs/zyphron-3.0/SYSTEM_ARCHITECTURE.md) · [Dependency Map](./docs/zyphron-3.0/SYSTEM_DEPENDENCY_MAP.md) · [Integration Contracts](./docs/zyphron-3.0/INTEGRATION_CONTRACTS.md)
- [Complete Technical Audit](./docs/zyphron-3.0/COMPLETE_TECHNICAL_AUDIT.md) · [Execution & Broker Audit](./docs/zyphron-3.0/EXECUTION_AND_BROKER_AUDIT.md) · [Financial Risk Audit](./docs/zyphron-3.0/FINANCIAL_RISK_AUDIT.md)
- [Performance Comparison](./docs/zyphron-3.0/PERFORMANCE_COMPARISON.md) · [Backtest Validation](./docs/zyphron-3.0/BACKTEST_VALIDATION.md) · [Experiment Registry](./docs/zyphron-3.0/EXPERIMENT_REGISTRY.md)
- [Account Scalability (11 Tiers)](./docs/zyphron-3.0/ACCOUNT_SCALABILITY.md) · [Strategy Research](./docs/zyphron-3.0/STRATEGY_RESEARCH.md) · [Adaptive Learning](./docs/zyphron-3.0/ADAPTIVE_LEARNING.md)
- [Android Compatibility](./docs/zyphron-3.0/ANDROID_COMPATIBILITY_REPORT.md) · [System Compatibility Matrix](./docs/zyphron-3.0/SYSTEM_COMPATIBILITY_MATRIX.md) · [Regression Test Report](./docs/zyphron-3.0/REGRESSION_TEST_REPORT.md)
- [Security Audit](./docs/zyphron-3.0/SECURITY_AUDIT.md) · [Deployment Guide](./docs/zyphron-3.0/DEPLOYMENT_GUIDE.md) · [Rollback & Recovery](./docs/zyphron-3.0/ROLLBACK_AND_RECOVERY.md) · [Known Limitations](./docs/zyphron-3.0/KNOWN_LIMITATIONS.md)

</details>

---

## Legal & Financial Risk Disclaimer

> [!WARNING]
> **Trading foreign exchange, gold (`XAUUSD`), CFDs, indices, and cryptocurrencies on margin carries a substantial risk of loss and may not be suitable for all investors.** You may lose some or all of your invested capital.

1. **No Financial or Investment Advice:** This repository, its models, signals, analytics, and documentation are provided strictly for **software engineering, quantitative research, and educational purposes**. Nothing contained herein constitutes financial, investment, legal, or tax advice.
2. **No Guarantee of Profitability:** Historical backtests, moving-block bootstrap estimates, simulations, and `DEMO`/`SHADOW` performance do **not** guarantee future live results. Real markets exhibit slippage, spread expansion, liquidity gaps, broker disconnects, and structural regime changes.
3. **As-Is Liability Limitation:** This software is provided *"as is"*, without warranty of any kind, express or implied. Under no circumstances shall the author or contributors be liable for trading losses, execution discrepancies, data outages, or consequential damages.
4. **Safety-First Default:** Real-money (`LIVE`) trading is strictly disabled by default. Operators are responsible for independent verification, regulatory compliance in their jurisdiction, and thorough `SHADOW`/`DEMO` soaking before committing any live capital.

---

## Genesis Control Plane & Anti-AI Policy

> [!IMPORTANT]
> **Proprietary Source-Available Software — Unauthorized Execution & AI Training Prohibited.**
> Running **ZyphronTrade** on any external server or workstation requires an explicit, unrevoked **Ed25519-signed license token (`ZYP1...`)** issued by the central **Genesis License Authority** (`https://zafroon.zyphron.ir`).

- **Central Authority Model:** The operator server runs in `LICENSE_AUTHORITY_MODE=AUTHORITY` holding the private Ed25519 signing key (never committed to git). All other deployments run as `CLIENT` nodes containing only the embedded public key (`core/license_guard.py`).
- **Fail-Closed Gate & Live Monitoring:** External nodes refuse to boot without a valid Genesis-approved license (`ZYPHRON_LICENSE_DENIED`), report periodic heartbeats (`hostname`, `app_domain`, `client_ip`, `pip_env`, `last_seen_utc`), enforce `allowed_hosts` / `max_nodes`, and halt immediately if revoked remotely (`ZYPHRON_LICENSE_LOCKED`).
- **AI / LLM & TDM Reservation:** Automated scraping, model training, fine-tuning, RAG ingestion, and derivative redistribution are strictly prohibited. See [`AI_POLICY.md`](./AI_POLICY.md) and [`webapp/public/robots.txt`](./webapp/public/robots.txt).

---

## Copyright, Trademark & License

- **Copyright:** `Copyright © 2026–2027 Iliya Naghipour. All Rights Reserved.`
- **License:** Governed by the **[ZyphronTrade Proprietary Source-Available License](./LICENSE)** (NOT MIT / open source).
- **AI Policy:** See **[AI_POLICY.md](./AI_POLICY.md)** for explicit AI/LLM opt-out and TDM reservation terms.
- **Trademarks & Branding:** **ZyphronTrade™**, **Zyphron Trader™**, **PIP Core 5.3™**, the logo/hero artwork, and project branding remain the exclusive trademarks of **Iliya Naghipour** — see **[NOTICE](./NOTICE)**.
- **Security Reporting:** Please follow **[SECURITY.md](./SECURITY.md)** to report vulnerabilities privately.

---

<div align="center">
  <sub>© 2026–2027 <a href="https://github.com/IliyaNaghipour">Iliya Naghipour</a> · <b>ZyphronTrade™</b> · Proprietary (<a href="./LICENSE">LICENSE</a>) · <a href="./AI_POLICY.md">AI_POLICY</a> · <a href="./NOTICE">NOTICE</a></sub>
</div>
