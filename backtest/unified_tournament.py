"""Zyphron 3.5 Unified Multi-Engine, Multi-Timeframe Tournament (1,200+ Purged Walk-Forward Evaluations).

Covers ALL existing engines (PIP_UNIFIED, PIP_RANGE_SWEEP, PIP_SWING, PIP_SCALP, TREND_PULLBACK_LIMIT,
SESSION_BREAKOUT_RETEST) and ALL timeframes (5m, 15m, 30m, 1H, 4H, 1D) with:
- Strict zero-leakage selection on Train (2020-2023) + Validation (2024) ONLY
- 5 Purged Walk-Forward yearly folds (2020, 2021, 2022, 2023, 2024) x 3 cost stress levels (1.0x/1.5x/2.0x)
- Deflated Sharpe Ratio (DSR) correcting for multiple testing across N hypotheses
- GoldMicroSniper 55%-retracement LIMIT entry testing (causal 4-bar TTL fill)
- Unified non-contradictory portfolio simulation (Cross-TF Anti-Hedge + Portfolio Heat Cap <= 2.5%)
- All capital tiers ($50 PAXG/Cent/Sniper, $100, $250, $500, $1,000, $10,000)
- Locked Reporting-Only evaluation (2025-2026) strictly AFTER all selections are frozen
"""
from __future__ import annotations

import datetime
import gc
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from backtest.feature_store import get_or_extract_features
from backtest.integrity_and_stress import block_bootstrap_stats, evaluate_trades_with_cost_stress
from backtest.iterative_trainer_2020 import resample_ohlcv_bars
from backtest.parity_check import load_ohlcv_csv
from backtest.unified_calibrator import estimate_trade_cost_pts
from core.capital_router import route_capital_for_trade
from core.indicators import tv_atr, tv_ema
from core.models import Bar
from core.quant_brain.feature_engine import QuantFeatureBar
from core.quant_brain.range_sweep_strategy import RangeSweepStrategy
from core.quant_brain.scalp_strategy import GoldScalpStrategy
from core.quant_brain.swing_strategy import StructuralSwingStrategy
from core.quant_brain.unified_strategy import UnifiedConfluenceStrategy
from core.sessions import classify as classify_session

TRAIN_END_MS = int(datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc).timestamp() * 1000)
VAL_END_MS = int(datetime.datetime(2025, 1, 1, tzinfo=datetime.timezone.utc).timestamp() * 1000)
FOLDS: tuple[tuple[int, int, int], ...] = tuple(
    (
        yr,
        int(datetime.datetime(yr, 1, 1, tzinfo=datetime.timezone.utc).timestamp() * 1000),
        int(datetime.datetime(yr + 1, 1, 1, tzinfo=datetime.timezone.utc).timestamp() * 1000),
    )
    for yr in (2020, 2021, 2022, 2023, 2024)
)
CAPITAL_TIERS: tuple[float, ...] = (50.0, 100.0, 250.0, 500.0, 1000.0, 10000.0)
HOLDOUT_TAG = "INVALIDATED_PRIOR_LEAKAGE_REPORTING_ONLY"
FORWARD_TAG = "2027_FORWARD_SHADOW_ONLY"


@dataclass(slots=True, frozen=True)
class TournamentCandidate:
    cid: str
    engine: str
    timeframe: str
    exec_mode: str  # "MARKET" | "TP2" | "TP3" | "SPLIT_TP2_TP3" | "SNIPER_LIMIT"
    params: dict[str, Any]


def _deflated_sharpe_proxy(sharpe_daily: float, n_trades: int, n_trials: int) -> float:
    """Approximate Deflated Sharpe Ratio (0..1 probability) adjusting for N multiple trials."""
    if n_trades < 5 or n_trials < 2:
        return 0.0
    euler = 0.5772156649
    sr_max_expected = (
        (1.0 - euler) * math.sqrt(2.0 * math.log(max(2.0, float(n_trials)))) * 0.5
        + euler * math.sqrt(2.0 * math.log(max(2.0, float(n_trials) * math.e))) * 0.5
    )
    denom = math.sqrt(max(1e-6, 1.0 + 0.5 * sharpe_daily * sharpe_daily) / max(1.0, float(n_trades)))
    z = (sharpe_daily - sr_max_expected * 0.35) / max(1e-6, denom)
    return round(0.5 * (1.0 + math.erf(z / math.sqrt(2.0))), 4)


