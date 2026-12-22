"""Walk-Forward engine (8-12 sliding windows, 3:1 IS/OOS, untouched Holdout) + A/B & Gate."""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import yaml

from backtest.monte_carlo import MonteCarloResult, block_bootstrap_mc, calibrate_page_hinkley_threshold
from backtest.parity_check import load_ohlcv_csv
from core.models import Bar
from core.strategies.s1_pip_smc import S1Config, run_s1_backtest


@dataclass(slots=True)
class WFWindow:
    index: int
    is_start: int
    is_end: int
    oos_start: int
    oos_end: int


@dataclass(slots=True)
class WFResult:
    symbol: str
    windows: int
    wfe: float
    oos_net_profit: float
    holdout_net_profit: float
    mc_result: MonteCarloResult
    calibrated_ph_threshold: float
    accepted: bool
    peak_rss_mb: float
    holdout_locked: bool = True


def load_backtest_config(path: str | Path = "config/backtest.yaml") -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        return {"holdout": {"locked": True, "months": 6, "allow_tuning": False, "require_explicit_cli_flag": "--unlock-final-holdout"}}
    with open(p, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return data if isinstance(data, dict) else {}


def walk_forward_splits(
    n_bars: int,
    n_windows: int = 8,
    is_ratio: float = 0.75,
    holdout_frac: float = 0.15,
) -> tuple[list[WFWindow], tuple[int, int]]:
    """Split bars into n_windows (3:1 IS/OOS) plus a trailing single-touch holdout slice."""
    holdout_start = int(n_bars * (1.0 - holdout_frac))
    wf_bars = holdout_start
    win_len = max(40, wf_bars // max(1, n_windows // 2 + 1))
    step = max(10, (wf_bars - win_len) // max(1, n_windows - 1)) if n_windows > 1 else 0

    windows: list[WFWindow] = []
    for k in range(n_windows):
        s = min(k * step, max(0, wf_bars - win_len))
        e = min(wf_bars, s + win_len)
        is_end = s + int((e - s) * is_ratio)
        windows.append(WFWindow(k, s, is_end, is_end, e))
    return windows, (holdout_start, n_bars)


def compute_wfe(ann_oos_return: float, ann_is_return: float) -> float:
    if ann_is_return <= 1e-9:
        return 0.0
    return ann_oos_return / ann_is_return


def evaluate_strategy_acceptance(
    wfe: float,
    oos_net: float,
    holdout_net: float,
    mc_95_dd: float,
) -> bool:
    return wfe >= 0.50 and oos_net > 0.0 and holdout_net > 0.0 and mc_95_dd < 15.0


def _peak_rss_mb() -> float:
    try:
        import resource

        # Linux ru_maxrss is in KB
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)
    except (ImportError, AttributeError):
        return 0.0


def run_walk_forward(
    bars: list[Bar],
    symbol: str = "XAUUSD",
    n_windows: int = 8,
    ob_include_same_bar_fvg: bool = False,
    flag_trade_enabled: bool = False,
    unlock_final_holdout: bool = False,
    config_path: str | Path = "config/backtest.yaml",
) -> WFResult:
    bt_cfg = load_backtest_config(config_path)
    holdout_cfg = bt_cfg.get("holdout", {})
    is_holdout_locked = bool(holdout_cfg.get("locked", True)) and not unlock_final_holdout

    windows, (ho_s, ho_e) = walk_forward_splits(len(bars), n_windows=n_windows)
    cfg = S1Config(
        mode="CORE_5_3",
        symbol=symbol,
        ob_include_same_bar_fvg=ob_include_same_bar_fvg,
        flag_trade_enabled=flag_trade_enabled,
    )

    is_rets: list[float] = []
    oos_rets: list[float] = []
    oos_net = 0.0
    r_mults: list[float] = []
    oos_daily_rets: list[float] = []

    for w in windows:
        r_is = run_s1_backtest(bars[w.is_start:w.is_end], cfg=cfg)
        r_oos = run_s1_backtest(bars[w.oos_start:w.oos_end], cfg=cfg)
        is_bars = max(1, w.is_end - w.is_start)
        oos_bars = max(1, w.oos_end - w.oos_start)
        is_rets.append((r_is.stats.net_profit / 10_000.0) * (35040.0 / is_bars))
        oos_rets.append((r_oos.stats.net_profit / 10_000.0) * (35040.0 / oos_bars))
        oos_net += r_oos.stats.net_profit
        r_mults.extend(t.final_r for t in r_oos.trades if t.final_r is not None)
        oos_daily_rets.extend(t.net_pl / 10_000.0 for t in r_oos.trades)

    ann_is = sum(is_rets) / max(1, len(is_rets))
    ann_oos = sum(oos_rets) / max(1, len(oos_rets))
    wfe = round(compute_wfe(ann_oos, ann_is), 3)

    if is_holdout_locked:
        holdout_net = 0.0
        daily_rets = oos_daily_rets or [0.0]
        mc_res = block_bootstrap_mc(daily_rets, n_iter=2000)
        ph_thresh = calibrate_page_hinkley_threshold(r_mults)
        accepted = wfe >= 0.50 and oos_net > 0.0 and mc_res.mc_95_max_dd_pct < 15.0
    else:
        ho_res = run_s1_backtest(bars[ho_s:ho_e], cfg=cfg)
        holdout_net = round(ho_res.stats.net_profit, 2)
        daily_rets = [t.net_pl / 10_000.0 for t in ho_res.trades] or [0.0]
        mc_res = block_bootstrap_mc(daily_rets, n_iter=2000)
        ph_thresh = calibrate_page_hinkley_threshold(r_mults)
        accepted = evaluate_strategy_acceptance(wfe, oos_net, holdout_net, mc_res.mc_95_max_dd_pct)

    return WFResult(
        symbol=symbol,
        windows=len(windows),
        wfe=wfe,
        oos_net_profit=round(oos_net, 2),
        holdout_net_profit=holdout_net,
        mc_result=mc_res,
        calibrated_ph_threshold=ph_thresh,
        accepted=accepted,
        peak_rss_mb=_peak_rss_mb(),
        holdout_locked=is_holdout_locked,
    )


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description="PIP Core 5.3 Walk-Forward & Monte Carlo")
    p.add_argument("--symbols", default="XAUUSD")
    p.add_argument("--csv", default="data/xauusd_15m_dukascopy.csv")
    p.add_argument("--windows", type=int, default=8)
    p.add_argument("--unlock-final-holdout", action="store_true", help="Explicitly unlock the 6-month final holdout")
    args = p.parse_args(argv)

    csv_path = Path(args.csv)
    if not csv_path.exists():
        raise FileNotFoundError(f"Missing CSV: {csv_path}")
    bars = load_ohlcv_csv(csv_path, tf="15m")

    for sym in [s.strip() for s in args.symbols.split(",") if s.strip()]:
        res = run_walk_forward(
            bars,
            symbol=sym,
            n_windows=args.windows,
            unlock_final_holdout=args.unlock_final_holdout,
        )
        print(
            json.dumps(
                {
                    "symbol": res.symbol,
                    "windows": res.windows,
                    "wfe": res.wfe,
                    "oos_net_profit": res.oos_net_profit,
                    "holdout_net_profit": res.holdout_net_profit,
                    "holdout_locked": res.holdout_locked,
                    "mc_95_max_dd_pct": res.mc_result.mc_95_max_dd_pct,
                    "calibrated_ph_threshold": res.calibrated_ph_threshold,
                    "accepted": res.accepted,
                    "peak_rss_mb": res.peak_rss_mb,
                }
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
