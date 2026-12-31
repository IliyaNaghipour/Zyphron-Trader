# Performance Comparison (Baseline vs Zyphron 3.0)
- `15m` pre-optimization (`Z3-EXP-001`): Train+Val `PF = 0.79`, `DD = 23.6%` (`REJECTED`).
- `15m` accepted (`Z3-EXP-002`): Train+Val `PF = 0.84`, `DD = 22.8%`, Holdout `1x PF = 1.58`, `1.5x PF = 1.49`, `2x PF = 1.39` (`ACCEPTED`).
- `15m` TP3 challenger (`Z3-EXP-005`): Holdout `1x PF = 1.97`, `1.5x PF = 1.85`, `2x PF = 1.74` (`SHADOW` candidate).
- `1H` champion (`Z3-EXP-008`): Train+Val `PF = 1.59`, `DD = 4.8%`, Holdout `1x PF = 1.91`, `1.5x PF = 1.81`, `2x PF = 1.72` (`ACCEPTED`).
- Aggressive `15m` (`Z3-EXP-006`): `TV DD = 34.0%`, Holdout `1.5x PF = 0.94`, `2x PF = 0.88` (`REJECTED`).
- All metrics are net of variable session/volatility-adjusted transaction costs and separated by split (never blended).
