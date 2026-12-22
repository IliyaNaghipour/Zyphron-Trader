"""Sunday Weekly Auto-Retrain: incremental 2-year Real Spot XAU/USD Dukascopy fetch + full retrain + report."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backtest.learning_runner import run_full_learning_pipeline
from backtest.real_spot_backtest import run_real_spot_backtest
from backtest.unified_calibrator import run_unified_calibration_from_csv
from config.settings import Settings
from scripts.fetch_2022_now_gold import DEFAULT_REAL_5M, DEFAULT_REAL_15M, fetch_dukascopy_xauusd_csv
from storage.db import Database


def main() -> int:
    os.chdir(ROOT)
    cfg = Settings()
    new_15m = fetch_dukascopy_xauusd_csv(DEFAULT_REAL_15M, timeframe="15m", lookback_days=730)
    new_5m = fetch_dukascopy_xauusd_csv(DEFAULT_REAL_5M, timeframe="5m", lookback_days=730)
    db = Database(cfg.DB_PATH)
    db.init_schema()
    try:
        rep = run_full_learning_pipeline(db)
        cal = run_unified_calibration_from_csv(db)
        bt = run_real_spot_backtest(db=db)
        msg = (
            f"Weekly Real Dukascopy Retrain ({cfg.PIP_ENV})\n"
            f"New 15m/5m bars: {new_15m}/{new_5m} | Total: {rep.get('total_bars', 0):,}\n"
            f"PIP_UNIFIED WF: PF={cal.get('profit_factor')} | WR={cal.get('win_rate_pct')}%\n"
            f"Real Backtest Combined: PF={bt.get('combined', {}).get('profit_factor')} | WR={bt.get('combined', {}).get('win_rate_pct')}%"
        )
        print(msg)
        if cfg.TELEGRAM_BOT_TOKEN and cfg.TELEGRAM_ADMIN_ID:
            try:
                httpx.post(
                    f"https://api.telegram.org/bot{cfg.TELEGRAM_BOT_TOKEN}/sendMessage",
                    json={"chat_id": int(cfg.TELEGRAM_ADMIN_ID), "text": msg},
                    timeout=10.0,
                )
            except Exception:
                pass
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
