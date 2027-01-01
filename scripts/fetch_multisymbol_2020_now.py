"""Resumable, 2 GB RAM-safe fetcher for real 2020-2026 15m & 1H data: PAXGUSDT, EURUSD, GBPUSD."""
from __future__ import annotations

import csv
import gc
import hashlib
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[1]
DATA_DIR = REPO / "data"
BINANCE_ENDPOINTS = (
    "https://data-api.binance.vision/api/v3/klines",
    "https://api.binance.com/api/v3/klines",
)


def _sha16(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()[:16]


def _last_ts_ms(path: Path) -> int | None:
    if not path.exists() or path.stat().st_size == 0:
        return None
    last: int | None = None
    with path.open("r", encoding="utf-8") as f:
        r = csv.reader(f)
        next(r, None)
        for row in r:
            if row and row[0].isdigit():
                v = int(row[0])
                last = v * 1000 if v < 10_000_000_000 else v
    return last


def _summarize(path: Path) -> None:
    if not path.exists():
        print(f"[MISSING] {path}")
        return
    n = 0
    first_ts = None
    last_ts = None
    with path.open("r", encoding="utf-8") as f:
        r = csv.reader(f)
        next(r, None)
        for row in r:
            if row and row[0].isdigit():
                ts = int(row[0])
                if first_ts is None:
                    first_ts = ts
                last_ts = ts
                n += 1
    d0 = datetime.fromtimestamp(first_ts / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d") if first_ts else "N/A"
    d1 = datetime.fromtimestamp(last_ts / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d") if last_ts else "N/A"
    print(f"[OK] {path.name}: {n} bars ({d0} -> {d1}) {_sha16(path)}", flush=True)


def fetch_dukascopy_pair(symbol: str, timeframe: str, start_date: str = "2020-01-01", chunk_days: int = 180) -> Path:
    import dukascopy_python as duka
    from dukascopy_python import instruments as inst

    inst_map = {"EURUSD": inst.I_EUR_USD, "GBPUSD": inst.I_GBP_USD}
    instrument = inst_map[symbol.upper()]
    tf_l = timeframe.lower()
    interval, step_ms = (60, 3_600_000) if tf_l == "1h" else (15, 900_000)
    dst = DATA_DIR / f"{symbol.lower()}_{tf_l}_2020_now.csv"
    dst.parent.mkdir(parents=True, exist_ok=True)

    now_dt = datetime.now(timezone.utc)
    start_dt = datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    last_ts = _last_ts_ms(dst)
    append = last_ts is not None and last_ts >= int(start_dt.timestamp() * 1000)
    cur = datetime.fromtimestamp((last_ts + step_ms) / 1000.0, tz=timezone.utc) if (append and last_ts) else start_dt
    if cur >= now_dt - timedelta(minutes=interval):
        _summarize(dst)
        return dst

    header_needed = not append
    prev_ts = last_ts if append else None
    while cur < now_dt:
        nxt = min(now_dt, cur + timedelta(days=chunk_days))
        rows = None
        for attempt in range(3):
            try:
                rows = list(
                    duka.fetch_candles(
                        instrument, interval, duka.TimeUnit.MINUTE, duka.OfferSide.BID, cur, nxt
                    )
                )
                break
            except Exception as exc:
                if attempt == 2:
                    print(f"[WARN] {symbol} {timeframe} {cur.date()}->{nxt.date()} failed: {exc}", flush=True)
                time.sleep(1.5 * (attempt + 1))
        if rows:
            with dst.open("w" if header_needed else "a", newline="", encoding="utf-8") as f:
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
            del rows
            gc.collect()
        cur = nxt
    _summarize(dst)
    return dst


def fetch_binance_klines(symbol: str = "PAXGUSDT", timeframe: str = "1h", start_date: str = "2020-08-01") -> Path:
    tf_l = timeframe.lower()
    step_ms = 3_600_000 if tf_l == "1h" else 900_000
    dst = DATA_DIR / f"{symbol.lower()}_{tf_l}_2020_now.csv"
    dst.parent.mkdir(parents=True, exist_ok=True)

    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    start_ms = int(datetime.strptime(start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)
    last_ts = _last_ts_ms(dst)
    append = last_ts is not None and last_ts >= start_ms
    cur_ms = (last_ts + step_ms) if (append and last_ts) else start_ms
    if cur_ms >= now_ms - step_ms:
        _summarize(dst)
        return dst

    header_needed = not append
    prev_ts = last_ts if append else None
    with httpx.Client(timeout=20.0) as client:
        while cur_ms < now_ms - step_ms:
            data = None
            for attempt in range(3):
                ep = BINANCE_ENDPOINTS[attempt % len(BINANCE_ENDPOINTS)]
                try:
                    resp = client.get(
                        ep,
                        params={
                            "symbol": symbol.upper(),
                            "interval": tf_l,
                            "startTime": cur_ms,
                            "limit": 1000,
                        },
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    break
                except Exception as exc:
                    if attempt == 2:
                        print(f"[WARN] {symbol} {timeframe} start={cur_ms} failed: {exc}", flush=True)
                    time.sleep(1.0 * (attempt + 1))
            if not data:
                break
            with dst.open("w" if header_needed else "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                if header_needed:
                    w.writerow(["timestamp", "open", "high", "low", "close", "volume"])
                    header_needed = False
                for k in data:
                    ts_ms = int(k[0])
                    if prev_ts is not None and ts_ms <= prev_ts:
                        continue
                    w.writerow([ts_ms, float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[5])])
                    prev_ts = ts_ms
            next_ms = int(data[-1][0]) + step_ms
            if next_ms <= cur_ms:
                break
            cur_ms = next_ms
            if len(data) < 1000:
                break
    _summarize(dst)
    return dst


def main() -> None:
    print("=== Fetching PAXGUSDT (Binance Spot 2020-08 -> Now) ===", flush=True)
    fetch_binance_klines("PAXGUSDT", "1h", "2020-08-01")
    fetch_binance_klines("PAXGUSDT", "15m", "2020-08-01")
    print("=== Fetching EURUSD (Dukascopy BID 2020-01 -> Now) ===", flush=True)
    fetch_dukascopy_pair("EURUSD", "1h", "2020-01-01")
    fetch_dukascopy_pair("EURUSD", "15m", "2020-01-01")
    print("=== Fetching GBPUSD (Dukascopy BID 2020-01 -> Now) ===", flush=True)
    fetch_dukascopy_pair("GBPUSD", "1h", "2020-01-01")
    fetch_dukascopy_pair("GBPUSD", "15m", "2020-01-01")
    print("ALL MULTISYMBOL FETCHES COMPLETE.", flush=True)


if __name__ == "__main__":
    main()
