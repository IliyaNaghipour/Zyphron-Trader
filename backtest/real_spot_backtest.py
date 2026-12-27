"""Strict Causal Combined Backtest (2021->Now): PIP_UNIFIED (15m) + PIP_SCALP (5m) + Anti-Hedge + Empirical Gating."""
from __future__ import annotations

import datetime
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from backtest.parity_check import load_ohlcv_csv
from backtest.unified_calibrator import _score_r, estimate_trade_cost_pts
from core.house_money import HouseMoneyManager
from core.models import Bar
from core.portfolio_risk import compute_real_be_buffer, is_position_risk_free
from core.quant_brain.feature_engine import extract_quant_features
from core.quant_brain.scalp_strategy import GoldScalpStrategy
from core.quant_brain.unified_strategy import UnifiedConfluenceStrategy
from scripts.fetch_2022_now_gold import resolve_historical_5m_csv, resolve_historical_csv
from storage import repositories as repo
from storage.db import Database


@dataclass(slots=True)
class _SimPos:
    engine: str
    direction: int
    entry: float
    sl: float
    cur_sl: float
    tp1: float
    tp2: float
    tp3: float
    be_lock: float
    sl_dist: float
    open_ts_ms: int
    session: str
    regime: str
    setup: str
    max_hold_ts_ms: int
    tp1_hit: bool = False
    tp2_hit: bool = False
    lots: float = 0.01
    atr14: float = 0.0


@dataclass(slots=True)
class _SimPending:
    engine: str
    direction: int
    limit_price: float
    sl: float
    tp1: float
    tp2: float
    tp3: float
    be_lock: float
    sl_dist: float
    created_ts_ms: int
    expires_ts_ms: int
    session: str
    regime: str
    setup: str
    atr14: float = 0.0


def _sim_bar_trade(
    bars: list[Bar],
    idx: int,
    direction: int,
    entry: float,
    sl: float,
    tp1: float,
    tp2: float,
    tp3: float,
    be_lock_price: float,
    spread_comm_usd: float = 0.36,
    max_hold: int = 96,
) -> tuple[float, str, int]:
    """Legacy single-trade simulator kept for backward compatibility and before/after baseline comparison."""
    sl_dist = abs(entry - sl)
    if sl_dist <= 0:
        return 0.0, "NONE", idx
    cur_sl = sl
    tp1_hit = False
    tp2_hit = False
    cost_r = spread_comm_usd / sl_dist
    end = min(len(bars), idx + 1 + max_hold)
    for j in range(idx + 1, end):
        b = bars[j]
        if direction == 1:
            if b.low <= cur_sl:
                tag = "LOCK_TP1" if tp2_hit else ("RISK_FREE" if tp1_hit else "SL")
                return ((cur_sl - entry) / sl_dist) - cost_r, tag, j
            if not tp1_hit and b.high >= tp1:
                tp1_hit = True
                cur_sl = max(cur_sl, be_lock_price)
            if tp1_hit and not tp2_hit and b.high >= tp2:
                tp2_hit = True
                cur_sl = max(cur_sl, tp1)
            if b.high >= tp3:
                return ((tp3 - entry) / sl_dist) - cost_r, "TP3", j
        else:
            if b.high >= cur_sl:
                tag = "LOCK_TP1" if tp2_hit else ("RISK_FREE" if tp1_hit else "SL")
                return ((entry - cur_sl) / sl_dist) - cost_r, tag, j
            if not tp1_hit and b.low <= tp1:
                tp1_hit = True
                cur_sl = min(cur_sl, be_lock_price)
            if tp1_hit and not tp2_hit and b.low <= tp2:
                tp2_hit = True
                cur_sl = min(cur_sl, tp1)
            if b.low <= tp3:
                return ((entry - tp3) / sl_dist) - cost_r, "TP3", j
    rem = ((bars[end - 1].close - entry) * direction) / sl_dist
    return rem - cost_r, "TIME", end - 1


