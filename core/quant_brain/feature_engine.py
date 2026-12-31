"""Zero-lookahead scientific feature extraction for XAUUSD (pure Python, zero broker/API deps)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from core.indicators import (
    chop,
    ker,
    tv_adx,
    tv_atr,
    tv_bollinger,
    tv_donchian,
    tv_ema,
    tv_rsi,
)
from core.models import Bar
from core.mtf_context import PERIOD_5M_MS, PERIOD_15M_MS, compute_mtf_arrays, compute_sub_htf_arrays
from core.patterns import FlagDetector
from core.quant_brain.structure_entry_engine import CausalStructureTracker, get_v5_profile
from core.sessions import classify as classify_session
from core.structure_analyzer import StructureAnalyzer
from fundamental.macro_proxies import align_oil_bars_pit, compute_oil_gold_metrics


@dataclass(slots=True)
class QuantFeatureBar:
    idx: int
    ts_ms: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    utc_hour: int
    day_of_week: int
    session: str
    is_killzone: bool
    ema20: float
    ema50: float
    ema200: float
    ema_trend: int
    rsi14: float
    atr14: float
    atr_pct: float
    adx14: float
    chop14: float
    ker10: float
    bb_pos: float
    donchian_break: int
    sweep_dir: int
    bos_dir: int
    fvg_dir: int
    regime: str
    htf_1h_trend: int
    htf_4h_trend: int
    macro_bias: float = 0.0
    pdh: float = 0.0
    pdl: float = 0.0
    near_pdh_pdl: int = 0
    htf_d1_trend: int = 0
    htf_1h_fractal: int = 0
    htf_4h_fractal: int = 0
    htf_d1_fractal: int = 0
    htf_1h_warm: bool = False
    htf_4h_warm: bool = False
    htf_d1_warm: bool = False
    adr14: float = 0.0
    adr_dir_up: float = 0.0
    adr_dir_dn: float = 0.0
    adr_range_pct: float = 0.0
    range_pos: float = 0.5
    range_zone: str = "MID_RANGE"
    is_mid_range: bool = True
    struct_leg_num: int = 0
    struct_bias: int = 0
    magnetic_target_price: float = 0.0
    magnetic_target_kind: str = "NONE"
    room_to_target_atr: float = 0.0
    flag_dir: int = 0
    near_sr_dir: int = 0
    wick_sweep_dir: int = 0
    safe_sl_long: float = 0.0
    safe_sl_short: float = 0.0
    oil_macro_bias: float = 0.0
    fvg_retest_dir: int = 0
    wick_ratio_lower: float = 0.0
    wick_ratio_upper: float = 0.0
    dist_ema20_atr: float = 0.0
    utc_minute: int = 0
    htf_5m_trend: int = 0
    htf_5m_warm: bool = False
    htf_15m_trend: int = 0
    htf_15m_fractal: int = 0
    htf_15m_warm: bool = False
    mtf_consensus_score: float = 0.0
    mtf_bias_dir: int = 0
    atr_avg_60: float = 0.0
    structure_state: str = "RANGING"
    trendline_break_dir: int = 0
    choch_dir: int = 0
    immediate_res: float = 0.0
    immediate_sup: float = 0.0
    retest_zone_buy: float = 0.0
    retest_zone_sell: float = 0.0
    next_supply_tp1: float = 0.0
    next_demand_tp1: float = 0.0
    major_immediate_res: float = 0.0
    major_res_touches: int = 0
    major_res_is_htf: bool = False
    major_immediate_sup: float = 0.0
    major_sup_touches: int = 0
    major_sup_is_htf: bool = False


def compute_mtf_consensus(
    tf_ms: int,
    d1_trend: int, d1_warm: bool,
    h4_trend: int, h4_fractal: int, h4_warm: bool,
    h1_trend: int, h1_fractal: int, h1_warm: bool,
    m15_trend: int, m15_fractal: int, m15_warm: bool,
    m5_trend: int, m5_warm: bool,
) -> tuple[float, int]:
    """Top-Down causal MTF consensus in [-100.0, +100.0] + directional bias (-1/0/+1)."""
    weighted_sum = 0.0
    active_weight = 0.0

    def _add(signal: float, weight: float, enabled: bool) -> None:
        nonlocal weighted_sum, active_weight
        if enabled:
            weighted_sum += signal * weight
            active_weight += weight

    # 1D Macro layer (weight 20)
    _add(float(d1_trend), 20.0, d1_warm and tf_ms < 86_400_000)

    # 4H Structure layer (weight 25: 70% EMA trend + 30% fractal)
    h4_sig = 0.7 * h4_trend + 0.3 * (h4_fractal if h4_fractal != 0 else h4_trend)
    _add(h4_sig, 25.0, h4_warm and tf_ms < 14_400_000)

    # 1H Operational trend layer (weight 25)
    h1_sig = 0.7 * h1_trend + 0.3 * (h1_fractal if h1_fractal != 0 else h1_trend)
    _add(h1_sig, 25.0, h1_warm and tf_ms < 3_600_000)

    # 15m Bridge layer for 5m & 1m (weight 20)
    m15_sig = 0.7 * m15_trend + 0.3 * (m15_fractal if m15_fractal != 0 else m15_trend)
    _add(m15_sig, 20.0, m15_warm and tf_ms < 900_000)

    # 5m Micro-bridge layer for 1m (weight 10)
    _add(float(m5_trend), 10.0, m5_warm and tf_ms < 300_000)

    if active_weight <= 0.0:
        return 0.0, 0

    score = round(max(-100.0, min(100.0, (weighted_sum / active_weight) * 100.0)), 1)
    bias = 1 if score >= 40.0 else (-1 if score <= -40.0 else 0)
    return score, bias


def _infer_tf_ms(bars: list[Bar]) -> int:
    """Infer base bar period in ms causally from sample deltas (fallback to Bar.tf label)."""
    deltas: list[int] = []
    for k in range(1, min(len(bars), 40)):
        d = bars[k].ts_ms - bars[k - 1].ts_ms
        if d > 0:
            deltas.append(d)
    if deltas:
        deltas.sort()
        return deltas[len(deltas) // 2]
    tf_raw = (bars[0].tf if bars else "15m").strip()
    return {
        "10s": 10_000, "30s": 30_000,
        "1m": 60_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000,
        "1H": 3_600_000, "1h": 3_600_000, "4H": 14_400_000, "4h": 14_400_000,
        "1D": 86_400_000, "1d": 86_400_000, "1W": 604_800_000, "1M": 2_592_000_000,
    }.get(tf_raw, 900_000)


def _infer_tf_label(bars: list[Bar], tf_ms: int) -> str:
    """Infer normalized timeframe label from period_ms (fallback to Bar.tf)."""
    ms_map = {
        10_000: "10s",
        30_000: "30s",
        60_000: "1m",
        300_000: "5m",
        900_000: "15m",
        1_800_000: "30m",
        3_600_000: "1H",
        14_400_000: "4H",
        86_400_000: "1D",
    }
    if tf_ms in ms_map:
        return ms_map[tf_ms]
    return (bars[0].tf if bars else "15m").strip()


def _causal_htf_sr_series(bars: list[Bar], period_ms: int) -> list[tuple[float, float]]:
    """Strictly closed-bar prior HTF swing high/low pair aligned to each base bar (zero lookahead)."""
    buckets: list[tuple[int, float, float]] = []
    bar_to_closed_bucket: list[int] = []
    cur_k: Optional[int] = None
    for b in bars:
        k = (b.ts_ms // period_ms) * period_ms
        if cur_k is None or k > cur_k:
            buckets.append((k, b.high, b.low))
            cur_k = k
        else:
            bk, bh, bl = buckets[-1]
            buckets[-1] = (bk, max(bh, b.high), min(bl, b.low))
        bar_to_closed_bucket.append(len(buckets) - 2)

    last_ph = 0.0
    last_pl = 0.0
    b_levels: list[tuple[float, float]] = []
    for bi in range(len(buckets)):
        p = bi - 2
        if p >= 2:
            hp = buckets[p][1]
            if hp >= buckets[p - 2][1] and hp >= buckets[p - 1][1] and hp > buckets[p + 1][1] and hp > buckets[bi][1]:
                last_ph = hp
            lp = buckets[p][2]
            if lp <= buckets[p - 2][2] and lp <= buckets[p - 1][2] and lp < buckets[p + 1][2] and lp < buckets[bi][2]:
                last_pl = lp
        b_levels.append((last_ph, last_pl))
    return [b_levels[bi] if bi >= 0 else (0.0, 0.0) for bi in bar_to_closed_bucket]


def _htf_trend_series(bars_15m: list[Bar], period_ms: int) -> list[int]:
    """Compute closed-bar-only HTF EMA50/200 trend aligned to each 15m bar index."""
    buckets: list[Bar] = []
    bar_to_bucket: list[int] = []
    cur_k: Optional[int] = None

    for b in bars_15m:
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
        # Only use the PREVIOUS closed HTF bucket (index - 1) to guarantee zero lookahead
        bar_to_bucket.append(len(buckets) - 2)

    htf_closes = [b.close for b in buckets]
    ef = tv_ema(htf_closes, 20)
    es = tv_ema(htf_closes, 50)
    trends: list[int] = []
    for i in range(len(buckets)):
        f, s, c = ef[i], es[i], htf_closes[i]
        if f is None or s is None:
            trends.append(0)
        elif c > f and f > s:
            trends.append(1)
        elif c < f and f < s:
            trends.append(-1)
        else:
            trends.append(0)

    return [trends[bi] if bi >= 0 else 0 for bi in bar_to_bucket]


def extract_quant_features(
    bars_15m: list[Bar],
    macro_bias_by_ts: dict[int, float] | None = None,
    h1_bars: list[Bar] | None = None,
    h4_bars: list[Bar] | None = None,
    d1_bars: list[Bar] | None = None,
    oil_bars: list[Bar] | None = None,
) -> list[QuantFeatureBar]:
    """Extract zero-lookahead technical + MTF + structure (1-2-3-4/Flag/SR) + session + Oil/Gold macro features."""
    n = len(bars_15m)
    if n < 210:
        return []

    opens = [b.open for b in bars_15m]
    highs = [b.high for b in bars_15m]
    lows = [b.low for b in bars_15m]
    closes = [b.close for b in bars_15m]
    vols = [b.volume for b in bars_15m]
    ts_list = [b.ts_ms for b in bars_15m]

    ema20 = tv_ema(closes, 20)
    ema50 = tv_ema(closes, 50)
    ema200 = tv_ema(closes, 200)
    rsi14 = tv_rsi(closes, 14)
    atr14 = tv_atr(highs, lows, closes, 14)
    adx14 = tv_adx(highs, lows, closes, 14)
    chop14 = chop(highs, lows, closes, 14)
    ker10 = ker(closes, 10)
    bb_up, _bb_mid, bb_lo = tv_bollinger(closes, 20, 2.0)
    don_hi, don_lo = tv_donchian(highs, lows, 20)

    mtf = compute_mtf_arrays(bars_15m, h1_bars=h1_bars, h4_bars=h4_bars, d1_bars=d1_bars)
    h1_trends = mtf["h1_ema"]
    h4_trends = mtf["h4_ema"]
    d1_trends = mtf["d1_ema"]
    h1_fracs = mtf["h1_frac"]
    h4_fracs = mtf["h4_frac"]
    d1_fracs = mtf["d1_frac"]
    h1_warm = mtf["h1_warm"]
    h4_warm = mtf["h4_warm"]
    d1_warm = mtf["d1_warm"]
    adr14_arr = mtf["adr14"]
    adr_up_arr = mtf["adr_up"]
    adr_dn_arr = mtf["adr_dn"]
    adr_rng_arr = mtf["adr_rng"]

    tf_ms = _infer_tf_ms(bars_15m)
    m5_arr = compute_sub_htf_arrays(bars_15m, PERIOD_5M_MS, "5m", need_fractal=False) if tf_ms < PERIOD_5M_MS else None
    m15_arr = compute_sub_htf_arrays(bars_15m, PERIOD_15M_MS, "15m", need_fractal=True) if tf_ms < PERIOD_15M_MS else None

    # Compute strictly-prior-day PDH / PDL per UTC day (zero lookahead)
    day_hl: dict[int, tuple[float, float]] = {}
    bar_days: list[int] = []
    for b in bars_15m:
        d_key = int(b.ts_ms // 86_400_000)
        bar_days.append(d_key)
        if d_key not in day_hl:
            day_hl[d_key] = (b.high, b.low)
        else:
            ph, pl = day_hl[d_key]
            day_hl[d_key] = (max(ph, b.high), min(pl, b.low))

    sorted_days = sorted(day_hl.keys())
    prev_day_map: dict[int, tuple[float, float]] = {}
    for idx_d, dk in enumerate(sorted_days):
        if idx_d > 0:
            prev_day_map[dk] = day_hl[sorted_days[idx_d - 1]]

    # Causal Structure Analyzer (Dealing Range, 1-2-3-4 Legs, S/R, Sweeps), FlagDetector & V5.1 Tracker
    tf_lbl = _infer_tf_label(bars_15m, tf_ms)
    v5_prof = get_v5_profile(tf_lbl)
    htf_sr_sources: list[list[tuple[float, float]]] = []
    if v5_prof.use_htf_sr_wall:
        htf_period_map = {"1H": 3_600_000, "4H": 14_400_000, "1D": 86_400_000}
        for src_tf in v5_prof.htf_sources:
            p_ms = htf_period_map.get(src_tf, 0)
            if p_ms > tf_ms:
                htf_sr_sources.append(_causal_htf_sr_series(bars_15m, p_ms))

    struct_eng = StructureAnalyzer(fractal_len=2, range_lookback=48)
    flag_eng = FlagDetector(pole_atr=1.4, max_ret=0.55, flag_trade_enabled=True)
    v5_tracker = CausalStructureTracker(profile=v5_prof)
    struct_snaps = []
    v5_snaps = []
    flag_dirs: list[int] = []
    for i in range(n):
        a_i = atr14[i] if atr14[i] is not None else max(1e-6, highs[i] - lows[i])
        e20_i = ema20[i] if ema20[i] is not None else closes[i]
        htf_lvls_i: list[float] | None = None
        if htf_sr_sources:
            lvls: list[float] = []
            for src in htf_sr_sources:
                ph_h, pl_h = src[i]
                if ph_h > 0.0:
                    lvls.append(ph_h)
                if pl_h > 0.0:
                    lvls.append(pl_h)
            if lvls:
                htf_lvls_i = lvls
        struct_snaps.append(struct_eng.update(i, highs, lows, closes, opens, ts_list, a_i))
        v5_snaps.append(v5_tracker.update(i, opens, highs, lows, closes, ts_list, a_i, ema20=e20_i, htf_levels=htf_lvls_i))
        fs = flag_eng.update(i, highs, lows, closes, vols, atr14[i])
        flag_dirs.append(1 if fs.bull_flag else (-1 if fs.bear_flag else 0))

    # Strictly PIT-aligned Oil closes when genuine Oil history is supplied
    oil_aligned = align_oil_bars_pit(ts_list, oil_bars) if oil_bars else []
    oil_bias_arr: list[float] = [0.0] * n
    if oil_aligned:
        for i in range(205, n):
            if oil_aligned[i] > 0.0:
                start_o = max(0, i - 60)
                if oil_aligned[start_o] > 0.0:
                    om = compute_oil_gold_metrics(
                        closes[start_o : i + 1],
                        oil_aligned[start_o : i + 1],
                        intraday_lookback=4,
                        momentum_lookback=20,
                        corr_window=20,
                    )
                    oil_bias_arr[i] = om.oil_macro_bias if om.available else 0.0

    out: list[QuantFeatureBar] = []
    active_bull_fvg: tuple[float, float, int] | None = None
    active_bear_fvg: tuple[float, float, int] | None = None
    for i in range(205, n):
        b = bars_15m[i]
        e20 = ema20[i]
        e50 = ema50[i]
        e200 = ema200[i]
        a14 = atr14[i]
        if e20 is None or e50 is None or e200 is None or a14 is None or a14 <= 0:
            continue

        r14 = rsi14[i] if rsi14[i] is not None else 50.0
        dx = adx14[i] if adx14[i] is not None else 20.0
        ch = chop14[i] if chop14[i] is not None else 50.0
        k10 = ker10[i] if ker10[i] is not None else 0.3

        ema_tr = 1 if (b.close > e50 and e50 > e200) else (-1 if (b.close < e50 and e50 < e200) else 0)

        bu = bb_up[i]
        bl = bb_lo[i]
        if bu is not None and bl is not None and (bu - bl) > 1e-9:
            bb_pos = max(-1.5, min(1.5, ((b.close - bl) / (bu - bl)) * 2.0 - 1.0))
        else:
            bb_pos = 0.0

        # Prior 20-bar Donchian breakout (strictly using prior bar's channel)
        d_hi_prev = don_hi[i - 1]
        d_lo_prev = don_lo[i - 1]
        don_brk = 0
        if d_hi_prev is not None and b.close > d_hi_prev:
            don_brk = 1
        elif d_lo_prev is not None and b.close < d_lo_prev:
            don_brk = -1

        # Liquidity sweep of prior 10-bar high/low with close back inside
        win_hi = max(highs[i - 10 : i])
        win_lo = min(lows[i - 10 : i])
        sweep_dir = 0
        if b.low < win_lo and b.close > win_lo:
            sweep_dir = 1
        elif b.high > win_hi and b.close < win_hi:
            sweep_dir = -1

        # Break of Structure (close breaks prior 10-bar extreme)
        bos_dir = 1 if b.close > win_hi else (-1 if b.close < win_lo else 0)

        # 3-bar Fair Value Gap (impulse marker kept for backward compatibility)
        fvg_dir = 0
        if bars_15m[i - 2].high < b.low:
            fvg_dir = 1
        elif bars_15m[i - 2].low > b.high:
            fvg_dir = -1

        # Causal TRUE FVG Retest tracking (expiry 12 bars, min gap >= 0.25 * ATR14)
        fvg_retest_dir = 0
        if active_bull_fvg is not None:
            z_lo, z_hi, c_idx = active_bull_fvg
            if (i - c_idx) > 12 or b.close < z_lo:
                active_bull_fvg = None
            elif i > c_idx and b.low <= z_hi and b.close >= z_lo and b.close > b.open:
                fvg_retest_dir = 1
                active_bull_fvg = None
        if active_bear_fvg is not None:
            z_lo, z_hi, c_idx = active_bear_fvg
            if (i - c_idx) > 12 or b.close > z_hi:
                active_bear_fvg = None
            elif i > c_idx and b.high >= z_lo and b.close <= z_hi and b.close < b.open:
                if fvg_retest_dir == 0:
                    fvg_retest_dir = -1
                active_bear_fvg = None

        # Register newly formed FVG strictly for FUTURE bars
        if bars_15m[i - 2].high < b.low and (b.low - bars_15m[i - 2].high) >= 0.25 * a14:
            active_bull_fvg = (bars_15m[i - 2].high, b.low, i)
        elif bars_15m[i - 2].low > b.high and (bars_15m[i - 2].low - b.high) >= 0.25 * a14:
            active_bear_fvg = (b.high, bars_15m[i - 2].low, i)

        bar_rng = max(1e-9, b.high - b.low)
        body_lo = min(b.open, b.close)
        body_hi = max(b.open, b.close)
        wick_ratio_lower = round((body_lo - b.low) / bar_rng, 4)
        wick_ratio_upper = round((b.high - body_hi) / bar_rng, 4)
        dist_ema20_atr = round((b.close - e20) / max(0.25, a14), 4)

        atr_win = [v for v in atr14[max(0, i - 59) : i + 1] if v is not None and v > 0]
        atr_avg_60 = (sum(atr_win) / len(atr_win)) if atr_win else a14
        atr_ratio = a14 / max(1e-6, atr_avg_60)

        atr_pct = (a14 / max(1.0, b.close)) * 100.0
        if dx >= 23.0 and ch <= 52.0:
            regime = "TRENDING"
        elif atr_ratio >= 1.45:
            regime = "VOLATILE"
        elif atr_ratio <= 0.65:
            regime = "QUIET"
        else:
            regime = "RANGING"

        dt = datetime.fromtimestamp(b.ts_ms / 1000.0, tz=timezone.utc)
        sess_info = classify_session(dt)
        sess = "NEWYORK" if sess_info.in_ny else ("LONDON" if sess_info.in_london else ("ASIA" if sess_info.in_asia else "OFF"))
        is_kz = sess_info.in_ldn_kz or sess_info.in_ny_kz

        mb = macro_bias_by_ts.get(b.ts_ms, 0.0) if macro_bias_by_ts else 0.0
        oil_mb = oil_bias_arr[i]
        if mb == 0.0 and oil_mb != 0.0:
            mb = round(oil_mb * 0.5, 2)
        elif mb != 0.0 and oil_mb != 0.0:
            mb = round(max(-100.0, min(100.0, mb * 0.85 + oil_mb * 0.15)), 2)

        sp = struct_snaps[i]
        v5s = v5_snaps[i]
        pdh_v, pdl_v = prev_day_map.get(bar_days[i], (0.0, 0.0))
        near_pd = 0
        if pdh_v > 0 and abs(b.close - pdh_v) <= 0.6 * a14:
            near_pd = 1
        elif pdl_v > 0 and abs(b.close - pdl_v) <= 0.6 * a14:
            near_pd = -1

        m5_tr = int(m5_arr["ema"][i]) if m5_arr is not None else 0
        m5_wm = bool(m5_arr["warm"][i]) if m5_arr is not None else False
        if m15_arr is not None:
            m15_tr = int(m15_arr["ema"][i])
            m15_fr = int(m15_arr["frac"][i])
            m15_wm = bool(m15_arr["warm"][i])
        else:
            m15_tr = ema_tr
            m15_fr = 0
            m15_wm = True

        mtf_score, mtf_bias = compute_mtf_consensus(
            tf_ms,
            d1_trends[i], d1_warm[i],
            h4_trends[i], h4_fracs[i], h4_warm[i],
            h1_trends[i], h1_fracs[i], h1_warm[i],
            m15_tr, m15_fr, m15_wm,
            m5_tr, m5_wm,
        )

        out.append(
            QuantFeatureBar(
                idx=i,
                ts_ms=b.ts_ms,
                open=b.open,
                high=b.high,
                low=b.low,
                close=b.close,
                volume=b.volume,
                utc_hour=dt.hour,
                day_of_week=dt.weekday(),
                session=sess,
                is_killzone=is_kz,
                ema20=e20,
                ema50=e50,
                ema200=e200,
                ema_trend=ema_tr,
                rsi14=r14,
                atr14=a14,
                atr_pct=atr_pct,
                adx14=dx,
                chop14=ch,
                ker10=k10,
                bb_pos=bb_pos,
                donchian_break=don_brk,
                sweep_dir=sweep_dir,
                bos_dir=bos_dir,
                fvg_dir=fvg_dir,
                regime=regime,
                htf_1h_trend=h1_trends[i],
                htf_4h_trend=h4_trends[i],
                macro_bias=mb,
                pdh=pdh_v,
                pdl=pdl_v,
                near_pdh_pdl=near_pd,
                htf_d1_trend=d1_trends[i],
                htf_1h_fractal=h1_fracs[i],
                htf_4h_fractal=h4_fracs[i],
                htf_d1_fractal=d1_fracs[i],
                htf_1h_warm=h1_warm[i],
                htf_4h_warm=h4_warm[i],
                htf_d1_warm=d1_warm[i],
                adr14=adr14_arr[i],
                adr_dir_up=adr_up_arr[i],
                adr_dir_dn=adr_dn_arr[i],
                adr_range_pct=adr_rng_arr[i],
                range_pos=sp.range_pos,
                range_zone=sp.range_zone,
                is_mid_range=sp.is_mid_range,
                struct_leg_num=sp.struct_leg_num,
                struct_bias=sp.struct_bias,
                magnetic_target_price=sp.magnetic_target_price,
                magnetic_target_kind=sp.magnetic_target_kind,
                room_to_target_atr=sp.room_to_target_atr,
                flag_dir=flag_dirs[i],
                near_sr_dir=sp.near_sr_dir,
                wick_sweep_dir=sp.wick_sweep_dir,
                safe_sl_long=sp.safe_sl_long,
                safe_sl_short=sp.safe_sl_short,
                oil_macro_bias=oil_mb,
                fvg_retest_dir=fvg_retest_dir,
                wick_ratio_lower=wick_ratio_lower,
                wick_ratio_upper=wick_ratio_upper,
                dist_ema20_atr=dist_ema20_atr,
                utc_minute=dt.minute,
                htf_5m_trend=m5_tr,
                htf_5m_warm=m5_wm,
                htf_15m_trend=m15_tr,
                htf_15m_fractal=m15_fr,
                htf_15m_warm=m15_wm,
                mtf_consensus_score=mtf_score,
                mtf_bias_dir=mtf_bias,
                atr_avg_60=round(atr_avg_60, 4),
                structure_state=v5s.structure_state,
                trendline_break_dir=v5s.trendline_break_dir,
                choch_dir=v5s.choch_dir,
                immediate_res=v5s.zones.immediate_resistance,
                immediate_sup=v5s.zones.immediate_support,
                retest_zone_buy=v5s.zones.retest_zone_buy,
                retest_zone_sell=v5s.zones.retest_zone_sell,
                next_supply_tp1=v5s.zones.next_supply_tp1,
                next_demand_tp1=v5s.zones.next_demand_tp1,
                major_immediate_res=v5s.zones.major_immediate_res,
                major_res_touches=v5s.zones.major_res_touches,
                major_res_is_htf=v5s.zones.major_res_is_htf,
                major_immediate_sup=v5s.zones.major_immediate_sup,
                major_sup_touches=v5s.zones.major_sup_touches,
                major_sup_is_htf=v5s.zones.major_sup_is_htf,
            )
        )
    return out