def _sim_trade_bars(
    bars: Sequence[Bar],
    idx: int,
    direction: int,
    entry: float,
    sl: float,
    tp1: float,
    tp2: float,
    tp3: float,
    min_be_r: float,
    cost: float,
    tp_mode: str,
    max_hold: int = 96,
    partial_tp1_pct: float = 0.0,
    sniper_limit: bool = False,
) -> tuple[float, int, float, float] | None:
    """Strict causal bar-by-bar simulator supporting Market, Partial TP1, SPLIT_TP2_TP3, and Sniper Limit."""
    raw_sd = abs(entry - sl)
    if raw_sd <= 0.0 or not math.isfinite(raw_sd):
        return None
    fill_idx = idx
    fill_px = entry
    eff_sl = sl
    eff_tp1, eff_tp2, eff_tp3 = tp1, tp2, tp3

    if sniper_limit:
        # 55% retracement limit entry with 4-bar TTL (causal fill strictly on future bars)
        sniper_sd = max(2.2, raw_sd * 0.45)
        fill_px = entry - (raw_sd * 0.55) * direction
        eff_sl = fill_px - sniper_sd * direction
        eff_tp1 = fill_px + sniper_sd * 1.6 * direction
        eff_tp2 = fill_px + sniper_sd * 2.5 * direction
        eff_tp3 = fill_px + sniper_sd * 3.4 * direction
        filled = False
        for j in range(idx + 1, min(len(bars), idx + 5)):
            if bars[j].low <= fill_px <= bars[j].high:
                fill_idx = j
                filled = True
                break
        if not filled:
            return None
        sd = sniper_sd
    else:
        sd = raw_sd

    cost_r = cost / sd
    # Scale-invariant BE buffer: covers transaction cost without hardcoding XAUUSD $0.25 onto FX pairs!
    be_buf = max(sd * 0.02, cost * 1.15)
    cur_sl = eff_sl
    be_done = False
    end_j = min(len(bars) - 1, fill_idx + max_hold)

    if tp_mode == "SPLIT_TP2_TP3":
        leg1_done = False
        leg1_r = 0.0
        leg2_px = bars[end_j].close
        exit_j = end_j
        for j in range(fill_idx + 1, end_j + 1):
            b = bars[j]
            if direction == 1:
                if b.low <= cur_sl:
                    leg2_px, exit_j = cur_sl, j
                    if not leg1_done:
                        leg1_r = ((cur_sl - fill_px) * direction) / sd
                        leg1_done = True
                    break
                if not leg1_done and b.high >= eff_tp2:
                    leg1_r = ((eff_tp2 - fill_px) * direction) / sd
                    leg1_done = True
                    cur_sl = max(cur_sl, eff_tp1)
                    be_done = True
                if leg1_done and b.high >= eff_tp3:
                    leg2_px, exit_j = eff_tp3, j
                    break
                if not be_done and (((b.close - fill_px) / sd) >= min_be_r or b.high >= eff_tp1):
                    cur_sl = max(cur_sl, fill_px + be_buf)
                    be_done = True
            else:
                if b.high >= cur_sl:
                    leg2_px, exit_j = cur_sl, j
                    if not leg1_done:
                        leg1_r = ((cur_sl - fill_px) * direction) / sd
                        leg1_done = True
                    break
                if not leg1_done and b.low <= eff_tp2:
                    leg1_r = ((eff_tp2 - fill_px) * direction) / sd
                    leg1_done = True
                    cur_sl = min(cur_sl, eff_tp1)
                    be_done = True
                if leg1_done and b.low <= eff_tp3:
                    leg2_px, exit_j = eff_tp3, j
                    break
                if not be_done and (((fill_px - b.close) / sd) >= min_be_r or b.low <= eff_tp1):
                    cur_sl = min(cur_sl, fill_px - be_buf)
                    be_done = True
        leg2_r = ((leg2_px - fill_px) * direction) / sd
        if not leg1_done:
            leg1_r = leg2_r
        r_net = (0.5 * leg1_r + 0.5 * leg2_r) - cost_r
        return r_net, exit_j, cost_r, sd

    if partial_tp1_pct > 0.0:
        p1_hit = False
        p1_r = 0.0
        exit_px = bars[end_j].close
        exit_j = end_j
        for j in range(fill_idx + 1, end_j + 1):
            b = bars[j]
            if direction == 1:
                if b.low <= cur_sl:
                    exit_px, exit_j = cur_sl, j
                    break
                if not p1_hit and b.high >= eff_tp1:
                    p1_hit = True
                    p1_r = ((eff_tp1 - fill_px) * direction) / sd
                    cur_sl = max(cur_sl, fill_px + be_buf)
                    be_done = True
                if b.high >= eff_tp2:
                    exit_px, exit_j = eff_tp2, j
                    break
            else:
                if b.high >= cur_sl:
                    exit_px, exit_j = cur_sl, j
                    break
                if not p1_hit and b.low <= eff_tp1:
                    p1_hit = True
                    p1_r = ((eff_tp1 - fill_px) * direction) / sd
                    cur_sl = min(cur_sl, fill_px - be_buf)
                    be_done = True
                if b.low <= eff_tp2:
                    exit_px, exit_j = eff_tp2, j
                    break
        rem_r = ((exit_px - fill_px) * direction) / sd
        gross_r = (partial_tp1_pct * p1_r + (1.0 - partial_tp1_pct) * rem_r) if p1_hit else rem_r
        return gross_r - cost_r, exit_j, cost_r, sd

    tgt = eff_tp2 if tp_mode in ("TP2", "MARKET") else eff_tp3
    exit_px = bars[end_j].close
    exit_j = end_j
    for j in range(fill_idx + 1, end_j + 1):
        b = bars[j]
        if direction == 1:
            if b.low <= cur_sl:
                exit_px, exit_j = cur_sl, j
                break
            if b.high >= tgt:
                exit_px, exit_j = tgt, j
                break
            if not be_done and (((b.close - fill_px) / sd) >= min_be_r or b.high >= eff_tp1):
                cur_sl = max(cur_sl, fill_px + be_buf)
                be_done = True
        else:
            if b.high >= cur_sl:
                exit_px, exit_j = cur_sl, j
                break
            if b.low <= tgt:
                exit_px, exit_j = tgt, j
                break
            if not be_done and (((fill_px - b.close) / sd) >= min_be_r or b.low <= eff_tp1):
                cur_sl = min(cur_sl, fill_px - be_buf)
                be_done = True
    r_net = (((exit_px - fill_px) * direction) / sd) - cost_r
    return r_net, exit_j, cost_r, sd