def _split_metrics(events: list[dict[str, Any]]) -> dict[str, Any]:
    if not events:
        return {"trades": 0, "win_rate_pct": 0.0, "profit_factor": 0.0, "net_r": 0.0, "expectancy_r": 0.0, "h1_pf": 0.0, "h2_pf": 0.0}
    rs = [float(e["r"]) for e in events]
    pf, wr, net = _score_r(rs)
    mid = len(rs) // 2
    pf1, wr1, _ = _score_r(rs[:mid]) if mid > 0 else (0.0, 0.0, 0.0)
    pf2, wr2, _ = _score_r(rs[mid:]) if mid < len(rs) else (0.0, 0.0, 0.0)
    return {
        "trades": len(rs),
        "win_rate_pct": wr,
        "profit_factor": pf,
        "net_r": net,
        "expectancy_r": round(sum(rs) / len(rs), 4),
        "h1_pf": pf1,
        "h1_wr": wr1,
        "h2_pf": pf2,
        "h2_wr": wr2,
    }


def _year_breakdown(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_yr: dict[int, list[float]] = {}
    for e in events:
        yr = datetime.datetime.fromtimestamp(e["exit_ts_ms"] / 1000.0, datetime.timezone.utc).year
        by_yr.setdefault(yr, []).append(float(e["r"]))
    out: list[dict[str, Any]] = []
    for yr in sorted(by_yr.keys()):
        rs = by_yr[yr]
        pf, wr, net = _score_r(rs)
        out.append({
            "year": yr,
            "trades": len(rs),
            "win_rate_pct": wr,
            "profit_factor": pf,
            "net_r": net,
            "expectancy_r": round(sum(rs) / max(1, len(rs)), 4),
        })
    return out


def build_empirical_gating_profile(
    events: Sequence[dict[str, Any]],
    min_trades: int = 25,
) -> dict[str, Any]:
    """Compute strictly empirical session/regime matrix & auto-shadow keys where OOS PF < 1.0."""
    buckets: dict[str, list[float]] = {}
    sess_buckets: dict[str, list[float]] = {}
    for e in events:
        eng = str(e.get("engine") or "NORMAL_15M")
        sess = str(e.get("session") or "UNKNOWN")
        reg = str(e.get("regime") or "UNKNOWN")
        r = float(e.get("r", 0.0))
        buckets.setdefault(f"{eng}|{sess}|{reg}", []).append(r)
        sess_buckets.setdefault(f"{eng}|{sess}|*", []).append(r)

    matrix: list[dict[str, Any]] = []
    auto_shadow_keys: dict[str, dict[str, Any]] = {}
    session_hit_rates: dict[str, dict[str, Any]] = {}

    for key, rs in sorted(buckets.items()):
        eng, sess, reg = key.split("|", 2)
        pf, wr, net = _score_r(rs)
        exp_r = round(sum(rs) / max(1, len(rs)), 4)
        status = "AUTO_SHADOW" if (len(rs) >= min_trades and (pf < 1.0 or exp_r <= 0.0)) else "LIVE"
        row = {
            "key": key,
            "engine": eng,
            "session": sess,
            "regime": reg,
            "trades": len(rs),
            "win_rate_pct": wr,
            "profit_factor": pf,
            "net_r": net,
            "expectancy_r": exp_r,
            "status": status,
        }
        matrix.append(row)
        if status == "AUTO_SHADOW":
            auto_shadow_keys[key] = row

    for key, rs in sorted(sess_buckets.items()):
        eng, sess, _ = key.split("|", 2)
        pf, wr, net = _score_r(rs)
        exp_r = round(sum(rs) / max(1, len(rs)), 4)
        session_hit_rates[f"{eng}:{sess}"] = {
            "trades": len(rs),
            "win_rate_pct": wr,
            "profit_factor": pf,
            "net_r": net,
            "expectancy_r": exp_r,
        }
        if len(rs) >= min_trades and (pf < 0.92 or exp_r < -0.04):
            auto_shadow_keys[key] = {
                "key": key,
                "engine": eng,
                "session": sess,
                "regime": "*",
                "trades": len(rs),
                "win_rate_pct": wr,
                "profit_factor": pf,
                "net_r": net,
                "expectancy_r": exp_r,
                "status": "AUTO_SHADOW",
            }

    return {
        "updated_utc": int(time.time()),
        "min_trades_threshold": min_trades,
        "matrix": matrix,
        "auto_shadow_keys": auto_shadow_keys,
        "session_hit_rates": session_hit_rates,
    }


def _simulate_combined_causal(
    bars_15m: list[Bar],
    bars_5m: list[Bar],
    feats_15m: list[Any],
    feats_5m: list[Any],
    enforce_anti_hedge: bool = True,
    require_rf_pyramid: bool = True,
    start_equity: float = 200.0,
    spread_comm_usd: float = 0.36,
    max_concurrent: int = 2,
    shared_cooldown_ms: int = 300_000,
    limit_ttl_ms: int = 600_000,
    symbol: str = "XAUUSD",
    mtf_mode: str = "STRICT",
    use_dynamic_cost: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run strictly chronological event-driven simulation on a single shared account."""
    uni = UnifiedConfluenceStrategy(min_confluence_score=65.0, mtf_mode=mtf_mode)
    scalp = GoldScalpStrategy()
    hm = HouseMoneyManager(base_lot=0.01, step_profit_usd=40.0, max_lot=0.05, vault_pct=0.50, brake_drawdown_pct=0.25)
    eq = float(start_equity)
    hm.ensure_baseline(eq)
    peak_eq = eq
    max_dd_pct = 0.0
    max_dd_usd = 0.0
    eq_points: list[dict[str, Any]] = []
    total_cost_pts = 0.0

    feat15_by_ts: dict[int, int] = {bars_15m[f.idx].ts_ms: k for k, f in enumerate(feats_15m) if k >= 1}
    feat5_by_ts: dict[int, int] = {bars_5m[f.idx].ts_ms: k for k, f in enumerate(feats_5m) if k >= 1}

    open_pos: list[_SimPos] = []
    pending: list[_SimPending] = []
    events: list[dict[str, Any]] = []
    hedge_blocks = 0
    pyramid_blocks = 0
    opposite_overlaps = 0
    cancelled_pending = 0
    last_open_ts_ms = 0
    real_be_buf = compute_real_be_buffer(symbol, live_spread=spread_comm_usd * 0.65, commission_usd_per_lot_rt=7.0)

    def _close_pos(p: _SimPos, exit_px: float, tag: str, ts_ms: int) -> None:
        nonlocal eq, peak_eq, max_dd_pct, max_dd_usd, total_cost_pts
        eff_cost = (
            estimate_trade_cost_pts(spread_comm_usd, session=p.session, atr14=p.atr14)
            if use_dynamic_cost
            else spread_comm_usd
        )
        total_cost_pts += eff_cost
        cost_r = eff_cost / max(1e-6, p.sl_dist)
        r_val = ((exit_px - p.entry) * p.direction) / max(1e-6, p.sl_dist) - cost_r
        pnl_usd = round(r_val * p.sl_dist * (p.lots * 100.0), 2)
        eq = round(eq + pnl_usd, 2)
        hm.record_closed_trade(pnl_usd)
        peak_eq = max(peak_eq, eq)
        dd_usd = max(0.0, peak_eq - eq)
        dd_pct = (dd_usd / peak_eq) * 100.0 if peak_eq > 0 else 0.0
        max_dd_usd = max(max_dd_usd, dd_usd)
        max_dd_pct = max(max_dd_pct, dd_pct)
        events.append({
            "engine": p.engine,
            "ts_ms": p.open_ts_ms,
            "exit_ts_ms": ts_ms,
            "direction": p.direction,
            "entry": p.entry,
            "sl_dist": p.sl_dist,
            "r": round(r_val, 3),
            "exit_tag": tag,
            "setup": p.setup,
            "session": p.session,
            "regime": p.regime,
            "lots": p.lots,
            "pnl_usd": pnl_usd,
            "equity_after": eq,
        })
        eq_points.append({"ts": int(ts_ms // 1000), "equity": eq})

    def _try_open(cand: _SimPos, ts_ms: int) -> bool:
        nonlocal hedge_blocks, pyramid_blocks, opposite_overlaps, cancelled_pending, last_open_ts_ms
        if len(open_pos) >= max_concurrent:
            return False
        if enforce_anti_hedge:
            if any(op.direction != cand.direction for op in open_pos):
                hedge_blocks += 1
                return False
            if require_rf_pyramid and any(
                op.direction == cand.direction and not is_position_risk_free(op.direction, op.entry, op.cur_sl, real_be_buf)
                for op in open_pos
            ):
                pyramid_blocks += 1
                return False
            before = len(pending)
            pending[:] = [po for po in pending if po.direction == cand.direction]
            cancelled_pending += before - len(pending)
        else:
            if any(op.direction != cand.direction for op in open_pos):
                opposite_overlaps += 1

        dec = hm.evaluate_lot(eq, cand.sl_dist, usd_per_point_per_lot=100.0)
        cand.lots = dec.lots
        open_pos.append(cand)
        last_open_ts_ms = ts_ms
        return True

    if bars_5m:
        eq_points.append({"ts": int(bars_5m[0].ts_ms // 1000), "equity": round(eq, 2)})

    for b in bars_5m:
        ts_ms = b.ts_ms
        # 1. Manage open positions strictly on current closed 5m bar
        rem_open: list[_SimPos] = []
        for p in open_pos:
            closed = False
            if p.direction == 1:
                if b.low <= p.cur_sl:
                    tag = "LOCK_TP1" if p.tp2_hit else ("RISK_FREE" if p.tp1_hit else "SL")
                    _close_pos(p, p.cur_sl, tag, ts_ms)
                    closed = True
                else:
                    if not p.tp1_hit and b.high >= p.tp1:
                        p.tp1_hit = True
                        p.cur_sl = max(p.cur_sl, p.be_lock)
                    if p.tp1_hit and not p.tp2_hit and b.high >= p.tp2:
                        p.tp2_hit = True
                        p.cur_sl = max(p.cur_sl, p.tp1)
                    if b.high >= p.tp3:
                        _close_pos(p, p.tp3, "TP3", ts_ms)
                        closed = True
            else:
                if b.high >= p.cur_sl:
                    tag = "LOCK_TP1" if p.tp2_hit else ("RISK_FREE" if p.tp1_hit else "SL")
                    _close_pos(p, p.cur_sl, tag, ts_ms)
                    closed = True
                else:
                    if not p.tp1_hit and b.low <= p.tp1:
                        p.tp1_hit = True
                        p.cur_sl = min(p.cur_sl, p.be_lock)
                    if p.tp1_hit and not p.tp2_hit and b.low <= p.tp2:
                        p.tp2_hit = True
                        p.cur_sl = min(p.cur_sl, p.tp1)
                    if b.low <= p.tp3:
                        _close_pos(p, p.tp3, "TP3", ts_ms)
                        closed = True
            if not closed and ts_ms >= p.max_hold_ts_ms:
                _close_pos(p, b.close, "TIME", ts_ms)
                closed = True
            if not closed:
                rem_open.append(p)
        open_pos = rem_open

        # 2. Check pending LIMIT order fills / expiry
        rem_pend: list[_SimPending] = []
        for po in pending:
            if ts_ms >= po.expires_ts_ms:
                continue
            filled = (po.direction == 1 and b.low <= po.limit_price) or (po.direction == -1 and b.high >= po.limit_price)
            if filled:
                _try_open(
                    _SimPos(
                        engine=po.engine,
                        direction=po.direction,
                        entry=po.limit_price,
                        sl=po.sl,
                        cur_sl=po.sl,
                        tp1=po.tp1,
                        tp2=po.tp2,
                        tp3=po.tp3,
                        be_lock=po.be_lock,
                        sl_dist=po.sl_dist,
                        open_ts_ms=ts_ms,
                        session=po.session,
                        regime=po.regime,
                        setup=po.setup,
                        max_hold_ts_ms=ts_ms + 48 * 300_000,
                        atr14=po.atr14,
                    ),
                    ts_ms,
                )
            else:
                rem_pend.append(po)
        pending = rem_pend

        # 3. Evaluate new signals on closed 15m / 5m bar (causal: uses only features <= ts_ms)
        if shared_cooldown_ms > 0 and last_open_ts_ms > 0 and (ts_ms - last_open_ts_ms) < shared_cooldown_ms:
            continue

        k15 = feat15_by_ts.get(ts_ms)
        if k15 is not None:
            f15, pf15 = feats_15m[k15], feats_15m[k15 - 1]
            ev = uni.evaluate(f15, pf15, timeframe="15m", symbol=symbol)
            if ev.direction != 0:
                sl_d = abs(ev.entry_price - ev.sl_price)
                be_px = round(ev.entry_price + ev.direction * max(real_be_buf, sl_d * 0.08), 2)
                _try_open(
                    _SimPos(
                        engine="NORMAL_15M",
                        direction=ev.direction,
                        entry=ev.entry_price,
                        sl=ev.sl_price,
                        cur_sl=ev.sl_price,
                        tp1=ev.tp1_price,
                        tp2=ev.tp2_price,
                        tp3=ev.tp3_price,
                        be_lock=be_px,
                        sl_dist=sl_d,
                        open_ts_ms=ts_ms,
                        session=ev.session,
                        regime=ev.regime,
                        setup="PIP_UNIFIED 15m",
                        max_hold_ts_ms=ts_ms + 96 * 900_000,
                        atr14=f15.atr14,
                    ),
                    ts_ms,
                )

        k5 = feat5_by_ts.get(ts_ms)
        if k5 is not None:
            f5, pf5 = feats_5m[k5], feats_5m[k5 - 1]
            sc = scalp.evaluate(f5, pf5, timeframe="5m", symbol=symbol)
            if sc.direction != 0:
                sl_d = abs(sc.entry_price - sc.sl_price)
                be_px = round(sc.entry_price + sc.direction * max(real_be_buf, abs(sc.be_lock_price - sc.entry_price)), 2)
                if sc.order_type == "LIMIT" and sc.limit_price > 0:
                    if not (enforce_anti_hedge and any(op.direction != sc.direction for op in open_pos)):
                        pending.append(
                            _SimPending(
                                engine="SCALP_5M",
                                direction=sc.direction,
                                limit_price=sc.limit_price,
                                sl=sc.sl_price,
                                tp1=sc.tp1_price,
                                tp2=sc.tp2_price,
                                tp3=sc.tp3_price,
                                be_lock=be_px,
                                sl_dist=sl_d,
                                created_ts_ms=ts_ms,
                                expires_ts_ms=ts_ms + limit_ttl_ms,
                                session=sc.session,
                                regime=sc.regime,
                                setup=sc.setup_name,
                                atr14=f5.atr14,
                            )
                        )
                    else:
                        hedge_blocks += 1
                else:
                    _try_open(
                        _SimPos(
                            engine="SCALP_5M",
                            direction=sc.direction,
                            entry=sc.entry_price,
                            sl=sc.sl_price,
                            cur_sl=sc.sl_price,
                            tp1=sc.tp1_price,
                            tp2=sc.tp2_price,
                            tp3=sc.tp3_price,
                            be_lock=be_px,
                            sl_dist=sl_d,
                            open_ts_ms=ts_ms,
                            session=sc.session,
                            regime=sc.regime,
                            setup=sc.setup_name,
                            max_hold_ts_ms=ts_ms + 48 * 300_000,
                            atr14=f5.atr14,
                        ),
                        ts_ms,
                    )

    if bars_5m:
        last_b = bars_5m[-1]
        for p in open_pos:
            _close_pos(p, last_b.close, "END", last_b.ts_ms)

    meta = {
        "end_equity": round(eq, 2),
        "net_profit_usd": round(eq - start_equity, 2),
        "return_pct": round(((eq - start_equity) / max(1.0, start_equity)) * 100.0, 1),
        "max_dd_pct": round(max_dd_pct, 2),
        "max_dd_usd": round(max_dd_usd, 2),
        "hedge_blocks": hedge_blocks,
        "pyramid_blocks": pyramid_blocks,
        "opposite_overlaps": opposite_overlaps,
        "cancelled_pending": cancelled_pending,
        "real_be_buffer": real_be_buf,
        "avg_cost_usd": round(total_cost_pts / max(1, len(events)), 4),
        "eq_points": eq_points,
        "hm": hm,
    }
    return events, meta


def run_real_spot_backtest(
    csv_15m: str | Path | None = None,
    csv_5m: str | Path | None = None,
    start_equity: float = 200.0,
    spread_comm_usd: float = 0.36,
    db: Database | None = None,
    persist_gating: bool = True,
    use_dynamic_cost: bool = True,
) -> dict[str, Any]:
    """Run strict causal 2021->Now combined backtest with Before/After Anti-Hedge comparison & empirical gating."""
    p15 = Path(csv_15m) if csv_15m else resolve_historical_csv()
    p5 = Path(csv_5m) if csv_5m else resolve_historical_5m_csv()
    if not p15.exists() or not p5.exists():
        return {"status": "NO_DATA", "error": f"Missing {p15} or {p5}"}

    bars_15m = load_ohlcv_csv(p15, tf="15m")
    bars_5m = load_ohlcv_csv(p5, tf="5m")
    feats_15m = extract_quant_features(bars_15m)
    feats_5m = extract_quant_features(bars_5m)

    # 1. AFTER (Protected + STRICT MTF D1+4H): Hard Anti-Hedge + Pyramiding Guard + Real Spread/Comm BE Buffer
    trade_events, meta_after = _simulate_combined_causal(
        bars_15m,
        bars_5m,
        feats_15m,
        feats_5m,
        enforce_anti_hedge=True,
        require_rf_pyramid=True,
        start_equity=start_equity,
        spread_comm_usd=spread_comm_usd,
        mtf_mode="STRICT",
        use_dynamic_cost=use_dynamic_cost,
    )

    # 2. BEFORE (Legacy Baseline): No Anti-Hedge / No Pyramiding Guard / Legacy MTF
    legacy_events, meta_before = _simulate_combined_causal(
        bars_15m,
        bars_5m,
        feats_15m,
        feats_5m,
        enforce_anti_hedge=False,
        require_rf_pyramid=False,
        start_equity=start_equity,
        spread_comm_usd=spread_comm_usd,
        mtf_mode="LEGACY",
        use_dynamic_cost=use_dynamic_cost,
    )

    eq_points = meta_after["eq_points"]
    if len(eq_points) > 90:
        step = max(1, len(eq_points) // 90)
        eq_curve = eq_points[::step]
        if eq_curve[-1] != eq_points[-1]:
            eq_curve.append(eq_points[-1])
    else:
        eq_curve = eq_points

    weekdays = max(
        1,
        len({
            b.ts_ms // 86_400_000
            for b in bars_5m
            if datetime.datetime.fromtimestamp(b.ts_ms / 1000, datetime.timezone.utc).weekday() < 5
        }),
    )

    normal_events = [e for e in trade_events if e["engine"].startswith("NORMAL_")]
    scalp_events = [e for e in trade_events if e["engine"] == "SCALP_5M"]
    norm_stats = _split_metrics(normal_events)
    scalp_stats = _split_metrics(scalp_events)
    all_stats = _split_metrics(trade_events)
    before_stats = _split_metrics(legacy_events)

    norm_stats["trades_per_day"] = round(len(normal_events) / weekdays, 2)
    scalp_stats["trades_per_day"] = round(len(scalp_events) / weekdays, 2)
    all_stats["trades_per_day"] = round(len(trade_events) / weekdays, 2)

    gating_profile = build_empirical_gating_profile(trade_events, min_trades=25)
    yearly = _year_breakdown(trade_events)

    recent_trades = [
        {
            "time_utc": datetime.datetime.fromtimestamp(e["ts_ms"] / 1000, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M"),
            "engine": e["engine"],
            "setup": e["setup"],
            "side": "BUY" if e["direction"] == 1 else "SELL",
            "entry": e["entry"],
            "lots": e["lots"],
            "r": e["r"],
            "pnl_usd": e["pnl_usd"],
            "exit": e["exit_tag"],
        }
        for e in trade_events[-20:]
    ]

    report: dict[str, Any] = {
        "status": "COMPLETED",
        "data_source": f"Dukascopy Real Spot XAU/USD ({p15.name} + {p5.name})",
        "date_from": datetime.datetime.fromtimestamp(bars_5m[0].ts_ms / 1000, datetime.timezone.utc).strftime("%Y-%m-%d"),
        "date_to": datetime.datetime.fromtimestamp(bars_5m[-1].ts_ms / 1000, datetime.timezone.utc).strftime("%Y-%m-%d"),
        "trading_weekdays": weekdays,
        "spread_commission_usd": spread_comm_usd,
        "dynamic_cost_model": use_dynamic_cost,
        "avg_cost_usd": meta_after["avg_cost_usd"],
        "real_be_buffer": meta_after["real_be_buffer"],
        "start_equity": round(start_equity, 2),
        "end_equity": meta_after["end_equity"],
        "net_profit_usd": meta_after["net_profit_usd"],
        "return_pct": meta_after["return_pct"],
        "max_dd_pct": meta_after["max_dd_pct"],
        "max_dd_usd": meta_after["max_dd_usd"],
        "anti_hedge_audit": {
            "hedge_blocks": meta_after["hedge_blocks"],
            "pyramid_blocks": meta_after["pyramid_blocks"],
            "cancelled_pending": meta_after["cancelled_pending"],
            "opposite_overlaps_after": meta_after["opposite_overlaps"],
            "opposite_overlaps_before": meta_before["opposite_overlaps"],
            "before_pf": before_stats["profit_factor"],
            "before_net_r": before_stats["net_r"],
            "before_max_dd_pct": meta_before["max_dd_pct"],
            "after_pf": all_stats["profit_factor"],
            "after_net_r": all_stats["net_r"],
            "after_max_dd_pct": meta_after["max_dd_pct"],
        },
        "house_money_final": meta_after["hm"].status_dict(meta_after["end_equity"], 4.0),
        "combined": all_stats,
        "mtf_mode": "STRICT",
        "mtf_ablation": {
            "mode": "STRICT_D1_4H_ALIGNED",
            "before_pf": before_stats["profit_factor"],
            "before_wr": before_stats["win_rate_pct"],
            "before_net_r": before_stats["net_r"],
            "after_pf": all_stats["profit_factor"],
            "after_wr": all_stats["win_rate_pct"],
            "after_net_r": all_stats["net_r"],
        },
        "normal_engine": norm_stats,
        "scalp_engine": scalp_stats,
        "yearly_breakdown": yearly,
        "empirical_gating": gating_profile,
        "equity_curve": eq_curve,
        "recent_trades": recent_trades,
    }
    if db is not None:
        repo.set_state(db, "real_spot_backtest_report", report)
        if persist_gating:
            repo.set_state(db, "empirical_gating_profile", gating_profile)
    return report
