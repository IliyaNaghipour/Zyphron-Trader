# Experiment Registry (10 Controlled Quantitative Cycles)
Git commit: `0a28f83` | Dataset hash: `sha256:44bc2ab62a217586` | Train/Val: `2020–2024` | Holdout: `2025–2026`

| ID | TF | Decision | TV PF | TV DD% | HO 1x PF | HO 1.5x PF | HO 2x PF | HO Trades | Hypothesis |
|---|---|---|---:|---:|---:|---:|---:|---:|---|
| `Z3-EXP-001` | `15m` | `REJECTED` | 0.79 | 23.6% | 2.08 | 1.96 | 1.84 | 73 | Baseline pre-optimization 15m tight SL 1.35x ATR |
| `Z3-EXP-002` | `15m` | `ACCEPTED` | 0.84 | 22.8% | 1.58 | 1.49 | 1.39 | 69 | Widen SL to 1.8x ATR and realistic TP 1.5/2.4/3.2 + block rollover hour 17 UTC |
| `Z3-EXP-003` | `15m` | `SHADOW` | 0.82 | 24.6% | 1.65 | 1.54 | 1.45 | 69 | Raise confluence threshold to 76.0 to filter marginal setups |
| `Z3-EXP-004` | `15m` | `SHADOW` | 0.85 | 20.2% | 1.61 | 1.51 | 1.41 | 69 | Lower BE trigger to 0.90R to lock risk-free earlier |
| `Z3-EXP-005` | `15m` | `SHADOW` | 0.86 | 26.1% | 1.97 | 1.85 | 1.74 | 69 | Run single-leg target to TP3 (3.2R) instead of TP2 (2.4R) |
| `Z3-EXP-006` | `15m` | `REJECTED` | 0.81 | 34.0% | 1.01 | 0.94 | 0.88 | 107 | Aggressive 2 confirmations + confluence 64.0 hypothesis (expected higher DD) |
| `Z3-EXP-007` | `15m` | `REJECTED` | 1.32 | 9.7% | 1.04 | 0.97 | 0.91 | 42 | Restrict 15m strictly to NEWYORK session |
| `Z3-EXP-008` | `1H` | `ACCEPTED` | 1.59 | 4.8% | 1.91 | 1.81 | 1.72 | 21 | 1H Champion baseline (LONDON/blocked NY, SL 1.25x ATR) |
| `Z3-EXP-009` | `1H` | `REJECTED` | 1.37 | 8.1% | 2.48 | 2.34 | 2.21 | 21 | 1H challenger: widen SL to 1.6x ATR and cap 2.4x |
| `Z3-EXP-010` | `1H` | `SHADOW` | 1.70 | 4.4% | 1.38 | 1.30 | 1.23 | 21 | 1H challenger: exit conservatively at TP2 instead of TP3 |