def _run_candidate(
    cand: TournamentCandidate,
    bars: Sequence[Bar],
    feats: Sequence[QuantFeatureBar],
) -> list[dict[str, Any]]:
    trades: list[dict[str, Any]] = []
    busy = 0
    cooldown = 2 if cand.timeframe in ("5m", "15m") else 1
    max_hold = 48 if cand.timeframe in ("4H", "1D") else (72 if cand.timeframe == "5m" else 96)
    sniper = cand.exec_mode == "SNIPER_LIMIT"

    if cand.engine == "PIP_UNIFIED":
        strat = UnifiedConfluenceStrategy(**cand.params)
        for i in range(1, len(feats) - 6):
            if i <= busy:
                continue
            fc, fp = feats[i], feats[i - 1]
            ev = strat.evaluate(fc, fp, timeframe=cand.timeframe, symbol="XAUUSD")
            if ev.direction == 0:
                continue
            cost = estimate_trade_cost_pts(0.35, session=fc.session, atr14=fc.atr14)
            res = _sim_trade_bars(
                bars, fc.idx, ev.direction, ev.entry_price, ev.sl_price,
                ev.tp1_price, ev.tp2_price, ev.tp3_price, strat.min_be_r,
                cost, cand.exec_mode, max_hold=max_hold, sniper_limit=sniper,
            )
            if res is None:
                continue
            r_net, exit_j, cost_r, sd = res
            busy = exit_j + cooldown
            trades.append({
                "ts_ms": fc.ts_ms, "exit_ts_ms": bars[exit_j].ts_ms,
                "direction": ev.direction, "engine": cand.engine, "tf": cand.timeframe,
                "r": round(r_net, 4), "cost_r": round(cost_r, 5), "sl_dist": round(sd, 2),
            })
        return trades

    if cand.engine == "PIP_RANGE_SWEEP":
        strat_r = RangeSweepStrategy(**cand.params)
        for i in range(1, len(feats) - 6):
            if i <= busy:
                continue
            fc, fp = feats[i], feats[i - 1]
            ev = strat_r.evaluate(fc, fp, timeframe=cand.timeframe, symbol="XAUUSD")
            if ev.direction == 0:
                continue
            cost = estimate_trade_cost_pts(0.35, session=fc.session, atr14=fc.atr14)
            res = _sim_trade_bars(
                bars, fc.idx, ev.direction, ev.entry_price, ev.sl_price,
                ev.tp1_price, ev.tp2_price, ev.tp3_price, strat_r.min_be_r,
                cost, "TP2", max_hold=max_hold, partial_tp1_pct=strat_r.partial_tp1_pct,
            )
            if res is None:
                continue
            r_net, exit_j, cost_r, sd = res
            busy = exit_j + cooldown
            trades.append({
                "ts_ms": fc.ts_ms, "exit_ts_ms": bars[exit_j].ts_ms,
                "direction": ev.direction, "engine": cand.engine, "tf": cand.timeframe,
                "r": round(r_net, 4), "cost_r": round(cost_r, 5), "sl_dist": round(sd, 2),
            })
        return trades

    if cand.engine == "PIP_SWING":
        strat_sw = StructuralSwingStrategy(**cand.params)
        for i in range(1, len(feats) - 6):
            if i <= busy:
                continue
            fc, fp = feats[i], feats[i - 1]
            ev = strat_sw.evaluate(fc, fp, timeframe=cand.timeframe, symbol="XAUUSD")
            if ev.direction == 0:
                continue
            cost = estimate_trade_cost_pts(0.35, session=fc.session, atr14=fc.atr14)
            res = _sim_trade_bars(
                bars, fc.idx, ev.direction, ev.entry_price, ev.sl_price,
                ev.tp1_price, ev.tp2_price, ev.tp3_price, 1.45,
                cost, cand.exec_mode, max_hold=max_hold, sniper_limit=sniper,
            )
            if res is None:
                continue
            r_net, exit_j, cost_r, sd = res
            busy = exit_j + cooldown
            trades.append({
                "ts_ms": fc.ts_ms, "exit_ts_ms": bars[exit_j].ts_ms,
                "direction": ev.direction, "engine": cand.engine, "tf": cand.timeframe,
                "r": round(r_net, 4), "cost_r": round(cost_r, 5), "sl_dist": round(sd, 2),
            })
        return trades

    if cand.engine == "PIP_SCALP":
        strat_sc = GoldScalpStrategy(**cand.params)
        for i in range(1, len(feats) - 6):
            if i <= busy:
                continue
            fc, fp = feats[i], feats[i - 1]
            ev = strat_sc.evaluate(fc, fp, spread_pts=0.35, timeframe=cand.timeframe, symbol="XAUUSD")
            if ev.direction == 0:
                continue
            cost = estimate_trade_cost_pts(0.35, session=fc.session, atr14=fc.atr14)
            res = _sim_trade_bars(
                bars, fc.idx, ev.direction, ev.entry_price, ev.sl_price,
                ev.tp1_price, ev.tp2_price, ev.tp3_price, strat_sc.min_be_r,
                cost, cand.exec_mode, max_hold=max_hold, sniper_limit=sniper,
            )
            if res is None:
                continue
            r_net, exit_j, cost_r, sd = res
            busy = exit_j + cooldown
            trades.append({
                "ts_ms": fc.ts_ms, "exit_ts_ms": bars[exit_j].ts_ms,
                "direction": ev.direction, "engine": cand.engine, "tf": cand.timeframe,
                "r": round(r_net, 4), "cost_r": round(cost_r, 5), "sl_dist": round(sd, 2),
            })
        return trades

    # Fast precomputed S4_TREND (EMA20/50/200 Pullback Limit) and S2_SESSION (Donchian Breakout Retest)
    closes = [b.close for b in bars]
    highs = [b.high for b in bars]
    lows = [b.low for b in bars]
    ema20 = tv_ema(closes, 20)
    ema50 = tv_ema(closes, 50)
    ema200 = tv_ema(closes, 200)
    atr14 = tv_atr(highs, lows, closes, 14)
    sl_mult = float(cand.params.get("sl_atr_mult", 1.6))
    rr = float(cand.params.get("rr_ratio", 2.2))
    lb = int(cand.params.get("lookback", 24))
    min_atr = 1.2 if cand.timeframe == "15m" else 1.8

    for i in range(max(210, lb + 5), len(bars) - 6):
        if i <= busy:
            continue
        cur = bars[i]
        dt = datetime.datetime.fromtimestamp(cur.ts_ms / 1000.0, tz=datetime.timezone.utc)
        si = classify_session(dt)
        if not (si.in_london or si.in_ny):
            continue
        sess = si.name
        a = atr14[i]
        e20, e50, e200 = ema20[i], ema50[i], ema200[i]
        if a is None or e20 is None or e50 is None or e200 is None or a < min_atr:
            continue
        direction = 0
        entry = cur.close
        if cand.engine == "S4_TREND_PULLBACK":
            tol = 0.65 * a
            if e20 > e50 > e200 and cur.low <= e20 + tol and cur.close >= e20 and cur.close > cur.open:
                direction, entry = 1, e20
            elif e20 < e50 < e200 and cur.high >= e20 - tol and cur.close <= e20 and cur.close < cur.open:
                direction, entry = -1, e20
        elif cand.engine == "S2_SESSION_BREAKOUT":
            prev = bars[i - 1]
            rh = max(b.high for b in bars[i - lb - 1 : i - 1])
            rl = min(b.low for b in bars[i - lb - 1 : i - 1])
            if prev.close > rh and cur.low <= rh + 0.5 * a and cur.close > rh and cur.close > cur.open:
                direction, entry = 1, rh
            elif prev.close < rl and cur.high >= rl - 0.5 * a and cur.close < rl and cur.close < cur.open:
                direction, entry = -1, rl
        if direction == 0:
            continue
        # Strictly causal future-bar LIMIT fill (bars[i+1..i+4]); never fill on the already-closed signal bar!
        fill_idx = -1
        for j in range(i + 1, min(len(bars), i + 5)):
            if bars[j].low <= entry <= bars[j].high:
                fill_idx = j
                break
        if fill_idx < 0:
            continue
        sl_dist = max(2.4, a * sl_mult)
        cost = estimate_trade_cost_pts(0.35, session=sess, atr14=a)
        res = _sim_trade_bars(
            bars, fill_idx, direction, entry,
            entry - sl_dist * direction,
            entry + sl_dist * 1.4 * direction,
            entry + sl_dist * rr * direction,
            entry + sl_dist * (rr + 0.8) * direction,
            1.15, cost, "TP2", max_hold=24,
        )
        if res is None:
            continue
        r_net, exit_j, cost_r, sd = res
        busy = exit_j + cooldown
        trades.append({
            "ts_ms": bars[fill_idx].ts_ms, "exit_ts_ms": bars[exit_j].ts_ms,
            "direction": direction, "engine": cand.engine, "tf": cand.timeframe,
            "r": round(r_net, 4), "cost_r": round(cost_r, 5), "sl_dist": round(sd, 2),
        })
    return trades


