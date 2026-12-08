"""Dukascopy tick loader: weekly Zstd Parquet storage + streaming reader (<500 MB RAM)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

from core.models import Tick


def write_ticks_parquet(ticks: list[tuple[int, float, float, float, float]], out_path: str | Path) -> Path:
    import pyarrow as pa
    import pyarrow.parquet as pq

    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    table = pa.table(
        {
            "ts_ms": pa.array([t[0] for t in ticks], type=pa.int64()),
            "bid": pa.array([t[1] for t in ticks], type=pa.float64()),
            "ask": pa.array([t[2] for t in ticks], type=pa.float64()),
            "bid_vol": pa.array([t[3] for t in ticks], type=pa.float64()),
            "ask_vol": pa.array([t[4] for t in ticks], type=pa.float64()),
        }
    )
    pq.write_table(table, p, compression="zstd")
    return p


def iter_ticks_parquet(path: str | Path, batch_size: int = 50_000) -> Iterator[Tick]:
    import pyarrow.parquet as pq

    pf = pq.ParquetFile(str(path))
    for batch in pf.iter_batches(batch_size=batch_size, columns=["ts_ms", "bid", "ask"]):
        ts_col = batch.column("ts_ms").to_pylist()
        bid_col = batch.column("bid").to_pylist()
        ask_col = batch.column("ask").to_pylist()
        for ts_ms, bid, ask in zip(ts_col, bid_col, ask_col, strict=True):
            yield Tick(ts_ms=int(ts_ms), bid=float(bid), ask=float(ask))


def fetch_ticks_weekly_parquet(
    symbol: str,
    start_utc: datetime,
    end_utc: datetime,
    base_dir: str | Path = "data/ticks",
) -> list[Path]:
    import dukascopy_python as duka
    from dukascopy_python import instruments as inst

    inst_map = {
        "XAUUSD": inst.I_XAU_USD,
        "EURUSD": inst.I_EUR_USD,
        "GBPUSD": inst.I_GBP_USD,
        "USDJPY": inst.I_USD_JPY,
    }
    instrument = inst_map[symbol.upper()]
    cur = start_utc.astimezone(timezone.utc)
    end = end_utc.astimezone(timezone.utc)
    written: list[Path] = []

    while cur < end:
        iso_year, iso_week, _ = cur.isocalendar()
        week_end = min(end, cur + timedelta(days=7))
        rows: list[tuple[int, float, float, float, float]] = []
        for tk in duka.fetch_ticks(instrument=instrument, start=cur, end=week_end, version=2):
            rows.append(
                (
                    int(tk.timestamp.timestamp() * 1000),
                    float(tk.bid),
                    float(tk.ask),
                    float(tk.bid_volume),
                    float(tk.ask_volume),
                )
            )
        if rows:
            out_file = Path(base_dir) / symbol.upper() / f"{iso_year}_w{iso_week:02d}.parquet"
            written.append(write_ticks_parquet(rows, out_file))
        cur = week_end
    return written
