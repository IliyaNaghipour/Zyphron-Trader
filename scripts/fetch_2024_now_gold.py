"""Fetch real 2-year Spot XAU/USD (15m + 5m) OHLCV bars from Dukascopy."""
from __future__ import annotations

from pathlib import Path

from scripts.fetch_2022_now_gold import DEFAULT_REAL_5M, DEFAULT_REAL_15M, fetch_dukascopy_xauusd_csv


def fetch_2024_to_now(out_path: str | Path = DEFAULT_REAL_15M) -> int:
    n15 = fetch_dukascopy_xauusd_csv(out_path=out_path, timeframe="15m", lookback_days=730)
    fetch_dukascopy_xauusd_csv(out_path=DEFAULT_REAL_5M, timeframe="5m", lookback_days=730)
    return n15


if __name__ == "__main__":
    n = fetch_2024_to_now()
    print(f"Fetched {n} real Spot XAU/USD 15m bars (+ 5m dataset updated)")
