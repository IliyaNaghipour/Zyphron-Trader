"""One-shot VPS script: Fetch real XAUUSD 2021->Now, run causal backtest + empirical gating, and retrain heatmap."""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from backtest.parity_check import load_ohlcv_csv
from backtest.real_spot_backtest import run_real_spot_backtest
from predictive_engine.trainer_walkforward import run_walkforward_training
from scripts.fetch_2022_now_gold import (
    DEFAULT_REAL_15M_2021,
    DEFAULT_REAL_5M_2021,
    fetch_2021_to_now,
    summarize_csv_coverage,
)
from storage import quant_repo
from storage.db import Database


def main() -> int:
    p = argparse.ArgumentParser(description="Fetch XAUUSD 2021->Now, run causal backtest, save gating & train heatmap")
    p.add_argument("--start", default="2021-01-01")
    p.add_argument("--skip-fetch", action="store_true")
    p.add_argument("--db", default="/root/pip-core-53/data/demo_ledger.db")
    p.add_argument("--out-dir", default="storage/models")
    p.add_argument("--csv-15m", default=DEFAULT_REAL_15M_2021)
    p.add_argument("--csv-5m", default=DEFAULT_REAL_5M_2021)
    p.add_argument("--episodes", type=int, default=100)
    args = p.parse_args()

    if not args.skip_fetch:
        print(f"=== 1/3 Fetching real Dukascopy Spot XAU/USD ({args.start} -> Now) ===")
        added = fetch_2021_to_now(out_15m=args.csv_15m, out_5m=args.csv_5m, start_date=args.start)
        print("Added:", added)
    print("Coverage 15m:", json.dumps(summarize_csv_coverage(args.csv_15m)))
    print("Coverage 5m:", json.dumps(summarize_csv_coverage(args.csv_5m)))

    db = Database(args.db)
    db.init_schema()
    try:
        print("=== 2/3 Running strict causal combined backtest (UNIFIED + SCALP + Anti-Hedge) ===")
        bt = run_real_spot_backtest(csv_15m=args.csv_15m, csv_5m=args.csv_5m, db=db, persist_gating=True)
        print("Backtest status:", bt.get("status"))
        if bt.get("status") == "COMPLETED":
            print("Combined:", bt["combined"])
            print("Anti-Hedge Audit:", bt["anti_hedge_audit"])
            print("Yearly:", bt["yearly_breakdown"])
            print("Auto-SHADOW keys:", list(bt["empirical_gating"]["auto_shadow_keys"].keys()))

        print("=== 3/3 Training full-history Walk-Forward Predictive Heatmap (2021->Now) ===")
        bars_15m = load_ohlcv_csv(Path(args.csv_15m), tf="15m")
        session_hr = (bt.get("empirical_gating") or {}).get("session_hit_rates") if bt.get("status") == "COMPLETED" else None
        rep = run_walkforward_training(
            bars=bars_15m,
            symbol="XAUUSD",
            timeframe="15m",
            dataset_label=str(args.csv_15m),
            episodes=args.episodes,
            out_dir=args.out_dir,
            max_bars=180_000,
            session_hit_rates=session_hr,
        )
        rep_dict = asdict(rep)
        quant_repo.insert_predictive_training_run(db, rep_dict)
        print(
            json.dumps(
                {
                    "accepted": rep.accepted,
                    "reject_reason": rep.reject_reason,
                    "oos_brier": rep.oos_brier,
                    "baseline_brier": rep.baseline_brier,
                    "oos_ece": rep.oos_ece,
                    "oos_accuracy": rep.oos_accuracy,
                    "pred_bull_share": rep.pred_bull_share,
                    "bull_base_rate": rep.bull_base_rate,
                    "bear_base_rate": rep.bear_base_rate,
                    "neutral_base_rate": rep.neutral_base_rate,
                    "peak_rss_mb": rep.peak_rss_mb,
                    "model_path": rep.model_path,
                },
                indent=2,
            )
        )
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
