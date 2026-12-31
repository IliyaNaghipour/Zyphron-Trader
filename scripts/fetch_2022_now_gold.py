"""Fetch real Spot XAU/USD OHLCV bars from Dukascopy (2021 -> Now, chunked & resumable, 2 GB RAM safe)."""
from __future__ import annotations

import argparse
import csv
import gc
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DEFAULT_REAL_15M_2021 = "data/xauusd_15m_2021_now.csv"
DEFAULT_REAL_5M_2021 = "data/xauusd_5m_2021_now.csv"
DEFAULT_REAL_15M_2020 = "data/xauusd_15m_2020_now.csv"
DEFAULT_REAL_5M_2020 = "data/xauusd_5m_2020_now.csv"
DEFAULT_REAL_1M_2020 = "data/xauusd_1m_2020_now.csv"
DEFAULT_REAL_1H_2020 = "data/xauusd_1h_2020_now.csv"
DEFAULT_REAL_4H_2020 = "data/xauusd_4h_2020_now.csv"
DEFAULT_REAL_1D_2005 = "data/xauusd_1d_2005_now.csv"
DEFAULT_REAL_OIL_1H_2020 = "data/usoil_1h_2020_now.csv"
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


def _first_csv_ts_ms(path: Path) -> int | None:
    if not path.exists() or path.stat().st_size == 0:
        return None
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
                return ts_v
    return None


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


