# Zyphron 3.5 Unified Multi-Engine, Multi-Timeframe Tournament Report

- **Total Candidates:** `82`
- **Purged Walk-Forward Folds:** `5` (`2020–2024`)
- **Cost Stress Levels:** `[1.0, 1.5, 2.0]`
- **Total Causal Evaluations:** **`1230`**
- **Holdout Status:** `INVALIDATED_PRIOR_LEAKAGE_REPORTING_ONLY` | **Forward Protocol:** `2027_FORWARD_SHADOW_ONLY`

## 1. Unified Non-Contradictory Portfolio by Capital Tier (`2020–2024` Train+Val)

| Capital | Routed Gold Path | Trades | WR% | PF | Max DD% | Net Return% | E[R] | Anti-Hedge Blocked |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| $50 | PAXGUSDT / Cent (1% exact) | 151 | 52.3% | 1.9 | 5.21% | +97.7% | +0.468 | 0 |
| $100 | PAXGUSDT / Cent (1% exact) | 151 | 52.3% | 1.9 | 5.21% | +97.3% | +0.468 | 0 |
| $250 | PAXGUSDT / Cent (1% exact) | 148 | 52.0% | 1.85 | 7.14% | +95.1% | +0.444 | 0 |
| $500 | XAUUSD Std 0.01 | 154 | 52.6% | 1.9 | 4.99% | +79.2% | +0.466 | 0 |
| $1000 | XAUUSD Multi-Leg | 154 | 52.6% | 1.9 | 4.37% | +77.2% | +0.466 | 0 |
| $10000 | XAUUSD Multi-Leg | 154 | 52.6% | 1.9 | 5.18% | +97.9% | +0.466 | 0 |

## 2. Unified Portfolio — Reporting-Only (`2025–2026`)

| Capital | Trades | WR% | PF | Max DD% | Net Return% | E[R] |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| $50 | 66 | 50.0% | 1.8 | 8.3% | +31.2% | +0.429 |
| $100 | 66 | 50.0% | 1.8 | 8.33% | +31.3% | +0.429 |
| $250 | 57 | 50.9% | 1.88 | 8.33% | +31.7% | +0.464 |
| $500 | 58 | 50.0% | 1.86 | 6.71% | +40.3% | +0.458 |
| $1000 | 65 | 53.8% | 2.16 | 7.38% | +39.1% | +0.573 |
| $10000 | 68 | 51.5% | 1.97 | 8.07% | +38.5% | +0.502 |

## 3. Timeframe Champions (Selected Strictly on Train+Val)

| ID | Engine | TF | Exec | TR PF | VAL 1x/1.5x | TV n / PF / DD% / Sh | Fold% | DSR | 2025–26 BB-PF (CI95) |
| --- | --- | --- | --- | ---: | --- | --- | ---: | ---: | --- |
| `T35-047` | `PIP_UNIFIED` | `1H` | `TP3` | 2.14 | 1.97 / 1.90 | 41 / 2.09 / 3.2% / 4.15 | 100% | 1.00 | 2.37 `[0.662, 6.717]` |
| `T35-010` | `PIP_UNIFIED` | `15m` | `TP2` | 1.79 | 1.87 / 1.74 | 113 / 1.81 / 5.3% / 3.99 | 100% | 1.00 | 1.86 `[1.138, 2.81]` |
