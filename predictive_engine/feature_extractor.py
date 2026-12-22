"""Strictly causal (zero-lookahead) feature extractor reusing PIP Core 5.3 engines."""
from __future__ import annotations

import math
from bisect import bisect_left, bisect_right, insort
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Sequence

import numpy as np

from core.indicators import (
    chop,
    ker,
    tv_adx,
    tv_atr,
    tv_bollinger,
    tv_donchian,
    tv_ema,
    tv_pivothigh,
    tv_pivotlow,
    tv_rsi,
)
from core.market_structure import MarketStructureEngine
from core.models import Bar, SwingState
from core.ob_fvg_engine import OBFVGEngine
from core.patterns import FlagDetector, Pattern123Detector
from core.regime_engine import Regime, RegimeClassifier
from core.sessions import classify as classify_session
from fundamental.macro_scorer import evaluate_news_guard, symbol_currencies
from fundamental.models import EconomicEvent

FEATURE_NAMES: tuple[str, ...] = (
    # Price-action & kinematics (0..5)
    "body_atr",
    "upper_wick_atr",
    "lower_wick_atr",
    "ret_1_atr",
    "ret_4_atr",
    "ret_16_atr",
    # SMC Market Structure & Liquidity (6..11)
    "dist_bsl_atr",
    "dist_ssl_atr",
    "struct_state",
    "bos_dir",
    "sweep_dir",
    "premium_discount",
    # Order Blocks & FVG (12..19)
    "dist_bull_ob_atr",
    "bull_ob_score",
    "dist_bear_ob_atr",
    "bear_ob_score",
    "dist_bull_fvg_atr",
    "bull_fvg_fill",
    "dist_bear_fvg_atr",
    "bear_fvg_fill",
    # 1-2-3 & Flag Patterns (20..25)
    "pat123_bull_stage",
    "pat123_bear_stage",
    "pat123_trigger",
    "flag_dir",
    "flag_pole_strength",
    "flag_ret_pct",
    # 7-TF MTF Matrix (26..33)
    "m15_trend",
    "m15_ema50_dist_pct",
    "h1_trend",
    "h1_ema50_dist_pct",
    "h4_trend",
    "h4_ema50_dist_pct",
    "d1_trend",
    "d1_ema50_dist_pct",
    # Regime & Volatility (34..42)
    "regime_trending",
    "regime_ranging",
    "regime_breakout",
    "adx14_norm",
    "chop14_norm",
    "ker10",
    "rsi14_norm",
    "bb_pos",
    "atr_ratio",
    # Macro & PIT News (43..49)
    "macro_bias_norm",
    "dxy_intraday_pct",
    "fred_dfii10_chg",
    "fred_dgs2_chg",
    "mins_to_tier1_norm",
    "mins_since_tier1_norm",
    "news_blocked",
    # Sessions (50..54)
    "sess_asia",
    "sess_london",
    "sess_ny",
    "sess_kz",
    "sess_off",
    # High-Signal Microstructure, Prior-Day Levels & Slopes (55..70)
    "dist_pdh_atr",
    "dist_pdl_atr",
    "day_open_dist_atr",
    "ret_2_atr",
    "ret_8_atr",
    "ret_32_atr",
    "ema50_slope_atr",
    "ema200_slope_atr",
    "close_ema200_atr",
    "bb_width_atr",
    "donchian_pos",
    "rsi_slope",
    "consec_dir",
    "vol_rel_20",
    "hour_sin",
    "hour_cos",
)

WARMUP_BARS: int = 205


@dataclass(slots=True)
class FeatureFrame:
    """Causal float32 feature matrix and aligned bar metadata."""

    X: np.ndarray  # shape (M, F), dtype float32
    bar_indices: np.ndarray  # shape (M,), dtype int32 (indices into source bars)
    ts_ms: np.ndarray  # shape (M,), dtype int64
    closes: np.ndarray  # shape (M,), dtype float64
    atr14: np.ndarray  # shape (M,), dtype float64
    feature_names: tuple[str, ...] = FEATURE_NAMES
    regimes: list[str] = field(default_factory=list)
    sessions: list[str] = field(default_factory=list)
    news_blocked: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=bool))
    mins_to_tier1: list[int | None] = field(default_factory=list)
    nearest_bsl: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    nearest_ssl: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    nearest_bull_ob: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    nearest_bear_ob: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    nearest_pdh: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    nearest_pdl: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    drivers_last: list[str] = field(default_factory=list)


