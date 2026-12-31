# Financial Risk Audit
- Single risk path: `api/server.py`, `api/routes_v2.py`, and `bot/handlers.py` all validate via `core/risk_engine.py`, `core/adaptive_capital.py`, and `core/execution_service.validate_and_normalize_sltp`.
- Rounding safety: Volume floored to broker step; post-rounding monetary risk recalculated; order rejected if min broker lot exceeds permitted risk budget (never inflates risk to fit min lot).
- Currency conversion: Non-USD quote pairs convert via `compute_fx_quote_to_acct` (tested on `USDJPY`).
- Portfolio controls: `PropFirmCircuitBreaker` (`$4.86` daily / `$8.64` DD micro floor on `$55.11`, strict `2.5%` / `8.0%` above `$300`), daily profit target (`$20 TRAIL_LOCK`), anti-hedge lock, weekend & rollover guards.
