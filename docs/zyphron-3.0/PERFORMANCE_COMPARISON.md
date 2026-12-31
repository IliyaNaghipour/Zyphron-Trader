# Performance Comparison (Baseline vs Zyphron 3.0)

> **Important:** The `2025–2026` period is **reporting-only** (`INVALIDATED_PRIOR_LEAKAGE_REPORTING_ONLY`) because PR #1 commit `e081fc1` referenced it inside `run_zyphron3_research_cycles.py` acceptance conditions. All new selection logic uses strictly Train (`2020–2023`) + Validation (`2024`).

## Original Equity-Compounded Split Summary (`research_results.json`, `sha256:44bc2ab62a217586`)

- `15m` pre-optimization (`Z3-EXP-001`): Train+Val `PF = 0.79`, `DD = 23.6%` (`n=148`, `-19.93%`); 2025–2026 reporting-only `PF = 2.08` (`n=73`, `+49.90%`).
- `15m` candidate (`Z3-EXP-002`): Train+Val `PF = 0.84`, `DD = 22.8%`; 2025–2026 reporting-only `1x PF = 1.58`, `1.5x PF = 1.49`, `2x PF = 1.39` (`n=69`).
- `15m` TP3 challenger (`Z3-EXP-005`): 2025–2026 reporting-only `1x PF = 1.97`, `1.5x PF = 1.85`, `2x PF = 1.74` (`SHADOW` candidate).
- `1H` champion (`Z3-EXP-008`): Train+Val `PF = 1.59`, `DD = 4.8%` (`n=40`); 2025–2026 reporting-only `1x PF = 1.91`, `1.5x PF = 1.81`, `2x PF = 1.72` (`n=21`).
- Aggressive `15m` (`Z3-EXP-006`): `TV DD = 34.0%`, 2025–2026 reporting-only `1.5x PF = 0.94`, `2x PF = 0.88` (`REJECTED`).

## Why `15m` Shows TV `PF = 0.84` vs 2025–2026 `PF > 1.5`

Even the **rejected** pre-optimization baseline `Z3-EXP-001` lost `-19.93%` (`PF = 0.79`) across 2020–2024 and jumped to `PF = 2.077` (`+49.90%`, `Sharpe = 5.255`) in 2025–2026. This strongly indicates a **macro Gold bull-trend regime tailwind in 2025–2026**, not proof that `15m` has a positive all-regime expectancy (in fact, `P(PF > 1) = 20.4%` on 2020–2024 with `n=152`).

## Statistical Reliability Warning (`1H` Small Sample)

On 2025–2026 (`n=21`), `1H` has `PF = 1.963` (R-space) with a **95% CI of `[0.672, 4.809]`** and `E[R]` **95% CI of `[-0.2473, +1.4581]`**. Dropping just the top 3 trades drops `PF` from `1.963` to `1.119`. Even on Train+Val (`n=40`), the 95% CI spans `[0.664, 3.304]`. Both `1H` and `15m` require extended Shadow forward evidence (`2027_FORWARD_SHADOW_ONLY`) before Demo/Live promotion.
