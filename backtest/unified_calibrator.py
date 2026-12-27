"""Purged Walk-Forward & Bootstrap Monte Carlo Calibrator for PIP_UNIFIED."""
from __future__ import annotations

import gc
import math
import random
import time
from pathlib import Path
from typing import Any

from backtest.parity_check import load_ohlcv_csv
from core.models import Bar
from core.quant_brain.feature_engine import QuantFeatureBar, extract_quant_features
from core.quant_brain.unified_strategy import UnifiedConfluenceStrategy
from storage import repositories as repo
from storage.db import Database

WEIGHT_PROFILES: dict[str, dict[str, float]] = {
    "BALANCED": {
        "SMC_STRUCTURE": 24.0,
        "LIQUIDITY_SWEEP": 22.0,
        "TREND_MOMENTUM": 22.0,
        "MEAN_REVERSION": 18.0,
        "SESSION_BREAKOUT": 14.0,
        "MACRO_BIAS": 15.0,
    },
    "SMC_HEAVY": {
        "SMC_STRUCTURE": 28.0,
        "LIQUIDITY_SWEEP": 26.0,
        "TREND_MOMENTUM": 20.0,
        "MEAN_REVERSION": 16.0,
        "SESSION_BREAKOUT": 12.0,
        "MACRO_BIAS": 15.0,
    },
    "TREND_HEAVY": {
        "SMC_STRUCTURE": 24.0,
        "LIQUIDITY_SWEEP": 26.0,
        "TREND_MOMENTUM": 26.0,
        "MEAN_REVERSION": 16.0,
        "SESSION_BREAKOUT": 12.0,
        "MACRO_BIAS": 15.0,
    },
}


def estimate_trade_cost_pts(
    base_cost_pts: float,
    session: str = "NEWYORK",
    atr14: float = 0.0,
) -> float:
    """Dynamic execution cost model penalizing off-session liquidity and high-volatility spikes."""
    base = max(0.0, float(base_cost_pts))
    sess_u = (session or "").strip().upper()
    if sess_u in ("OFF", "NONE", "UNKNOWN", ""):
        mult = 2.2
    elif sess_u == "ASIA":
        mult = 1.35
    else:
        mult = 1.0
    vol_slip = min(0.80, max(0.0, float(atr14) - 6.0) * 0.10) if atr14 > 0 else 0.0
    return round(base * mult + vol_slip, 4)


def _simulate_trade_r(
    bars: list[Bar],
    idx: int,
    direction: int,
    entry: float,
    sl: float,
    tp2: float,
    max_hold: int = 120,
    tp1: float | None = None,
    tp3: float | None = None,
    spread_cost_pts: float = 0.30,
    session: str = "NEWYORK",
    atr14: float = 0.0,
) -> float:
    sl_dist = abs(entry - sl)
    if sl_dist <= 0:
        return 0.0
    eff_tp1 = tp1 if (tp1 is not None and tp1 > 0) else (entry + direction * sl_dist * 1.2)
    eff_tp2 = tp2 if tp2 > 0 else (entry + direction * sl_dist * 2.0)
    eff_tp3 = tp3 if (tp3 is not None and tp3 > 0) else (entry + direction * sl_dist * 3.0)
    cur_sl = sl
    tp1_hit = False
    tp2_hit = False
    be_buf = 0.25 if entry > 100 else 0.0002
    eff_cost = estimate_trade_cost_pts(spread_cost_pts, session=session, atr14=atr14)
    cost_r = eff_cost / sl_dist if entry > 100 else 0.05
    end = min(len(bars), idx + 1 + max_hold)
    for j in range(idx + 1, end):
        b = bars[j]
        if direction == 1:
            if b.low <= cur_sl:
                return ((cur_sl - entry) / sl_dist) - cost_r
            if not tp1_hit and b.high >= eff_tp1:
                tp1_hit = True
                cur_sl = max(cur_sl, entry + be_buf)
            if tp1_hit and not tp2_hit and b.high >= eff_tp2:
                tp2_hit = True
                cur_sl = max(cur_sl, eff_tp1)
            if b.high >= eff_tp3:
                return ((eff_tp3 - entry) / sl_dist) - cost_r
        else:
            if b.high >= cur_sl:
                return ((entry - cur_sl) / sl_dist) - cost_r
            if not tp1_hit and b.low <= eff_tp1:
                tp1_hit = True
                cur_sl = min(cur_sl, entry - be_buf)
            if tp1_hit and not tp2_hit and b.low <= eff_tp2:
                tp2_hit = True
                cur_sl = min(cur_sl, eff_tp1)
            if b.low <= eff_tp3:
                return ((entry - eff_tp3) / sl_dist) - cost_r
    last_close = bars[end - 1].close
    rem = ((last_close - entry) * direction) / sl_dist
    return max(-1.2, min(3.0, rem - cost_r))


