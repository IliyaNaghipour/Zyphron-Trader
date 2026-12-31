"""Strict Causal 2020->Now 1,000-Backtest & Max-10-Iteration Self-Training Engine (Upgraded).

Phase 0 fixes:
- True net-non-negative Break-Even buffer (`be_buf = max(min_be_buffer_pts, cost_pts * be_buffer_mult)`)
  so RISK_FREE exits are never falsely counted as losses.
- Real Partial Take-Profit at TP1 (`partial_tp1_pct`, default 0.35 for trend / 0.70 for range sweep),
  preserving strict worst-case intra-bar order (SL checked before TP1 / BE / TP2 / TP3).
- Breakeven/scratch separation in metrics (`breakeven_trades`, `non_loss_rate_pct`).
- Stratified Monte Carlo across separate account tiers (`$100`, `$500`, `$1000`, `$5000`) with exact
  XAUUSD 0.01-lot flooring and `min_recommended_capital_usd`.
- Anti-Overfit refinement: protects TRENDING regime, enforces PF >= 1.05 on BOTH Train & Val,
  and includes 1.5x pessimistic cost stress test in Graduation Gate.
- Supports all 4 strategy engines: PIP_UNIFIED, PIP_SCALP, PIP_SWING, and PIP_RANGE_SWEEP.
"""
from __future__ import annotations

import datetime
import gc
import math
import random
from dataclasses import dataclass, field
from typing import Any, Sequence

from core.models import Bar
from core.portfolio_risk import atr_volatility_scale
from core.quant_brain.feature_engine import QuantFeatureBar, extract_quant_features
from core.quant_brain.meta_veto_filter import MetaVetoFilter, extract_meta_features
from core.quant_brain.range_sweep_strategy import RangeSweepStrategy
from core.quant_brain.scalp_strategy import GoldScalpStrategy
from core.quant_brain.structure_entry_engine import DualPathEntryEngine, get_v5_profile
from core.quant_brain.swing_strategy import StructuralSwingStrategy
from core.quant_brain.unified_strategy import UnifiedConfluenceStrategy

TS_2023_H2_START_MS = int(datetime.datetime(2023, 7, 1, tzinfo=datetime.timezone.utc).timestamp() * 1000)
TS_2024_START_MS = int(datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc).timestamp() * 1000)
TS_2024_H2_START_MS = int(datetime.datetime(2024, 7, 1, tzinfo=datetime.timezone.utc).timestamp() * 1000)
TS_2025_START_MS = int(datetime.datetime(2025, 1, 1, tzinfo=datetime.timezone.utc).timestamp() * 1000)
TS_2025_MAR_START_MS = int(datetime.datetime(2025, 3, 1, tzinfo=datetime.timezone.utc).timestamp() * 1000)

PROTECTED_REGIMES: frozenset[str] = frozenset({"TRENDING"})
MIN_COVERAGE_DAYS: dict[str, int] = {
    "1m": 730,
    "5m": 1460,
    "15m": 1460,
    "30m": 1460,
    "1H": 1460,
    "4H": 1460,
    "1D": 1460,
    "1W": 1460,
    "1M": 1460,
}
MIN_BARS_COVERAGE: dict[str, int] = {
    "1m": 500_000,
    "5m": 250_000,
}


