# Known Limitations & Remaining Risks

1. **Standard `0.01 lot` Gold on `$50–$55` equity**: A normal `$5` XAUUSD SL represents `~9–10%` equity risk, exceeding safe thresholds. Mitigation: use FX pairs (`EURUSD`/`GBPUSD`), a Cent account, or increase equity to `$300–$1,000+`.
2. **Sub-minute `10s/30s` bars**: cTrader Open API provides no historical M1-sub-minute trendbars; `10s/30s` build causally from live ticks only (empty until market ticks arrive; persisted across restarts up to 600 bars).
3. **Invalidated 2025–2026 Holdout Status**: Commit `e081fc1` leaked `2025–2026` metrics into the experiment acceptance rule; although fixed in `scripts/run_zyphron3_research_cycles.py`, the 2025–2026 dataset can no longer be treated as an untouched holdout.
4. **Statistical Uncertainty (`15m` Regime Dependency & `1H` Small Sample)**: `15m` has `P(PF > 1) = 20.4%` across 2020–2024 (`n=152`, `PF 95% CI: [0.555, 1.270]`); `1H` has small sample sizes (`n=40` TV, `n=21` 2025–2026) whose 95% CIs for PF and `E[R]` both cross break-even (`1.0` / `0.0`).
5. **Broker Deal-Stream Feed to `OrderLifecycleTracker`**: While `OrderLifecycleTracker` and `plan_multileg_compensation` are now wired into `api/server.py`'s RPC submission path (`SENT` / `ACCEPTED` / `REJECTED` / `UNKNOWN`), asynchronous cTrader execution fill callbacks are not yet piped into `tracker.apply_deal(...)` during live streaming (remaining integration item for Demo validation).
6. **Local Android SDK**: Gradle/Android SDK are unavailable on the Windows authoring workstation; Android builds execute via GitHub Actions.
7. **Holiday / Weekend Market Closure**: Forward Demo order-fill validation on `XAUUSD` requires open market ticks after New Year's Eve closure (**`BLOCKED`** until market reopens).