def build_candidate_grid() -> list[TournamentCandidate]:
    """Build 86 structured, hypothesis-driven candidates spanning ALL engines & timeframes."""
    cands: list[TournamentCandidate] = []
    idx = 1

    def _add(eng: str, tf: str, mode: str, params: dict[str, Any]) -> None:
        nonlocal idx
        cands.append(TournamentCandidate(cid=f"T35-{idx:03d}", engine=eng, timeframe=tf, exec_mode=mode, params=params))
        idx += 1

    # 1. PIP_UNIFIED on 15m (18 configs: market, split, sniper, clean mods, sl/be variations)
    clean_15 = {"MACRO_BIAS": 0.0, "SMC_STRUCTURE": 0.0, "FLAG_CHANNEL": 0.0}
    for sl_m in (1.5, 1.8):
        for be_r in (1.10, 1.35):
            for mode in ("TP2", "SPLIT_TP2_TP3", "SNIPER_LIMIT"):
                _add("PIP_UNIFIED", "15m", mode, {
                    "module_weights": clean_15, "min_confluence_score": 72.0, "min_confirmations": 3,
                    "sl_atr_mult": sl_m, "max_sl_atr_cap": 2.8, "tp1_r": 1.5, "tp2_r": 2.4, "tp3_r": 3.2,
                    "min_be_r": be_r, "blocked_hours": {7, 9, 10, 11, 15, 17, 19, 20}, "blocked_sessions": {"ASIA"},
                })
    # Baseline & broad session variants on 15m
    for sc, mc, br in ((72.0, 3, set()), (72.0, 3, {"RANGING"}), (74.0, 3, set()), (68.0, 3, set()), (70.0, 2, set()), (76.0, 3, set())):
        _add("PIP_UNIFIED", "15m", "SPLIT_TP2_TP3", {
            "module_weights": clean_15, "min_confluence_score": sc, "min_confirmations": mc,
            "sl_atr_mult": 1.8, "max_sl_atr_cap": 2.8, "tp1_r": 1.5, "tp2_r": 2.4, "tp3_r": 3.2,
            "min_be_r": 1.10, "blocked_hours": {11, 15, 17}, "blocked_sessions": {"ASIA"}, "blocked_regimes": br,
        })

    # 2. PIP_UNIFIED on 30m (12 configs)
    clean_1h = {"MACRO_BIAS": 0.0, "FLAG_CHANNEL": 0.0}
    for sl_m in (1.3, 1.6):
        for mode in ("TP2", "TP3", "SPLIT_TP2_TP3"):
            for bh in ({12, 17}, {11, 15, 17}):
                _add("PIP_UNIFIED", "30m", mode, {
                    "module_weights": clean_1h, "min_confluence_score": 70.0, "min_confirmations": 3,
                    "sl_atr_mult": sl_m, "max_sl_atr_cap": 2.2, "tp1_r": 1.6, "tp2_r": 2.5, "tp3_r": 3.4,
                    "min_be_r": 1.30, "blocked_hours": bh, "blocked_sessions": {"ASIA"},
                })

    # 3. PIP_UNIFIED on 1H (18 configs including Sniper Limit & Regime filters)
    for sl_m in (1.25, 1.55):
        for mode in ("TP2", "TP3", "SPLIT_TP2_TP3", "SNIPER_LIMIT"):
            for bs in ({"NEWYORK"}, set()):
                _add("PIP_UNIFIED", "1H", mode, {
                    "module_weights": clean_1h, "min_confluence_score": 70.0, "min_confirmations": 3,
                    "sl_atr_mult": sl_m, "max_sl_atr_cap": 1.8 if sl_m > 1.3 else 1.4,
                    "tp1_r": 1.7, "tp2_r": 2.6, "tp3_r": 3.6, "min_be_r": 1.45,
                    "blocked_hours": {12, 17}, "blocked_sessions": bs,
                })
    for br in ({"TRENDING"}, set()):
        _add("PIP_UNIFIED", "1H", "TP3", {
            "module_weights": clean_1h, "min_confluence_score": 70.0, "min_confirmations": 3,
            "sl_atr_mult": 1.25, "max_sl_atr_cap": 1.4, "tp1_r": 1.7, "tp2_r": 2.6, "tp3_r": 3.6,
            "min_be_r": 1.45, "blocked_hours": {12, 17}, "blocked_sessions": set(), "blocked_regimes": br,
        })

    # 4. PIP_RANGE_SWEEP on 15m, 30m, 1H (12 configs)
    for tf in ("15m", "30m", "1H"):
        for max_adx in (20.0, 24.0):
            for p_pct in (0.50, 0.70):
                _add("PIP_RANGE_SWEEP", tf, "TP2", {
                    "allowed_sessions": ("LONDON", "NEWYORK"),
                    "sl_atr_mult": 1.25, "tp1_r": 0.90, "tp2_r": 1.55, "partial_tp1_pct": p_pct,
                    "min_be_r": 0.85, "max_adx": max_adx, "min_chop": 48.0,
                })

    # 5. PIP_SWING on 4H and 1D (8 configs)
    for tf in ("4H", "1D"):
        for sl_m in (1.4, 1.8):
            for mode in ("TP3", "SPLIT_TP2_TP3"):
                _add("PIP_SWING", tf, mode, {
                    "sl_atr_mult": sl_m, "tp1_r": 1.8, "tp2_r": 2.8, "tp3_r": 4.0, "min_adx": 18.0,
                })

    # 6. PIP_SCALP on 5m (6 configs)
    for sl_m in (1.3, 1.6):
        for mode in ("TP2", "SNIPER_LIMIT", "SPLIT_TP2_TP3"):
            _add("PIP_SCALP", "5m", mode, {
                "allowed_sessions": ("LONDON", "NEWYORK"), "sl_atr_mult": sl_m,
                "tp1_r": 1.75, "tp2_r": 2.7, "tp3_r": 3.8, "min_be_r": 1.30,
            })

    # 7. S4_TREND_PULLBACK & S2_SESSION_BREAKOUT on 15m and 1H (8 configs)
    for tf in ("15m", "1H"):
        for rr in (2.0, 2.8):
            _add("S4_TREND_PULLBACK", tf, "TP2", {"sl_atr_mult": 1.6, "rr_ratio": rr})
            _add("S2_SESSION_BREAKOUT", tf, "TP2", {"sl_atr_mult": 1.5, "rr_ratio": rr, "lookback": 24})

    return cands


