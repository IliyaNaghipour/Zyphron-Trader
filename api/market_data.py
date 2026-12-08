"""Real market data & analytics cache built from Dukascopy XAUUSD 15m bars (until Phase 6 live feed)."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backtest.parity_check import load_ohlcv_csv
from core.indicators import Resampler, tv_atr, tv_ema
from core.models import Bar
from core.regime_engine import RegimeClassifier
from core.strategies.s1_pip_smc import S1BacktestResult, S1Config, run_s1_backtest


def _aggregate_from_15m(bars_15m: list[Bar]) -> dict[str, list[Bar]]:
    """Build 15m, 1H, 4H, 1D, 1M closed bars without using pandas."""
    tf_ms = {"1H": 3_600_000, "4H": 14_400_000, "1D": 86_400_000}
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


class MarketDataService:
    """Caches real XAUUSD candles, S1 zones/markers/stats, Regime, and 7TF MTF matrix."""

    def __init__(self, csv_path: str | Path = "data/xauusd_15m_dukascopy.csv", mode: str = "CORE_5_3") -> None:
        self.csv_path = Path(csv_path)
        self.mode = mode
        self.symbol = "XAUUSD"
        self.bars_by_tf: dict[str, list[Bar]] = {"15m": [], "1H": [], "4H": [], "1D": [], "1M": []}
        self.s1_result: S1BacktestResult | None = None
        self.regime_name: str = "RANGING"
        self.regime_metrics: dict[str, float] = {"chop": 50.0, "adx": 20.0, "ker": 0.3, "atr_pct_rank": 50.0}
        self.mtf_rows: list[dict[str, Any]] = []
        self.updated_utc: str = ""
        self._resampler_ref = Resampler

    def reload(self) -> None:
        if not self.csv_path.exists():
            return
        bars_15m = load_ohlcv_csv(self.csv_path, tf="15m")
        if not bars_15m:
            return

        self.bars_by_tf = _aggregate_from_15m(bars_15m)
        self.s1_result = run_s1_backtest(
            bars_15m,
            bars_1h=self.bars_by_tf["1H"],
            cfg=S1Config(mode=self.mode, symbol=self.symbol),
        )

        # Regime on 1H bars
        h1 = self.bars_by_tf["1H"]
        if len(h1) >= 30:
            rc = RegimeClassifier()
            snap = rc.update_bars(
                [b.high for b in h1],
                [b.low for b in h1],
                [b.close for b in h1],
            )
            self.regime_name = snap.regime.value
            self.regime_metrics = {
                "chop": round(snap.chop_val, 2),
                "adx": round(snap.adx_val, 2),
                "ker": round(snap.ker_val, 3),
                "atr_pct_rank": round(snap.atr_pct_rank, 1),
            }

        self.mtf_rows = self._compute_mtf_rows()
        self.updated_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    def _compute_mtf_rows(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = [
            {"tf": "1m", "status": "LTF", "trend": 0, "ema_dist_pct": None, "atr": None},
            {"tf": "5m", "status": "LTF", "trend": 0, "ema_dist_pct": None, "atr": None},
        ]
        for tf in ("15m", "1H", "4H", "1D", "1M"):
            bars = self.bars_by_tf.get(tf, [])
            if len(bars) < 200:
                rows.append({"tf": tf, "status": "NODATA", "trend": 0, "ema_dist_pct": None, "atr": None})
                continue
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
        return rows

    def last_price(self) -> float | None:
        bars = self.bars_by_tf.get("15m", [])
        return round(bars[-1].close, 2) if bars else None

    def get_candles_payload(self, tf: str = "15m", limit: int = 500) -> dict[str, Any]:
        tf_key = tf if tf in self.bars_by_tf else "15m"
        bars = self.bars_by_tf[tf_key][-limit:]
        bar_dicts = [
            {"time": int(b.ts_ms // 1000), "open": b.open, "high": b.high, "low": b.low, "close": b.close}
            for b in bars
        ]
        min_t = bar_dicts[0]["time"] if bar_dicts else 0

        zones: list[dict[str, Any]] = []
        markers: list[dict[str, Any]] = []
        eq_curve: list[dict[str, Any]] = []
        if self.s1_result is not None and bar_dicts:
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

        return {
            "symbol": self.symbol,
            "tf": tf_key,
            "last_price": self.last_price(),
            "regime": self.regime_name,
            "bars": bar_dicts,
            "zones": zones,
            "markers": markers,
            "equity_curve": eq_curve,
            "stats": self.get_stats_payload(),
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

    def get_snapshot_bars_and_zones(self, limit: int = 80) -> tuple[list[Bar], list[tuple[float, float, str]]]:
        bars = self.bars_by_tf.get("15m", [])[-limit:]
        zones: list[tuple[float, float, str]] = []
        if self.s1_result is not None:
            for z in self.s1_result.active_ob_zones[:4]:
                zones.append((float(z["top"]), float(z["bottom"]), "OB+" if z["direction"] == 1 else "OB-"))
        return bars, zones