def validate_ohlcv_integrity(path: str | Path) -> dict[str, Any]:
    """Stream-validate monotonic unique timestamps and OHLC consistency without loading all bars."""
    p = Path(path)
    if not p.exists():
        return {"valid": False, "path": str(p), "error": "MISSING", "total_bars": 0, "coverage_days": 0}
    first_ts: int | None = None
    last_ts: int | None = None
    dups = 0
    out_of_order = 0
    invalid_ohlc = 0
    total = 0
    with p.open("r", encoding="utf-8") as f:
        r = csv.reader(f)
        next(r, None)
        for row in r:
            if len(row) < 5 or not row[0].isdigit():
                continue
            ts = int(row[0])
            if ts < 10_000_000_000:
                ts *= 1000
            if last_ts is not None:
                if ts == last_ts:
                    dups += 1
                elif ts < last_ts:
                    out_of_order += 1
            if first_ts is None:
                first_ts = ts
            last_ts = ts
            try:
                op, hi, lo, cl = float(row[1]), float(row[2]), float(row[3]), float(row[4])
                if hi + 1e-6 < max(op, cl) or lo - 1e-6 > min(op, cl) or hi < lo:
                    invalid_ohlc += 1
            except ValueError:
                invalid_ohlc += 1
            total += 1
    cov_days = int((last_ts - first_ts) // 86_400_000) if (first_ts is not None and last_ts is not None and last_ts > first_ts) else 0
    return {
        "valid": (total > 0 and dups == 0 and out_of_order == 0 and invalid_ohlc == 0),
        "path": str(p),
        "total_bars": total,
        "duplicates": dups,
        "out_of_order": out_of_order,
        "invalid_ohlc": invalid_ohlc,
        "coverage_days": cov_days,
        "date_from": datetime.fromtimestamp(first_ts / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d") if first_ts else None,
        "date_to": datetime.fromtimestamp(last_ts / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d") if last_ts else None,
    }


def _merge_sorted_unique_csv(part_a: Path, part_b: Path, dst: Path) -> int:
    """Memory-efficient sorted unique merge of two OHLCV CSVs by ts_ms."""
    merged: dict[int, tuple[str, str, str, str, str]] = {}
    for src in (part_a, part_b):
        if not src.exists():
            continue
        with src.open("r", encoding="utf-8") as f:
            r = csv.reader(f)
            next(r, None)
            for row in r:
                if len(row) < 6 or not row[0].isdigit():
                    continue
                ts = int(row[0])
                if ts < 10_000_000_000:
                    ts *= 1000
                merged[ts] = (row[1], row[2], row[3], row[4], row[5])
    tmp_out = dst.with_suffix(".merged.tmp")
    sorted_keys = sorted(merged.keys())
    with tmp_out.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["timestamp", "open", "high", "low", "close", "volume"])
        for ts in sorted_keys:
            o, h, l, c, v = merged[ts]
            w.writerow([ts, o, h, l, c, v])
    os.replace(tmp_out, dst)
    n_out = len(sorted_keys)
    merged.clear()
    gc.collect()
    return n_out


def summarize_csv_coverage(path: str | Path) -> dict[str, object]:
    """Validate monotonic timestamps & summarize year-by-year bar coverage without loading all bars."""
    p = Path(path)
    if not p.exists():
        return {"exists": False, "path": str(p), "total_bars": 0, "coverage_days": 0}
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
    cov_days = int((last_ts - first_ts) // 86_400_000) if (first_ts is not None and last_ts is not None and last_ts > first_ts) else 0
    return {
        "exists": True,
        "path": str(p),
        "total_bars": total,
        "coverage_days": cov_days,
        "duplicates_skipped": dups,
        "date_from": datetime.fromtimestamp(first_ts / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d") if first_ts else None,
        "date_to": datetime.fromtimestamp(last_ts / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d") if last_ts else None,
        "bars_by_year": dict(sorted(by_year.items())),
    }


def fetch_dukascopy_instrument_csv(
    out_path: str | Path,
    instrument_code: str = "XAUUSD",
    timeframe: str = "15m",
    start_date: str = "2020-01-01",
    chunk_days: int = 90,
) -> int:
    """Fetch genuine historical BID candles for XAUUSD or WTI Oil from Dukascopy incrementally."""
    import dukascopy_python as duka
    from dukascopy_python import instruments as inst

    code_u = (instrument_code or "XAUUSD").strip().upper()
    if code_u in ("USOIL", "WTI", "XTIUSD", "OIL"):
        duka_inst = getattr(inst, "I_LIGHT_CMD_USD", None) or getattr(inst, "I_OIL_CRUDE", None) or "LIGHTCMD/USD"
    else:
        duka_inst = inst.I_XAU_USD

    tf_l = timeframe.lower()
    if tf_l == "1m":
        interval, unit, step_ms = 1, duka.TimeUnit.MINUTE, 60_000
    elif tf_l == "5m":
        interval, unit, step_ms = 5, duka.TimeUnit.MINUTE, 300_000
    elif tf_l == "30m":
        interval, unit, step_ms = 30, duka.TimeUnit.MINUTE, 1_800_000
    elif tf_l == "1h":
        interval, unit, step_ms = 1, duka.TimeUnit.HOUR, 3_600_000
    elif tf_l == "4h":
        interval, unit, step_ms = 4, duka.TimeUnit.HOUR, 14_400_000
    elif tf_l == "1d":
        interval, unit, step_ms = 1, duka.TimeUnit.DAY, 86_400_000
    else:
        interval, unit, step_ms = 15, duka.TimeUnit.MINUTE, 900_000

    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    now_dt = datetime.now(timezone.utc)
    start_dt = datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    start_ms = int(start_dt.timestamp() * 1000)
    total_written = 0

    def _fetch_chunks_into(target_path: Path, range_start: datetime, range_end: datetime, prev_ts_init: int | None, label: str) -> int:
        chunks = _month_chunks(range_start, range_end, chunk_days=chunk_days)
        written_local = 0
        header_needed_l = not target_path.exists() or target_path.stat().st_size == 0
        prev_ts_l = prev_ts_init
        for c_idx, (c_start, c_end) in enumerate(chunks, start=1):
            rows = None
            for attempt in range(4):
                try:
                    rows = list(
                        duka.fetch_candles(
                            duka_inst,
                            interval,
                            unit,
                            duka.OfferSide.BID,
                            c_start,
                            c_end,
                        )
                    )
                    break
                except Exception as exc:
                    if attempt == 3:
                        print(f"[WARN] {code_u} {timeframe} {label} chunk {c_idx}/{len(chunks)} ({c_start.date()}->{c_end.date()}) failed: {exc}")
                    time.sleep(2.0 * (2 ** attempt))

            if rows:
                mode = "w" if header_needed_l else "a"
                written_chunk = 0
                with target_path.open(mode, newline="", encoding="utf-8") as f:
                    w = csv.writer(f)
                    if header_needed_l:
                        w.writerow(["timestamp", "open", "high", "low", "close", "volume"])
                        header_needed_l = False
                    for c in rows:
                        ts_ms = int(c.timestamp.timestamp() * 1000)
                        if prev_ts_l is not None and ts_ms <= prev_ts_l:
                            continue
                        w.writerow([ts_ms, float(c.open), float(c.high), float(c.low), float(c.close), float(c.volume)])
                        prev_ts_l = ts_ms
                        written_chunk += 1
                written_local += written_chunk
                print(
                    f"[{code_u} {timeframe} {label}] chunk {c_idx}/{len(chunks)} "
                    f"{c_start.strftime('%Y-%m-%d')}->{c_end.strftime('%Y-%m-%d')}: +{written_chunk} bars"
                )
                del rows
                gc.collect()
        return written_local

    # Resumable Backfill when existing file starts LATER than requested start_date
    first_ts = _first_csv_ts_ms(dst)
    if first_ts is not None and first_ts > start_ms + max(step_ms * 2, 7 * 86_400_000):
        bf_tmp = dst.with_suffix(".backfill.tmp")
        bf_last = _last_csv_ts_ms(bf_tmp)
        bf_start = (
            datetime.fromtimestamp((bf_last + step_ms) / 1000.0, tz=timezone.utc)
            if bf_last is not None
            else start_dt
        )
        bf_end = datetime.fromtimestamp((first_ts - step_ms) / 1000.0, tz=timezone.utc)
        if bf_start < bf_end:
            print(f"[{code_u} {timeframe}] Backfilling gap {bf_start.date()} -> {bf_end.date()} ...")
            total_written += _fetch_chunks_into(bf_tmp, bf_start, bf_end, bf_last, "BACKFILL")
        if bf_tmp.exists() and bf_tmp.stat().st_size > 0:
            merged_n = _merge_sorted_unique_csv(bf_tmp, dst, dst)
            print(f"[{code_u} {timeframe}] Backfill merged & deduplicated -> {merged_n} total bars")
            try:
                bf_tmp.unlink(missing_ok=True)
            except OSError:
                pass

    last_ts = _last_csv_ts_ms(dst)
    append_mode = last_ts is not None and last_ts >= start_ms
    cur_start = (
        datetime.fromtimestamp((last_ts + step_ms) / 1000.0, tz=timezone.utc)
        if (append_mode and last_ts is not None)
        else start_dt
    )
    if cur_start < now_dt - timedelta(milliseconds=step_ms):
        total_written += _fetch_chunks_into(dst, cur_start, now_dt, last_ts if append_mode else None, "FWD")

    return total_written


def fetch_2020_to_now(
    out_15m: str | Path = DEFAULT_REAL_15M_2020,
    out_5m: str | Path = DEFAULT_REAL_5M_2020,
    out_1h: str | Path = DEFAULT_REAL_1H_2020,
    out_4h: str | Path = DEFAULT_REAL_4H_2020,
    out_oil_1h: str | Path = DEFAULT_REAL_OIL_1H_2020,
    start_date: str = "2020-01-01",
    include_oil: bool = True,
) -> dict[str, int]:
    """Fetch complete real Spot XAU/USD (5m/15m/1h/4h) + WTI Oil (1h) history from 2020-01-01 to present."""
    res: dict[str, int] = {}
    res["4h_added"] = fetch_dukascopy_instrument_csv(out_4h, "XAUUSD", "4h", start_date=start_date, chunk_days=365)
    res["1h_added"] = fetch_dukascopy_instrument_csv(out_1h, "XAUUSD", "1h", start_date=start_date, chunk_days=180)
    res["15m_added"] = fetch_dukascopy_instrument_csv(out_15m, "XAUUSD", "15m", start_date=start_date, chunk_days=90)
    res["5m_added"] = fetch_dukascopy_instrument_csv(out_5m, "XAUUSD", "5m", start_date=start_date, chunk_days=60)
    if include_oil:
        try:
            res["oil_1h_added"] = fetch_dukascopy_instrument_csv(
                out_oil_1h, "USOIL", "1h", start_date=start_date, chunk_days=180
            )
        except Exception as exc:
            print(f"[WARN] Oil fetch skipped: {exc}")
            res["oil_1h_added"] = 0
    return res


def fetch_all_timeframes_2020_to_now(
    start_date: str = "2020-01-01",
    start_1d: str = "2005-01-01",
    start_1m: str = "2023-01-01",
    include_oil: bool = True,
) -> dict[str, int]:
    """Fetch genuine Dukascopy bars for ALL 9 timeframes (1m/5m/15m/30m/1H/4H/1D/1W/1M) + WTI Oil."""
    res = fetch_2020_to_now(start_date=start_date, include_oil=include_oil)
    # 1D from 2005->Now gives full EMA200 warmup for 1D, 1W, and 1M!
    res["1d_added"] = fetch_dukascopy_instrument_csv(
        DEFAULT_REAL_1D_2005, "XAUUSD", "1d", start_date=start_1d, chunk_days=730
    )
    # 1m monthly chunked with resumable Backfill (default 2023->Now for >=730d coverage)
    res["1m_added"] = fetch_dukascopy_instrument_csv(
        DEFAULT_REAL_1M_2020, "XAUUSD", "1m", start_date=start_1m, chunk_days=30
    )
    return res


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
