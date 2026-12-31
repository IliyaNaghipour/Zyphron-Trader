# Performance Comparison (Revalidated Under Structurally Isolated Protocol)

> **Critical Correction:** Under the prior leaked script (`e081fc1`), `Z3-EXP-002` (`15m`) was marked `ACCEPTED` and `Z3-EXP-005` was marked `SHADOW` because 2025–2026 metrics were inspected during selection. Once `CandidateSelectionEngine` was physically isolated from `2025–2026` and `docs/zyphron-3.0/research_results.json` was regenerated (`sha256:44bc2ab62a217586`, moving-block bootstrap `block_size=5, n_boot=2000, seed=42`), **9 of 10 experiments are `REJECTED` and only 1 (`Z3-EXP-008`, `1H`) remains `SHADOW`**.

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

## Key Quantitative Takeaways
- The `15m` jump from 2020–2024 (`PF 0.79–0.86`) to 2025–2026 (`PF 1.58–2.11`) is overwhelmingly a **Gold macro trend regime effect** (even rejected baseline `Z3-EXP-001` achieved `BB-PF=2.11` in 2025–2026 while losing in 2020–2024).
- `Z3-EXP-008` (`1H`) is the only strategy consistently profitable across Train, Validation, and 2025–2026, but its sample size (`n=8` Val, `n=21` 2025–2026) yields wide 95% CIs crossing `1.0` — therefore strictly **`SHADOW`**, not Demo/Live authorized.
