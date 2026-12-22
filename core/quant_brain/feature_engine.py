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
from core.mtf_context import compute_mtf_arrays
from core.sessions import classify as classify_session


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
) -> list[QuantFeatureBar]:
    """Extract zero-lookahead technical + MTF (1H/4H/D1 EMA & Fractal) + session + macro features."""
    n = len(bars_15m)
    if n < 210:
        return []

    highs = [b.high for b in bars_15m]
    lows = [b.low for b in bars_15m]
    closes = [b.close for b in bars_15m]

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

    out: list[QuantFeatureBar] = []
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

        # 3-bar Fair Value Gap (completed at bar i, using bars i-2, i-1, i)
        fvg_dir = 0
        if bars_15m[i - 2].high < b.low:
            fvg_dir = 1
        elif bars_15m[i - 2].low > b.high:
            fvg_dir = -1

        atr_pct = (a14 / max(1.0, b.close)) * 100.0
        if dx >= 23.0 and ch <= 52.0:
            regime = "TRENDING"
        elif atr_pct >= 0.45:
            regime = "VOLATILE"
        elif atr_pct <= 0.08:
            regime = "QUIET"
        else:
            regime = "RANGING"

        dt = datetime.fromtimestamp(b.ts_ms / 1000.0, tz=timezone.utc)
        sess_info = classify_session(dt)
        sess = "NEWYORK" if sess_info.in_ny else ("LONDON" if sess_info.in_london else ("ASIA" if sess_info.in_asia else "OFF"))
        is_kz = sess_info.in_ldn_kz or sess_info.in_ny_kz

        mb = macro_bias_by_ts.get(b.ts_ms, 0.0) if macro_bias_by_ts else 0.0
        pdh_v, pdl_v = prev_day_map.get(bar_days[i], (0.0, 0.0))
        near_pd = 0
        if pdh_v > 0 and abs(b.close - pdh_v) <= 0.6 * a14:
            near_pd = 1
        elif pdl_v > 0 and abs(b.close - pdl_v) <= 0.6 * a14:
            near_pd = -1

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
            )
        )
    return out
