"""Real market data & analytics cache built from Dukascopy XAUUSD 15m bars (until Phase 6 live feed)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from backtest.parity_check import load_ohlcv_csv
from core.indicators import Resampler, tv_atr, tv_bollinger, tv_ema, tv_rsi
from core.models import Bar
from core.regime_engine import RegimeClassifier
from core.strategies.s1_pip_smc import S1BacktestResult, S1Config, run_s1_backtest

MAX_CACHED_BARS: int = 15_000

_TF_ALIASES: dict[str, str] = {
    "10s": "10s",
    "30s": "30s",
    "1m": "1m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "1h": "1H",
    "1H": "1H",
    "4h": "4H",
    "4H": "4H",
    "1d": "1D",
    "1D": "1D",
    "1w": "1W",
    "1W": "1W",
    "1M": "1M",
}


def normalize_tf(tf: str) -> str:
    return _TF_ALIASES.get(tf.strip(), _TF_ALIASES.get(tf.strip().lower(), "15m"))


def _aggregate_from_15m(bars_15m: list[Bar]) -> dict[str, list[Bar]]:
    """Build 15m, 30m, 1H, 4H, 1D, 1M closed bars without using pandas."""
    tf_ms = {"30m": 1_800_000, "1H": 3_600_000, "4H": 14_400_000, "1D": 86_400_000}
    out: dict[str, list[Bar]] = {"15m": list(bars_15m)}

    for tf, period in tf_ms.items():
        buckets: dict[int, Bar] = {}
        for b in bars_15m:
            k = (b.ts_ms // period) * period
            cur = buckets.get(k)
            if cur is None:
                buckets[k] = Bar(k, b.open, b.high, b.low, b.close, b.volume, tf)
            else:
                cur.high = max(cur.high, b.high)
                cur.low = min(cur.low, b.low)
                cur.close = b.close
                cur.volume += b.volume
        out[tf] = [buckets[k] for k in sorted(buckets)]

    # 1W ISO week (Monday 00:00 UTC)
    w_buckets: dict[int, Bar] = {}
    for b in bars_15m:
        dt = datetime.fromtimestamp(b.ts_ms / 1000.0, tz=timezone.utc)
        mon = (dt - timedelta(days=dt.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        w_ts = int(mon.timestamp() * 1000)
        cur = w_buckets.get(w_ts)
        if cur is None:
            w_buckets[w_ts] = Bar(w_ts, b.open, b.high, b.low, b.close, b.volume, "1W")
        else:
            cur.high = max(cur.high, b.high)
            cur.low = min(cur.low, b.low)
            cur.close = b.close
            cur.volume += b.volume
    out["1W"] = [w_buckets[k] for k in sorted(w_buckets)]

    # 1M calendar month
    m_buckets: dict[int, Bar] = {}
    for b in bars_15m:
        dt = datetime.fromtimestamp(b.ts_ms / 1000.0, tz=timezone.utc)
        m_ts = int(datetime(dt.year, dt.month, 1, tzinfo=timezone.utc).timestamp() * 1000)
        cur = m_buckets.get(m_ts)
        if cur is None:
            m_buckets[m_ts] = Bar(m_ts, b.open, b.high, b.low, b.close, b.volume, "1M")
        else:
            cur.high = max(cur.high, b.high)
            cur.low = min(cur.low, b.low)
            cur.close = b.close
            cur.volume += b.volume
    out["1M"] = [m_buckets[k] for k in sorted(m_buckets)]
    return out


def _align_bucket_ms(ts_ms: int, tf: str) -> int:
    """Align a millisecond UTC timestamp to the opening timestamp of its timeframe bucket."""
    clean = normalize_tf(tf)
    tf_ms = {
        "10s": 10_000,
        "30s": 30_000,
        "1m": 60_000,
        "5m": 300_000,
        "15m": 900_000,
        "30m": 1_800_000,
        "1H": 3_600_000,
        "4H": 14_400_000,
        "1D": 86_400_000,
    }
    if clean in tf_ms:
        p = tf_ms[clean]
        return (ts_ms // p) * p
    dt = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc)
    if clean == "1W":
        mon = (dt - timedelta(days=dt.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        return int(mon.timestamp() * 1000)
    if clean == "1M":
        return int(datetime(dt.year, dt.month, 1, tzinfo=timezone.utc).timestamp() * 1000)
    return (ts_ms // 900_000) * 900_000


def _update_htf_incremental(sym_map: dict[str, list[Bar]], bar_15m: Bar) -> None:
    """Incrementally update 30m/1H/4H/1D/1W/1M closed bars from one closed 15m bar."""
    for htf in ("30m", "1H", "4H", "1D", "1W", "1M"):
        bucket = sym_map.get(htf)
        if not bucket:
            m15 = sym_map.get("15m", [])
            if len(m15) >= 2:
                agg = _aggregate_from_15m(m15)
                for k, v in agg.items():
                    if k != "15m":
                        sym_map[k] = v
            return
        b_ms = _align_bucket_ms(bar_15m.ts_ms, htf)
        last = bucket[-1]
        if last.ts_ms == b_ms:
            last.high = max(last.high, bar_15m.high)
            last.low = min(last.low, bar_15m.low)
            last.close = bar_15m.close
            last.volume += bar_15m.volume
        elif b_ms > last.ts_ms:
            bucket.append(Bar(b_ms, bar_15m.open, bar_15m.high, bar_15m.low, bar_15m.close, bar_15m.volume, htf))
            if len(bucket) > MAX_CACHED_BARS:
                del bucket[:-MAX_CACHED_BARS]


def _symbol_digits(symbol: str) -> int:
    s = symbol.upper()
    if s.startswith("XAU"):
        return 2
    if s.startswith("XAG") or "JPY" in s:
        return 3
    return 5


class MarketDataService:
    """Caches multi-symbol OHLCV candles, S1 zones/markers/stats, Regime, and 7TF MTF matrix."""

    def __init__(self, csv_path: str | Path = "data/xauusd_15m_dukascopy.csv", mode: str = "CORE_5_3") -> None:
        self.csv_path = Path(csv_path)
        self.mode = mode
        self.symbol = "XAUUSD"
        self.bars_by_symbol_tf: dict[str, dict[str, list[Bar]]] = {
            "XAUUSD": {tf: [] for tf in ("10s", "30s", "1m", "5m", "15m", "30m", "1H", "4H", "1D", "1W", "1M")}
        }
        self.s1_result: S1BacktestResult | None = None
        self.regime_name: str = "RANGING"
        self.regime_by_symbol: dict[str, str] = {}
        self.regime_metrics: dict[str, float] = {"chop": 50.0, "adx": 20.0, "ker": 0.3, "atr_pct_rank": 50.0}
        self.mtf_rows: list[dict[str, Any]] = []
        self.updated_utc: str = ""
        self.live_quotes: dict[str, tuple[float, float, int]] = {}
        self.forming_bars: dict[str, dict[str, Bar]] = {}
        self.on_subminute_bar_closed: Any = None
        self._history_exhausted: set[tuple[str, str]] = set()
        self._history_exhausted_at: dict[tuple[str, str], float] = {}
        self._resampler_ref = Resampler

    @property
    def bars_by_tf(self) -> dict[str, list[Bar]]:
        return self.bars_by_symbol_tf.setdefault(
            self.symbol, {tf: [] for tf in ("10s", "30s", "1m", "5m", "15m", "30m", "1H", "4H", "1D", "1W", "1M")}
        )

    @bars_by_tf.setter
    def bars_by_tf(self, value: dict[str, list[Bar]]) -> None:
        self.bars_by_symbol_tf[self.symbol] = value

    def reload(self) -> None:
        src = self.csv_path
        if src.name == "xauusd_15m_dukascopy.csv":
            for cand in (Path("data/xauusd_15m_real_2y.csv"), Path("data/xauusd_15m_real.csv")):
                if cand.exists() and cand.stat().st_size > 1024:
                    src = cand
                    break
        if not src.exists():
            return
        bars_15m = load_ohlcv_csv(src, tf="15m")
        if len(bars_15m) > MAX_CACHED_BARS:
            bars_15m = bars_15m[-MAX_CACHED_BARS:]
        if bars_15m:
            self.load_bars_15m(bars_15m, symbol=self.symbol)

    def load_bars_15m(self, bars_15m: list[Bar], symbol: str = "XAUUSD") -> None:
        if not bars_15m:
            return
        sym = symbol.upper()
        agg = _aggregate_from_15m(bars_15m)
        self.bars_by_symbol_tf[sym] = agg

        if sym == self.symbol:
            self.s1_result = run_s1_backtest(
                bars_15m,
                bars_1h=agg["1H"],
                cfg=S1Config(mode=self.mode, symbol=self.symbol),
            )

        # Regime on 1H bars
        h1 = agg.get("1H", [])
        if len(h1) >= 30:
            rc = RegimeClassifier()
            snap = rc.update_bars(
                [b.high for b in h1],
                [b.low for b in h1],
                [b.close for b in h1],
            )
            self.regime_by_symbol[sym] = snap.regime.value
            if sym == self.symbol:
                self.regime_name = snap.regime.value
                self.regime_metrics = {
                    "chop": round(snap.chop_val, 2),
                    "adx": round(snap.adx_val, 2),
                    "ker": round(snap.ker_val, 3),
                    "atr_pct_rank": round(snap.atr_pct_rank, 1),
                }

        if sym == self.symbol:
            self.mtf_rows = self._compute_mtf_rows()
        self.updated_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    def _compute_mtf_rows(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for tf in ("1m", "5m", "15m", "30m", "1H", "4H", "1D", "1W", "1M"):
            bars = self.bars_by_tf.get(tf, [])
            if len(bars) >= 200:
                closes = [b.close for b in bars]
                ef = tv_ema(closes, 50)[-1]
                es = tv_ema(closes, 200)[-1]
                atr = tv_atr([b.high for b in bars], [b.low for b in bars], closes, 14)[-1]
                if ef is None or es is None:
                    rows.append({"tf": tf, "status": "NODATA", "trend": 0, "ema_dist_pct": None, "atr": None})
                    continue
                c = closes[-1]
                trend = 1 if (c > ef and ef > es) else (-1 if (c < ef and ef < es) else 0)
                dist = round((c - ef) / ef * 100.0, 2) if ef else 0.0
                rows.append({
                    "tf": tf,
                    "status": "READY",
                    "trend": trend,
                    "ema_dist_pct": dist,
                    "atr": round(atr, 2) if atr is not None else None,
                })
            elif len(bars) >= 50:
                closes = [b.close for b in bars]
                ef = tv_ema(closes, 20)[-1]
                es = tv_ema(closes, 50)[-1]
                atr = tv_atr([b.high for b in bars], [b.low for b in bars], closes, 14)[-1]
                if ef is None or es is None:
                    rows.append({"tf": tf, "status": "NODATA", "trend": 0, "ema_dist_pct": None, "atr": None})
                    continue
                c = closes[-1]
                trend = 1 if (c > ef and ef > es) else (-1 if (c < ef and ef < es) else 0)
                dist = round((c - ef) / ef * 100.0, 2) if ef else 0.0
                rows.append({
                    "tf": tf,
                    "status": "WARM",
                    "trend": trend,
                    "ema_dist_pct": dist,
                    "atr": round(atr, 2) if atr is not None else None,
                })
            elif tf in ("1m", "5m"):
                rows.append({"tf": tf, "status": "LTF", "trend": 0, "ema_dist_pct": None, "atr": None})
            else:
                rows.append({"tf": tf, "status": "NODATA", "trend": 0, "ema_dist_pct": None, "atr": None})
        return rows

    def on_live_spot(self, symbol: str, bid: float, ask: float, ts_ms: int) -> None:
        sym = symbol.upper()
        self.live_quotes[sym] = (bid, ask, ts_ms)
        if bid <= 0 or ask <= 0:
            return
        digits = _symbol_digits(sym)
        mid = round((bid + ask) / 2.0, digits)
        fmap = self.forming_bars.setdefault(sym, {})
        sym_map = self.bars_by_symbol_tf.get(sym, {})
        htf_set = {"30m", "1H", "4H", "1D", "1W", "1M"}
        for tf in ("10s", "30s", "1m", "5m", "15m", "30m", "1H", "4H", "1D", "1W", "1M"):
            b_ms = _align_bucket_ms(ts_ms, tf)
            if tf in ("10s", "30s"):
                # Strictly causal live-tick aggregation (zero fabricated historical bars!)
                sub_sym_map = self.bars_by_symbol_tf.setdefault(
                    sym, {tf_k: [] for tf_k in ("10s", "30s", "1m", "5m", "15m", "30m", "1H", "4H", "1D", "1W", "1M")}
                )
                sub_closed = sub_sym_map.setdefault(tf, [])
                if sub_closed and b_ms < sub_closed[-1].ts_ms:
                    continue
                cur = fmap.get(tf)
                if cur is None:
                    fmap[tf] = Bar(b_ms, mid, mid, mid, mid, 1.0, tf)
                elif b_ms > cur.ts_ms:
                    finished = Bar(cur.ts_ms, cur.open, cur.high, cur.low, cur.close, cur.volume, tf)
                    fmap[tf] = Bar(b_ms, mid, mid, mid, mid, 1.0, tf)
                    if not sub_closed or finished.ts_ms > sub_closed[-1].ts_ms:
                        sub_closed.append(finished)
                        if len(sub_closed) > 600:
                            del sub_closed[:-600]
                        if self.on_subminute_bar_closed is not None:
                            self.on_subminute_bar_closed(sym, finished)
                elif b_ms == cur.ts_ms:
                    cur.high = max(cur.high, mid)
                    cur.low = min(cur.low, mid)
                    cur.close = mid
                    cur.volume += 1.0
                continue
            closed = sym_map.get(tf, [])
            if closed and b_ms < closed[-1].ts_ms:
                continue
            if closed and b_ms == closed[-1].ts_ms:
                # LTF buckets in closed[] are already completed bars; HTF buckets in closed[] are in-progress aggregates
                if tf not in htf_set:
                    continue
                cur = fmap.get(tf)
                base_bar = closed[-1]
                if cur is None or cur.ts_ms != b_ms:
                    fmap[tf] = Bar(
                        b_ms,
                        base_bar.open,
                        max(base_bar.high, mid),
                        min(base_bar.low, mid),
                        mid,
                        base_bar.volume,
                        tf,
                    )
                else:
                    cur.high = max(cur.high, base_bar.high, mid)
                    cur.low = min(cur.low, base_bar.low, mid)
                    cur.close = mid
                continue
            cur = fmap.get(tf)
            if cur is None or b_ms > cur.ts_ms:
                open_px = closed[-1].close if closed else mid
                fmap[tf] = Bar(b_ms, open_px, max(open_px, mid), min(open_px, mid), mid, 0.0, tf)
            elif b_ms == cur.ts_ms:
                cur.high = max(cur.high, mid)
                cur.low = min(cur.low, mid)
                cur.close = mid

    def export_subminute_cache(self) -> dict[str, dict[str, list[dict[str, Any]]]]:
        """Export real tick-aggregated 10s/30s bars for persistence across restarts."""
        out: dict[str, dict[str, list[dict[str, Any]]]] = {}
        for sym, tf_map in self.bars_by_symbol_tf.items():
            sub: dict[str, list[dict[str, Any]]] = {}
            for tf in ("10s", "30s"):
                bars = tf_map.get(tf) or []
                if bars:
                    sub[tf] = [
                        {
                            "ts_ms": int(b.ts_ms),
                            "open": float(b.open),
                            "high": float(b.high),
                            "low": float(b.low),
                            "close": float(b.close),
                            "volume": float(b.volume),
                        }
                        for b in bars[-600:]
                    ]
            if sub:
                out[sym] = sub
        return out

    def import_subminute_cache(self, payload: dict[str, Any] | None) -> int:
        """Restore persisted real 10s/30s bars cleanly (zero fabricated bars)."""
        if not isinstance(payload, dict):
            return 0
        restored = 0
        for sym, tf_map in payload.items():
            if not isinstance(tf_map, dict):
                continue
            sym_u = str(sym).upper()
            dst_map = self.bars_by_symbol_tf.setdefault(
                sym_u, {tf_k: [] for tf_k in ("10s", "30s", "1m", "5m", "15m", "30m", "1H", "4H", "1D", "1W", "1M")}
            )
            for tf in ("10s", "30s"):
                raw_bars = tf_map.get(tf)
                if not isinstance(raw_bars, list):
                    continue
                bars = [
                    Bar(
                        int(b["ts_ms"]),
                        float(b["open"]),
                        float(b["high"]),
                        float(b["low"]),
                        float(b["close"]),
                        float(b.get("volume", 1.0)),
                        tf,
                    )
                    for b in raw_bars[-600:]
                    if isinstance(b, dict) and "ts_ms" in b and "open" in b and "close" in b
                ]
                bars.sort(key=lambda x: x.ts_ms)
                if bars:
                    dst_map[tf] = bars
                    restored += len(bars)
        return restored

    def on_live_forming_bar(self, symbol: str, bar: Bar) -> None:
        """Store an in-progress forming bar for live chart visualization (never mutates closed bars)."""
        sym = symbol.upper()
        tf = normalize_tf(bar.tf)
        sym_map = self.bars_by_symbol_tf.get(sym, {})
        closed = sym_map.get(tf, [])
        if closed and bar.ts_ms <= closed[-1].ts_ms:
            return
        fmap = self.forming_bars.setdefault(sym, {})
        existing = fmap.get(tf)
        has_live_mid = sym in self.live_quotes
        if existing is not None and existing.ts_ms == bar.ts_ms and has_live_mid:
            # Preserve live MID close while widening high/low from broker trendbar
            existing.high = max(existing.high, bar.high)
            existing.low = min(existing.low, bar.low)
            existing.volume = bar.volume
        else:
            fmap[tf] = Bar(bar.ts_ms, bar.open, bar.high, bar.low, bar.close, bar.volume, tf)
        if tf == "15m":
            for htf in ("30m", "1H", "4H", "1D", "1W", "1M"):
                b_ms = _align_bucket_ms(bar.ts_ms, htf)
                htf_closed = sym_map.get(htf, [])
                if htf_closed and b_ms < htf_closed[-1].ts_ms:
                    continue
                cur = fmap.get(htf)
                if cur is None or b_ms > cur.ts_ms:
                    if htf_closed and b_ms == htf_closed[-1].ts_ms:
                        base_b = htf_closed[-1]
                        fmap[htf] = Bar(
                            b_ms,
                            base_b.open,
                            max(base_b.high, bar.high),
                            min(base_b.low, bar.low),
                            existing.close if (existing is not None and existing.ts_ms == bar.ts_ms and has_live_mid) else bar.close,
                            base_b.volume + bar.volume,
                            htf,
                        )
                    else:
                        open_px = htf_closed[-1].close if htf_closed else bar.open
                        fmap[htf] = Bar(b_ms, open_px, max(open_px, bar.high), min(open_px, bar.low), bar.close, bar.volume, htf)
                elif b_ms == cur.ts_ms:
                    cur.high = max(cur.high, bar.high)
                    cur.low = min(cur.low, bar.low)
                    if not has_live_mid:
                        cur.close = bar.close

    def load_bars_batch(self, symbol: str, tf: str, bars: list[Bar]) -> None:
        """Bulk-load historical bars for a symbol/tf and recompute aggregates once (avoids O(N^2) event-loop stalls)."""
        if not bars:
            return
        sym = symbol.upper()
        sym_map = self.bars_by_symbol_tf.setdefault(
            sym, {tf_k: [] for tf_k in ("10s", "30s", "1m", "5m", "15m", "30m", "1H", "4H", "1D", "1W", "1M")}
        )
        by_ts = {b.ts_ms: b for b in sym_map.get(tf, [])}
        for b in bars:
            by_ts[b.ts_ms] = b
        merged = [by_ts[k] for k in sorted(by_ts)][-MAX_CACHED_BARS:]
        sym_map[tf] = merged
        if tf == "15m" and len(merged) >= 2:
            agg = _aggregate_from_15m(merged)
            for k, v in agg.items():
                if k != "15m" and v:
                    existing_htf = sym_map.get(k, [])
                    first_agg_ts = v[0].ts_ms
                    older_native = [b for b in existing_htf if b.ts_ms < first_agg_ts]
                    sym_map[k] = (older_native + v)[-MAX_CACHED_BARS:] if older_native else v
            h1 = sym_map.get("1H", [])
            if len(h1) >= 30:
                rc = RegimeClassifier()
                snap = rc.update_bars([b.high for b in h1], [b.low for b in h1], [b.close for b in h1])
                self.regime_by_symbol[sym] = snap.regime.value
                if sym == self.symbol:
                    self.regime_name = snap.regime.value
                    self.regime_metrics = {
                        "chop": round(snap.chop_val, 2),
                        "adx": round(snap.adx_val, 2),
                        "ker": round(snap.ker_val, 3),
                        "atr_pct_rank": round(snap.atr_pct_rank, 1),
                    }
            if sym == self.symbol:
                self.mtf_rows = self._compute_mtf_rows()
        self.updated_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    def merge_historical_bars(self, symbol: str, tf: str, bars: list[Bar], max_keep: int = 12_000) -> int:
        """Merge older broker bars into cache without clobbering newer closed/forming bars. Returns newly added count."""
        if not bars:
            return 0
        sym = symbol.upper()
        norm_tf = normalize_tf(tf)
        sym_map = self.bars_by_symbol_tf.setdefault(
            sym, {tf_k: [] for tf_k in ("10s", "30s", "1m", "5m", "15m", "30m", "1H", "4H", "1D", "1W", "1M")}
        )
        existing = sym_map.get(norm_tf, [])
        by_ts = {b.ts_ms: b for b in existing}
        added = 0
        for b in bars:
            nb = b if b.tf == norm_tf else Bar(b.ts_ms, b.open, b.high, b.low, b.close, b.volume, norm_tf)
            if nb.ts_ms not in by_ts:
                by_ts[nb.ts_ms] = nb
                added += 1
        if added == 0:
            return 0
        merged = [by_ts[k] for k in sorted(by_ts)]
        if len(merged) > max_keep:
            merged = merged[-max_keep:]
        sym_map[norm_tf] = merged
        # Refresh regime/PDH gently if we now have more 1H/1D history
        if norm_tf == "1H" and len(merged) >= 30:
            rc = RegimeClassifier()
            snap = rc.update_bars([b.high for b in merged], [b.low for b in merged], [b.close for b in merged])
            self.regime_by_symbol[sym] = snap.regime.value
        return added

    def mark_history_exhausted(self, symbol: str, tf: str) -> None:
        import time as _time
        key = (symbol.upper(), normalize_tf(tf))
        self._history_exhausted.add(key)
        self._history_exhausted_at[key] = _time.monotonic()

    def is_history_exhausted(self, symbol: str, tf: str, ttl_sec: float = 1800.0) -> bool:
        import time as _time
        key = (symbol.upper(), normalize_tf(tf))
        if key not in self._history_exhausted:
            return False
        at = self._history_exhausted_at.get(key, 0.0)
        if (_time.monotonic() - at) > ttl_sec:
            self._history_exhausted.discard(key)
            self._history_exhausted_at.pop(key, None)
            return False
        return True

    def on_live_closed_bar(self, symbol: str, bar: Bar) -> None:
        sym = symbol.upper()
        tf = normalize_tf(bar.tf)
        sym_map = self.bars_by_symbol_tf.setdefault(
            sym, {tf_k: [] for tf_k in ("10s", "30s", "1m", "5m", "15m", "30m", "1H", "4H", "1D", "1W", "1M")}
        )
        # Prevent partial Resampler HTF emissions from corrupting 15m-derived HTF bars
        if tf in ("30m", "1H", "4H", "1D", "1W", "1M") and sym_map.get("15m"):
            return
        bucket = sym_map.setdefault(tf, [])
        norm_bar = bar if bar.tf == tf else Bar(bar.ts_ms, bar.open, bar.high, bar.low, bar.close, bar.volume, tf)
        if bucket and bucket[-1].ts_ms == norm_bar.ts_ms:
            bucket[-1] = norm_bar
        elif bucket and norm_bar.ts_ms < bucket[-1].ts_ms:
            return
        else:
            bucket.append(norm_bar)
            if len(bucket) > MAX_CACHED_BARS:
                del bucket[:-MAX_CACHED_BARS]
        fmap = self.forming_bars.get(sym)
        if fmap is not None and tf in fmap and fmap[tf].ts_ms <= norm_bar.ts_ms:
            del fmap[tf]
        if tf == "15m":
            _update_htf_incremental(sym_map, norm_bar)
            if fmap is not None:
                for htf in ("30m", "1H", "4H", "1D", "1W", "1M"):
                    htf_b = sym_map.get(htf, [])
                    if htf in fmap and htf_b and fmap[htf].ts_ms < htf_b[-1].ts_ms:
                        del fmap[htf]
        self.updated_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        if tf in ("15m", "1H"):
            h1 = sym_map.get("1H", [])
            if len(h1) >= 30:
                rc = RegimeClassifier()
                snap = rc.update_bars([b.high for b in h1], [b.low for b in h1], [b.close for b in h1])
                self.regime_by_symbol[sym] = snap.regime.value
                if sym == self.symbol:
                    self.regime_name = snap.regime.value
                    self.regime_metrics = {
                        "chop": round(snap.chop_val, 2),
                        "adx": round(snap.adx_val, 2),
                        "ker": round(snap.ker_val, 3),
                        "atr_pct_rank": round(snap.atr_pct_rank, 1),
                    }
            if sym == self.symbol:
                self.mtf_rows = self._compute_mtf_rows()

    def last_price_for(self, symbol: str) -> float | None:
        sym = symbol.upper()
        digits = _symbol_digits(sym)
        q = self.live_quotes.get(sym)
        if q is not None:
            return round((q[0] + q[1]) / 2.0, digits)
        bars = self.bars_by_symbol_tf.get(sym, {}).get("15m", [])
        return round(bars[-1].close, digits) if bars else None

    def last_price(self) -> float | None:
        return self.last_price_for(self.symbol)

    def get_candles_payload(
        self,
        tf: str = "15m",
        limit: int = 500,
        symbol: str = "XAUUSD",
        before: int | None = None,
        can_backfill: bool = False,
    ) -> dict[str, Any]:
        sym = (symbol or self.symbol).upper()
        digits = _symbol_digits(sym)
        sym_map = self.bars_by_symbol_tf.get(sym, {})
        req_tf = normalize_tf(tf)
        tf_key = req_tf if (sym_map.get(req_tf) or req_tf in ("10s", "30s")) else ("15m" if sym_map.get("15m") else req_tf)
        all_tf_bars = sym_map.get(tf_key, [])
        eligible = [b for b in all_tf_bars if int(b.ts_ms // 1000) < before] if before is not None else all_tf_bars
        bars = eligible[-limit:]
        has_more = (len(eligible) > len(bars)) or (
            can_backfill
            and len(all_tf_bars) < 12_000
            and not self.is_history_exhausted(sym, req_tf)
        )
        bar_dicts = [
            {"time": int(b.ts_ms // 1000), "open": b.open, "high": b.high, "low": b.low, "close": b.close}
            for b in bars
        ]
        min_t = bar_dicts[0]["time"] if bar_dicts else 0

        # Compute TradingView-exact indicators on bounded warmup window, then slice to requested bars
        indicators: dict[str, list[dict[str, float]]] = {
            "ema50": [],
            "ema200": [],
            "bb_upper": [],
            "bb_lower": [],
            "rsi14": [],
        }
        if all_tf_bars and bar_dicts:
            offset = max(0, len(eligible) - len(bars))
            warmup_start = max(0, offset - 600)
            slice_end = offset + len(bars)
            win_bars = all_tf_bars[warmup_start:slice_end]
            closes_win = [b.close for b in win_bars]
            ema50 = tv_ema(closes_win, 50)
            ema200 = tv_ema(closes_win, 200)
            bb_up, _bb_mid, bb_lo = tv_bollinger(closes_win, 20, 2.0)
            rsi14 = tv_rsi(closes_win, 14)
            local_off = offset - warmup_start
            for idx, bd in enumerate(bar_dicts):
                src_i = local_off + idx
                t_sec = bd["time"]
                if ema50[src_i] is not None:
                    indicators["ema50"].append({"time": t_sec, "value": round(float(ema50[src_i]), digits)})  # type: ignore[arg-type]
                if ema200[src_i] is not None:
                    indicators["ema200"].append({"time": t_sec, "value": round(float(ema200[src_i]), digits)})  # type: ignore[arg-type]
                if bb_up[src_i] is not None and bb_lo[src_i] is not None:
                    indicators["bb_upper"].append({"time": t_sec, "value": round(float(bb_up[src_i]), digits)})  # type: ignore[arg-type]
                    indicators["bb_lower"].append({"time": t_sec, "value": round(float(bb_lo[src_i]), digits)})  # type: ignore[arg-type]
                if rsi14[src_i] is not None:
                    indicators["rsi14"].append({"time": t_sec, "value": round(float(rsi14[src_i]), 2)})  # type: ignore[arg-type]

        forming_dict: dict[str, Any] | None = None
        if before is None:
            fbar = self.forming_bars.get(sym, {}).get(tf_key)
            if fbar is not None:
                f_sec = int(fbar.ts_ms // 1000)
                f_dict = {"time": f_sec, "open": fbar.open, "high": fbar.high, "low": fbar.low, "close": fbar.close}
                if not bar_dicts or f_sec > bar_dicts[-1]["time"]:
                    bar_dicts.append(f_dict)
                    forming_dict = f_dict
                elif f_sec == bar_dicts[-1]["time"]:
                    bar_dicts[-1] = f_dict
                    forming_dict = f_dict
                min_t = bar_dicts[0]["time"] if bar_dicts else 0

        zones: list[dict[str, Any]] = []
        markers: list[dict[str, Any]] = []
        eq_curve: list[dict[str, Any]] = []
        if sym == self.symbol and self.s1_result is not None and bar_dicts:
            last_t = bar_dicts[-1]["time"]
            for z in self.s1_result.active_ob_zones:
                zones.append({
                    **z,
                    "startTime": max(min_t, z["startTime"]),
                    "endTime": last_t,
                    "fillColor": "rgba(38,166,154,0.18)" if z["direction"] == 1 else "rgba(239,83,80,0.18)",
                    "borderColor": "#26a69a" if z["direction"] == 1 else "#ef5350",
                })
            for fz in self.s1_result.active_fvg_zones:
                zones.append({
                    **fz,
                    "startTime": max(min_t, fz["startTime"]),
                    "endTime": last_t,
                    "fillColor": "rgba(56,189,248,0.12)" if fz["direction"] == 1 else "rgba(217,70,239,0.12)",
                    "borderColor": "#38bdf8" if fz["direction"] == 1 else "#d946ef",
                })
            if tf_key == "15m":
                markers = [m for m in self.s1_result.markers if m["time"] >= min_t]
            eq_curve = [{"time": t, "value": v} for t, v in self.s1_result.equity_curve if t >= min_t]

        # Lightweight multi-symbol SMC structure (PDH/PDL, Asia/London session ranges, FVG/OB zones)
        pdh: float | None = None
        pdl: float | None = None
        d1_bars = sym_map.get("1D", [])
        if len(d1_bars) >= 2:
            pdh = round(d1_bars[-2].high, digits)
            pdl = round(d1_bars[-2].low, digits)

        session_ranges: list[dict[str, Any]] = []
        m15_bars = sym_map.get("15m", [])[-200:]
        if m15_bars:
            last_t = bar_dicts[-1]["time"] if bar_dicts else int(m15_bars[-1].ts_ms // 1000)
            asia_b = [b for b in m15_bars if 0 <= datetime.fromtimestamp(b.ts_ms / 1000.0, tz=timezone.utc).hour < 6]
            ldn_b = [b for b in m15_bars if 8 <= datetime.fromtimestamp(b.ts_ms / 1000.0, tz=timezone.utc).hour < 12]
            if asia_b:
                session_ranges.append({
                    "id": "ASIA_RNG",
                    "label": "ASIA",
                    "startTime": max(min_t, int(asia_b[0].ts_ms // 1000)),
                    "endTime": last_t,
                    "top": round(max(b.high for b in asia_b[-24:]), digits),
                    "bottom": round(min(b.low for b in asia_b[-24:]), digits),
                })
            if ldn_b:
                session_ranges.append({
                    "id": "LDN_RNG",
                    "label": "LDN",
                    "startTime": max(min_t, int(ldn_b[0].ts_ms // 1000)),
                    "endTime": last_t,
                    "top": round(max(b.high for b in ldn_b[-16:]), digits),
                    "bottom": round(min(b.low for b in ldn_b[-16:]), digits),
                })
            if not zones and len(m15_bars) >= 10:
                # Compute recent 3-bar FVG zones for non-XAUUSD symbols
                for idx_f in range(2, len(m15_bars)):
                    b0, b2 = m15_bars[idx_f - 2], m15_bars[idx_f]
                    t_f = max(min_t, int(b2.ts_ms // 1000))
                    if b2.low > b0.high:
                        zones.append({
                            "id": f"FVG_B_{t_f}",
                            "label": "FVG+",
                            "direction": 1,
                            "startTime": t_f,
                            "endTime": last_t,
                            "top": round(b2.low, digits),
                            "bottom": round(b0.high, digits),
                            "fillColor": "rgba(56,189,248,0.12)",
                            "borderColor": "#38bdf8",
                        })
                    elif b2.high < b0.low:
                        zones.append({
                            "id": f"FVG_S_{t_f}",
                            "label": "FVG-",
                            "direction": -1,
                            "startTime": t_f,
                            "endTime": last_t,
                            "top": round(b0.low, digits),
                            "bottom": round(b2.high, digits),
                            "fillColor": "rgba(217,70,239,0.12)",
                            "borderColor": "#d946ef",
                        })
                zones = zones[-6:]

        canonical_tfs = ["10s", "30s", "1m", "5m", "15m", "30m", "1H", "4H", "1D", "1W", "1M"]
        avail_tfs = canonical_tfs if can_backfill else [k for k in canonical_tfs if sym_map.get(k) or k in ("10s", "30s")]
        return {
            "symbol": sym,
            "tf": tf_key,
            "available_tfs": avail_tfs,
            "has_more": has_more,
            "total_bars": len(all_tf_bars),
            "last_price": self.last_price_for(sym),
            "regime": self.regime_by_symbol.get(sym, self.regime_name if sym == self.symbol else "UNKNOWN"),
            "bars": bar_dicts,
            "forming_bar": forming_dict,
            "indicators": indicators,
            "zones": zones,
            "structure": {
                "pdh": pdh,
                "pdl": pdl,
                "session_ranges": session_ranges,
                "zones": zones,
            },
            "markers": markers,
            "equity_curve": eq_curve,
            "stats": self.get_stats_payload() if sym == self.symbol else {},
            "updated_utc": self.updated_utc,
        }

    def get_mtf_payload(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "regime": self.regime_name,
            "metrics": self.regime_metrics,
            "rows": self.mtf_rows,
            "updated_utc": self.updated_utc,
        }

    def get_stats_payload(self) -> dict[str, Any]:
        if self.s1_result is None:
            return {
                "total_trades": 0,
                "wins": 0,
                "losses": 0,
                "win_rate_pct": 0.0,
                "profit_factor": None,
                "net_profit": 0.0,
                "commission": 0.0,
                "max_abs_dd": 0.0,
                "max_pct_dd": 0.0,
                "ob_trades": 0,
                "x123_trades": 0,
            }
        s = self.s1_result.stats
        d = self.s1_result.drawdown
        return {
            "source": "BACKTEST_SIM",
            "total_trades": s.total_trades,
            "wins": s.wins,
            "losses": s.losses,
            "win_rate_pct": round(s.win_rate_pct, 2),
            "profit_factor": round(s.profit_factor, 2) if s.profit_factor is not None else None,
            "net_profit": round(s.net_profit, 2),
            "commission": round(s.total_commission, 2),
            "max_abs_dd": round(d.max_abs_dd, 2),
            "max_pct_dd": round(d.max_pct_dd, 2),
            "ob_trades": s.ob_trades,
            "x123_trades": s.x123_trades,
        }

    def get_journal_payload(self, limit: int = 30) -> list[dict[str, Any]]:
        if self.s1_result is None:
            return []
        recent = self.s1_result.trades[-limit:]
        return [
            {
                "source": "BACKTEST_SIM",
                "direction": "LONG" if t.direction == 1 else "SHORT",
                "setup": t.setup_source,
                "gross_pl": round(t.gross_pl, 2),
                "commission": round(t.commission, 2),
                "net_pl": round(t.net_pl, 2),
                "r": round(t.final_r, 2) if t.final_r is not None else None,
                "tp1": t.tp1_executed,
                "tp2": t.tp2_executed,
                "sl": t.sl_executed,
            }
            for t in reversed(recent)
        ]

    def get_snapshot_bars_and_zones(self, limit: int = 80, symbol: str | None = None) -> tuple[list[Bar], list[tuple[float, float, str]]]:
        sym = (symbol or self.symbol).upper()
        bars = self.bars_by_symbol_tf.get(sym, {}).get("15m", [])[-limit:]
        zones: list[tuple[float, float, str]] = []
        if sym == self.symbol and self.s1_result is not None:
            for z in self.s1_result.active_ob_zones[:4]:
                zones.append((float(z["top"]), float(z["bottom"]), "OB+" if z["direction"] == 1 else "OB-"))
        return bars, zones
