"""Fetch real Spot XAU/USD OHLCV bars from Dukascopy (2021 -> Now, chunked & resumable, 2 GB RAM safe)."""
from __future__ import annotations

import argparse
import csv
import gc
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULT_REAL_15M_2021 = "data/xauusd_15m_2021_now.csv"
DEFAULT_REAL_5M_2021 = "data/xauusd_5m_2021_now.csv"
DEFAULT_REAL_15M = "data/xauusd_15m_real_2y.csv"
DEFAULT_REAL_5M = "data/xauusd_5m_real_2y.csv"


def resolve_historical_csv(
    preferred_2021: str | Path = DEFAULT_REAL_15M_2021,
    preferred_2y: str | Path = DEFAULT_REAL_15M,
    recent_real: str | Path = "data/xauusd_15m_real.csv",
    legacy_duka: str | Path = "data/xauusd_15m_dukascopy.csv",
    fallback_2024: str | Path = "data/xauusd_15m_2024_now.csv",
    fallback_2022: str | Path = "data/xauusd_15m_2022_now.csv",
) -> Path:
    """Resolve genuine Dukascopy Spot XAU/USD CSV preferring full 2021->Now history."""
    for p in (
        Path(preferred_2021),
        Path(preferred_2y),
        Path(recent_real),
        Path(legacy_duka),
        Path(fallback_2024),
        Path(fallback_2022),
    ):
        if p.exists() and p.stat().st_size > 1024:
            return p
    return Path(preferred_2021)


def resolve_historical_5m_csv(
    preferred_2021: str | Path = DEFAULT_REAL_5M_2021,
    preferred_2y: str | Path = DEFAULT_REAL_5M,
    recent_real: str | Path = "data/xauusd_5m_real.csv",
) -> Path:
    """Resolve genuine Dukascopy Spot XAU/USD 5m CSV preferring full 2021->Now history."""
    for p in (Path(preferred_2021), Path(preferred_2y), Path(recent_real)):
        if p.exists() and p.stat().st_size > 1024:
            return p
    return Path(preferred_2021)


def _last_csv_ts_ms(path: Path) -> int | None:
    if not path.exists() or path.stat().st_size == 0:
        return None
    last_ts: int | None = None
    with path.open("r", encoding="utf-8") as f:
        r = csv.reader(f)
        header = next(r, None)
        if not header:
            return None
        for row in r:
            if row and row[0].isdigit():
                ts_v = int(row[0])
                if ts_v < 10_000_000_000:
                    ts_v *= 1000
                last_ts = ts_v
    return last_ts


def _month_chunks(start_dt: datetime, end_dt: datetime, chunk_days: int = 90) -> list[tuple[datetime, datetime]]:
    chunks: list[tuple[datetime, datetime]] = []
    cur = start_dt
    step = timedelta(days=max(7, chunk_days))
    while cur < end_dt:
        nxt = min(end_dt, cur + step)
        chunks.append((cur, nxt))
        cur = nxt
    return chunks


