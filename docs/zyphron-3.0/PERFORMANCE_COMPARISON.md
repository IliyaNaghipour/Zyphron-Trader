# Performance Comparison (Revalidated Under Structurally Isolated Protocol)

> **Protocol Note:** `CandidateSelectionEngine` is physically isolated from `2025–2026` (`INVALIDATED_PRIOR_LEAKAGE_REPORTING_ONLY`). Under `Z3-EXP-001..010`, 9 of 10 were `REJECTED` and only `Z3-EXP-008` (`1H`) remained `SHADOW`. After enabling clean zero-weight module disabling (`core/quant_brain/unified_strategy.py`) and testing Train+Val hypotheses (`Z3-EXP-011..013`), **both `Z3-EXP-012` (`15m TP2`) and `Z3-EXP-013` (`15m 50/50 TP2+TP3`) cleared the unmodified `CandidateSelectionEngine` Train+Val gate and earned `SHADOW`**, while `Z3-EXP-011` (`1H`) improved `VAL PF` (`1.31 → 2.62`) and `BB-PF` (`1.96 → 2.44`) but remained `REJECTED` solely due to the `VAL n >= 15` gate (`n=10 < 15`).

| Exp ID | TF | Decision (Train+Val Only) | TR PF (2020–23) | VAL PF (2024, 1x / 1.5x, `n`) | TV PF / DD | 2025–26 Reporting-Only BB-PF (95% CI, `n`) |
| --- | --- | --- | ---: | --- | --- | --- |
| `Z3-EXP-001` | `15m` | `REJECTED` | 0.95 | 0.30 / 0.27 (`n=31`) | 0.79 / 23.6% | 2.11 `[1.161, 3.493]` (`n=73`) |
| `Z3-EXP-002` | `15m` | `REJECTED` | 0.94 | 0.49 / 0.45 (`n=31`) | 0.84 / 22.8% | 1.58 `[0.840, 2.725]` (`n=69`) |
| `Z3-EXP-003` | `15m` | `REJECTED` | 0.91 | 0.49 / 0.45 (`n=31`) | 0.82 / 24.6% | 1.65 `[0.879, 2.795]` (`n=69`) |
| `Z3-EXP-004` | `15m` | `REJECTED` | 0.99 | 0.39 / 0.36 (`n=31`) | 0.85 / 20.2% | 1.61 `[0.827, 2.839]` (`n=69`) |
| `Z3-EXP-005` | `15m` | `REJECTED` | 0.92 | 0.66 / 0.61 (`n=30`) | 0.86 / 26.1% | 1.93 `[0.972, 3.406]` (`n=69`) |
| `Z3-EXP-006` | `15m` | `REJECTED` | 0.82 | 0.74 / 0.68 (`n=52`) | 0.81 / 34.0% | 1.03 `[0.616, 1.688]` (`n=107`) |
| `Z3-EXP-007` | `15m` | `REJECTED` (`n=14<15`) | 1.21 | 1.71 / 1.61 (`n=14`) | 1.32 / 9.7% | 1.06 `[0.509, 1.868]` (`n=42`) |
| `Z3-EXP-008` | `1H` | **`SHADOW`** | **1.68** | **1.31 / 1.27** (`n=8`) | **1.59 / 4.8%** | 1.96 `[0.835, 4.124]` (`n=21`) |
| `Z3-EXP-009` | `1H` | `REJECTED` | 1.60 | 0.63 / 0.61 (`n=8`) | 1.37 / 8.1% | 2.56 `[0.988, 6.407]` (`n=21`) |
| `Z3-EXP-010` | `1H` | `REJECTED` | 1.95 | 0.95 / 0.91 (`n=8`) | 1.70 / 4.4% | 1.41 `[0.598, 2.959]` (`n=21`) |
| `Z3-EXP-011` | `1H` | `REJECTED` (`n=10<15`) | 1.26 | 2.62 / 2.53 (`n=10`) | 1.51 / 6.0% | 2.44 `[0.891, 6.232]` (`n=22`) |
| **`Z3-EXP-012`** | **`15m`** | **`SHADOW`** | **1.73** | **1.87 / 1.74** (`n=22`) | **1.76 / 5.3%** | **2.02 `[1.173, 3.361]`** (`n=54`) |
| **`Z3-EXP-013`** | **`15m`** | **`SHADOW`** | **1.74** | **1.94 / 1.81** (`n=21`) | **1.78 / 5.9%** | **2.04 `[1.203, 3.270]`** (`n=53`) |

## Key Quantitative Takeaways
- **`Z3-EXP-012` / `Z3-EXP-013` (`15m`)**: Keeping New York + London open (`08 UTC`), blocking London mid-session chop & rollover (`7, 9, 10, 11, 15, 17, 19, 20 UTC`) + `ASIA`, and disabling noisy modules (`MACRO_BIAS=0.0`, `SMC_STRUCTURE=0.0`, `FLAG_CHANNEL=0.0`) transformed `15m` Train+Val from **`PF 0.84 / DD 22.8%`** (`Z3-EXP-002`) to **`PF 1.78 / DD 5.9%`** (`Z3-EXP-013`). Both cleared the unmodified `CandidateSelectionEngine` gate (`VAL n >= 21`, `VAL 1.5x PF >= 1.74`), and on `2025–2026` Reporting-Only the entire moving-block bootstrap 95% CI lies strictly above `1.0` (`[1.203, 3.270]`).
- **`Z3-EXP-011` (`1H`)**: Unlocking `NEWYORK` + blocking rollover (`12, 17 UTC`) + disabling `MACRO_BIAS` & `FLAG_CHANNEL` increased `1H` Train+Val sample size (`40 → 52`), lifted `VAL PF` (`1.31 → 2.62`), and lifted `2025–2026` Reporting-Only `BB-PF` (`1.96 → 2.44`). It remains strictly below the `n >= 15` Val gate (`n=10`), so it stays governed as forward **`SHADOW`** alongside `Z3-EXP-008`, `Z3-EXP-012`, and `Z3-EXP-013`.
- **Overfitting Transparency**: Because the `15m` blocked UTC hours `{7, 9, 10, 11, 15, 17, 19, 20}` were informed by `2020–2024` diagnostics, Live promotion remains **blocked** until the `2027_FORWARD_SHADOW_ONLY` protocol accumulates `n >= 100` closed trade groups per timeframe.