def filter_pit_events(events: Sequence[EconomicEvent], current_utc_sec: int) -> list[EconomicEvent]:
    """Return only events strictly available at or before current_utc_sec (Zero-Lookahead PIT)."""
    return [ev for ev in events if ev.available_at_utc <= current_utc_sec]


def _htf_trend_and_ema50(
    bars_base: Sequence[Bar],
    period_ms: int,
    external_htf_bars: Sequence[Bar] | None = None,
    tail_only: bool = False,
) -> tuple[list[int], list[float | None]]:
    """Compute strictly closed-bar-only HTF trend and EMA50 aligned to each base bar index."""
    if external_htf_bars and len(external_htf_bars) >= 12:
        ext_src = external_htf_bars[-240:] if (tail_only and len(external_htf_bars) > 240) else external_htf_bars
        # Fast ordered check avoids O(N log N) sort when already chronological
        is_sorted = all(ext_src[k].ts_ms >= ext_src[k - 1].ts_ms for k in range(1, len(ext_src)))
        ext = ext_src if is_sorted else sorted(ext_src, key=lambda b: b.ts_ms)
        htf_closes = [b.close for b in ext]
        ef = tv_ema(htf_closes, 20)
        es = tv_ema(htf_closes, 50)
        need_fb = len(ext) < 55
        ef_fb = tv_ema(htf_closes, 8) if need_fb else ef
        es_fb = tv_ema(htf_closes, 20) if need_fb else es
        trends: list[int] = []
        ema_out: list[float | None] = []
        for i in range(len(ext)):
            c = htf_closes[i]
            f, s = ef[i], es[i]
            if need_fb and (f is None or s is None):
                f, s = ef_fb[i], es_fb[i]
            if f is None or s is None:
                trends.append(0)
                ema_out.append(None)
            else:
                ema_out.append(s)
                if c > f and f > s:
                    trends.append(1)
                elif c < f and f < s:
                    trends.append(-1)
                else:
                    trends.append(0)
        base_ms = 900_000
        if len(bars_base) >= 2:
            diffs = [bars_base[k].ts_ms - bars_base[k - 1].ts_ms for k in range(1, min(10, len(bars_base))) if bars_base[k].ts_ms > bars_base[k - 1].ts_ms]
            if diffs:
                base_ms = max(60_000, min(diffs))
        close_times = [b.ts_ms + period_ms for b in ext]
        if tail_only:
            out_t = [0] * len(bars_base)
            out_e: list[float | None] = [None] * len(bars_base)
            last_end = bars_base[-1].ts_ms + base_ms
            idx = bisect_right(close_times, last_end) - 1
            if idx >= 0:
                out_t[-1] = trends[idx]
                out_e[-1] = ema_out[idx]
            return out_t, out_e
        out_t = []
        out_e = []
        for b in bars_base:
            cur_end = b.ts_ms + base_ms
            idx = bisect_right(close_times, cur_end) - 1
            out_t.append(trends[idx] if idx >= 0 else 0)
            out_e.append(ema_out[idx] if idx >= 0 else None)
        return out_t, out_e

    buckets: list[Bar] = []
    bar_to_prev_bucket: list[int] = []
    cur_k: int | None = None

    for b in bars_base:
        k = (b.ts_ms // period_ms) * period_ms
        if cur_k is None or k > cur_k:
            buckets.append(Bar(k, b.open, b.high, b.low, b.close, b.volume, "HTF"))
            cur_k = k
        else:
            cur = buckets[-1]
            cur.high = max(cur.high, b.high)
            cur.low = min(cur.low, b.low)
            cur.close = b.close
            cur.volume += b.volume
        # Strictly index the PREVIOUS closed HTF bucket (len - 2) -> zero lookahead
        bar_to_prev_bucket.append(len(buckets) - 2)

    htf_closes = [b.close for b in buckets]
    ef = tv_ema(htf_closes, 20)
    es = tv_ema(htf_closes, 50)
    ef_fb = tv_ema(htf_closes, 8)
    es_fb = tv_ema(htf_closes, 20)
    trends: list[int] = []
    ema_vals: list[float | None] = []
    for i in range(len(buckets)):
        c = htf_closes[i]
        f, s = ef[i], es[i]
        if f is None or s is None:
            f, s = ef_fb[i], es_fb[i]
        if f is None or s is None:
            trends.append(0)
            ema_vals.append(None)
        else:
            ema_vals.append(s)
            if c > f and f > s:
                trends.append(1)
            elif c < f and f < s:
                trends.append(-1)
            else:
                trends.append(0)

    out_trend = [trends[bi] if bi >= 0 else 0 for bi in bar_to_prev_bucket]
    out_ema50 = [ema_vals[bi] if bi >= 0 else None for bi in bar_to_prev_bucket]
    return out_trend, out_ema50


def _clip(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


def _eval_news_pit_fast(
    symbol: str,
    current_utc: int,
    sorted_events: Sequence[EconomicEvent],
    rel_times: Sequence[int],
) -> tuple[bool, int | None, int | None]:
    """O(log N + window) PIT-safe news guard + minutes to/since Tier-1 event."""
    if not sorted_events:
        return False, None, None
    ccys = symbol_currencies(symbol)
    lo_idx = bisect_right(rel_times, current_utc - 14_400)
    hi_idx = bisect_right(rel_times, current_utc + 14_400)
    window_evs: list[EconomicEvent] = []
    mins_since_t1: int | None = None

    for idx in range(lo_idx, hi_idx):
        ev = sorted_events[idx]
        if ev.available_at_utc > current_utc:
            continue
        window_evs.append(ev)
        if ev.tier == 1 and ev.currency.upper() in ccys and ev.release_at_utc <= current_utc:
            ms_diff = int((current_utc - ev.release_at_utc) // 60)
            if mins_since_t1 is None or ms_diff < mins_since_t1:
                mins_since_t1 = ms_diff

    if not window_evs:
        return False, None, mins_since_t1
    ng = evaluate_news_guard(symbol, current_utc, window_evs)
    return ng.entry_blocked, ng.mins_to_tier1, mins_since_t1


def extract_features(
    bars: Sequence[Bar],
    symbol: str = "XAUUSD",
    events: Sequence[EconomicEvent] | None = None,
    macro_series: Sequence[dict[str, Any]] | None = None,
    static_macro: dict[str, Any] | None = None,
    min_warmup: int = WARMUP_BARS,
    last_bar_only: bool = False,
    htf_bars: dict[str, Sequence[Bar]] | None = None,
) -> FeatureFrame:
    """Extract strictly causal (<= t) float32 feature matrix from closed bars + PIT macro/events.

    Guarantee: extract_features(bars[:t+1])[-1] == extract_features(bars)[t] bit-for-bit.
    """
    n = len(bars)
    n_feat = len(FEATURE_NAMES)
    if n <= min_warmup:
        return FeatureFrame(
            X=np.zeros((0, n_feat), dtype=np.float32),
            bar_indices=np.zeros(0, dtype=np.int32),
            ts_ms=np.zeros(0, dtype=np.int64),
            closes=np.zeros(0, dtype=np.float64),
            atr14=np.zeros(0, dtype=np.float64),
        )

    opens = [b.open for b in bars]
    highs = [b.high for b in bars]
    lows = [b.low for b in bars]
    closes = [b.close for b in bars]
    volumes = [b.volume for b in bars]

    # Causal indicator series (each index i depends strictly on <= i)
    ema50 = tv_ema(closes, 50)
    ema200 = tv_ema(closes, 200)
    rsi14 = tv_rsi(closes, 14)
    atr14 = tv_atr(highs, lows, closes, 14)
    adx14 = tv_adx(highs, lows, closes, 14)
    chop14 = chop(highs, lows, closes, 14)
    ker10 = ker(closes, 10)
    bb_up, _bb_mid, bb_lo = tv_bollinger(closes, 20, 2.0)
    don_hi, don_lo = tv_donchian(highs, lows, 20)
    ph_raw = tv_pivothigh(highs, 2, 2)
    pl_raw = tv_pivotlow(lows, 2, 2)

    # Strictly completed prior-bucket HTF series
    hb = htf_bars or {}
    h1_trends, h1_ema50 = _htf_trend_and_ema50(bars, 3_600_000, hb.get("1H"), tail_only=last_bar_only)
    h4_trends, h4_ema50 = _htf_trend_and_ema50(bars, 14_400_000, hb.get("4H"), tail_only=last_bar_only)
    d1_trends, d1_ema50 = _htf_trend_and_ema50(bars, 86_400_000, hb.get("1D"), tail_only=last_bar_only)

    # Sort events by release_at_utc for O(log N) PIT window lookup
    sorted_events: list[EconomicEvent] = sorted(events, key=lambda e: e.release_at_utc) if events else []
    rel_times: list[int] = [e.release_at_utc for e in sorted_events]

    # Sort macro_series by ts_utc for strictly causal forward pointer
    sorted_macro: list[dict[str, Any]] = sorted(macro_series, key=lambda m: int(m["ts_utc"])) if macro_series else []
    macro_ptr = -1

    # Causal stateful SMC/pattern/regime engines
    tick_sz = 0.01 if symbol.upper().startswith("XAU") else (0.001 if symbol.upper().startswith("XAG") or "JPY" in symbol.upper() else 0.0001)
    ms_eng = MarketStructureEngine(fractal_len=2, unified_lifecycle=True, tick_size=tick_sz)
    ob_eng = OBFVGEngine(ob_only_htf=False)
    pat123 = Pattern123Detector(fractal_len=2, max_age=30, mode="CORE_5_3")
    flag_det = FlagDetector(flag_trade_enabled=True)
    reg_cls = RegimeClassifier(hysteresis_bars=2)

    atr_sum_60 = 0.0
    atr_win: list[float] = []
    atr_recent_100: deque[float | None] = deque()
    atr_sorted: list[float] = []
    last_valid_atr: float | None = None
    vol_win: deque[float] = deque(maxlen=20)
    vol_sum_20 = 0.0

    # Causal calendar UTC day open & prior completed day High/Low
    cur_utc_day = -1
    cur_day_hi = bars[0].high
    cur_day_lo = bars[0].low
    day_open_px = bars[0].open
    prev_day_hi = bars[0].high
    prev_day_lo = bars[0].low
    consec_streak = 0

    rows_X: list[list[float]] = []
    rows_idx: list[int] = []
    rows_ts: list[int] = []
    rows_close: list[float] = []
    rows_atr: list[float] = []
    rows_reg: list[str] = []
    rows_sess: list[str] = []
    rows_nb: list[bool] = []
    rows_m2t1: list[int | None] = []
    rows_bsl: list[float] = []
    rows_ssl: list[float] = []
    rows_bob: list[float] = []
    rows_sob: list[float] = []
    rows_pdh: list[float] = []
    rows_pdl: list[float] = []
    last_drivers: list[str] = []

    sym_u = symbol.upper()
    s_macro = static_macro or {}

    for i in range(n):
        b = bars[i]
        a14 = atr14[i]
        if len(atr_recent_100) == 100:
            old_atr = atr_recent_100.popleft()
            if old_atr is not None:
                del atr_sorted[bisect_left(atr_sorted, old_atr)]
        if a14 is not None:
            last_valid_atr = a14
            if not atr_sorted:
                atr_rank = 50.0
            else:
                atr_rank = 100.0 * bisect_right(atr_sorted, a14) / len(atr_sorted)
            insort(atr_sorted, a14)
            atr_recent_100.append(a14)
            if a14 > 0:
                atr_win.append(a14)
                atr_sum_60 += a14
                if len(atr_win) > 60:
                    atr_sum_60 -= atr_win.pop(0)
        else:
            atr_recent_100.append(None)
            if len(atr_sorted) < 2 or last_valid_atr is None:
                atr_rank = 50.0
            else:
                atr_rank = 100.0 * (bisect_right(atr_sorted, last_valid_atr) - 1) / (len(atr_sorted) - 1)

        if len(vol_win) == 20:
            vol_sum_20 -= vol_win[0]
        v_cur = max(0.0, float(b.volume))
        vol_win.append(v_cur)
        vol_sum_20 += v_cur

        bar_day = b.ts_ms // 86_400_000
        if bar_day != cur_utc_day:
            if cur_utc_day != -1:
                prev_day_hi = cur_day_hi
                prev_day_lo = cur_day_lo
            cur_utc_day = bar_day
            cur_day_hi = b.high
            cur_day_lo = b.low
            day_open_px = b.open
        else:
            if b.high > cur_day_hi:
                cur_day_hi = b.high
            if b.low < cur_day_lo:
                cur_day_lo = b.low

        if b.close > b.open:
            consec_streak = consec_streak + 1 if consec_streak > 0 else 1
        elif b.close < b.open:
            consec_streak = consec_streak - 1 if consec_streak < 0 else -1
        else:
            consec_streak = 0

        # Advance causal engines on EVERY bar i=0..n-1 (essential for prefix invariance!)
        st_upd = ms_eng.update(i, highs, lows, closes)
        ob_eng.update(i, opens, highs, lows, closes, a14, h1_trends[i], st_upd, 0.0)
        p123_upd = pat123.update(i, ph_raw[i], pl_raw[i], b.close)
        flg_upd = flag_det.update(i, highs, lows, closes, volumes, a14)

        dx_val = adx14[i] if adx14[i] is not None else 20.0
        ch_val = chop14[i] if chop14[i] is not None else 50.0
        kr_val = ker10[i] if ker10[i] is not None else 0.3

        bar_sec = int(b.ts_ms // 1000)

        reg_snap = reg_cls.classify_metrics(ch_val, dx_val, kr_val, atr_rank, blackout_active=False)
        reg_name = reg_snap.regime.value

        # Advance PIT macro pointer
        while macro_ptr + 1 < len(sorted_macro) and int(sorted_macro[macro_ptr + 1]["ts_utc"]) <= bar_sec:
            macro_ptr += 1

        if i < min_warmup or (last_bar_only and i < n - 1) or a14 is None or a14 <= 1e-9 or ema50[i] is None or ema200[i] is None:
            continue

        nb, m_to_t1, m_since_t1 = _eval_news_pit_fast(sym_u, bar_sec, sorted_events, rel_times)

        e50 = float(ema50[i])  # type: ignore[arg-type]
        e200 = float(ema200[i])  # type: ignore[arg-type]
        inv_atr = 1.0 / a14

        # 1. Price-action kinematics
        body_atr = _clip((b.close - b.open) * inv_atr, -5.0, 5.0)
        upper_wick_atr = _clip((b.high - max(b.open, b.close)) * inv_atr, 0.0, 5.0)
        lower_wick_atr = _clip((min(b.open, b.close) - b.low) * inv_atr, 0.0, 5.0)
        ret_1_atr = _clip((b.close - closes[i - 1]) * inv_atr, -6.0, 6.0)
        ret_4_atr = _clip((b.close - closes[i - 4]) * inv_atr, -8.0, 8.0)
        ret_16_atr = _clip((b.close - closes[i - 16]) * inv_atr, -12.0, 12.0)

        # 2. SMC Market Structure & BSL/SSL liquidity
        active_highs = [sp.price for sp in ms_eng.swings if sp.is_high and sp.state == SwingState.ACTIVE and sp.price >= b.close]
        active_lows = [sp.price for sp in ms_eng.swings if (not sp.is_high) and sp.state == SwingState.ACTIVE and sp.price <= b.close]
        near_bsl = min(active_highs) if active_highs else (st_upd.last_ph if st_upd.last_ph else b.close + 4.0 * a14)
        near_ssl = max(active_lows) if active_lows else (st_upd.last_pl if st_upd.last_pl else b.close - 4.0 * a14)
        dist_bsl_atr = _clip((near_bsl - b.close) * inv_atr, -10.0, 10.0)
        dist_ssl_atr = _clip((b.close - near_ssl) * inv_atr, -10.0, 10.0)

        bos_dir = 1.0 if (st_upd.bos_up or st_upd.choch_up) else (-1.0 if (st_upd.bos_dn or st_upd.choch_dn) else 0.0)
        sweep_dir = 1.0 if st_upd.sweep_dn else (-1.0 if st_upd.sweep_up else 0.0)

        rng_hi = max(highs[i - 49 : i + 1])
        rng_lo = min(lows[i - 49 : i + 1])
        pd_pos = _clip((b.close - rng_lo) / max(1e-9, rng_hi - rng_lo), 0.0, 1.0)

        # 3. Order Blocks & FVG
        bull_obs = [ob.zone for ob in ob_eng.ob_zones if ob.zone.direction == 1]
        bear_obs = [ob.zone for ob in ob_eng.ob_zones if ob.zone.direction == -1]
        if bull_obs:
            best_bob = min(bull_obs, key=lambda z: abs(b.close - z.top))
            dist_bob = _clip((b.close - best_bob.top) * inv_atr, -10.0, 10.0)
            bob_score = best_bob.score / 100.0
            bob_px = best_bob.top
        else:
            dist_bob, bob_score, bob_px = 10.0, 0.0, b.close - 3.0 * a14

        if bear_obs:
            best_sob = min(bear_obs, key=lambda z: abs(z.bottom - b.close))
            dist_sob = _clip((best_sob.bottom - b.close) * inv_atr, -10.0, 10.0)
            sob_score = best_sob.score / 100.0
            sob_px = best_sob.bottom
        else:
            dist_sob, sob_score, sob_px = 10.0, 0.0, b.close + 3.0 * a14

        bull_fvgs = [fz for fz in ob_eng.fvg_zones if fz.direction == 1]
        bear_fvgs = [fz for fz in ob_eng.fvg_zones if fz.direction == -1]
        if bull_fvgs:
            best_bfvg = min(bull_fvgs, key=lambda z: abs(b.close - z.top))
            dist_bfvg = _clip((b.close - best_bfvg.top) * inv_atr, -10.0, 10.0)
            bfvg_fill = best_bfvg.fill_pct
        else:
            dist_bfvg, bfvg_fill = 10.0, 1.0

        if bear_fvgs:
            best_sfvg = min(bear_fvgs, key=lambda z: abs(z.bottom - b.close))
            dist_sfvg = _clip((best_sfvg.bottom - b.close) * inv_atr, -10.0, 10.0)
            sfvg_fill = best_sfvg.fill_pct
        else:
            dist_sfvg, sfvg_fill = 10.0, 1.0

        # 4. 1-2-3 & Flag Patterns
        p123_bull = float(pat123.b_stage) / 4.0
        p123_bear = float(pat123.s_stage) / 4.0
        p123_trig = 1.0 if p123_upd.bull_123 else (-1.0 if p123_upd.bear_123 else 0.0)
        flg_dir = 1.0 if flg_upd.bull_flag else (-1.0 if flg_upd.bear_flag else 0.0)
        flg_pole = _clip(flg_upd.pole_strength, 0.0, 5.0)
        flg_ret = _clip(flg_upd.retracement_pct, 0.0, 1.0)

        # 5. 7-TF MTF Matrix
        m15_tr = 1.0 if (b.close > e50 and e50 > e200) else (-1.0 if (b.close < e50 and e50 < e200) else 0.0)
        m15_dist = _clip((b.close - e50) / max(1e-9, e50) * 100.0, -10.0, 10.0)

        def _htf_dist(e50_val: float | None) -> float:
            if e50_val is None or e50_val <= 1e-9:
                return 0.0
            return _clip((b.close - e50_val) / e50_val * 100.0, -15.0, 15.0)

        # 6. Regime & Volatility
        atr_sma60 = (atr_sum_60 / len(atr_win)) if atr_win else a14
        atr_ratio = _clip(a14 / max(1e-9, atr_sma60), 0.2, 4.0)
        r14 = (rsi14[i] if rsi14[i] is not None else 50.0) / 100.0
        bu, bl = bb_up[i], bb_lo[i]
        bb_pos = _clip(((b.close - bl) / (bu - bl)) * 2.0 - 1.0, -1.5, 1.5) if (bu is not None and bl is not None and (bu - bl) > 1e-9) else 0.0

        # 7. Macro & News Intelligence (PIT)
        m_row = sorted_macro[macro_ptr] if macro_ptr >= 0 else s_macro
        raw_mb = float(m_row.get("macro_score", m_row.get("macro_bias", 0.0)) or 0.0)
        if sym_u.startswith("USD"):
            raw_mb = -raw_mb
        mb_norm = _clip(raw_mb / 100.0, -1.0, 1.0)
        dxy_pct = _clip(float(m_row.get("dxy_intraday_pct", 0.0) or 0.0), -5.0, 5.0)
        dfii10 = _clip(float(m_row.get("dfii10_chg_5d", 0.0) or 0.0), -1.0, 1.0)
        dgs2 = _clip(float(m_row.get("dgs2_chg_5d", 0.0) or 0.0), -1.0, 1.0)

        m2t1_norm = min(240.0, float(m_to_t1)) / 240.0 if m_to_t1 is not None else 1.0
        msince_norm = min(240.0, float(m_since_t1)) / 240.0 if m_since_t1 is not None else 1.0

        # 8. Sessions
        dt = datetime.fromtimestamp(b.ts_ms / 1000.0, tz=timezone.utc)
        s_info = classify_session(dt)
        sess_lbl = "NEWYORK" if s_info.in_ny else ("LONDON" if s_info.in_london else ("ASIA" if s_info.in_asia else "OFF"))
        is_kz = s_info.in_ldn_kz or s_info.in_ny_kz

        # 9. Microstructure, prior-day levels, slopes & cyclical hour
        dist_pdh_atr = _clip((prev_day_hi - b.close) * inv_atr, -10.0, 10.0)
        dist_pdl_atr = _clip((b.close - prev_day_lo) * inv_atr, -10.0, 10.0)
        day_open_dist_atr = _clip((b.close - day_open_px) * inv_atr, -10.0, 10.0)
        ret_2_atr = _clip((b.close - closes[i - 2]) * inv_atr, -6.0, 6.0)
        ret_8_atr = _clip((b.close - closes[i - 8]) * inv_atr, -10.0, 10.0)
        ret_32_atr = _clip((b.close - closes[i - 32]) * inv_atr, -15.0, 15.0)
        e50_prev = ema50[i - 4]
        e200_prev = ema200[i - 8]
        ema50_slope_atr = _clip((e50 - float(e50_prev)) * inv_atr, -5.0, 5.0) if e50_prev is not None else 0.0
        ema200_slope_atr = _clip((e200 - float(e200_prev)) * inv_atr, -5.0, 5.0) if e200_prev is not None else 0.0
        close_ema200_atr = _clip((b.close - e200) * inv_atr, -12.0, 12.0)
        bb_width_atr = _clip((bu - bl) * inv_atr, 0.2, 12.0) if (bu is not None and bl is not None) else 2.5
        dh, dl = don_hi[i], don_lo[i]
        don_pos = _clip((b.close - dl) / max(1e-9, dh - dl), 0.0, 1.0) if (dh is not None and dl is not None) else 0.5
        r_prev = rsi14[i - 3]
        rsi_slope = _clip(((rsi14[i] or 50.0) - (r_prev if r_prev is not None else 50.0)) / 100.0, -0.5, 0.5)
        consec_norm = _clip(consec_streak / 8.0, -1.0, 1.0)
        vol_avg = vol_sum_20 / max(1, len(vol_win))
        vol_rel = _clip(v_cur / max(1e-6, vol_avg), 0.2, 5.0) if vol_avg > 0 else 1.0
        hour_ang = (2.0 * math.pi) * ((dt.hour * 3600 + dt.minute * 60) / 86400.0)
        hour_sin = math.sin(hour_ang)
        hour_cos = math.cos(hour_ang)

        rows_X.append([
            body_atr,
            upper_wick_atr,
            lower_wick_atr,
            ret_1_atr,
            ret_4_atr,
            ret_16_atr,
            dist_bsl_atr,
            dist_ssl_atr,
            float(st_upd.struct_state),
            bos_dir,
            sweep_dir,
            pd_pos,
            dist_bob,
            bob_score,
            dist_sob,
            sob_score,
            dist_bfvg,
            bfvg_fill,
            dist_sfvg,
            sfvg_fill,
            p123_bull,
            p123_bear,
            p123_trig,
            flg_dir,
            flg_pole,
            flg_ret,
            m15_tr,
            m15_dist,
            float(h1_trends[i]),
            _htf_dist(h1_ema50[i]),
            float(h4_trends[i]),
            _htf_dist(h4_ema50[i]),
            float(d1_trends[i]),
            _htf_dist(d1_ema50[i]),
            1.0 if reg_name == Regime.TRENDING.value else 0.0,
            1.0 if reg_name == Regime.RANGING.value else 0.0,
            1.0 if reg_name == Regime.HIGH_VOL_BREAKOUT.value else 0.0,
            _clip(dx_val / 50.0, 0.0, 2.0),
            _clip(ch_val / 100.0, 0.0, 1.0),
            _clip(kr_val, 0.0, 1.0),
            r14,
            bb_pos,
            atr_ratio,
            mb_norm,
            dxy_pct,
            dfii10,
            dgs2,
            m2t1_norm,
            msince_norm,
            1.0 if nb else 0.0,
            1.0 if sess_lbl == "ASIA" else 0.0,
            1.0 if sess_lbl == "LONDON" else 0.0,
            1.0 if sess_lbl == "NEWYORK" else 0.0,
            1.0 if is_kz else 0.0,
            1.0 if sess_lbl == "OFF" else 0.0,
            dist_pdh_atr,
            dist_pdl_atr,
            day_open_dist_atr,
            ret_2_atr,
            ret_8_atr,
            ret_32_atr,
            ema50_slope_atr,
            ema200_slope_atr,
            close_ema200_atr,
            bb_width_atr,
            don_pos,
            rsi_slope,
            consec_norm,
            vol_rel,
            hour_sin,
            hour_cos,
        ])
        rows_idx.append(i)
        rows_ts.append(b.ts_ms)
        rows_close.append(b.close)
        rows_atr.append(a14)
        rows_reg.append(reg_name)
        rows_sess.append(sess_lbl)
        rows_nb.append(nb)
        rows_m2t1.append(m_to_t1)
        rows_bsl.append(near_bsl)
        rows_ssl.append(near_ssl)
        rows_bob.append(bob_px)
        rows_sob.append(sob_px)
        rows_pdh.append(prev_day_hi)
        rows_pdl.append(prev_day_lo)
        if i == n - 1:
            drv: list[str] = []
            htf_sum = int(h1_trends[i]) + int(h4_trends[i]) + int(d1_trends[i])
            if htf_sum >= 2:
                drv.append("هم‌جهتی صعودی HTF (1H/4H)")
            elif htf_sum <= -2:
                drv.append("هم‌جهتی نزولی HTF (1H/4H)")
            if sweep_dir > 0:
                drv.append("جذب نقدینگی کف (SSL Sweep)")
            elif sweep_dir < 0:
                drv.append("جذب نقدینگی سقف (BSL Sweep)")
            if bos_dir > 0:
                drv.append("شکست ساختار صعودی (BOS)")
            elif bos_dir < 0:
                drv.append("شکست ساختار نزولی (BOS)")
            near_b_ob = dist_bob <= 1.0 and bob_score >= 0.45
            near_s_ob = dist_sob <= 1.0 and sob_score >= 0.45
            if near_b_ob and (not near_s_ob or dist_bob <= dist_sob):
                drv.append("حمایت Order Block صعودی")
            elif near_s_ob:
                drv.append("مقاومت Order Block نزولی")
            if 0.0 <= dist_pdh_atr <= 0.7:
                drv.append("نزدیک سقف روز قبل (PDH)")
            elif 0.0 <= dist_pdl_atr <= 0.7:
                drv.append("نزدیک کف روز قبل (PDL)")
            if reg_name == Regime.TRENDING.value and dx_val >= 22.0:
                drv.append(f"رژیم رونددار (ADX {dx_val:.0f})")
            elif reg_name == Regime.RANGING.value and ch_val >= 52.0:
                drv.append(f"رژیم رنج (Chop {ch_val:.0f})")
            elif reg_name == Regime.HIGH_VOL_BREAKOUT.value:
                drv.append("نوسان بالا / شکست محدوده")
            if bb_width_atr < 1.35:
                drv.append("فشردگی باند بولینگر (آستانه حرکت)")
            if r14 >= 0.72:
                drv.append("اشباع خرید RSI")
            elif r14 <= 0.28:
                drv.append("اشباع فروش RSI")
            last_drivers = drv[:4]

    if not rows_X:
        return FeatureFrame(
            X=np.zeros((0, n_feat), dtype=np.float32),
            bar_indices=np.zeros(0, dtype=np.int32),
            ts_ms=np.zeros(0, dtype=np.int64),
            closes=np.zeros(0, dtype=np.float64),
            atr14=np.zeros(0, dtype=np.float64),
        )

    return FeatureFrame(
        X=np.asarray(rows_X, dtype=np.float32),
        bar_indices=np.asarray(rows_idx, dtype=np.int32),
        ts_ms=np.asarray(rows_ts, dtype=np.int64),
        closes=np.asarray(rows_close, dtype=np.float64),
        atr14=np.asarray(rows_atr, dtype=np.float64),
        regimes=rows_reg,
        sessions=rows_sess,
        news_blocked=np.asarray(rows_nb, dtype=bool),
        mins_to_tier1=rows_m2t1,
        nearest_bsl=np.asarray(rows_bsl, dtype=np.float64),
        nearest_ssl=np.asarray(rows_ssl, dtype=np.float64),
        nearest_bull_ob=np.asarray(rows_bob, dtype=np.float64),
        nearest_bear_ob=np.asarray(rows_sob, dtype=np.float64),
        nearest_pdh=np.asarray(rows_pdh, dtype=np.float64),
        nearest_pdl=np.asarray(rows_pdl, dtype=np.float64),
        drivers_last=last_drivers,
    )