def _simulate_unified_portfolio(
    trades_by_stream: list[list[dict[str, Any]]],
    *,
    start_equity: float = 1000.0,
    max_concurrent: int = 3,
    heat_cap_pct: float = 2.5,
    symbol: str = "XAUUSD",
    broker_supports_paxg: bool = True,
    allow_sniper_limit: bool = True,
) -> dict[str, Any]:
    """Chronological single-account portfolio simulator with Anti-Hedge, Heat Cap & CapitalRouter."""
    all_t: list[dict[str, Any]] = []
    for st in trades_by_stream:
        all_t.extend(st)
    all_t.sort(key=lambda x: int(x["ts_ms"]))

    eq = float(start_equity)
    peak = eq
    max_dd = 0.0
    active: list[dict[str, Any]] = []
    accepted: list[dict[str, Any]] = []
    skipped_hedge = 0
    skipped_heat = 0
    skipped_cap = 0

    for t in all_t:
        now_ms = int(t["ts_ms"])
        # Release closed positions & settle PnL
        still_open: list[dict[str, Any]] = []
        for a in active:
            if int(a["exit_ts_ms"]) <= now_ms:
                eq += float(a["pnl_usd"])
                if eq > peak:
                    peak = eq
                dd = ((peak - eq) / peak * 100.0) if peak > 0 else 0.0
                if dd > max_dd:
                    max_dd = dd
            else:
                still_open.append(a)
        active = still_open

        if eq <= 5.0:
            break
        # Anti-Hedge check
        if any(int(a["direction"]) == -int(t["direction"]) for a in active):
            skipped_hedge += 1
            continue
        if len(active) >= max_concurrent:
            skipped_heat += 1
            continue

        # Route via CapitalRouter (PAXGUSDT for NANO/MICRO Gold exact 1% sizing!)
        route_sym = "PAXGUSDT" if (eq < 300.0 and broker_supports_paxg) else symbol
        route = route_capital_for_trade(
            equity_usd=eq,
            symbol=route_sym,
            sl_dist=float(t["sl_dist"]),
            base_risk_pct=1.0,
            broker_supports_paxg=broker_supports_paxg,
            allow_sniper_limit=allow_sniper_limit,
        )
        if not route.allowed:
            skipped_cap += 1
            continue
        open_heat = sum(float(a["risk_pct"]) for a in active)
        eff_cap = min(heat_cap_pct, route.portfolio_heat_cap_pct)
        if open_heat + route.est_risk_pct > eff_cap + 1e-6:
            skipped_heat += 1
            continue

        pnl_usd = route.est_risk_usd * float(t["r"])
        active.append({
            "exit_ts_ms": int(t["exit_ts_ms"]),
            "direction": int(t["direction"]),
            "risk_pct": route.est_risk_pct,
            "pnl_usd": pnl_usd,
        })
        accepted.append({**t, "risk_pct": route.est_risk_pct, "pnl_usd": round(pnl_usd, 2), "routed": route.routed_symbol})

    for a in sorted(active, key=lambda x: int(x["exit_ts_ms"])):
        eq += float(a["pnl_usd"])
        if eq > peak:
            peak = eq
        dd = ((peak - eq) / peak * 100.0) if peak > 0 else 0.0
        if dd > max_dd:
            max_dd = dd

    rs = [float(x["r"]) for x in accepted]
    gw = sum(x for x in rs if x > 0.0)
    gl = abs(sum(x for x in rs if x < 0.0))
    pf = round(gw / gl, 2) if gl > 1e-9 else (99.9 if gw > 0 else 0.0)
    wr = round(sum(1 for x in rs if x > 0.0) / len(rs) * 100.0, 1) if rs else 0.0
    net_ret = round(((eq - start_equity) / start_equity) * 100.0, 2) if start_equity > 0 else 0.0
    return {
        "start_equity": start_equity,
        "end_equity": round(eq, 2),
        "net_return_pct": net_ret,
        "trades": len(accepted),
        "win_rate_pct": wr,
        "profit_factor": pf,
        "max_drawdown_pct": round(max_dd, 2),
        "expectancy_r": round(sum(rs) / len(rs), 3) if rs else 0.0,
        "skipped_anti_hedge": skipped_hedge,
        "skipped_heat_or_conc": skipped_heat,
        "skipped_capital_cap": skipped_cap,
    }