def _score_r(r_list: list[float]) -> tuple[float, float, float]:
    if not r_list:
        return 0.0, 0.0, 0.0
    wins = [r for r in r_list if r > 0]
    losses = [abs(r) for r in r_list if r < 0]
    gw = sum(wins)
    gl = sum(losses)
    pf = (gw / gl) if gl > 1e-9 else (3.0 if gw > 0 else 0.0)
    wr = (len(wins) / len(r_list)) * 100.0
    return round(pf, 3), round(wr, 2), round(sum(r_list), 2)


def _bootstrap_mc95_dd(r_list: list[float], iters: int = 300, risk_pct: float = 0.005) -> float:
    if len(r_list) < 5:
        return 0.0
    rng = random.Random(42)
    dds: list[float] = []
    n = len(r_list)
    for _ in range(iters):
        eq = 100.0
        peak = 100.0
        max_dd = 0.0
        for _k in range(n):
            r = r_list[rng.randrange(n)]
            eq *= 1.0 + risk_pct * r
            if eq > peak:
                peak = eq
            dd = ((peak - eq) / peak) * 100.0 if peak > 0 else 0.0
            if dd > max_dd:
                max_dd = dd
        dds.append(max_dd)
    dds.sort()
    idx95 = min(len(dds) - 1, int(math.floor(0.95 * len(dds))))
    return round(dds[idx95], 2)


