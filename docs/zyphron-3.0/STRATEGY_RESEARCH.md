# Strategy Research
- Evaluated on real `2020–2026` XAUUSD data (`sha256:44bc2ab62a217586`) across Train (`2020–2023`), Validation (`2024`), and quarantined Holdout (`2025–2026`).
- **`1H` Champion (`Z3-EXP-008`)**: Profitable in ALL splits and survives `2.0x` cost stress (`HO 2x PF = 1.72`).
- **`15m` Accepted (`Z3-EXP-002`)**: Wider `1.8x ATR` SL + realistic `1.5/2.4/3.2R` TPs + blocked rollover hour `17 UTC` cuts drawdown and survives `2.0x` cost stress (`HO 2x PF = 1.39`).
- **`15m` Aggressive (`Z3-EXP-006`)**: `min_confirmations=2, min_confluence=64` **REJECTED** (`TV DD 34.0%`, `HO 1.5x PF = 0.94`).
- **`5m` Scalp**: Historically negative net R over 6 years (`-61R` to `-126R`); kept OFF by default.