def resample_ohlcv_bars(bars: Sequence[Bar], target_tf: str) -> list[Bar]:
    """Pure-Python causal UTC OHLCV resampler supporting 30m, 1H, 4H, 1D, 1W, 1M."""
    if not bars:
        return []
    tf_raw = (target_tf or "").strip()
    if tf_raw == "1M" or tf_raw.lower() == "1mo":
        norm_tf = "1M"
    elif tf_raw.lower() == "30m":
        norm_tf = "30m"
    elif tf_raw.lower() == "1h":
        norm_tf = "1H"
    elif tf_raw.lower() == "4h":
        norm_tf = "4H"
    elif tf_raw.lower() == "1d":
        norm_tf = "1D"
    elif tf_raw.lower() == "1w":
        norm_tf = "1W"
    else:
        return list(bars)

    out: list[Bar] = []
    cur_key: tuple[int, ...] | None = None

    for b in sorted(bars, key=lambda x: x.ts_ms):
        dt = datetime.datetime.fromtimestamp(b.ts_ms / 1000.0, tz=datetime.timezone.utc)
        if norm_tf == "30m":
            b_ts = (b.ts_ms // 1_800_000) * 1_800_000
            key: tuple[int, ...] = (b_ts,)
        elif norm_tf == "1H":
            b_ts = (b.ts_ms // 3_600_000) * 3_600_000
            key = (b_ts,)
        elif norm_tf == "4H":
            b_ts = (b.ts_ms // 14_400_000) * 14_400_000
            key = (b_ts,)
        elif norm_tf == "1D":
            key = (dt.year, dt.month, dt.day)
            b_ts = int(datetime.datetime(dt.year, dt.month, dt.day, tzinfo=datetime.timezone.utc).timestamp() * 1000)
        elif norm_tf == "1W":
            iso_y, iso_w, _ = dt.isocalendar()
            key = (iso_y, iso_w)
            monday = dt - datetime.timedelta(days=dt.weekday())
            b_ts = int(datetime.datetime(monday.year, monday.month, monday.day, tzinfo=datetime.timezone.utc).timestamp() * 1000)
        else:  # 1M
            key = (dt.year, dt.month)
            b_ts = int(datetime.datetime(dt.year, dt.month, 1, tzinfo=datetime.timezone.utc).timestamp() * 1000)

        if cur_key is None or key != cur_key:
            cur_key = key
            out.append(Bar(b_ts, float(b.open), float(b.high), float(b.low), float(b.close), float(b.volume), norm_tf))
        else:
            last = out[-1]
            if b.high > last.high:
                last.high = float(b.high)
            if b.low < last.low:
                last.low = float(b.low)
            last.close = float(b.close)
            last.volume += float(b.volume)
    return out


@dataclass(slots=True)
class SimTrade:
    ts_ms: int
    exit_ts_ms: int
    direction: int
    entry: float
    sl: float
    sl_dist: float
    exit_r: float
    net_r: float
    mae_r: float
    mfe_r: float
    session: str
    regime: str
    range_zone: str
    utc_hour: int
    setup: str
    exit_reason: str
    entry_features: list[float] = field(default_factory=list)
    atr_vol_scale: float = 1.0


@dataclass(slots=True)
class HorizonPolicy:
    strategy_id: str
    sl_atr_mult: float = 1.35
    tp1_r: float = 1.70
    tp2_r: float = 2.60
    tp3_r: float = 3.60
    min_be_r: float = 1.30
    blocked_hours: set[int] = field(default_factory=set)
    blocked_regimes: set[str] = field(default_factory=set)
    blocked_sessions: set[str] = field(default_factory=set)
    allowed_regimes: set[str] = field(default_factory=set)
    enforce_anti_mid_range: bool = True
    min_adx: float = 0.0
    min_confluence: float = 70.0
    partial_tp1_pct: float = 0.25
    max_sl_atr_cap: float = 1.40
    module_weights: dict[str, float] = field(default_factory=dict)
    be_buffer_mult: float = 1.15
    min_be_buffer_pts: float = 0.30
    enable_v5_entry_engine: bool = False

    def copy(self) -> "HorizonPolicy":
        return HorizonPolicy(
            strategy_id=self.strategy_id,
            sl_atr_mult=self.sl_atr_mult,
            tp1_r=self.tp1_r,
            tp2_r=self.tp2_r,
            tp3_r=self.tp3_r,
            min_be_r=self.min_be_r,
            blocked_hours=set(self.blocked_hours),
            blocked_regimes=set(self.blocked_regimes),
            blocked_sessions=set(self.blocked_sessions),
            allowed_regimes=set(self.allowed_regimes),
            enforce_anti_mid_range=self.enforce_anti_mid_range,
            min_adx=self.min_adx,
            min_confluence=self.min_confluence,
            partial_tp1_pct=self.partial_tp1_pct,
            max_sl_atr_cap=self.max_sl_atr_cap,
            module_weights=dict(self.module_weights),
            be_buffer_mult=self.be_buffer_mult,
            min_be_buffer_pts=self.min_be_buffer_pts,
            enable_v5_entry_engine=self.enable_v5_entry_engine,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy_id": self.strategy_id,
            "sl_atr_mult": round(self.sl_atr_mult, 2),
            "tp1_r": round(self.tp1_r, 2),
            "tp2_r": round(self.tp2_r, 2),
            "tp3_r": round(self.tp3_r, 2),
            "min_be_r": round(self.min_be_r, 2),
            "blocked_hours": sorted(self.blocked_hours),
            "blocked_regimes": sorted(self.blocked_regimes),
            "blocked_sessions": sorted(self.blocked_sessions),
            "allowed_regimes": sorted(self.allowed_regimes),
            "enforce_anti_mid_range": self.enforce_anti_mid_range,
            "min_adx": round(self.min_adx, 1),
            "min_confluence": round(self.min_confluence, 1),
            "partial_tp1_pct": round(self.partial_tp1_pct, 2),
            "max_sl_atr_cap": round(self.max_sl_atr_cap, 2),
            "module_weights": {k: round(float(v), 2) for k, v in self.module_weights.items()},
            "be_buffer_mult": round(self.be_buffer_mult, 2),
            "min_be_buffer_pts": round(self.min_be_buffer_pts, 3),
            "enable_v5_entry_engine": bool(self.enable_v5_entry_engine),
        }


def compute_trade_metrics(trades: Sequence[SimTrade]) -> dict[str, Any]:
    n = len(trades)
    if n == 0:
        return {
            "trades": 0,
            "wins": 0,
            "losses": 0,
            "breakeven_trades": 0,
            "win_rate_pct": 0.0,
            "non_loss_rate_pct": 0.0,
            "avg_win_r": 0.0,
            "avg_loss_r": 0.0,
            "payoff_ratio": 0.0,
            "profit_factor": 0.0,
            "expectancy_r": 0.0,
            "net_r": 0.0,
            "max_dd_r": 0.0,
        }
    wins = [t.net_r for t in trades if t.net_r > 0.0]
    losses = [abs(t.net_r) for t in trades if t.net_r < 0.0]
    be_cnt = sum(1 for t in trades if abs(t.net_r) <= 0.02)
    non_loss_cnt = sum(1 for t in trades if t.net_r >= -0.02)
    gw = sum(wins)
    gl = sum(losses)
    avg_w = (gw / len(wins)) if wins else 0.0
    avg_l = (gl / len(losses)) if losses else 0.0
    payoff = (avg_w / avg_l) if avg_l > 1e-9 else (avg_w if avg_w > 0 else 0.0)
    pf = (gw / gl) if gl > 1e-9 else (3.0 if gw > 0 else 0.0)
    cum = 0.0
    peak = 0.0
    max_dd = 0.0
    for t in trades:
        cum += t.net_r
        if cum > peak:
            peak = cum
        dd = peak - cum
        if dd > max_dd:
            max_dd = dd
    return {
        "trades": n,
        "wins": len(wins),
        "losses": len(losses),
        "breakeven_trades": be_cnt,
        "win_rate_pct": round((len(wins) / n) * 100.0, 2),
        "non_loss_rate_pct": round((non_loss_cnt / n) * 100.0, 2),
        "avg_win_r": round(avg_w, 3),
        "avg_loss_r": round(avg_l, 3),
        "payoff_ratio": round(min(payoff, 10.0), 3),
        "profit_factor": round(min(pf, 10.0), 3),
        "expectancy_r": round(cum / n, 4),
        "net_r": round(cum, 3),
        "max_dd_r": round(max_dd, 3),
    }


def _simulate_single_trade_causal(
    feats: Sequence[QuantFeatureBar],
    entry_idx: int,
    direction: int,
    entry: float,
    sl: float,
    tp1: float,
    tp2: float,
    tp3: float,
    min_be_r: float,
    cost_pts: float,
    max_hold_bars: int,
    session: str,
    regime: str,
    range_zone: str,
    utc_hour: int,
    setup: str,
    *,
    partial_tp1_pct: float = 0.0,
    be_buffer_mult: float = 1.15,
    min_be_buffer_pts: float = 0.30,
    entry_features: list[float] | None = None,
    atr_vol_scale: float = 1.0,
) -> tuple[SimTrade | None, int]:
    """Simulate a trade bar-by-bar using strictly future closed bars with Partial TP1 & true BE buffer."""
    sl_dist = abs(entry - sl)
    if sl_dist <= 1e-9 or entry_idx + 1 >= len(feats):
        return None, entry_idx + 1

    eff_partial = max(0.0, min(0.95, float(partial_tp1_pct)))
    cur_sl = sl
    tp1_hit = False
    tp2_hit = False
    be_activated = False
    rem_size = 1.0
    realized_net_r = 0.0
    mae_r = 0.0
    mfe_r = 0.0
    end = min(len(feats), entry_idx + 1 + max_hold_bars)
    cost_r = cost_pts / sl_dist
    be_buf = max(max(0.0, float(min_be_buffer_pts)), cost_pts * max(1.0, float(be_buffer_mult)))

    for j in range(entry_idx + 1, end):
        b = feats[j]
        fav = ((b.high - entry) / sl_dist) if direction == 1 else ((entry - b.low) / sl_dist)
        adv = ((b.low - entry) / sl_dist) if direction == 1 else ((entry - b.high) / sl_dist)
        if fav > mfe_r:
            mfe_r = fav
        if adv < mae_r:
            mae_r = adv

        if direction == 1:
            # Worst-case intra-bar: ALWAYS check SL before TP / BE
            if b.low <= cur_sl:
                raw_r = (cur_sl - entry) / sl_dist
                final_net_r = round(realized_net_r + rem_size * (raw_r - cost_r), 4)
                if tp2_hit:
                    tag = "LOCK_TP1"
                elif tp1_hit and eff_partial > 0.0 and be_activated:
                    tag = "TP1_PARTIAL+RISK_FREE"
                elif be_activated:
                    tag = "RISK_FREE"
                else:
                    tag = "SL"
                return SimTrade(
                    feats[entry_idx].ts_ms, b.ts_ms, direction, entry, sl, sl_dist,
                    raw_r, final_net_r, round(mae_r, 3), round(mfe_r, 3),
                    session, regime, range_zone, utc_hour, setup, tag,
                    entry_features=list(entry_features) if entry_features else [],
                    atr_vol_scale=atr_vol_scale,
                ), j
            if not tp1_hit and b.high >= tp1:
                tp1_hit = True
                if eff_partial > 0.0:
                    tp1_raw_r = (tp1 - entry) / sl_dist
                    realized_net_r += eff_partial * (tp1_raw_r - cost_r)
                    rem_size = max(0.0, 1.0 - eff_partial)
            if not be_activated and (fav >= min_be_r or (tp1_hit and (tp1 - entry) >= sl_dist * min_be_r)):
                be_activated = True
                cur_sl = max(cur_sl, entry + be_buf)
            if tp1_hit and not tp2_hit and b.high >= tp2:
                tp2_hit = True
                cur_sl = max(cur_sl, max(tp1, entry + sl_dist * 1.0))
            if rem_size > 0.0 and b.high >= tp3:
                raw_r = (tp3 - entry) / sl_dist
                final_net_r = round(realized_net_r + rem_size * (raw_r - cost_r), 4)
                return SimTrade(
                    feats[entry_idx].ts_ms, b.ts_ms, direction, entry, sl, sl_dist,
                    raw_r, final_net_r, round(mae_r, 3), round(mfe_r, 3),
                    session, regime, range_zone, utc_hour, setup, "TP3",
                    entry_features=list(entry_features) if entry_features else [],
                    atr_vol_scale=atr_vol_scale,
                ), j
        else:
            if b.high >= cur_sl:
                raw_r = (entry - cur_sl) / sl_dist
                final_net_r = round(realized_net_r + rem_size * (raw_r - cost_r), 4)
                if tp2_hit:
                    tag = "LOCK_TP1"
                elif tp1_hit and eff_partial > 0.0 and be_activated:
                    tag = "TP1_PARTIAL+RISK_FREE"
                elif be_activated:
                    tag = "RISK_FREE"
                else:
                    tag = "SL"
                return SimTrade(
                    feats[entry_idx].ts_ms, b.ts_ms, direction, entry, sl, sl_dist,
                    raw_r, final_net_r, round(mae_r, 3), round(mfe_r, 3),
                    session, regime, range_zone, utc_hour, setup, tag,
                    entry_features=list(entry_features) if entry_features else [],
                    atr_vol_scale=atr_vol_scale,
                ), j
            if not tp1_hit and b.low <= tp1:
                tp1_hit = True
                if eff_partial > 0.0:
                    tp1_raw_r = (entry - tp1) / sl_dist
                    realized_net_r += eff_partial * (tp1_raw_r - cost_r)
                    rem_size = max(0.0, 1.0 - eff_partial)
            if not be_activated and (fav >= min_be_r or (tp1_hit and (entry - tp1) >= sl_dist * min_be_r)):
                be_activated = True
                cur_sl = min(cur_sl, entry - be_buf)
            if tp1_hit and not tp2_hit and b.low <= tp2:
                tp2_hit = True
                cur_sl = min(cur_sl, min(tp1, entry - sl_dist * 1.0))
            if rem_size > 0.0 and b.low <= tp3:
                raw_r = (entry - tp3) / sl_dist
                final_net_r = round(realized_net_r + rem_size * (raw_r - cost_r), 4)
                return SimTrade(
                    feats[entry_idx].ts_ms, b.ts_ms, direction, entry, sl, sl_dist,
                    raw_r, final_net_r, round(mae_r, 3), round(mfe_r, 3),
                    session, regime, range_zone, utc_hour, setup, "TP3",
                    entry_features=list(entry_features) if entry_features else [],
                    atr_vol_scale=atr_vol_scale,
                ), j

    exit_b = feats[end - 1]
    raw_r = ((exit_b.close - entry) * direction) / sl_dist
    final_net_r = round(realized_net_r + rem_size * (raw_r - cost_r), 4)
    return SimTrade(
        feats[entry_idx].ts_ms, exit_b.ts_ms, direction, entry, sl, sl_dist,
        raw_r, final_net_r, round(mae_r, 3), round(mfe_r, 3),
        session, regime, range_zone, utc_hour, setup, "TIME",
        entry_features=list(entry_features) if entry_features else [],
        atr_vol_scale=atr_vol_scale,
    ), end - 1


def simulate_horizon(
    feats: Sequence[QuantFeatureBar],
    policy: HorizonPolicy,
    *,
    spread_usd: float = 0.28,
    commission_pts: float = 0.07,
    slippage_pts: float = 0.08,
    max_hold_bars: int = 96,
    symbol: str = "XAUUSD",
    timeframe: str | None = None,
    start_ts_ms: int | None = None,
    end_ts_ms: int | None = None,
) -> list[SimTrade]:
    """Run strictly chronological simulation of one strategy horizon under the given policy."""
    cost_pts = max(0.0, spread_usd) + max(0.0, commission_pts) + max(0.0, slippage_pts)
    sid = policy.strategy_id.upper()

    if sid == "PIP_SCALP":
        strat: Any = GoldScalpStrategy(
            sl_atr_mult=policy.sl_atr_mult,
            tp1_r=policy.tp1_r,
            tp2_r=policy.tp2_r,
            tp3_r=policy.tp3_r,
            min_be_r=policy.min_be_r,
            partial_tp1_pct=policy.partial_tp1_pct,
            enforce_anti_mid_range=policy.enforce_anti_mid_range,
            min_adx_trend=max(16.0, policy.min_adx),
            blocked_hours=tuple(policy.blocked_hours),
            allowed_regimes=tuple(policy.allowed_regimes) if policy.allowed_regimes else ("TRENDING", "VOLATILE"),
        )
        tf = timeframe or "5m"
    elif sid == "PIP_SWING":
        strat = StructuralSwingStrategy(
            sl_atr_mult=policy.sl_atr_mult,
            tp1_r=policy.tp1_r,
            tp2_r=policy.tp2_r,
            tp3_r=policy.tp3_r,
            min_adx=policy.min_adx,
        )
        tf = timeframe or "4H"
    elif sid == "PIP_RANGE_SWEEP":
        strat = RangeSweepStrategy(
            sl_atr_mult=policy.sl_atr_mult,
            tp1_r=policy.tp1_r,
            tp2_r=policy.tp2_r,
            tp3_r=policy.tp3_r,
            partial_tp1_pct=policy.partial_tp1_pct,
            min_be_r=policy.min_be_r,
        )
        tf = timeframe or "15m"
    else:
        strat = UnifiedConfluenceStrategy(
            module_weights=policy.module_weights or None,
            min_confluence_score=policy.min_confluence,
            enforce_anti_mid_range=policy.enforce_anti_mid_range,
            sl_atr_mult=policy.sl_atr_mult,
            tp1_r=policy.tp1_r,
            tp2_r=policy.tp2_r,
            tp3_r=policy.tp3_r,
            blocked_hours=policy.blocked_hours,
            allowed_regimes=policy.allowed_regimes,
            max_sl_atr_cap=policy.max_sl_atr_cap,
            partial_tp1_pct=policy.partial_tp1_pct,
            min_be_r=policy.min_be_r,
        )
        tf = timeframe or "15m"

    trades: list[SimTrade] = []
    v5_prof = get_v5_profile(tf) if policy.enable_v5_entry_engine else None
    v5_engine = DualPathEntryEngine(ttl_bars=8, enable_entry3_rejection=False, profile=v5_prof) if policy.enable_v5_entry_engine else None
    digits = 2 if symbol.upper().startswith("XAU") else (3 if symbol.upper().startswith("XAG") or "JPY" in symbol.upper() else 5)
    min_sl_val = 2.4 if symbol.upper().startswith("XAU") else (0.15 if symbol.upper().startswith("XAG") else (0.15 if "JPY" in symbol.upper() else 0.0015))
    i = 1
    n = len(feats)
    while i < n - 2:
        f = feats[i]
        if start_ts_ms is not None and f.ts_ms < start_ts_ms:
            i += 1
            continue
        if end_ts_ms is not None and f.ts_ms >= end_ts_ms:
            break
        if f.utc_hour in policy.blocked_hours:
            i += 1
            continue
        if f.regime in policy.blocked_regimes:
            i += 1
            continue
        if policy.allowed_regimes and f.regime not in policy.allowed_regimes:
            i += 1
            continue
        if f.session in policy.blocked_sessions:
            i += 1
            continue
        if policy.min_adx > 0.0 and f.adx14 < policy.min_adx:
            i += 1
            continue

        prev = feats[i - 1]
        direction = 0
        entry = sl = tp1 = tp2 = tp3 = 0.0
        setup = ""

        # V5: Check any active ArmedSetup first (Dual-Path Pullback / Breakout trigger)
        if v5_engine is not None:
            active_st = v5_engine.get_active_setup(symbol, tf)
            if active_st is not None:
                v5_dec = v5_engine.evaluate_armed_on_bar(
                    active_st,
                    f,
                    prev,
                    sl_atr_mult=policy.sl_atr_mult,
                    tp1_r=policy.tp1_r,
                    tp2_r=policy.tp2_r,
                    tp3_r=policy.tp3_r,
                    max_sl_atr_cap=policy.max_sl_atr_cap,
                    min_sl=min_sl_val,
                    digits=digits,
                    current_bar_idx=f.idx,
                )
                if v5_dec.action == "TRIGGER":
                    direction = v5_dec.direction
                    entry, sl, tp1, tp2, tp3 = v5_dec.entry_price, v5_dec.sl_price, v5_dec.tp1_price, v5_dec.tp2_price, v5_dec.tp3_price
                    setup = v5_dec.entry_path

        if direction == 0:
            if sid == "PIP_SCALP":
                ev = strat.evaluate(f, prev, timeframe=tf, symbol=symbol, spread_pts=spread_usd)
                direction = ev.direction
                entry, sl, tp1, tp2, tp3 = ev.entry_price, ev.sl_price, ev.tp1_price, ev.tp2_price, ev.tp3_price
                setup = ev.setup_name
                conf_score = getattr(ev, "confidence", 70.0)
            elif sid == "PIP_SWING":
                ev = strat.evaluate(f, prev, timeframe=tf, symbol=symbol)
                direction = ev.direction
                entry, sl, tp1, tp2, tp3 = ev.entry_price, ev.sl_price, ev.tp1_price, ev.tp2_price, ev.tp3_price
                setup = ev.setup_name
                conf_score = getattr(ev, "confidence", 70.0)
            elif sid == "PIP_RANGE_SWEEP":
                ev = strat.evaluate(f, prev, timeframe=tf, symbol=symbol)
                direction = ev.direction
                entry, sl, tp1, tp2, tp3 = ev.entry_price, ev.sl_price, ev.tp1_price, ev.tp2_price, ev.tp3_price
                setup = ev.setup_name
                conf_score = getattr(ev, "confidence", 70.0)
            else:
                ev = strat.evaluate(f, prev, timeframe=tf, symbol=symbol)
                direction = ev.direction
                entry, sl, tp1, tp2, tp3 = ev.entry_price, ev.sl_price, ev.tp1_price, ev.tp2_price, ev.tp3_price
                setup = "UNIFIED_V2"
                conf_score = getattr(ev, "confluence_score", 70.0)

            if v5_engine is not None:
                if direction != 0:
                    v5_guard = v5_engine.check_clearance_and_arm(
                        f,
                        prev,
                        direction,
                        conf_score,
                        symbol=symbol,
                        timeframe=tf,
                        sl_dist=abs(entry - sl),
                        tp1_r=policy.tp1_r,
                        tp2_r=policy.tp2_r,
                        tp3_r=policy.tp3_r,
                        max_sl_atr_cap=policy.max_sl_atr_cap,
                        digits=digits,
                    )
                    if v5_guard.action == "ARMED":
                        i += 1
                        continue
                    if v5_guard.action == "TRIGGER":
                        entry, sl, tp1, tp2, tp3 = (
                            v5_guard.entry_price,
                            v5_guard.sl_price,
                            v5_guard.tp1_price,
                            v5_guard.tp2_price,
                            v5_guard.tp3_price,
                        )
                        setup = v5_guard.entry_path
                elif sid == "PIP_UNIFIED" and v5_prof is not None and v5_prof.mode == "ADDITIVE":
                    # Branch C: Recover near-threshold CHoCH/Trendline setups aligned with MTF
                    bull_w = sum(m.weight for m in ev.modules if m.module != "MACRO_BIAS" and m.direction == 1)
                    bear_w = sum(m.weight for m in ev.modules if m.module != "MACRO_BIAS" and m.direction == -1)
                    c_dir = 1 if bull_w > bear_w else (-1 if bear_w > bull_w else 0)
                    if c_dir != 0:
                        v5_engine.try_arm_additive_recovery(
                            f,
                            prev,
                            c_dir,
                            conf_score,
                            policy.min_confluence,
                            symbol=symbol,
                            timeframe=tf,
                            digits=digits,
                        )

        if direction == 0:
            i += 1
            continue

        tr_vol_scale = min(1.0, atr_volatility_scale(f.atr14, getattr(f, "atr_avg_60", f.atr14)))
        tr_feats = extract_meta_features(f, direction, abs(entry - sl))
        tr, exit_idx = _simulate_single_trade_causal(
            feats, i, direction, entry, sl, tp1, tp2, tp3,
            min_be_r=policy.min_be_r,
            cost_pts=cost_pts,
            max_hold_bars=max_hold_bars,
            session=f.session,
            regime=f.regime,
            range_zone=f.range_zone,
            utc_hour=f.utc_hour,
            setup=setup,
            partial_tp1_pct=policy.partial_tp1_pct,
            be_buffer_mult=policy.be_buffer_mult,
            min_be_buffer_pts=policy.min_be_buffer_pts,
            entry_features=tr_feats,
            atr_vol_scale=tr_vol_scale,
        )
        if tr is not None:
            trades.append(tr)
            i = max(i + 1, exit_idx + 1)
        else:
            i += 1
    return trades


def _simulate_tier_mc(
    trades: Sequence[SimTrade],
    cap: float,
    *,
    runs: int,
    seed: int,
    risk_pct: float,
    max_single_risk_pct: float,
    strict_skip_small_acct: bool,
) -> dict[str, Any]:
    rng = random.Random(seed)
    block = min(5, max(1, len(trades) // 8))
    n_sample = max(25, min(120, len(trades)))

    rets: list[float] = []
    dds: list[float] = []
    pfs: list[float] = []
    payoffs: list[float] = []
    survived = 0
    total_seen = 0
    total_skipped = 0

    for _ in range(runs):
        eq = cap
        peak = eq
        max_dd = 0.0
        gw = 0.0
        gl = 0.0
        wins = 0
        losses = 0

        sample: list[SimTrade] = []
        while len(sample) < n_sample:
            st = rng.randint(0, max(0, len(trades) - block))
            sample.extend(trades[st : st + block])
        sample = sample[:n_sample]

        for t in sample:
            if eq <= 2.0:
                break
            total_seen += 1
            min_lot_risk_usd = t.sl_dist * 1.0  # 0.01 lot XAUUSD = $1 per $1 move
            vol_sc = max(0.50, min(1.0, float(getattr(t, "atr_vol_scale", 1.0))))
            eff_trade_risk_pct = risk_pct * vol_sc
            desired_risk_usd = eq * (min(max_single_risk_pct, eff_trade_risk_pct) / 100.0)
            raw_lots = desired_risk_usd / max(0.01, t.sl_dist * 100.0)
            lots = math.floor(raw_lots * 100.0) / 100.0
            if lots < 0.01:
                if strict_skip_small_acct and min_lot_risk_usd > eq * (max_single_risk_pct / 100.0):
                    total_skipped += 1
                    continue
                lots = 0.01
            eff_risk_usd = lots * t.sl_dist * 100.0
            pnl = t.net_r * eff_risk_usd
            if eq + pnl <= 0.0:
                gl += eq
                eq = 0.0
                losses += 1
                max_dd = 100.0
                break
            eq += pnl
            if pnl > 0.0:
                gw += pnl
                wins += 1
            elif pnl < 0.0:
                gl += abs(pnl)
                losses += 1
            if eq > peak:
                peak = eq
            dd = ((peak - eq) / peak * 100.0) if peak > 0 else 0.0
            if dd > max_dd:
                max_dd = dd

        rets.append(((eq - cap) / cap) * 100.0)
        dds.append(max_dd)
        pfs.append((gw / gl) if gl > 1e-9 else (3.0 if gw > 0 else 0.0))
        aw = (gw / wins) if wins else 0.0
        al = (gl / losses) if losses else 0.0
        payoffs.append((aw / al) if al > 1e-9 else 0.0)
        if eq > cap * 0.20:
            survived += 1

    rets.sort()
    dds.sort()
    skipped_pct = round((total_skipped / max(1, total_seen)) * 100.0, 2)
    return {
        "capital_usd": cap,
        "runs": runs,
        "survival_rate_pct": round((survived / runs) * 100.0, 2),
        "median_return_pct": round(rets[len(rets) // 2], 2),
        "mc95_dd_pct": round(dds[min(len(dds) - 1, math.floor(0.95 * len(dds)))], 2),
        "mean_pf": round(sum(pfs) / len(pfs), 3),
        "mean_payoff": round(sum(payoffs) / len(payoffs), 3),
        "skipped_overrisk_pct": skipped_pct,
        "viable": skipped_pct < 25.0,
    }


def run_1000_monte_carlo_backtests(
    trades: Sequence[SimTrade],
    *,
    runs: int = 1000,
    seed: int = 2020,
    risk_per_trade_pct: float = 1.0,
    max_single_risk_pct: float = 2.5,
    strict_skip_small_acct: bool = True,
    tiers: tuple[float, ...] = (100.0, 500.0, 1000.0, 5000.0),
    risk_pct: float | None = None,
) -> dict[str, Any]:
    """Stratified Monte Carlo backtests evaluated separately per account tier."""
    eff_risk_pct = risk_per_trade_pct if risk_pct is None else risk_pct
    if len(trades) < 10:
        empty_tier = {
            "runs": runs,
            "survival_rate_pct": 0.0,
            "median_return_pct": 0.0,
            "mc95_dd_pct": 100.0,
            "mean_pf": 0.0,
            "mean_payoff": 0.0,
            "skipped_overrisk_pct": 0.0,
            "viable": False,
        }
        return {
            **empty_tier,
            "min_recommended_capital_usd": 0.0,
            "by_account_tier": {f"${int(c)}": dict(empty_tier, capital_usd=c) for c in tiers},
        }

    sl_dists = sorted(t.sl_dist for t in trades if t.sl_dist > 0)
    median_sl = sl_dists[len(sl_dists) // 2] if sl_dists else 5.0
    min_rec_cap = round(median_sl / 0.02, 2)

    by_tier: dict[str, dict[str, Any]] = {}
    for idx, cap in enumerate(tiers):
        lbl = f"${int(cap)}"
        by_tier[lbl] = _simulate_tier_mc(
            trades,
            cap,
            runs=runs,
            seed=seed + idx * 101,
            risk_pct=eff_risk_pct,
            max_single_risk_pct=max_single_risk_pct,
            strict_skip_small_acct=strict_skip_small_acct,
        )

    # Top-level summary mirrors standard $1000 tier for backward compatibility
    ref_tier = by_tier.get("$1000") or next(iter(by_tier.values()))
    return {
        "runs": runs,
        "survival_rate_pct": ref_tier["survival_rate_pct"],
        "median_return_pct": ref_tier["median_return_pct"],
        "mc95_dd_pct": ref_tier["mc95_dd_pct"],
        "mean_pf": ref_tier["mean_pf"],
        "mean_payoff": ref_tier["mean_payoff"],
        "skipped_overrisk_pct": ref_tier["skipped_overrisk_pct"],
        "min_recommended_capital_usd": min_rec_cap,
        "by_account_tier": by_tier,
    }


def _diagnose_and_refine(
    train_trades: Sequence[SimTrade],
    policy: HorizonPolicy,
    iteration: int,
    *,
    tried_modes: set[str] | None = None,
    timeframe: str = "15m",
) -> tuple[HorizonPolicy, str]:
    """Extract real failure modes from train trades and propose one unique bounded refinement."""
    cand = policy.copy()
    tried = tried_modes if tried_modes is not None else set()
    sid = policy.strategy_id.upper()
    tf_up = (timeframe or "").upper()

    if len(train_trades) < 12:
        next_c = round(max(58.0, cand.min_confluence - 4.0), 1)
        key = f"low_conf:{next_c}"
        if key not in tried:
            tried.add(key)
            cand.enforce_anti_mid_range = True
            cand.min_confluence = next_c
            return cand, f"Iter {iteration}: low train sample ({len(train_trades)}), relaxed confluence -> {cand.min_confluence:.0f}"
        tried.add(f"low_sample_noop:{iteration}")
        return cand, f"Iter {iteration}: low train sample ({len(train_trades)}), no further relaxation"

    m = compute_trade_metrics(train_trades)
    if (
        iteration == 1
        and m["payoff_ratio"] < 1.25
        and sid != "PIP_RANGE_SWEEP"
        and cand.tp1_r < 2.2
        and "payoff_step" not in tried
    ):
        tried.add("payoff_step")
        cand.tp1_r = round(min(2.2, cand.tp1_r + 0.2), 2)
        cand.tp2_r = round(max(cand.tp1_r + 0.6, cand.tp2_r + 0.2), 2)
        cand.tp3_r = round(max(cand.tp2_r + 0.6, cand.tp3_r + 0.3), 2)
        cand.min_be_r = round(min(1.6, max(1.0, cand.min_be_r + 0.15)), 2)
        return cand, f"Iter {iteration}: Payoff={m['payoff_ratio']:.2f}<1.25 -> TP1={cand.tp1_r}R, BE>={cand.min_be_r}R"

    hr_r: dict[int, list[float]] = {}
    sess_r: dict[str, list[float]] = {}
    for t in train_trades:
        hr_r.setdefault(t.utc_hour, []).append(t.net_r)
        sess_r.setdefault(t.session, []).append(t.net_r)

    losers_hi_mfe = [t for t in train_trades if t.net_r < 0 and t.mfe_r >= 1.0]
    base_mode = iteration % 8
    for offset in range(8):
        mode = (base_mode + offset) % 8
        if mode == 1:
            # TUNE_CONFLUENCE (70 -> 74 -> 78)
            for next_c in (74.0, 78.0):
                if cand.min_confluence < next_c - 1e-6 and f"conf:{next_c}" not in tried:
                    tried.add(f"conf:{next_c}")
                    cand.min_confluence = next_c
                    return cand, f"Iter {iteration}: raised min_confluence -> {cand.min_confluence:.1f}"
        elif mode == 2:
            # TUNE_SL_MULT (decoupled from MFE leak so every TF tests SL sizing cleanly!)
            if sid == "PIP_SWING":
                sl_grid = (1.35, 1.45, 1.65, 1.25)
            elif sid == "PIP_SCALP" and tf_up == "1M":
                sl_grid = (2.00, 2.80, 1.80, 2.40)
            elif sid == "PIP_SCALP":
                sl_grid = (1.40, 1.75, 1.25, 2.00)
            else:
                sl_grid = (1.25, 1.20, 1.45)
            for next_sl in sl_grid:
                if abs(cand.sl_atr_mult - next_sl) > 0.03 and f"sl:{next_sl}" not in tried:
                    tried.add(f"sl:{next_sl}")
                    cand.sl_atr_mult = next_sl
                    cand.max_sl_atr_cap = max(cand.max_sl_atr_cap, next_sl + 0.05)
                    return cand, f"Iter {iteration}: tuned sl_atr_mult -> {cand.sl_atr_mult:.2f}"
        elif mode == 3:
            # TUNE_PARTIAL_TP1 (0.25 -> 0.15 -> 0.0)
            if sid != "PIP_RANGE_SWEEP" and cand.partial_tp1_pct > 0.0:
                for next_p in (0.15, 0.0):
                    if cand.partial_tp1_pct > next_p + 1e-6 and f"partial:{next_p}" not in tried:
                        tried.add(f"partial:{next_p}")
                        cand.partial_tp1_pct = next_p
                        return cand, f"Iter {iteration}: tuned partial_tp1_pct -> {cand.partial_tp1_pct:.2f}"
        elif mode == 4:
            # TUNE_BLOCK_WORST_HOUR (NEVER on 1D/1W/1M)
            if tf_up in ("1D", "1W", "1M"):
                continue
            if len(cand.blocked_hours) < 4:
                worst = min(
                    (
                        (h, sum(rs), len(rs))
                        for h, rs in hr_r.items()
                        if len(rs) >= 8 and h not in cand.blocked_hours and f"hour:{h}" not in tried
                    ),
                    key=lambda x: x[1],
                    default=None,
                )
                if worst and worst[1] < -2.5:
                    tried.add(f"hour:{worst[0]}")
                    cand.blocked_hours.add(worst[0])
                    return cand, f"Iter {iteration}: blocked losing UTC hour {worst[0]:02d} (sumR={worst[1]:+.1f}, n={worst[2]})"
        elif mode == 5:
            # TUNE_ADX (PIP_SWING tests 14/16/18; others test 14/18/20)
            adx_grid = (14.0, 16.0, 18.0) if sid == "PIP_SWING" else (14.0, 18.0, 20.0)
            if sid != "PIP_RANGE_SWEEP" and cand.min_adx < adx_grid[-1]:
                for next_adx in adx_grid:
                    if cand.min_adx < next_adx - 1e-6 and f"adx:{next_adx}" not in tried:
                        tried.add(f"adx:{next_adx}")
                        cand.min_adx = next_adx
                        return cand, f"Iter {iteration}: raised min_adx filter -> {cand.min_adx:.0f}"
        elif mode == 6:
            # Adjust min_be_r on MFE leaks
            if len(losers_hi_mfe) >= 5 and sid != "PIP_RANGE_SWEEP" and cand.min_be_r < 1.60:
                for step in (0.15, 0.30):
                    next_be = round(min(1.60, cand.min_be_r + step), 2)
                    if next_be > cand.min_be_r + 1e-6 and f"be:{next_be}" not in tried:
                        tried.add(f"be:{next_be}")
                        cand.min_be_r = next_be
                        return cand, f"Iter {iteration}: MFE leak ({len(losers_hi_mfe)} losers hit >=1R) -> min_be_r={cand.min_be_r}R"
        elif mode == 7:
            # Block worst losing session (never block both LONDON and NEWYORK)
            if len(cand.blocked_sessions) < 1:
                worst_s = min(
                    (
                        (ss, sum(rs), len(rs))
                        for ss, rs in sess_r.items()
                        if len(rs) >= 15
                        and ss not in cand.blocked_sessions
                        and f"sess:{ss}" not in tried
                        and not (
                            ss in ("LONDON", "NEWYORK")
                            and any(b in ("LONDON", "NEWYORK") for b in cand.blocked_sessions)
                        )
                    ),
                    key=lambda x: x[1],
                    default=None,
                )
                if worst_s and worst_s[1] < -4.0:
                    tried.add(f"sess:{worst_s[0]}")
                    cand.blocked_sessions.add(worst_s[0])
                    return cand, f"Iter {iteration}: blocked losing session {worst_s[0]} (sumR={worst_s[1]:+.1f}, n={worst_s[2]})"
        else:
            # mode == 0: Extend runner targets (TP1 +0.2 up to 2.0, TP2/TP3 +0.3)
            if sid != "PIP_RANGE_SWEEP":
                if cand.tp1_r < 2.0 - 1e-6:
                    next_tp1 = round(min(2.0, cand.tp1_r + 0.2), 2)
                    next_tp2 = round(max(next_tp1 + 0.6, cand.tp2_r + 0.3), 2)
                    next_tp3 = round(max(next_tp2 + 0.6, cand.tp3_r + 0.3), 2)
                    key = f"targets:{next_tp1}:{next_tp2}"
                    if key not in tried:
                        tried.add(key)
                        cand.tp1_r = next_tp1
                        cand.tp2_r = next_tp2
                        cand.tp3_r = next_tp3
                        return cand, f"Iter {iteration}: extended targets TP1={cand.tp1_r}R / TP2={cand.tp2_r}R / TP3={cand.tp3_r}R"
                elif cand.tp2_r < 3.4 - 1e-6:
                    next_tp2 = round(min(3.4, cand.tp2_r + 0.3), 2)
                    next_tp3 = round(max(next_tp2 + 0.6, min(4.5, cand.tp3_r + 0.3)), 2)
                    key = f"targets_r:{next_tp2}:{next_tp3}"
                    if key not in tried:
                        tried.add(key)
                        cand.tp2_r = next_tp2
                        cand.tp3_r = next_tp3
                        return cand, f"Iter {iteration}: extended runners TP2={cand.tp2_r}R / TP3={cand.tp3_r}R"
            else:
                next_p = round(min(0.80, cand.partial_tp1_pct + 0.05), 2)
                key = f"range_partial:{next_p}"
                if next_p > cand.partial_tp1_pct + 1e-6 and key not in tried:
                    tried.add(key)
                    cand.partial_tp1_pct = next_p
                    return cand, f"Iter {iteration}: tuned range partial_tp1_pct -> {cand.partial_tp1_pct:.2f}"

    if cand.max_sl_atr_cap > 1.20:
        next_cap = round(max(1.15, cand.max_sl_atr_cap - 0.10), 2)
        key = f"slcap:{next_cap}"
        if key not in tried:
            tried.add(key)
            cand.max_sl_atr_cap = next_cap
            return cand, f"Iter {iteration}: tightened max_sl_atr_cap -> {cand.max_sl_atr_cap:.2f}"

    tried.add(f"exhausted:{iteration}")
    return cand, f"Iter {iteration}: no untried refinement remaining (exhausted)"


def _score_val(m: dict[str, Any]) -> float:
    if m["trades"] < 12:
        return -1000.0
    payoff_bonus = min(2.5, m["payoff_ratio"]) * 16.0
    pf_bonus = min(3.0, m["profit_factor"]) * 38.0
    dd_pen = (m["max_dd_r"] * 0.7) + (max(0.0, m["max_dd_r"] - 12.0) * 1.8)
    return pf_bonus + payoff_bonus + (m["expectancy_r"] * 45.0) - dd_pen


def _joint_selection_score(train_m: dict[str, Any], val_m: dict[str, Any]) -> float:
    return 0.50 * _score_val(train_m) + 0.50 * _score_val(val_m)


def _passes_dual_pf(train_m: dict[str, Any], val_m: dict[str, Any], min_pf: float = 1.05) -> bool:
    return (
        float(train_m.get("profit_factor", 0.0)) >= min_pf
        and float(val_m.get("profit_factor", 0.0)) >= min_pf
        and int(train_m.get("trades", 0)) >= 20
        and int(val_m.get("trades", 0)) >= 10
    )


def _should_accept_candidate(
    cand_tr: dict[str, Any],
    cand_val: dict[str, Any],
    cand_joint: float,
    best_tr: dict[str, Any],
    best_val: dict[str, Any],
    best_joint: float,
    min_train_trades: int,
    min_val_trades: int,
) -> bool:
    if cand_val["trades"] < min_val_trades or cand_tr["trades"] < min_train_trades:
        return False
    cand_dual = _passes_dual_pf(cand_tr, cand_val)
    best_dual = _passes_dual_pf(best_tr, best_val)
    if cand_dual and not best_dual:
        return True
    if best_dual and not cand_dual:
        return False
    train_guard = (cand_tr["profit_factor"] >= 1.05) if (best_tr["profit_factor"] >= 1.05) else (cand_tr["profit_factor"] >= best_tr["profit_factor"])
    val_guard = (cand_val["profit_factor"] >= 1.05) if (best_val["profit_factor"] >= 1.05) else (cand_val["profit_factor"] >= best_val["profit_factor"])
    return bool(cand_joint > best_joint + 0.25 and train_guard and val_guard)


def evaluate_graduation_gates(
    timeframe: str,
    coverage_days: int,
    total_bars: int,
    holdout_metrics: dict[str, Any],
    cost_15x_metrics: dict[str, Any],
    best_train_metrics: dict[str, Any],
    best_val_metrics: dict[str, Any],
    mc_1k: dict[str, Any],
) -> tuple[bool, list[str]]:
    """Evaluate all 8 locked quantitative gates + mandatory data_coverage gate."""
    failed: list[str] = []
    if holdout_metrics["trades"] < 20:
        failed.append("holdout_trades>=20")
    if holdout_metrics["payoff_ratio"] < 1.15:
        failed.append("holdout_payoff>=1.15")
    if holdout_metrics["profit_factor"] < 1.25:
        failed.append("holdout_pf>=1.25")
    if holdout_metrics["expectancy_r"] <= 0.10:
        failed.append("holdout_exp>0.10")
    if cost_15x_metrics["profit_factor"] < 1.15:
        failed.append("cost_1_5x_pf>=1.15")
    if best_val_metrics["profit_factor"] < 1.05:
        failed.append("val_pf>=1.05")
    if best_train_metrics["profit_factor"] < 1.05:
        failed.append("train_pf>=1.05")
    if mc_1k["mc95_dd_pct"] >= 20.0:
        failed.append("mc95_dd_1000<20.0")
    req_days = MIN_COVERAGE_DAYS.get(timeframe, 1460)
    req_bars = MIN_BARS_COVERAGE.get(timeframe, 0)
    if coverage_days < req_days or (req_bars > 0 and total_bars < req_bars):
        failed.append("data_coverage")
    return (len(failed) == 0), failed


def train_horizon_iterative(
    strategy_id: str,
    bars: list[Bar],
    *,
    oil_bars: list[Bar] | None = None,
    runs: int = 1000,
    max_iterations: int = 10,
    spread_usd: float = 0.28,
    max_hold_bars: int = 96,
    symbol: str = "XAUUSD",
    timeframe: str | None = None,
    max_bars: int = 120_000,
    enable_v5_entry_engine: bool = False,
    precomputed_feats: list[QuantFeatureBar] | None = None,
) -> dict[str, Any]:
    """Run iterative diagnosis->refinement->retest (max 10 iterations) + Stratified MC 1,000 + locked holdout."""
    work_bars = bars[-max_bars:] if (max_bars > 0 and len(bars) > max_bars) else bars
    sid = strategy_id.upper()
    eff_tf = timeframe or ("5m" if sid == "PIP_SCALP" else ("4H" if sid == "PIP_SWING" else "15m"))
    feats = precomputed_feats if precomputed_feats is not None else extract_quant_features(work_bars, oil_bars=oil_bars)
    if len(feats) < 220:
        return {
            "strategy_id": sid,
            "timeframe": eff_tf,
            "status": "INSUFFICIENT_DATA",
            "bars": len(work_bars),
            "features": len(feats),
            "graduation_passed": False,
        }

    span_start = feats[0].ts_ms
    span_end = feats[-1].ts_ms
    if eff_tf == "1m" and span_start < TS_2023_H2_START_MS and span_end > TS_2025_MAR_START_MS:
        val_start = TS_2024_H2_START_MS
        holdout_start = TS_2025_MAR_START_MS
    elif span_start < TS_2024_START_MS and span_end > TS_2025_START_MS:
        val_start = TS_2024_START_MS
        holdout_start = TS_2025_START_MS
    else:
        val_start = feats[int(len(feats) * 0.60)].ts_ms
        holdout_start = feats[int(len(feats) * 0.80)].ts_ms

    if sid == "PIP_SCALP":
        if (eff_tf or "").lower() == "1m":
            policy = HorizonPolicy(sid, sl_atr_mult=2.40, tp1_r=1.80, tp2_r=2.80, tp3_r=4.00, min_be_r=1.35, partial_tp1_pct=0.0, max_sl_atr_cap=3.00, enable_v5_entry_engine=enable_v5_entry_engine)
        else:
            policy = HorizonPolicy(sid, sl_atr_mult=1.55, tp1_r=1.75, tp2_r=2.70, tp3_r=3.80, min_be_r=1.30, partial_tp1_pct=0.15, max_sl_atr_cap=2.00, enable_v5_entry_engine=enable_v5_entry_engine)
    elif sid == "PIP_SWING":
        policy = HorizonPolicy(sid, sl_atr_mult=1.55, max_sl_atr_cap=1.65, tp1_r=2.00, tp2_r=3.00, tp3_r=4.20, min_be_r=1.35, partial_tp1_pct=0.25, min_confluence=70.0, enable_v5_entry_engine=enable_v5_entry_engine)
    elif sid == "PIP_RANGE_SWEEP":
        policy = HorizonPolicy(sid, sl_atr_mult=1.25, tp1_r=0.90, tp2_r=1.50, tp3_r=1.60, min_be_r=0.85, partial_tp1_pct=0.70, max_sl_atr_cap=1.25, enforce_anti_mid_range=False, enable_v5_entry_engine=enable_v5_entry_engine)
    else:
        policy = HorizonPolicy(sid, sl_atr_mult=1.35, max_sl_atr_cap=1.40, tp1_r=1.70, tp2_r=2.60, tp3_r=3.60, min_be_r=1.30, partial_tp1_pct=0.25, min_confluence=70.0, enable_v5_entry_engine=enable_v5_entry_engine)

    baseline_train = simulate_horizon(feats, policy, spread_usd=spread_usd, max_hold_bars=max_hold_bars, symbol=symbol, timeframe=eff_tf, end_ts_ms=val_start)
    baseline_val = simulate_horizon(feats, policy, spread_usd=spread_usd, max_hold_bars=max_hold_bars, symbol=symbol, timeframe=eff_tf, start_ts_ms=val_start, end_ts_ms=holdout_start)
    best_policy = policy.copy()
    best_train_metrics = compute_trade_metrics(baseline_train)
    best_val_metrics = compute_trade_metrics(baseline_val)
    best_val_score = _score_val(best_val_metrics)
    best_joint_score = _joint_selection_score(best_train_metrics, best_val_metrics)
    best_train_trades = baseline_train
    best_val_trades = baseline_val
    min_val_trades = max(12, int(best_val_metrics["trades"] * 0.55))
    min_train_trades = max(25, int(best_train_metrics["trades"] * 0.50))

    iteration_log: list[dict[str, Any]] = [{
        "iteration": 0,
        "action": "Baseline V3 policy",
        "accepted": True,
        "train": best_train_metrics,
        "val": best_val_metrics,
        "val_score": round(best_val_score, 2),
        "joint_score": round(best_joint_score, 2),
    }]

    no_improve = 0
    tried_actions: set[str] = set()
    for it in range(1, max(1, min(12, max_iterations)) + 1):
        cand_policy, action = _diagnose_and_refine(
            best_train_trades,
            best_policy,
            it,
            tried_modes=tried_actions,
            timeframe=eff_tf,
        )
        if "(exhausted)" in action:
            iteration_log.append({
                "iteration": it,
                "action": action,
                "accepted": False,
                "train": best_train_metrics,
                "val": best_val_metrics,
                "val_score": round(best_val_score, 2),
                "joint_score": round(best_joint_score, 2),
            })
            break
        cand_train = simulate_horizon(feats, cand_policy, spread_usd=spread_usd, max_hold_bars=max_hold_bars, symbol=symbol, timeframe=eff_tf, end_ts_ms=val_start)
        cand_val = simulate_horizon(feats, cand_policy, spread_usd=spread_usd, max_hold_bars=max_hold_bars, symbol=symbol, timeframe=eff_tf, start_ts_ms=val_start, end_ts_ms=holdout_start)
        tr_m = compute_trade_metrics(cand_train)
        val_m = compute_trade_metrics(cand_val)
        val_s = _score_val(val_m)
        joint_s = _joint_selection_score(tr_m, val_m)
        accepted = _should_accept_candidate(
            tr_m,
            val_m,
            joint_s,
            best_train_metrics,
            best_val_metrics,
            best_joint_score,
            min_train_trades,
            min_val_trades,
        )
        iteration_log.append({
            "iteration": it,
            "action": action,
            "accepted": accepted,
            "train": tr_m,
            "val": val_m,
            "val_score": round(val_s, 2),
            "joint_score": round(joint_s, 2),
        })
        if accepted:
            best_policy = cand_policy
            best_train_metrics = tr_m
            best_val_metrics = val_m
            best_val_score = val_s
            best_joint_score = joint_s
            best_train_trades = cand_train
            best_val_trades = cand_val
            no_improve = 0
        else:
            no_improve += 1
            if no_improve >= 6:
                break

    holdout_trades_raw = simulate_horizon(feats, best_policy, spread_usd=spread_usd, max_hold_bars=max_hold_bars, symbol=symbol, timeframe=eff_tf, start_ts_ms=holdout_start)
    holdout_raw_metrics = compute_trade_metrics(holdout_trades_raw)

    # Phase 4: Fit MetaVetoFilter strictly on Train, select threshold strictly on Val, evaluate locked on Holdout
    mv = MetaVetoFilter(c_reg=0.5)
    mv_report = mv.fit_and_validate(
        [t.entry_features for t in best_train_trades if t.entry_features],
        [t.net_r for t in best_train_trades if t.entry_features],
        [t.entry_features for t in best_val_trades if t.entry_features],
        [t.net_r for t in best_val_trades if t.entry_features],
        [t.entry_features for t in holdout_trades_raw if t.entry_features],
        [t.net_r for t in holdout_trades_raw if t.entry_features],
        min_train_samples=(30 if eff_tf == "4H" else 40),
    )
    best_train_raw_metrics = best_train_metrics
    best_val_raw_metrics = best_val_metrics
    if mv.enabled:
        filt_train = [t for t in best_train_trades if not t.entry_features or mv.allow(t.entry_features)[0]]
        filt_val = [t for t in best_val_trades if not t.entry_features or mv.allow(t.entry_features)[0]]
        best_train_metrics = compute_trade_metrics(filt_train)
        best_val_metrics = compute_trade_metrics(filt_val)
        holdout_trades = [t for t in holdout_trades_raw if not t.entry_features or mv.allow(t.entry_features)[0]]
        holdout_metrics = compute_trade_metrics(holdout_trades)
        oos_combined_raw = simulate_horizon(feats, best_policy, spread_usd=spread_usd, max_hold_bars=max_hold_bars, symbol=symbol, timeframe=eff_tf, start_ts_ms=val_start)
        oos_combined = [t for t in oos_combined_raw if not t.entry_features or mv.allow(t.entry_features)[0]]
        raw_15x = simulate_horizon(feats, best_policy, spread_usd=spread_usd * 1.5, commission_pts=0.11, slippage_pts=0.15, max_hold_bars=max_hold_bars, symbol=symbol, timeframe=eff_tf, start_ts_ms=holdout_start)
        filt_15x = [t for t in raw_15x if not t.entry_features or mv.allow(t.entry_features)[0]]
        raw_06x = simulate_horizon(feats, best_policy, spread_usd=spread_usd * 0.6, commission_pts=0.05, slippage_pts=0.0, max_hold_bars=max_hold_bars, symbol=symbol, timeframe=eff_tf, start_ts_ms=holdout_start)
        filt_06x = [t for t in raw_06x if not t.entry_features or mv.allow(t.entry_features)[0]]
        cost_scenarios = {
            "raw": compute_trade_metrics(filt_06x),
            "base": holdout_metrics,
            "pessimistic_15x": compute_trade_metrics(filt_15x),
        }
    else:
        holdout_trades = holdout_trades_raw
        holdout_metrics = holdout_raw_metrics
        oos_combined = simulate_horizon(feats, best_policy, spread_usd=spread_usd, max_hold_bars=max_hold_bars, symbol=symbol, timeframe=eff_tf, start_ts_ms=val_start)
        cost_scenarios = {
            "raw": compute_trade_metrics(simulate_horizon(feats, best_policy, spread_usd=spread_usd * 0.6, commission_pts=0.05, slippage_pts=0.0, max_hold_bars=max_hold_bars, symbol=symbol, timeframe=eff_tf, start_ts_ms=holdout_start)),
            "base": holdout_metrics,
            "pessimistic_15x": compute_trade_metrics(simulate_horizon(feats, best_policy, spread_usd=spread_usd * 1.5, commission_pts=0.11, slippage_pts=0.15, max_hold_bars=max_hold_bars, symbol=symbol, timeframe=eff_tf, start_ts_ms=holdout_start)),
        }

    mc = run_1000_monte_carlo_backtests(oos_combined, runs=runs, seed=2020 + hash(f"{sid}:{eff_tf}") % 997)
    mc_1k = (mc.get("by_account_tier") or {}).get("$1000", mc)

    coverage_days = int((work_bars[-1].ts_ms - work_bars[0].ts_ms) // 86_400_000) if len(work_bars) >= 2 else 0
    bar_count = len(work_bars)
    graduation_passed, failed_gates = evaluate_graduation_gates(
        eff_tf,
        coverage_days,
        bar_count,
        holdout_metrics,
        cost_scenarios["pessimistic_15x"],
        best_train_metrics,
        best_val_metrics,
        mc_1k,
    )

    best_policy_dict = best_policy.to_dict()
    best_policy_dict["meta_veto_state"] = mv.to_dict()

    date_from = datetime.datetime.fromtimestamp(work_bars[0].ts_ms / 1000.0, tz=datetime.timezone.utc).strftime("%Y-%m-%d")
    date_to = datetime.datetime.fromtimestamp(work_bars[-1].ts_ms / 1000.0, tz=datetime.timezone.utc).strftime("%Y-%m-%d")

    entry_path_breakdown: dict[str, int] = {}
    for tr in holdout_trades:
        entry_path_breakdown[tr.setup] = entry_path_breakdown.get(tr.setup, 0) + 1

    if precomputed_feats is None:
        del feats
        gc.collect()

    return {
        "strategy_id": sid,
        "timeframe": eff_tf,
        "bars_used": bar_count,
        "total_bars": bar_count,
        "coverage_days": coverage_days,
        "date_from": date_from,
        "date_to": date_to,
        "status": "COMPLETED",
        "mode_recommendation": "LIVE" if graduation_passed else "SHADOW",
        "graduation_passed": graduation_passed,
        "failed_gates": failed_gates,
        "best_policy": best_policy_dict,
        "meta_veto": mv_report,
        "iterations_run": len(iteration_log) - 1,
        "iteration_log": iteration_log,
        "baseline_train": iteration_log[0]["train"],
        "best_train": best_train_metrics,
        "best_train_raw": best_train_raw_metrics,
        "baseline_val": iteration_log[0]["val"],
        "best_val": best_val_metrics,
        "best_val_raw": best_val_raw_metrics,
        "locked_holdout": holdout_metrics,
        "locked_holdout_raw": holdout_raw_metrics,
        "cost_scenarios": cost_scenarios,
        "monte_carlo_1000": mc,
        "entry_path_breakdown": entry_path_breakdown,
    }


def _norm_ab_metrics(res: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], float, bool]:
    """Normalize either trainer result dict or spec-shaped dict for _compute_oos_score/_select_ab_winner."""
    is_live = (
        bool(res.get("graduation_passed", False))
        or str(res.get("status", "")).upper() == "LIVE"
        or str(res.get("mode_recommendation", "")).upper() == "LIVE"
    ) and len(res.get("failed_gates", [])) == 0
    val = res.get("val") if isinstance(res.get("val"), dict) else (res.get("best_val") or {})
    holdout = res.get("holdout") if isinstance(res.get("holdout"), dict) else (res.get("locked_holdout") or {})
    if isinstance(res.get("holdout_cost_1_5x"), dict):
        c15 = res["holdout_cost_1_5x"]
    else:
        c15 = (res.get("cost_scenarios") or {}).get("pessimistic_15x") or {}
    if isinstance(res.get("mc_1000"), dict) and "dd_95_pct" in res["mc_1000"]:
        mc_dd = float(res["mc_1000"]["dd_95_pct"])
    else:
        mc_dd = float((res.get("monte_carlo_1000") or {}).get("mc95_dd_pct", 100.0))
    return val, holdout, c15, mc_dd, is_live


def _compute_oos_score(res: dict[str, Any]) -> float:
    val, holdout, c15, mc95_dd, _is_live = _norm_ab_metrics(res)
    cost_15_pf = float(c15.get("profit_factor", 0.0))
    val_pf = float(val.get("profit_factor", 0.0))
    net_r = float(holdout.get("net_r", 0.0))
    max_dd_r = max(1.0, float(holdout.get("max_drawdown_r", holdout.get("max_dd_r", 1.0))))
    calmar_r = min(3.0, max(0.0, net_r / max_dd_r))
    return (0.45 * cost_15_pf) + (0.25 * val_pf) + (0.30 * calmar_r) - (mc95_dd / 100.0)


def _select_ab_winner(v4_res: dict[str, Any], v5_res: dict[str, Any]) -> tuple[str, str]:
    v4_val_d, v4_ho, v4_c15_d, v4_mc, v4_live = _norm_ab_metrics(v4_res)
    v5_val_d, v5_ho, v5_c15_d, v5_mc, v5_live = _norm_ab_metrics(v5_res)

    if not v5_live:
        return "V4", "v5_failed_locked_gates"
    if not v4_live and v5_live:
        return "V5", "v5_graduated_where_v4_shadow"

    # Both passed all 9 locked gates (including train_pf >= 1.05 & val_pf >= 1.05).
    # NEVER compare in-sample Train PF; judge strictly on Out-of-Sample robustness.
    v4_trades = int(v4_ho.get("trades", 0))
    v5_trades = int(v5_ho.get("trades", 0))
    if v5_trades < max(20, int(0.75 * v4_trades)):
        return "V4", f"v5_trade_starvation ({v5_trades} < 75% of {v4_trades})"

    v4_c15 = float(v4_c15_d.get("profit_factor", 0.0))
    v5_c15 = float(v5_c15_d.get("profit_factor", 0.0))
    v4_val = float(v4_val_d.get("profit_factor", 0.0))
    v5_val = float(v5_val_d.get("profit_factor", 0.0))

    # Hard OOS degradation guards
    if v5_mc > v4_mc + 0.5:
        return "V4", f"v5_worse_mc95_dd ({v5_mc:.2f}% > {v4_mc:.2f}%)"
    if v5_val < v4_val * 0.95:
        return "V4", f"v5_worse_val_pf ({v5_val:.3f} < 95% of {v4_val:.3f})"
    if v5_c15 < v4_c15 - 0.02:
        return "V4", f"v5_worse_cost_1_5x_pf ({v5_c15:.3f} < {v4_c15:.3f})"

    v4_score = _compute_oos_score(v4_res)
    v5_score = _compute_oos_score(v5_res)
    if v5_score >= v4_score:
        return "V5", f"v5_oos_superior ({v5_score:.3f} >= {v4_score:.3f})"
    return "V4", f"v4_oos_superior ({v4_score:.3f} > {v5_score:.3f})"


def train_horizon_ab_v5(
    strategy_id: str,
    bars: list[Bar],
    *,
    oil_bars: list[Bar] | None = None,
    runs: int = 1000,
    max_iterations: int = 12,
    spread_usd: float = 0.28,
    max_hold_bars: int = 96,
    symbol: str = "XAUUSD",
    timeframe: str | None = None,
    max_bars: int = 0,
) -> dict[str, Any]:
    """Compare V4 (enable_v5_entry_engine=False) vs V5.1 (True) strictly on Out-of-Sample robustness."""
    work_bars = bars[-max_bars:] if (max_bars > 0 and len(bars) > max_bars) else bars
    feats = extract_quant_features(work_bars, oil_bars=oil_bars)
    if len(feats) < 220:
        return {
            "strategy_id": strategy_id.upper(),
            "timeframe": timeframe or "15m",
            "status": "INSUFFICIENT_DATA",
            "bars": len(work_bars),
            "graduation_passed": False,
        }

    v4_res = train_horizon_iterative(
        strategy_id,
        work_bars,
        oil_bars=oil_bars,
        runs=runs,
        max_iterations=max_iterations,
        spread_usd=spread_usd,
        max_hold_bars=max_hold_bars,
        symbol=symbol,
        timeframe=timeframe,
        max_bars=0,
        enable_v5_entry_engine=False,
        precomputed_feats=feats,
    )
    v5_res = train_horizon_iterative(
        strategy_id,
        work_bars,
        oil_bars=oil_bars,
        runs=runs,
        max_iterations=max_iterations,
        spread_usd=spread_usd,
        max_hold_bars=max_hold_bars,
        symbol=symbol,
        timeframe=timeframe,
        max_bars=0,
        enable_v5_entry_engine=True,
        precomputed_feats=feats,
    )

    del feats
    gc.collect()

    v4_pass = bool(v4_res.get("graduation_passed", False))
    v5_pass = bool(v5_res.get("graduation_passed", False))
    v4_mc_dd = float((v4_res.get("monte_carlo_1000") or {}).get("mc95_dd_pct", 100.0))
    v5_mc_dd = float((v5_res.get("monte_carlo_1000") or {}).get("mc95_dd_pct", 100.0))
    v4_oos = round(_compute_oos_score(v4_res), 4)
    v5_oos = round(_compute_oos_score(v5_res), 4)

    selected_ver, sel_reason = _select_ab_winner(v4_res, v5_res)
    use_v5 = selected_ver == "V5"

    chosen = dict(v5_res if use_v5 else v4_res)
    chosen["selected_engine"] = selected_ver
    chosen["selected_version"] = selected_ver
    chosen["selection_reason"] = sel_reason
    chosen["v4_oos_score"] = v4_oos
    chosen["v5_oos_score"] = v5_oos
    chosen["ab_v4_vs_v5"] = {
        "selected": selected_ver,
        "selected_version": selected_ver,
        "reason": sel_reason,
        "selection_reason": sel_reason,
        "v4_oos_score": v4_oos,
        "v5_oos_score": v5_oos,
        "v4": {
            "graduation_passed": v4_pass,
            "failed_gates": v4_res.get("failed_gates", []),
            "train": v4_res.get("best_train"),
            "val": v4_res.get("best_val"),
            "holdout": v4_res.get("locked_holdout"),
            "cost_15x": (v4_res.get("cost_scenarios") or {}).get("pessimistic_15x"),
            "mc95_dd_pct": v4_mc_dd,
            "oos_score": v4_oos,
            "entry_path_breakdown": v4_res.get("entry_path_breakdown", {}),
        },
        "v5": {
            "graduation_passed": v5_pass,
            "failed_gates": v5_res.get("failed_gates", []),
            "train": v5_res.get("best_train"),
            "val": v5_res.get("best_val"),
            "holdout": v5_res.get("locked_holdout"),
            "cost_15x": (v5_res.get("cost_scenarios") or {}).get("pessimistic_15x"),
            "mc95_dd_pct": v5_mc_dd,
            "oos_score": v5_oos,
            "entry_path_breakdown": v5_res.get("entry_path_breakdown", {}),
        },
    }
    return chosen