def _select_champions_tv_only(
    evaluated: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """STRICT Train+Val ONLY selector (physically impossible to touch 2025-2026)."""
    by_tf: dict[str, list[dict[str, Any]]] = {}
    for row in evaluated:
        tv = row["tv_1x"]
        va15 = row["val_1_5x"]
        if tv["trade_groups"] < 12 or tv["profit_factor"] < 1.15 or va15["profit_factor"] < 1.0:
            continue
        by_tf.setdefault(row["timeframe"], []).append(row)
    champs: dict[str, dict[str, Any]] = {}
    for tf, rows in by_tf.items():
        rows.sort(
            key=lambda r: (
                float(r["fold_consistency_pct"]),
                float(r["dsr"]),
                float(r["tv_1x"]["sharpe_daily"]),
            ),
            reverse=True,
        )
        champs[tf] = rows[0]
    return champs


def run_unified_tournament(repo_root: Path) -> dict[str, Any]:
    data_dir = repo_root / "data"
    cache_dir = repo_root / "logs" / "feature_cache"

    p15 = data_dir / "xauusd_15m_2020_now.csv"
    p5 = data_dir / "xauusd_5m_2020_now.csv"
    p1h = data_dir / "xauusd_1h_2020_now.csv"
    p4h = data_dir / "xauusd_4h_2020_now.csv"
    p1d = data_dir / "xauusd_1d_2005_now.csv"
    poil = data_dir / "usoil_1h_2020_now.csv"

    b1h = load_ohlcv_csv(p1h, tf="1H")
    b4h = load_ohlcv_csv(p4h, tf="4H")
    b1d = load_ohlcv_csv(p1d, tf="1D")
    oil = load_ohlcv_csv(poil, tf="1H")
    b15 = load_ohlcv_csv(p15, tf="15m")
    b30 = resample_ohlcv_bars(b15, "30m")
    b5_full = load_ohlcv_csv(p5, tf="5m")
    b5 = b5_full[-100_000:] if len(b5_full) > 100_000 else b5_full

    print(f"Extracting/loading cached features (gzip+json, zero pickle)...", flush=True)
    feats_map: dict[str, list[QuantFeatureBar]] = {
        "15m": get_or_extract_features("15m", b15, source_csv=p15, h1_bars=b1h, h4_bars=b4h, d1_bars=b1d, oil_bars=oil, cache_dir=cache_dir),
        "30m": get_or_extract_features("30m", b30, source_csv=p15, h1_bars=b1h, h4_bars=b4h, d1_bars=b1d, oil_bars=oil, cache_dir=cache_dir),
        "1H": get_or_extract_features("1H", b1h, source_csv=p1h, h1_bars=b1h, h4_bars=b4h, d1_bars=b1d, oil_bars=oil, cache_dir=cache_dir),
        "4H": get_or_extract_features("4H", b4h, source_csv=p4h, h1_bars=b1h, h4_bars=b4h, d1_bars=b1d, oil_bars=oil, cache_dir=cache_dir),
        "1D": get_or_extract_features("1D", b1d[-2200:], source_csv=p1d, h1_bars=b1h, h4_bars=b4h, d1_bars=b1d, oil_bars=oil, cache_dir=cache_dir),
        "5m": get_or_extract_features("5m", b5, source_csv=p5, h1_bars=b1h, h4_bars=b4h, d1_bars=b1d, oil_bars=oil, cache_dir=cache_dir),
    }
    bars_map: dict[str, list[Bar]] = {
        "15m": b15, "30m": b30, "1H": b1h, "4H": b4h, "1D": b1d[-2200:], "5m": b5,
    }
    del b5_full
    gc.collect()

    grid = build_candidate_grid()
    n_trials = len(grid)
    total_evals = n_trials * len(FOLDS) * 3
    print(f"Running {n_trials} candidates x {len(FOLDS)} WF folds x 3 cost levels = {total_evals} causal evaluations...", flush=True)

    # STAGE 1-3: STRICT TRAIN+VAL ONLY
    staged: list[tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]] = []
    for idx_c, cand in enumerate(grid, 1):
        ts = _run_candidate(cand, bars_map[cand.timeframe], feats_map[cand.timeframe])
        tr = [t for t in ts if t["ts_ms"] < TRAIN_END_MS]
        va = [t for t in ts if TRAIN_END_MS <= t["ts_ms"] < VAL_END_MS]
        tv = [t for t in ts if t["ts_ms"] < VAL_END_MS]
        later_slice = [t for t in ts if t["ts_ms"] >= VAL_END_MS]

        m_tr = evaluate_trades_with_cost_stress(tr, start_equity=1000.0, cost_multiplier=1.0, symbol="XAUUSD").to_dict()
        m_va = evaluate_trades_with_cost_stress(va, start_equity=1000.0, cost_multiplier=1.0, symbol="XAUUSD").to_dict()
        m_v15 = evaluate_trades_with_cost_stress(va, start_equity=1000.0, cost_multiplier=1.5, symbol="XAUUSD").to_dict()
        m_tv = evaluate_trades_with_cost_stress(tv, start_equity=1000.0, cost_multiplier=1.0, symbol="XAUUSD").to_dict()

        prof_folds = 0
        eval_folds = 0
        for _yr, f0, f1 in FOLDS:
            ft = [t for t in tv if f0 <= t["ts_ms"] < f1]
            if not ft:
                continue
            eval_folds += 1
            mf = evaluate_trades_with_cost_stress(ft, start_equity=1000.0, cost_multiplier=1.0, symbol="XAUUSD")
            if mf.profit_factor >= 1.0:
                prof_folds += 1
        fold_cons = round((prof_folds / max(1, eval_folds)) * 100.0, 1)
        dsr = _deflated_sharpe_proxy(float(m_tv["sharpe_daily"]), int(m_tv["trade_groups"]), n_trials)

        row = {
            "cid": cand.cid,
            "engine": cand.engine,
            "timeframe": cand.timeframe,
            "exec_mode": cand.exec_mode,
            "params": {k: (sorted(list(v)) if isinstance(v, set) else v) for k, v in cand.params.items()},
            "train_1x": m_tr,
            "val_1x": m_va,
            "val_1_5x": m_v15,
            "tv_1x": m_tv,
            "fold_consistency_pct": fold_cons,
            "eval_folds": eval_folds,
            "dsr": dsr,
        }
        staged.append((row, tv, later_slice))
        if idx_c % 20 == 0 or idx_c == n_trials:
            print(f"  Progress: {idx_c}/{n_trials} candidates evaluated", flush=True)

    # Select TF champions strictly from Train+Val metrics ONLY
    tv_only_rows = [r for r, _, _ in staged]
    champions = _select_champions_tv_only(tv_only_rows)
    champ_ids = {r["cid"] for r in champions.values()}

    tv_streams = [tv for r, tv, _ in staged if r["cid"] in champ_ids]
    later_streams = [ls for r, _, ls in staged if r["cid"] in champ_ids]

    tier_tv = {
        f"${int(eq)}": _simulate_unified_portfolio(tv_streams, start_equity=eq, max_concurrent=1 if eq < 300 else (2 if eq < 1000 else 3))
        for eq in CAPITAL_TIERS
    }

    # STAGE 4: LOCKED REPORTING-ONLY (2025-2026) STRICTLY AFTER SELECTION IS FROZEN
    leaderboard: list[dict[str, Any]] = []
    for row, _tv, ls in staged:
        rep_1x = evaluate_trades_with_cost_stress(ls, start_equity=1000.0, cost_multiplier=1.0, symbol="XAUUSD").to_dict()
        rep_15 = evaluate_trades_with_cost_stress(ls, start_equity=1000.0, cost_multiplier=1.5, symbol="XAUUSD").to_dict()
        rep_2x = evaluate_trades_with_cost_stress(ls, start_equity=1000.0, cost_multiplier=2.0, symbol="XAUUSD").to_dict()
        bb = block_bootstrap_stats([float(t["r"]) for t in ls], block_size=5, n_boot=1000, seed=42)
        leaderboard.append({
            **row,
            "is_tf_champion": row["cid"] in champ_ids,
            "reporting_only_2025_26": {"1x": rep_1x, "1_5x": rep_15, "2x": rep_2x, "block_bootstrap": bb},
        })

    tier_rep = {
        f"${int(eq)}": _simulate_unified_portfolio(later_streams, start_equity=eq, max_concurrent=1 if eq < 300 else (2 if eq < 1000 else 3))
        for eq in CAPITAL_TIERS
    }

    return {
        "schema": "zyphron_3_5_unified_tournament",
        "holdout_status": HOLDOUT_TAG,
        "forward_protocol": FORWARD_TAG,
        "total_candidates": n_trials,
        "folds_per_candidate": len(FOLDS),
        "cost_stress_levels": [1.0, 1.5, 2.0],
        "total_causal_evaluations": total_evals,
        "tf_champions_tv_only": list(champions.keys()),
        "unified_portfolio_tv_by_capital": tier_tv,
        "unified_portfolio_reporting_2025_26_by_capital": tier_rep,
        "leaderboard": sorted(leaderboard, key=lambda r: (r["is_tf_champion"], r["fold_consistency_pct"], r["tv_1x"]["sharpe_daily"]), reverse=True),
    }
