"""Parity Gate & Dukascopy real-data runner for S1 (PARITY_5_2 and CORE_5_3)."""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from core.models import Bar
from core.strategies.s1_pip_smc import S1BacktestResult, S1Config, run_s1_backtest


def fetch_dukascopy_candles_csv(
    out_csv: str | Path,
    days: int = 90,
    interval_min: int = 15,
    symbol: str = "XAUUSD",
) -> Path:
    """Fetch real historical BID candles from Dukascopy via dukascopy-python==7.0.0."""
    import dukascopy_python as duka
    from dukascopy_python import instruments as inst

    inst_map = {
        "XAUUSD": inst.I_XAU_USD,
        "EURUSD": inst.I_EUR_USD,
        "GBPUSD": inst.I_GBP_USD,
        "USDJPY": inst.I_USD_JPY,
    }
    instrument = inst_map[symbol.upper()]
    end_dt = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    start_dt = end_dt - timedelta(days=days)

    out_path = Path(out_csv)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    candles = duka.fetch_candles(
        instrument=instrument,
        interval=interval_min,
        time_unit=duka.TimeUnit.MINUTE,
        offer_side=duka.OfferSide.BID,
        start=start_dt,
        end=end_dt,
    )
    count = 0
    with open(out_path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "open", "high", "low", "close", "volume"])
        for c in candles:
            ts_sec = int(c.timestamp.timestamp())
            w.writerow([ts_sec, c.open, c.high, c.low, c.close, c.volume])
            count += 1
    if count == 0:
        raise RuntimeError(f"No Dukascopy candles fetched for {symbol}")
    return out_path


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


def result_to_dict(res: S1BacktestResult) -> dict:
    s = res.stats
    return {
        "mode": res.mode,
        "bars": res.bars_count,
        "total_trades": s.total_trades,
        "wins": s.wins,
        "losses": s.losses,
        "breakeven": s.breakeven,
        "win_rate_pct": round(s.win_rate_pct, 2),
        "profit_factor": round(s.profit_factor, 3) if s.profit_factor is not None else None,
        "net_profit": round(s.net_profit, 2),
        "commission": round(s.total_commission, 2),
        "max_abs_dd": round(res.drawdown.max_abs_dd, 2),
        "max_pct_dd": round(res.drawdown.max_pct_dd, 2),
        "tp1_positions": s.tp1_positions,
        "tp2_positions": s.tp2_positions,
        "sl_full_positions": s.sl_full_positions,
        "sl_after_tp1_positions": s.sl_after_tp1_positions,
        "ob_trades": s.ob_trades,
        "ob_net_profit": round(s.ob_net_profit, 2),
        "x123_trades": s.x123_trades,
        "x123_net_profit": round(s.x123_net_profit, 2),
        "delta_net": round(res.delta_net, 6),
        "orphan_count": res.orphan_count,
        "risk_blocked_count": res.risk_blocked_count,
    }


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description="PIP Core 5.3 S1 Parity & Dukascopy Runner")
    p.add_argument("--fetch-dukascopy", action="store_true", help="Download real XAUUSD 15m candles from Dukascopy")
    p.add_argument("--days", type=int, default=90)
    p.add_argument("--csv", default="data/xauusd_15m_dukascopy.csv")
    p.add_argument("--mode", choices=["BOTH", "PARITY_5_2", "CORE_5_3"], default="BOTH")
    p.add_argument("--expected-json", default=None)
    args = p.parse_args(argv)

    csv_path = Path(args.csv)
    if args.fetch_dukascopy or not csv_path.exists():
        fetch_dukascopy_candles_csv(csv_path, days=args.days, interval_min=15, symbol="XAUUSD")

    bars = load_ohlcv_csv(csv_path, tf="15m")
    modes = ["PARITY_5_2", "CORE_5_3"] if args.mode == "BOTH" else [args.mode]
    reports = []
    for m in modes:
        res = run_s1_backtest(bars, cfg=S1Config(mode=m, symbol="XAUUSD"))
        d = result_to_dict(res)
        reports.append(d)
        print(json.dumps(d, ensure_ascii=False))

    if args.expected_json:
        exp = json.loads(Path(args.expected_json).read_text(encoding="utf-8"))
        rep = reports[0]
        assert rep["orphan_count"] == 0, "Orphan records > 0"
        assert abs(rep["net_profit"] - exp["net_profit"]) <= 0.05, f"Net diff {rep['net_profit']} vs {exp['net_profit']}"
        for k in ("total_trades", "ob_trades", "x123_trades", "tp1_positions", "tp2_positions"):
            if k in exp:
                assert rep[k] == exp[k], f"Mismatch on {k}: {rep[k]} != {exp[k]}"
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
