"""CLI Runner: Fetch genuine 2020->Now Dukascopy data and run 1,000-backtest / max-10-iteration training across ALL 9 timeframes."""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from backtest.iterative_trainer_2020 import resample_ohlcv_bars, train_horizon_ab_v5, train_horizon_iterative
from backtest.parity_check import load_ohlcv_csv
from scripts.fetch_2022_now_gold import (
    DEFAULT_REAL_1D_2005,
    DEFAULT_REAL_1H_2020,
    DEFAULT_REAL_1M_2020,
    DEFAULT_REAL_4H_2020,
    DEFAULT_REAL_5M_2020,
    DEFAULT_REAL_15M_2020,
    DEFAULT_REAL_OIL_1H_2020,
    fetch_2020_to_now,
    fetch_all_timeframes_2020_to_now,
    summarize_csv_coverage,
    validate_ohlcv_integrity,
)
from storage import repositories as repo
from storage.db import Database


def main() -> int:
    p = argparse.ArgumentParser(description="All-Timeframe 2020->Now 1,000-Backtest & Max-10-Iteration Self-Trainer")
    p.add_argument("--start", default="2020-01-01")
    p.add_argument("--start-1d", default="2005-01-01")
    p.add_argument("--start-1m", default="2023-01-01")
    p.add_argument("--all-timeframes", action="store_true", default=True)
    p.add_argument("--runs", type=int, default=1000)
    p.add_argument("--max-iterations", type=int, default=12)
    p.add_argument("--skip-fetch", action="store_true")
    p.add_argument("--no-oil", action="store_true")
    p.add_argument("--include-experimental", action="store_true", help="Include experimental PIP_RANGE_SWEEP jobs")
    p.add_argument("--ab-test-v5", action="store_true", help="Run A/B comparison V4 (OFF) vs V5 (ON) with Auto-Fallback")
    p.add_argument("--db", default="")
    p.add_argument("--out-json", default="logs/training_report_2020.json")
    args = p.parse_args()

    if not args.skip_fetch:
        if args.all_timeframes:
            print(f"=== Fetching real Dukascopy ALL 9 TFs (1m from {args.start_1m}, 5m/15m/1h/4h+Oil from {args.start}, 1D from {args.start_1d}) ===")
            added = fetch_all_timeframes_2020_to_now(
                start_date=args.start,
                start_1d=args.start_1d,
                start_1m=args.start_1m,
                include_oil=not args.no_oil,
            )
        else:
            print(f"=== Fetching real Dukascopy XAUUSD (5m/15m/1h/4h) + Oil (1h) from {args.start} -> Now ===")
            added = fetch_2020_to_now(start_date=args.start, include_oil=not args.no_oil)
        print("Added bars:", json.dumps(added))

    oil_bars = None
    oil_path = Path(DEFAULT_REAL_OIL_1H_2020)
    if oil_path.exists() and oil_path.stat().st_size > 1024:
        oil_bars = load_ohlcv_csv(oil_path, tf="1H")
        print(f"Loaded genuine WTI Oil 1H bars: {len(oil_bars)}")

    # Load base real CSVs once (resampling 30m from 15m, and 1W/1M from 1D for zero-lookahead exactness!)
    bars_1m = load_ohlcv_csv(Path(DEFAULT_REAL_1M_2020), tf="1m") if Path(DEFAULT_REAL_1M_2020).exists() else []
    bars_5m = load_ohlcv_csv(Path(DEFAULT_REAL_5M_2020), tf="5m") if Path(DEFAULT_REAL_5M_2020).exists() else []
    bars_15m = load_ohlcv_csv(Path(DEFAULT_REAL_15M_2020), tf="15m") if Path(DEFAULT_REAL_15M_2020).exists() else []
    bars_30m = resample_ohlcv_bars(bars_15m, "30m") if bars_15m else []
    bars_1h = load_ohlcv_csv(Path(DEFAULT_REAL_1H_2020), tf="1H") if Path(DEFAULT_REAL_1H_2020).exists() else []
    bars_4h = load_ohlcv_csv(Path(DEFAULT_REAL_4H_2020), tf="4H") if Path(DEFAULT_REAL_4H_2020).exists() else []
    bars_1d = load_ohlcv_csv(Path(DEFAULT_REAL_1D_2005), tf="1D") if Path(DEFAULT_REAL_1D_2005).exists() else (
        resample_ohlcv_bars(bars_4h, "1D") if bars_4h else []
    )
    bars_1w = resample_ohlcv_bars(bars_1d, "1W") if bars_1d else []
    bars_1M = resample_ohlcv_bars(bars_1d, "1M") if bars_1d else []

    jobs = [
        ("1m", "PIP_SCALP", bars_1m, 180, 0.25),
        ("5m", "PIP_SCALP", bars_5m, 96, 0.25),
        ("15m", "PIP_UNIFIED", bars_15m, 96, 0.28),
        ("30m", "PIP_UNIFIED", bars_30m, 64, 0.28),
        ("1H", "PIP_UNIFIED", bars_1h, 48, 0.30),
        ("4H", "PIP_SWING", bars_4h, 40, 0.35),
        ("1D", "PIP_SWING", bars_1d, 25, 0.45),
        ("1W", "PIP_SWING", bars_1w, 16, 0.60),
        ("1M", "PIP_SWING", bars_1M, 10, 0.80),
    ]
    if args.include_experimental:
        jobs.extend([
            ("15m_RANGE", "PIP_RANGE_SWEEP", bars_15m, 24, 0.28),
            ("30m_RANGE", "PIP_RANGE_SWEEP", bars_30m, 24, 0.28),
        ])

    report: dict[str, object] = {
        "generated_utc": int(time.time()),
        "start_date": args.start,
        "runs_per_tf": args.runs,
        "max_iterations": args.max_iterations,
        "oil_bars_used": len(oil_bars) if oil_bars else 0,
        "coverage": {
            "1m": summarize_csv_coverage(DEFAULT_REAL_1M_2020),
            "5m": summarize_csv_coverage(DEFAULT_REAL_5M_2020),
            "15m": summarize_csv_coverage(DEFAULT_REAL_15M_2020),
            "1h": summarize_csv_coverage(DEFAULT_REAL_1H_2020),
            "4h": summarize_csv_coverage(DEFAULT_REAL_4H_2020),
            "1d": summarize_csv_coverage(DEFAULT_REAL_1D_2005),
            "oil_1h": summarize_csv_coverage(DEFAULT_REAL_OIL_1H_2020),
        },
        "integrity": {
            "1m": validate_ohlcv_integrity(DEFAULT_REAL_1M_2020),
            "5m": validate_ohlcv_integrity(DEFAULT_REAL_5M_2020),
            "15m": validate_ohlcv_integrity(DEFAULT_REAL_15M_2020),
            "1h": validate_ohlcv_integrity(DEFAULT_REAL_1H_2020),
            "4h": validate_ohlcv_integrity(DEFAULT_REAL_4H_2020),
            "1d": validate_ohlcv_integrity(DEFAULT_REAL_1D_2005),
            "oil_1h": validate_ohlcv_integrity(DEFAULT_REAL_OIL_1H_2020),
        },
        "timeframes": {},
        "horizons": {},
    }

    tfs_out: dict[str, object] = {}
    horizons_out: dict[str, object] = {}
    for tf, sid, tf_bars, max_hold, spread in jobs:
        if len(tf_bars) < 220:
            print(f"[SKIP] {tf} ({sid}): insufficient real bars ({len(tf_bars)}<220)")
            tfs_out[tf] = {
                "strategy_id": sid,
                "timeframe": tf,
                "status": "INSUFFICIENT_DATA",
                "bars": len(tf_bars),
                "graduation_passed": False,
            }
            continue
        print(f"\n=== Training {tf} [{sid}] on {len(tf_bars)} real bars ({args.runs} MC runs, max {args.max_iterations} iters, ab_v5={args.ab_test_v5}) ===", flush=True)
        if args.ab_test_v5:
            res = train_horizon_ab_v5(
                sid,
                tf_bars,
                oil_bars=oil_bars,
                runs=args.runs,
                max_iterations=args.max_iterations,
                spread_usd=spread,
                max_hold_bars=max_hold,
                timeframe=tf,
                max_bars=0,
            )
        else:
            res = train_horizon_iterative(
                sid,
                tf_bars,
                oil_bars=oil_bars,
                runs=args.runs,
                max_iterations=args.max_iterations,
                spread_usd=spread,
                max_hold_bars=max_hold,
                timeframe=tf,
                max_bars=0,
            )
        cov_days = int((tf_bars[-1].ts_ms - tf_bars[0].ts_ms) // 86_400_000) if len(tf_bars) >= 2 else 0
        res.setdefault("coverage_days", cov_days)
        res.setdefault("total_bars", len(tf_bars))
        tfs_out[tf] = res
        if tf in ("5m", "15m", "4H"):
            horizons_out[sid] = res
        ab_tag = f" selected={res.get('selected_engine')} ({res.get('selection_reason','')})" if args.ab_test_v5 else ""
        print(
            f"[{tf} | {sid}] mode={res.get('mode_recommendation')}{ab_tag} | "
            f"holdout={json.dumps(res.get('locked_holdout'))} | "
            f"mc1000={json.dumps(res.get('monte_carlo_1000'))}",
            flush=True,
        )

    report["timeframes"] = tfs_out
    report["horizons"] = horizons_out
    out_p = Path(args.out_json)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\nSaved full 9-timeframe training report -> {out_p}")

    if args.db:
        db = Database(args.db)
        db.init_schema()
        try:
            repo.set_state(db, "iterative_training_report_2020", report)
            print(f"Persisted report to SQLite -> {args.db}")
        finally:
            db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