def fetch_dukascopy_xauusd_csv(
    out_path: str | Path = DEFAULT_REAL_15M_2021,
    timeframe: str = "15m",
    lookback_days: int = 730,
    start_date: str | None = None,
    chunk_days: int = 90,
) -> int:
    """Fetch genuine Spot XAU/USD BID candles from Dukascopy incrementally in bounded chunks."""
    import dukascopy_python as duka
    from dukascopy_python import instruments as inst

    tf_l = timeframe.lower()
    if tf_l == "5m":
        interval, step_ms = 5, 300_000
    elif tf_l == "1h":
        interval, step_ms = 60, 3_600_000
    else:
        interval, step_ms = 15, 900_000

    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    now_dt = datetime.now(timezone.utc)
    if start_date:
        start_dt = datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    else:
        start_dt = now_dt - timedelta(days=lookback_days)

    last_ts = _last_csv_ts_ms(dst)
    append_mode = last_ts is not None and last_ts >= int(start_dt.timestamp() * 1000)
    cur_start = (
        datetime.fromtimestamp((last_ts + step_ms) / 1000.0, tz=timezone.utc)
        if (append_mode and last_ts is not None)
        else start_dt
    )
    if cur_start >= now_dt - timedelta(minutes=interval):
        return 0

    chunks = _month_chunks(cur_start, now_dt, chunk_days=chunk_days)
    total_written = 0
    header_needed = not append_mode
    prev_ts = last_ts if append_mode else None

    for c_idx, (c_start, c_end) in enumerate(chunks, start=1):
        rows = None
        for attempt in range(3):
            try:
                rows = list(
                    duka.fetch_candles(
                        inst.I_XAU_USD,
                        interval,
                        duka.TimeUnit.MINUTE,
                        duka.OfferSide.BID,
                        c_start,
                        c_end,
                    )
                )
                break
            except Exception as exc:
                if attempt == 2:
                    print(f"[WARN] Chunk {c_idx}/{len(chunks)} ({c_start.date()}->{c_end.date()}) failed: {exc}")
                time.sleep(1.5 * (attempt + 1))

        if rows:
            mode = "w" if header_needed else "a"
            written_chunk = 0
            with dst.open(mode, newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                if header_needed:
                    w.writerow(["timestamp", "open", "high", "low", "close", "volume"])
                    header_needed = False
                for c in rows:
                    ts_ms = int(c.timestamp.timestamp() * 1000)
                    if prev_ts is not None and ts_ms <= prev_ts:
                        continue
                    w.writerow([ts_ms, float(c.open), float(c.high), float(c.low), float(c.close), float(c.volume)])
                    prev_ts = ts_ms
                    written_chunk += 1
            total_written += written_chunk
            print(
                f"[{timeframe}] chunk {c_idx}/{len(chunks)} "
                f"{c_start.strftime('%Y-%m-%d')}->{c_end.strftime('%Y-%m-%d')}: +{written_chunk} bars"
            )
            del rows
            gc.collect()

    return total_written


def summarize_csv_coverage(path: str | Path) -> dict[str, object]:
    """Validate monotonic timestamps & summarize year-by-year bar coverage without loading all bars."""
    p = Path(path)
    if not p.exists():
        return {"exists": False, "path": str(p)}
    by_year: dict[int, int] = {}
    first_ts: int | None = None
    last_ts: int | None = None
    dups = 0
    total = 0
    with p.open("r", encoding="utf-8") as f:
        r = csv.reader(f)
        next(r, None)
        for row in r:
            if not row or not row[0].isdigit():
                continue
            ts = int(row[0])
            if ts < 10_000_000_000:
                ts *= 1000
            if last_ts is not None and ts <= last_ts:
                dups += 1
                continue
            if first_ts is None:
                first_ts = ts
            last_ts = ts
            yr = datetime.fromtimestamp(ts / 1000.0, tz=timezone.utc).year
            by_year[yr] = by_year.get(yr, 0) + 1
            total += 1
    return {
        "exists": True,
        "path": str(p),
        "total_bars": total,
        "duplicates_skipped": dups,
        "date_from": datetime.fromtimestamp(first_ts / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d") if first_ts else None,
        "date_to": datetime.fromtimestamp(last_ts / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d") if last_ts else None,
        "bars_by_year": dict(sorted(by_year.items())),
    }


def fetch_2021_to_now(
    out_15m: str | Path = DEFAULT_REAL_15M_2021,
    out_5m: str | Path = DEFAULT_REAL_5M_2021,
    start_date: str = "2021-01-01",
) -> dict[str, int]:
    """Fetch complete Spot XAU/USD 15m + 5m history from 2021-01-01 to present (chunked & resumable)."""
    n15 = fetch_dukascopy_xauusd_csv(out_path=out_15m, timeframe="15m", start_date=start_date, chunk_days=90)
    n5 = fetch_dukascopy_xauusd_csv(out_path=out_5m, timeframe="5m", start_date=start_date, chunk_days=45)
    return {"15m_added": n15, "5m_added": n5}


def fetch_2022_to_now(
    out_path: str | Path = DEFAULT_REAL_15M_2021,
    start_year: int = 2021,
) -> int:
    """Backward-compatible entry point (now supports full 2021->Now without the old 900-day cap)."""
    return fetch_dukascopy_xauusd_csv(
        out_path=out_path,
        timeframe="15m",
        start_date=f"{start_year}-01-01",
        chunk_days=90,
    )


def main() -> None:
    p = argparse.ArgumentParser(description="Fetch real Spot XAU/USD OHLCV dataset (2021->Now) from Dukascopy")
    p.add_argument("--out", default=DEFAULT_REAL_15M_2021)
    p.add_argument("--tf", default="15m")
    p.add_argument("--start", default="2021-01-01")
    p.add_argument("--days", type=int, default=0)
    p.add_argument("--chunk-days", type=int, default=90)
    args = p.parse_args()
    if args.days > 0:
        n = fetch_dukascopy_xauusd_csv(out_path=args.out, timeframe=args.tf, lookback_days=args.days, chunk_days=args.chunk_days)
    else:
        n = fetch_dukascopy_xauusd_csv(out_path=args.out, timeframe=args.tf, start_date=args.start, chunk_days=args.chunk_days)
    cov = summarize_csv_coverage(args.out)
    print(f"Fetched +{n} real Spot XAU/USD {args.tf} bars -> {args.out}")
    print(f"Coverage: {cov}")


if __name__ == "__main__":
    main()
