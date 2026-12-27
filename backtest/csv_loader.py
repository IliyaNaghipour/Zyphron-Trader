"""Minimal pure-Python OHLCV CSV loader (shared by MarketDataService and backtests)."""
from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path

from core.models import Bar


def _parse_ts_ms(raw: str) -> int:
    s = raw.strip()
    if s.isdigit():
        val = int(s)
        return val * 1000 if val < 10_000_000_000 else val
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def load_ohlcv_csv(path: str | Path, tf: str = "15m") -> list[Bar]:
    bars: list[Bar] = []
    with open(path, "r", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        assert reader.fieldnames is not None
        cols = {c.lower(): c for c in reader.fieldnames}
        t_col = cols.get("time") or cols.get("timestamp") or cols.get("datetime")
        v_col = cols.get("volume") or cols.get("vol")
        if not t_col:
            raise ValueError(f"Missing time column in {path}")
        for row in reader:
            bars.append(
                Bar(
                    ts_ms=_parse_ts_ms(row[t_col]),
                    open=float(row[cols["open"]]),
                    high=float(row[cols["high"]]),
                    low=float(row[cols["low"]]),
                    close=float(row[cols["close"]]),
                    volume=float(row[v_col]) if v_col and row[v_col] else 0.0,
                    tf=tf,
                )
            )
    return bars
