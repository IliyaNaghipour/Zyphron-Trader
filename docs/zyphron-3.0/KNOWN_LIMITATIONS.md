# Known Limitations & Remaining Risks
1. **Standard `0.01 lot` Gold on `$50–$55` equity**: A normal `$5` XAUUSD SL represents `~9–10%` equity risk, exceeding safe thresholds. Mitigation: use FX pairs (`EURUSD`/`GBPUSD`), a Cent account, or increase equity to `$300–$1,000+`.
2. **Sub-minute `10s/30s` bars**: cTrader Open API provides no historical M1-sub-minute trendbars; `10s/30s` build causally from live ticks only (empty until market ticks arrive; persisted across restarts up to 600 bars).
3. **`15m` 2020–2024 Train+Val PF**: Under strict single-leg simulation without dynamic multi-TF rotation, `15m` had `TV PF = 0.84` vs `HO PF = 1.58`; continue monitoring in Shadow/Demo before any Live authorization.
4. **Local Android SDK**: Gradle/Android SDK are unavailable on the Windows authoring workstation; Android builds execute via GitHub Actions.
5. **Holiday / Weekend Market Closure**: Forward Demo order-fill validation on `XAUUSD` requires open market ticks after New Year's Eve closure (**`BLOCKED`** until market reopens).
