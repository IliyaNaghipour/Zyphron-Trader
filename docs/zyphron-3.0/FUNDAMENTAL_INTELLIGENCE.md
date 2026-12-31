# Fundamental Intelligence
- All 7 modules in `fundamental/` maintain zero forbidden imports and zero naive datetimes.
- Point-in-time safety: `available_at_utc <= current_event_utc` enforced across `calendar_client.py`, `fred_alfred.py`, `macro_scorer.py`, and `models.py`.
- Zero fabrication: Unavailable oil/macro feeds report `available: false` / `UNKNOWN` rather than synthetic values.
- Intermarket oil/gold ratio & FRED yields integrate into `PIP_UNIFIED` `MACRO_BIAS` without overriding hard risk or execution rules.