def calibrate_unified_strategy(
    bars: list[Bar],
    db: Database | None = None,
    max_bars: int = 30_000,
) -> dict[str, Any]:
    """Run 3-split Purged Walk-Forward & Bootstrap Monte Carlo calibration for PIP_UNIFIED."""
    if len(bars) > max_bars:
        bars = bars[-max_bars:]
    feats: list[QuantFeatureBar] = extract_quant_features(bars)
    if len(feats) < 500:
        return {
            "status": "INSUFFICIENT_DATA",
            "bars": len(bars),
            "best_profile": "BALANCED",
            "best_threshold": 70.0,
            "best_weights": WEIGHT_PROFILES["BALANCED"],
            "wfe": 0.0,
            "profit_factor": 0.0,
            "win_rate_pct": 0.0,
            "oos_trades": 0,
            "mc95_dd_pct": 0.0,
            "updated_at_utc": int(time.time()),
        }

    # Expanding purged walk-forward windows with purge + embargo gaps (4 windows on long history)
    n_f = len(feats)
    purge = 24
    embargo = 12
    if n_f >= 1000:
        seg = n_f // 6
        splits: list[tuple[int, int, int, int]] = []
        for w in range(4):
            tr_s = 0
            tr_e = (2 + w) * seg
            te_s = tr_e + purge + embargo
            te_e = n_f if w == 3 else (3 + w) * seg
            if te_e - te_s >= 40:
                splits.append((tr_s, tr_e, te_s, te_e))
    else:
        fold_size = n_f // 4
        splits = [
            (0, 2 * fold_size, 2 * fold_size + purge, 3 * fold_size),
            (fold_size // 2, 3 * fold_size, 3 * fold_size + purge, n_f),
        ]

    best_score = -1e9
    best_cfg: tuple[str, float] = ("BALANCED", 70.0)
    best_oos_r: list[float] = []
    best_is_r: list[float] = []
    best_windows: list[dict[str, Any]] = []

    for prof_name, weights in WEIGHT_PROFILES.items():
        for thresh in (65.0, 70.0, 75.0):
            strat = UnifiedConfluenceStrategy(module_weights=weights, min_confluence_score=thresh)
            all_is: list[float] = []
            all_oos: list[float] = []
            win_stats: list[dict[str, Any]] = []

            for w_idx, (tr_s, tr_e, te_s, te_e) in enumerate(splits, start=1):
                w_is: list[float] = []
                w_oos: list[float] = []
                last_idx = -10
                for k in range(max(1, tr_s), min(tr_e, n_f - 10)):
                    if k - last_idx < 4:
                        continue
                    ev = strat.evaluate(feats[k], feats[k - 1], timeframe="15m", symbol="XAUUSD")
                    if ev.direction != 0:
                        last_idx = k
                        r_val = _simulate_trade_r(
                            bars,
                            feats[k].idx,
                            ev.direction,
                            ev.entry_price,
                            ev.sl_price,
                            ev.tp2_price,
                            tp1=ev.tp1_price,
                            tp3=ev.tp3_price,
                            session=ev.session,
                            atr14=feats[k].atr14,
                        )
                        w_is.append(r_val)
                        all_is.append(r_val)

                last_idx = -10
                for k in range(max(1, te_s), min(te_e, n_f - 10)):
                    if k - last_idx < 4:
                        continue
                    ev = strat.evaluate(feats[k], feats[k - 1], timeframe="15m", symbol="XAUUSD")
                    if ev.direction != 0:
                        last_idx = k
                        r_val = _simulate_trade_r(
                            bars,
                            feats[k].idx,
                            ev.direction,
                            ev.entry_price,
                            ev.sl_price,
                            ev.tp2_price,
                            tp1=ev.tp1_price,
                            tp3=ev.tp3_price,
                            session=ev.session,
                            atr14=feats[k].atr14,
                        )
                        w_oos.append(r_val)
                        all_oos.append(r_val)

                w_pf, w_wr, w_net = _score_r(w_oos)
                win_stats.append({
                    "window": w_idx,
                    "is_trades": len(w_is),
                    "oos_trades": len(w_oos),
                    "oos_pf": w_pf,
                    "oos_wr": w_wr,
                    "oos_net_r": w_net,
                })

            oos_pf, _oos_wr, oos_net_r = _score_r(all_oos)
            obj = oos_net_r + (oos_pf - 1.0) * 10.0 if len(all_oos) >= 10 else -999.0
            if obj > best_score:
                best_score = obj
                best_cfg = (prof_name, thresh)
                best_oos_r = all_oos
                best_is_r = all_is
                best_windows = win_stats

    is_pf, _is_wr, is_net_r = _score_r(best_is_r)
    oos_pf, oos_wr, oos_net_r = _score_r(best_oos_r)
    is_avg = is_net_r / max(1, len(best_is_r))
    oos_avg = oos_net_r / max(1, len(best_oos_r))
    wfe = round(max(0.0, min(2.0, oos_avg / is_avg)), 3) if is_avg > 1e-6 else (1.0 if oos_pf >= 1.1 else 0.0)
    mc95 = _bootstrap_mc95_dd(best_oos_r)
    pos_wins = sum(1 for ws in best_windows if ws["oos_trades"] > 0 and ws["oos_net_r"] > 0)

    report: dict[str, Any] = {
        "status": "COMPLETED",
        "bars_evaluated": len(bars),
        "best_profile": best_cfg[0],
        "best_threshold": best_cfg[1],
        "best_weights": WEIGHT_PROFILES[best_cfg[0]],
        "wfe": wfe,
        "profit_factor": oos_pf,
        "win_rate_pct": oos_wr,
        "oos_trades": len(best_oos_r),
        "oos_net_r": oos_net_r,
        "is_pf": is_pf,
        "mc95_dd_pct": mc95,
        "wf_window_count": len(best_windows),
        "positive_windows": pos_wins,
        "dynamic_cost_model": True,
        "wf_windows": best_windows,
        "updated_at_utc": int(time.time()),
    }
    if db is not None:
        repo.set_state(db, "unified_calibration_report", report)
        repo.set_state(
            db,
            "unified_calibrated_params",
            {"profile": best_cfg[0], "min_confluence_score": best_cfg[1], "module_weights": WEIGHT_PROFILES[best_cfg[0]]},
        )
    gc.collect()
    return report


def run_unified_calibration_from_csv(
    db: Database,
    csv_path: str | Path = "data/xauusd_15m_real_2y.csv",
    fallback_csv: str | Path = "data/xauusd_15m_real.csv",
) -> dict[str, Any]:
    src = Path(csv_path) if Path(csv_path).exists() else (Path(fallback_csv) if Path(fallback_csv).exists() else Path("data/xauusd_15m_dukascopy.csv"))
    if not src.exists():
        return {"status": "NO_DATA", "error": f"Missing {csv_path}"}
    bars = load_ohlcv_csv(src, tf="15m")
    return calibrate_unified_strategy(bars, db=db)
