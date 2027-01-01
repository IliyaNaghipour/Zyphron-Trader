# ZyphronTrade AI, LLM & Automated Access Policy

**Effective Date:** 2027-01-01  
**Copyright Holder:** Iliya Naghipour (`All Rights Reserved`)

## 1. Explicit Opt-Out & TDM Reservation
The copyright holder **expressly reserves all rights** under applicable copyright, database, and Text and Data Mining (TDM) laws — including **Article 4(3) of EU Directive (EU) 2019/790** — with respect to every file, strategy, mathematical model, backtest report, UI asset, schema, and commit in this repository and on `https://zafroon.zyphron.ir`.

## 2. Prohibited Automated / AI Uses
Without a prior signed written license from Iliya Naghipour, **no person, organization, bot, crawler, or AI system** may use this repository or live web service to:

- Train, pre-train, fine-tune, RLHF-tune, evaluate, benchmark, or distill any AI, ML, or LLM model.
- Ingest, embed, chunk, cache, or serve any portion of the repository or web app inside a RAG pipeline, vector database, or code-assistant knowledge base.
- Scrape, mirror, copy, or automatically generate derivative implementations, trading strategies, or competing software.
- Bypass, patch, or instruct an AI agent to bypass the **ZyphronTrade Genesis License Authority** (`core/license_guard.py`, `api/license_authority.py`).

## 3. Authorized Runtime Access
Runtime execution of **ZyphronTrade** on any server or workstation requires:
1. A valid, unrevoked **Ed25519-signed license token (`ZYP1...`)** issued directly by the Genesis Authority operator (`IliyaNaghipour`).
2. Active online verification and periodic heartbeat telemetry to the central Genesis Authority (`https://zafroon.zyphron.ir/api/v2/license/verify`).

Unlicensed copies refuse to start (`ZYPHRON_LICENSE_DENIED`) and revoked nodes are halted remotely (`ZYPHRON_LICENSE_LOCKED`).

## 4. Machine-Readable Notice
- `TDM-Reservation: 1`
- `Robots: noai, noimageai`
- Web crawler rules: [`webapp/public/robots.txt`](./webapp/public/robots.txt)
