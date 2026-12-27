"""CLI runner for honest XAUUSD 15m Walk-Forward backtesting (2021 -> Now)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from backtest.csv_loader import load_ohlcv_csv
from backtest.honest_walkforward import CostModel, run_honest_walkforward
from core.strategy_engine import SessionBreakoutRetestStrategy, TrendPullbackLimitStrategy


def main() -> int:
    parser = argparse.ArgumentParser(description="Run honest XAUUSD 15m walk-forward backtest.")
    parser.add_argument("--csv", required=True, help="Path to XAUUSD 15m OHLCV CSV")
    parser.add_argument("--strategy", choices=("trend", "breakout", "both"), default="both")
    parser.add_argument("--spread", type=float, default=1.20)
    parser.add_argument("--commission", type=float, default=0.07)
    parser.add_argument("--slippage", type=float, default=0.10)
    parser.add_argument("--folds", type=int, default=5)
    parser.add_argument("--unlock-holdout", action="store_true")
    parser.add_argument("--out", default="", help="Optional JSON output path")
    args = parser.parse_args()

    bars = load_ohlcv_csv(args.csv, tf="15m")
    cm = CostModel(spread_usd=args.spread, commission_per_001_lot_usd=args.commission, slippage_usd=args.slippage)
    strats = []
    if args.strategy in ("trend", "both"):
        strats.append(TrendPullbackLimitStrategy())
    if args.strategy in ("breakout", "both"):
        strats.append(SessionBreakoutRetestStrategy())

    results = [
        run_honest_walkforward(
            bars,
            s,
            cost_model=cm,
            n_folds=args.folds,
            unlock_holdout=args.unlock_holdout,
        )
        for s in strats
    ]
    payload = {"csv": str(args.csv), "results": results}
    text = json.dumps(payload, indent=2)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8", newline="\n")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
