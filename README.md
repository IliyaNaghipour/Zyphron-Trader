<div align="center">

# ⚡ Zyphron Trader 3.0

**Unified Autonomous Algorithmic Trading Platform, Quantitative Research Lab & Multi-Client Terminal**

[![CI](https://github.com/IliyaNaghipour/Zyphron-Trader/actions/workflows/ci.yml/badge.svg)](https://github.com/IliyaNaghipour/Zyphron-Trader/actions/workflows/ci.yml)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/Backend-FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![React 19](https://img.shields.io/badge/WebApp-React%2019%20%2B%20TypeScript-61DAFB?logo=react&logoColor=black)](https://react.dev/)
[![Android APK](https://img.shields.io/badge/Android-v3.0.0%20Signed-3DDC84?logo=android&logoColor=white)](https://github.com/IliyaNaghipour/Zyphron-Trader/actions/workflows/android-apk.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Mode: DEMO-First](https://img.shields.io/badge/Execution-DEMO--First%20%7C%20LIVE%20Gated-orange.svg)](#legal--financial-risk-disclaimer)

[Live Terminal](https://zafroon.zyphron.ir) · [Documentation](./docs/zyphron-3.0/SYSTEM_ARCHITECTURE.md) · [Audit Report](./docs/zyphron-3.0/COMPLETE_TECHNICAL_AUDIT.md) · [Security Policy](./SECURITY.md)

</div>

---

## Overview

**Zyphron Trader 3.0** (built on the PIP Core 5.3 single-brain engine) is a lightweight, server-first algorithmic trading and research platform designed to run smoothly on a **2 GB RAM Linux VPS** while powering three synchronized clients:

- **FastAPI + WebSocket Backend** with cTrader Open API, multi-user isolation, and durable SQLite WAL storage.
- **React 19 + Lightweight Charts WebApp** with real-time `10s` to `1M` charting, drawing tools, heatmaps, and live market-state banners.
- **Native Signed Android App** (`ir.zyphron.trader`) with rotating OTP authentication, biometric lock, and OTA in-app updates.
- **Telegram Bot Control Plane** (`aiogram v3`) with two-step confirmations for sensitive actions and chart snapshots.

---

## Architecture

```mermaid
flowchart LR
    MKT["cTrader / Market Feeds"] --> MDS["MarketDataService (10s–1M, UTC)"]
    MDS --> FE["Causal Features & Macro (PIT)"]
    FE --> SE["Single-Brain Strategy Engine"]
    SE --> RS["Unified Risk Service (11 Tiers)"]
    RS --> EC["Execution Coordinator (10-State FSM)"]
    EC --> BR["Broker Adapter & Reconciliation"]
    BR --> DB["SQLite WAL (Single-Writer Lock)"]
    DB --> AN["Analytics, Block Bootstrap & Lab"]
    DB --> API["FastAPI + WebSocket Hub"]
    API --> WA["React 19 WebApp"]
    API --> AND["Android App (v3.0.0)"]
    API --> TG["Telegram Bot (aiogram v3)"]
```

---

## Core Capabilities

| Domain | What Zyphron Trader 3.0 Provides |
| --- | --- |
| **Order Lifecycle & Broker Integrity** | Normalized `BrokerExecutionEvent` contract, durable 10-state `OrderLifecycleTracker` (`CREATED → SENT → ACCEPTED → PARTIALLY_FILLED → FILLED`, plus `UNKNOWN`, `RECONCILING`, `CANCELLED`, `EXPIRED`, `REJECTED`), idempotent deal deduplication, overfill escalation, and out-of-order ACK/submit safety. |
| **Startup & Reconnect Reconciliation** | Fail-closed `ExecutionCoordinator.reconcile_with_broker()` wired directly into `CTraderAdapter` handshake and entry gates. Orphan positions or discrepancies quarantine new entries (`503 QUARANTINED_EXPOSURE`) while keeping risk-reducing closes active. |
| **Multi-Leg Compensation** | Executable, idempotent, broker-verified `execute_multileg_compensation()` — cancels pending unfilled legs, refuses blind closes on `UNKNOWN` legs, flattens confirmed orphan exposure with bounded retries, and persists every action in `compensation_actions`. |
| **Unified Risk Service** | Single authoritative `evaluate_unified_order_risk()` across automated strategies, Telegram execution, Quick Order, and Proposals: strict quote freshness, multi-currency FX conversion (never silent `1.0`), floor-based volume sizing, real spread/slippage/commission costs, and hard adaptive caps across 11 capital tiers (`$50` to `$100,000`). |
| **Real-Time Multi-TF Charting** | TradingView Lightweight Charts v5 across `10s`, `30s`, `1m`, `5m`, `15m`, `30m`, `1H`, `4H`, `1D`, `1W`, `1M` with canonical UTC deduplication (`mergeAndDedupeBars`), causal sub-minute bar building, Heikin Ashi support, drawing primitives, and real-time holiday/rollover/stale-tick banners. |
| **Isolated Quant Research Lab** | Pure-Python backtesting with deal-ID trade grouping, per-trade `cost_r` stress testing (`1.0x` / `1.5x` / `2.0x`), moving-block bootstrap (`block_size=5, n_boot=2000`), and a physically separated `CandidateSelectionEngine` that structurally cannot accept Holdout metrics. |
| **Model Governance & Feature Flags** | `ChampionChallengerGate` preventing unvalidated online learning from overwriting active models, backed by SQLite `experiment_registry` and `model_lifecycle_registry` migrations plus live `/api/v2/brain/status` governance telemetry. |

---

## Project Structure

```text
.
├── api/                 # FastAPI server, REST v2 routes, WebSocket hub, MarketDataService, TMA/OTP auth
├── android-app/         # Native Android wrapper (Kotlin, Gradle, signed OTA InAppUpdater)
├── backtest/            # Cost stress suite, moving-block bootstrap, research protocol, scalability benchmark
├── bot/                 # aiogram v3 Telegram control bot, 2-step confirms, mplfinance snapshots
├── brokers/             # cTrader Open API, Binance Paper, Crypto adapters & session manager
├── config/              # Settings (Pydantic), strategy configs, calibrated policy artifacts
├── core/                # Pure-Python Single Brain (zero broker/web/pandas imports)
├── docs/zyphron-3.0/    # 21 architecture, audit, risk, validation & scalability reports + JSON evidence
├── fundamental/         # Point-in-time economic events & macro scoring (strictly available_at_utc <= now)
├── predictive_engine/   # Shadow/diagnostic predictive heatmap & inference integration
├── scripts/             # Server deployment, policy seeding & isolated research cycle runner
├── storage/             # Single-writer SQLite WAL database, migrations (002–011) & repositories
├── tests/               # 400+ automated unit, integration, reconciliation, risk & E2E tests
└── webapp/              # React 19 + TypeScript + Vite + Lightweight Charts v5 terminal
```

---

## Quick Start (Development)

### Requirements
- **Python 3.12** with [`uv`](https://docs.astral.sh/uv/)
- **Node.js 20+** (for `webapp/` only)

### Backend Setup & Test Suite

```bash
# Install dependencies into .venv
uv sync

# Run full pytest suite (Python 3.12)
uv run pytest -q -k "not test_mplfinance_memory_stability"
```

### WebApp Build & Tests

```bash
cd webapp
npm ci --no-audit --no-fund
npm run build
npm test
```

### Environment Configuration

Copy `.env.demo.example` to `.env` and supply your own strong secrets (`BROKER_MASTER_KEY`, `JWT_SECRET`, Telegram & cTrader credentials). Never commit `.env` or keystores.

---

## Research & Validation Discipline

All quantitative evaluations enforce strict chronological separation (`Train 2020–2023`, `Validation 2024`, locked reporting-only `2025–2026`, and forward protocol `2027_FORWARD_SHADOW_ONLY`).

- **Zero fake profitability claims:** Following removal of prior 2025–2026 selection leakage, **9 of 10** tested candidates were **`REJECTED`** under strict Train+Validation gating, leaving only `Z3-EXP-008` (`1H`) in **`SHADOW`** pending `n >= 100` closed forward trades.
- See [Performance Comparison](./docs/zyphron-3.0/PERFORMANCE_COMPARISON.md), [Backtest Validation](./docs/zyphron-3.0/BACKTEST_VALIDATION.md), and [Known Limitations](./docs/zyphron-3.0/KNOWN_LIMITATIONS.md).

---

## Documentation Index (`docs/zyphron-3.0/`)

- [System Architecture](./docs/zyphron-3.0/SYSTEM_ARCHITECTURE.md) · [Dependency Map](./docs/zyphron-3.0/SYSTEM_DEPENDENCY_MAP.md) · [Integration Contracts](./docs/zyphron-3.0/INTEGRATION_CONTRACTS.md)
- [Complete Technical Audit](./docs/zyphron-3.0/COMPLETE_TECHNICAL_AUDIT.md) · [Execution & Broker Audit](./docs/zyphron-3.0/EXECUTION_AND_BROKER_AUDIT.md) · [Financial Risk Audit](./docs/zyphron-3.0/FINANCIAL_RISK_AUDIT.md)
- [Account Scalability (11 Tiers)](./docs/zyphron-3.0/ACCOUNT_SCALABILITY.md) · [Strategy Research](./docs/zyphron-3.0/STRATEGY_RESEARCH.md) · [Adaptive Learning](./docs/zyphron-3.0/ADAPTIVE_LEARNING.md)
- [Deployment Guide](./docs/zyphron-3.0/DEPLOYMENT_GUIDE.md) · [Rollback & Recovery](./docs/zyphron-3.0/ROLLBACK_AND_RECOVERY.md) · [Security Audit](./docs/zyphron-3.0/SECURITY_AUDIT.md)

---

## Legal & Financial Risk Disclaimer

> [!WARNING]
> **Trading foreign exchange, gold (`XAUUSD`), CFDs, and cryptocurrencies on margin carries a high level of risk and may not be suitable for all investors.** You can lose some or all of your invested capital.

1. **No Financial Advice:** This repository and its documentation are provided strictly for **software engineering, quantitative research, and educational purposes**. Nothing in this project constitutes financial, investment, tax, or legal advice.
2. **No Guarantee of Profit:** Historical backtests, simulations, and `DEMO`/`SHADOW` results do **not** guarantee future live performance. Markets are subject to slippage, liquidity gaps, spread widening, broker outages, and regime shifts.
3. **Use at Your Own Risk:** The software is licensed under the [MIT License](./LICENSE) *"as is"*, without warranty of any kind. The authors and contributors assume no liability for trading losses, execution discrepancies, or system outages.
4. **Safety Default:** Real-money (`LIVE`) execution is disabled by default. Always validate thoroughly on `SHADOW` and `DEMO` accounts before ever authorizing live capital.

---

<div align="center">
  <sub>Built and maintained by <a href="https://github.com/IliyaNaghipour">Iliya Naghipour</a> · Licensed under the <a href="./LICENSE">MIT License</a></sub>
</div>
