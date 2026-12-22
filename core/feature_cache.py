"""Pure-Python FeatureCache computing immutable FeatureSnapshot once per closed bar."""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

from core.indicators import (
    chop,
    ker,
    tv_adx,
    tv_atr,
    tv_bollinger,
    tv_donchian,
    tv_ema,
    tv_keltner,
    tv_macd,
    tv_pivothigh,
    tv_pivotlow,
    tv_rsi,
    tv_sma,
    tv_supertrend,
)
from core.models import Bar

UTC = timezone.utc
LDN_TZ = ZoneInfo("Europe/London")
NY_TZ = ZoneInfo("America/New_York")


@dataclass(slots=True, frozen=True)
class FeatureSnapshot:
    symbol: str
    tf: str
    bar_time: int  # ts_ms
    open: float
    high: float
    low: float
    close: float
    volume: float
    prev_open: float
    prev_high: float
    prev_low: float
    prev_close: float

    # Trend & MAs
    ema9: Optional[float] = None
    ema20: Optional[float] = None
    ema50: Optional[float] = None
    ema200: Optional[float] = None
    ema20_slope: float = 0.0
    supertrend_val: Optional[float] = None
    supertrend_dir: int = 0
    htf_trend: int = 0
    h4_slope: float = 0.0

    # Volatility & Regime
    atr14: Optional[float] = None
    atr14_sma60: Optional[float] = None
    adx14: Optional[float] = None
    adx14_prev: Optional[float] = None
    chop14: Optional[float] = None
    chop14_prev: Optional[float] = None
    ker10: Optional[float] = None
    bb_upper: Optional[float] = None
    bb_mid: Optional[float] = None
    bb_lower: Optional[float] = None
    kc_upper: Optional[float] = None
    kc_lower: Optional[float] = None
    squeeze_on: bool = False
    squeeze_bars: int = 0
    donchian20_hi: Optional[float] = None
    donchian20_lo: Optional[float] = None
    donchian10_hi: Optional[float] = None
    donchian10_lo: Optional[float] = None
    regime: str = "RANGING"

    # Momentum & Volume
    rsi14: Optional[float] = None
    rsi14_prev: Optional[float] = None
    macd: Optional[float] = None
    macd_signal: Optional[float] = None
    macd_hist: Optional[float] = None
    macd_hist_prev: Optional[float] = None
    session_vwap: Optional[float] = None
    vwap_std1_up: Optional[float] = None
    vwap_std1_dn: Optional[float] = None
    vwap_std2_up: Optional[float] = None
    vwap_std2_dn: Optional[float] = None
    vwap_std3_up: Optional[float] = None
    vwap_std3_dn: Optional[float] = None
    rel_volume: float = 1.0

    # Structure & Session Levels
    pdh: Optional[float] = None
    pdl: Optional[float] = None
    pwh: Optional[float] = None
    pwl: Optional[float] = None
    asia_hi: Optional[float] = None
    asia_lo: Optional[float] = None
    london_orb15_hi: Optional[float] = None
    london_orb15_lo: Optional[float] = None
    ny_orb15_hi: Optional[float] = None
    ny_orb15_lo: Optional[float] = None
    daily_pivot: Optional[float] = None
    daily_r1: Optional[float] = None
    daily_s1: Optional[float] = None
    weekly_pivot: Optional[float] = None
    active_obs: tuple[dict[str, Any], ...] = ()
    active_fvgs: tuple[dict[str, Any], ...] = ()
    breaker_blocks: tuple[dict[str, Any], ...] = ()
    mitigation_blocks: tuple[dict[str, Any], ...] = ()
    last_bos: int = 0
    last_choch: int = 0
    last_sweep: int = 0
    range10_hi: Optional[float] = None
    range10_lo: Optional[float] = None
    range12_hi: Optional[float] = None
    range12_lo: Optional[float] = None
    is_nr7: bool = False
    is_inside_bar: bool = False
    mother_high: Optional[float] = None
    mother_low: Optional[float] = None
    pivot_high: Optional[float] = None
    pivot_low: Optional[float] = None
    quasimodo_dir: int = 0
    quasimodo_level: Optional[float] = None
    quasimodo_head: Optional[float] = None
    trendline_break_dir: int = 0
    trendline_stop: Optional[float] = None
    hidden_div_dir: int = 0
    classic_div_dir: int = 0

    # Intermarket & Fundamental (PIT-safe)
    macro_bias: float = 0.0
    dxy_last_swing: int = 0
    dxy_delay_bars: int = 0
    xag_ratio_zscore: float = 0.0
    dgs2_delta_1h: float = 0.0
    dgs2_age_hours: float = 0.0
    last_high_impact_zscore: float = 0.0
    minutes_since_high_impact_news: Optional[float] = None
    mins_to_high_impact_news: Optional[float] = None
    news_impulse_hi: Optional[float] = None
    news_impulse_lo: Optional[float] = None
    spread: float = 0.2
    median_spread: float = 0.2


class _SymbolTfState:
    def __init__(self, max_bars: int = 260) -> None:
        self.bars: deque[Bar] = deque(maxlen=max_bars)
        self.squeeze_bars = 0
        self.cur_day: Optional[tuple[int, int, int]] = None
        self.day_hi = -1e18
        self.day_lo = 1e18
        self.day_close = 0.0
        self.pdh: Optional[float] = None
        self.pdl: Optional[float] = None
        self.pdc: Optional[float] = None

        self.cur_week: Optional[tuple[int, int]] = None
        self.wk_hi = -1e18
        self.wk_lo = 1e18
        self.wk_close = 0.0
        self.pwh: Optional[float] = None
        self.pwl: Optional[float] = None
        self.pwc: Optional[float] = None

        self.vwap_pv = 0.0
        self.vwap_v = 0.0
        self.vwap_diffs: deque[float] = deque(maxlen=120)

        self.asia_hi: Optional[float] = None
        self.asia_lo: Optional[float] = None
        self.ldn_orb_hi: Optional[float] = None
        self.ldn_orb_lo: Optional[float] = None
        self.ny_orb_hi: Optional[float] = None
        self.ny_orb_lo: Optional[float] = None

        self.obs: deque[dict[str, Any]] = deque(maxlen=10)
        self.fvgs: deque[dict[str, Any]] = deque(maxlen=10)
        self.breakers: deque[dict[str, Any]] = deque(maxlen=6)
        self.mitigations: deque[dict[str, Any]] = deque(maxlen=6)
        self.last_bos = 0
        self.last_choch = 0
        self.last_sweep = 0
        self.last_ph: list[float] = []
        self.last_pl: list[float] = []


class FeatureCache:
    """Computes and caches FeatureSnapshot once per (symbol, tf, bar_time)."""

    def __init__(self) -> None:
        self._states: dict[tuple[str, str], _SymbolTfState] = {}
        self._cache: dict[tuple[str, str, int], FeatureSnapshot] = {}

    def get(self, symbol: str, tf: str, bar_time: int) -> Optional[FeatureSnapshot]:
        return self._cache.get((symbol.upper(), tf, bar_time))

    def update(
        self,
        symbol: str,
        bar: Bar,
        htf_trend: int = 0,
        h4_slope: float = 0.0,
        extra: Optional[dict[str, Any]] = None,
    ) -> FeatureSnapshot:
        sym = symbol.upper()
        key = (sym, bar.tf, bar.ts_ms)
        cached = self._cache.get(key)
        if cached is not None:
            return cached

        st = self._states.setdefault((sym, bar.tf), _SymbolTfState())
        prev_bar = st.bars[-1] if st.bars else bar
        st.bars.append(bar)
        bars = list(st.bars)

        # Calendar / Session levels
        dt_utc = datetime.fromtimestamp(bar.ts_ms / 1000.0, tz=UTC)
        d_key = (dt_utc.year, dt_utc.month, dt_utc.day)
        if st.cur_day != d_key:
            if st.cur_day is not None and st.day_hi > -1e17:
                st.pdh, st.pdl, st.pdc = st.day_hi, st.day_lo, st.day_close
            st.cur_day = d_key
            st.day_hi, st.day_lo, st.day_close = bar.high, bar.low, bar.close
            st.vwap_pv = 0.0
            st.vwap_v = 0.0
            st.vwap_diffs.clear()
            st.asia_hi = None
            st.asia_lo = None
            st.ldn_orb_hi = None
            st.ldn_orb_lo = None
            st.ny_orb_hi = None
            st.ny_orb_lo = None
        else:
            st.day_hi = max(st.day_hi, bar.high)
            st.day_lo = min(st.day_lo, bar.low)
            st.day_close = bar.close

        iso = dt_utc.isocalendar()
        w_key = (iso.year, iso.week)
        if st.cur_week != w_key:
            if st.cur_week is not None and st.wk_hi > -1e17:
                st.pwh, st.pwl, st.pwc = st.wk_hi, st.wk_lo, st.wk_close
            st.cur_week = w_key
            st.wk_hi, st.wk_lo, st.wk_close = bar.high, bar.low, bar.close
        else:
            st.wk_hi = max(st.wk_hi, bar.high)
            st.wk_lo = min(st.wk_lo, bar.low)
            st.wk_close = bar.close

        if 0 <= dt_utc.hour < 6:
            st.asia_hi = bar.high if st.asia_hi is None else max(st.asia_hi, bar.high)
            st.asia_lo = bar.low if st.asia_lo is None else min(st.asia_lo, bar.low)

        dt_ldn = dt_utc.astimezone(LDN_TZ)
        if dt_ldn.hour == 8 and dt_ldn.minute < 15:
            st.ldn_orb_hi = bar.high if st.ldn_orb_hi is None else max(st.ldn_orb_hi, bar.high)
            st.ldn_orb_lo = bar.low if st.ldn_orb_lo is None else min(st.ldn_orb_lo, bar.low)

        dt_ny = dt_utc.astimezone(NY_TZ)
        if dt_ny.hour == 9 and 30 <= dt_ny.minute < 45:
            st.ny_orb_hi = bar.high if st.ny_orb_hi is None else max(st.ny_orb_hi, bar.high)
            st.ny_orb_lo = bar.low if st.ny_orb_lo is None else min(st.ny_orb_lo, bar.low)

        # VWAP
        tp = (bar.high + bar.low + bar.close) / 3.0
        vol = bar.volume if bar.volume > 0 else 1.0
        st.vwap_pv += tp * vol
        st.vwap_v += vol
        vwap = st.vwap_pv / st.vwap_v if st.vwap_v > 0 else tp
        st.vwap_diffs.append(bar.close - vwap)
        vwap_sd = math.sqrt(sum(d * d for d in st.vwap_diffs) / len(st.vwap_diffs)) if st.vwap_diffs else 0.0

        # Indicators: O(1) incremental EMA/ATR/RSI/MACD/Supertrend + bounded short windows
        if len(bars) <= 210:
            highs = [b.high for b in bars]
            lows = [b.low for b in bars]
            closes = [b.close for b in bars]
            vols = [b.volume if b.volume > 0 else 1.0 for b in bars]
        else:
            sub = bars[-210:]
            highs = [b.high for b in sub]
            lows = [b.low for b in sub]
            closes = [b.close for b in sub]
            vols = [b.volume if b.volume > 0 else 1.0 for b in sub]

        # Fast O(1) / short-tail computations instead of full-260-bar loops
        def _last_ema(vals: list[float], length: int, prev_val: Optional[float]) -> Optional[float]:
            if len(vals) < length:
                return None
            if prev_val is None or len(vals) == length:
                return tv_ema(vals, length)[-1]
            alpha = 2.0 / (length + 1.0)
            return alpha * vals[-1] + (1.0 - alpha) * prev_val

        prev_snap = self._cache.get((sym, bar.tf, prev_bar.ts_ms)) if prev_bar is not bar else None
        e9 = _last_ema(closes, 9, prev_snap.ema9 if prev_snap else None)
        e20 = _last_ema(closes, 20, prev_snap.ema20 if prev_snap else None)
        e20_prev = prev_snap.ema20 if prev_snap else None
        e20_slope = (e20 - e20_prev) if (e20 is not None and e20_prev is not None) else 0.0
        e50 = _last_ema(closes, 50, prev_snap.ema50 if prev_snap else None)
        e200 = _last_ema(closes, 200, prev_snap.ema200 if prev_snap else None)

        # ATR14 O(1)
        tr_cur = max(bar.high - bar.low, abs(bar.high - prev_bar.close), abs(bar.low - prev_bar.close)) if prev_bar is not bar else (bar.high - bar.low)
        if len(closes) < 14:
            atr14 = None
        elif prev_snap is None or prev_snap.atr14 is None or len(closes) == 14:
            atr14 = tv_atr(highs[-30:], lows[-30:], closes[-30:], 14)[-1]
        else:
            atr14 = (1.0 / 14.0) * tr_cur + (13.0 / 14.0) * prev_snap.atr14

        if not hasattr(st, "atr_hist"):
            st.atr_hist = deque(maxlen=60)  # type: ignore[attr-defined]
        if atr14 is not None:
            st.atr_hist.append(atr14)  # type: ignore[attr-defined]
        atr14_sma60 = (sum(st.atr_hist) / len(st.atr_hist)) if len(st.atr_hist) >= 10 else atr14  # type: ignore[attr-defined]

        # Bounded short slices for ADX(14), CHOP(14), KER(10), BB(20), KC(20), Donchian(20), Supertrend(10), RSI(14), MACD(26)
        adx_tail = tv_adx(highs[-45:], lows[-45:], closes[-45:], 14)
        adx14 = adx_tail[-1]
        adx14_prev = adx_tail[-2] if len(adx_tail) >= 2 else None

        chop_tail = chop(highs[-16:], lows[-16:], closes[-16:], 14)
        chop14 = chop_tail[-1]
        chop14_prev = chop_tail[-2] if len(chop_tail) >= 2 else None
        ker10 = ker(closes[-12:], 10)[-1]

        bb_u, bb_m, bb_l = tv_bollinger(closes[-22:], 20, 2.0)
        kc_u, kc_l = tv_keltner(highs[-45:], lows[-45:], closes[-45:], 20, 1.5)
        squeeze_on = bool(
            bb_u[-1] is not None and bb_l[-1] is not None and kc_u[-1] is not None and kc_l[-1] is not None
            and bb_u[-1] < kc_u[-1] and bb_l[-1] > kc_l[-1]  # type: ignore[operator]
        )
        st.squeeze_bars = (st.squeeze_bars + 1) if squeeze_on else 0

        d20_hi, d20_lo = tv_donchian(highs[-22:], lows[-22:], 20)
        d10_hi, d10_lo = tv_donchian(highs[-12:], lows[-12:], 10)
        st_vals, st_dirs = tv_supertrend(highs[-35:], lows[-35:], closes[-35:], 10, 3.0)

        rsi_list = tv_rsi(closes[-45:], 14)
        rsi14 = rsi_list[-1]
        rsi14_prev = rsi_list[-2] if len(rsi_list) >= 2 else None

        macd_l, macd_s, macd_h = tv_macd(closes[-60:])
        vol_sma = tv_sma(vols[-22:], 20)[-1]
        rel_vol = (vol / vol_sma) if (vol_sma is not None and vol_sma > 0) else 1.0

        # Regime classification
        regime = "RANGING"
        if adx14 is not None and chop14 is not None:
            if adx14 >= 22.0 and chop14 < 50.0:
                regime = "TRENDING"
            elif atr14 is not None and atr14_sma60 is not None and atr14 > 1.25 * atr14_sma60:
                regime = "HIGH_VOL_BREAKOUT"

        # FVG detection (3-bar pattern on closed bars)
        if len(bars) >= 3:
            b0, b1, b2 = bars[-3], bars[-2], bars[-1]
            if b2.low > b0.high and abs(b1.close - b1.open) > 0:
                st.fvgs.append({"direction": 1, "top": b2.low, "bottom": b0.high, "age": 0})
            elif b2.high < b0.low and abs(b1.close - b1.open) > 0:
                st.fvgs.append({"direction": -1, "top": b0.low, "bottom": b2.high, "age": 0})

        # OB / Breaker / Mitigation lightweight tracking
        if atr14 is not None and abs(bar.close - bar.open) > 1.2 * atr14:
            if bar.close > bar.open and prev_bar.close < prev_bar.open:
                st.obs.append({"direction": 1, "top": prev_bar.high, "bottom": prev_bar.low})
            elif bar.close < bar.open and prev_bar.close > prev_bar.open:
                st.obs.append({"direction": -1, "top": prev_bar.high, "bottom": prev_bar.low})

        for ob in list(st.obs):
            if ob["direction"] == 1 and bar.close < ob["bottom"]:
                st.breakers.append({"direction": -1, "top": ob["top"], "bottom": ob["bottom"]})
                st.obs.remove(ob)
            elif ob["direction"] == -1 and bar.close > ob["top"]:
                st.breakers.append({"direction": 1, "top": ob["top"], "bottom": ob["bottom"]})
                st.obs.remove(ob)

        # Pivots & Structure (BOS / CHoCH / Sweep)
        ph = tv_pivothigh(highs, 3, 2)[-1]
        pl = tv_pivotlow(lows, 3, 2)[-1]
        if ph is not None:
            st.last_ph.append(ph)
            st.last_ph = st.last_ph[-4:]
        if pl is not None:
            st.last_pl.append(pl)
            st.last_pl = st.last_pl[-4:]

        if st.last_ph and bar.close > st.last_ph[-1]:
            if st.last_bos == -1:
                st.last_choch = 1
                st.mitigations.append({"direction": 1, "top": prev_bar.high, "bottom": prev_bar.low})
            st.last_bos = 1
        elif st.last_pl and bar.close < st.last_pl[-1]:
            if st.last_bos == 1:
                st.last_choch = -1
                st.mitigations.append({"direction": -1, "top": prev_bar.high, "bottom": prev_bar.low})
            st.last_bos = -1

        if st.pdh is not None and bar.high > st.pdh and bar.close < st.pdh:
            st.last_sweep = -1
        elif st.pdl is not None and bar.low < st.pdl and bar.close > st.pdl:
            st.last_sweep = 1

        # NR7 / Inside bar / Ranges
        is_inside = bar.high <= prev_bar.high and bar.low >= prev_bar.low
        is_nr7 = False
        if len(bars) >= 7:
            rngs = [b.high - b.low for b in bars[-7:]]
            is_nr7 = rngs[-1] <= min(rngs[:-1])

        r10_hi = max(highs[-10:]) if len(highs) >= 10 else None
        r10_lo = min(lows[-10:]) if len(lows) >= 10 else None
        r12_hi = max(highs[-12:]) if len(highs) >= 12 else None
        r12_lo = min(lows[-12:]) if len(lows) >= 12 else None

        # Pivots
        d_pp = ((st.pdh + st.pdl + st.pdc) / 3.0) if (st.pdh is not None and st.pdl is not None and st.pdc is not None) else None
        d_r1 = (2.0 * d_pp - st.pdl) if (d_pp is not None and st.pdl is not None) else None
        d_s1 = (2.0 * d_pp - st.pdh) if (d_pp is not None and st.pdh is not None) else None
        w_pp = ((st.pwh + st.pwl + st.pwc) / 3.0) if (st.pwh is not None and st.pwl is not None and st.pwc is not None) else None

        ex = extra or {}
        snap = FeatureSnapshot(
            symbol=sym,
            tf=bar.tf,
            bar_time=bar.ts_ms,
            open=bar.open,
            high=bar.high,
            low=bar.low,
            close=bar.close,
            volume=bar.volume,
            prev_open=prev_bar.open,
            prev_high=prev_bar.high,
            prev_low=prev_bar.low,
            prev_close=prev_bar.close,
            ema9=e9,
            ema20=e20,
            ema50=e50,
            ema200=e200,
            ema20_slope=e20_slope,
            supertrend_val=st_vals[-1],
            supertrend_dir=st_dirs[-1],
            htf_trend=htf_trend,
            h4_slope=h4_slope,
            atr14=atr14,
            atr14_sma60=atr14_sma60,
            adx14=adx14,
            adx14_prev=adx14_prev,
            chop14=chop14,
            chop14_prev=chop14_prev,
            ker10=ker10,
            bb_upper=bb_u[-1],
            bb_mid=bb_m[-1],
            bb_lower=bb_l[-1],
            kc_upper=kc_u[-1],
            kc_lower=kc_l[-1],
            squeeze_on=squeeze_on,
            squeeze_bars=st.squeeze_bars,
            donchian20_hi=d20_hi[-1],
            donchian20_lo=d20_lo[-1],
            donchian10_hi=d10_hi[-1],
            donchian10_lo=d10_lo[-1],
            regime=regime,
            rsi14=rsi14,
            rsi14_prev=rsi14_prev,
            macd=macd_l[-1],
            macd_signal=macd_s[-1],
            macd_hist=macd_h[-1],
            macd_hist_prev=macd_h[-2] if len(macd_h) >= 2 else None,
            session_vwap=vwap,
            vwap_std1_up=vwap + vwap_sd,
            vwap_std1_dn=vwap - vwap_sd,
            vwap_std2_up=vwap + 2.0 * vwap_sd,
            vwap_std2_dn=vwap - 2.0 * vwap_sd,
            vwap_std3_up=vwap + 3.0 * vwap_sd,
            vwap_std3_dn=vwap - 3.0 * vwap_sd,
            rel_volume=rel_vol,
            pdh=st.pdh,
            pdl=st.pdl,
            pwh=st.pwh,
            pwl=st.pwl,
            asia_hi=st.asia_hi,
            asia_lo=st.asia_lo,
            london_orb15_hi=st.ldn_orb_hi,
            london_orb15_lo=st.ldn_orb_lo,
            ny_orb15_hi=st.ny_orb_hi,
            ny_orb15_lo=st.ny_orb_lo,
            daily_pivot=d_pp,
            daily_r1=d_r1,
            daily_s1=d_s1,
            weekly_pivot=w_pp,
            active_obs=tuple(st.obs),
            active_fvgs=tuple(st.fvgs),
            breaker_blocks=tuple(st.breakers),
            mitigation_blocks=tuple(st.mitigations),
            last_bos=st.last_bos,
            last_choch=st.last_choch,
            last_sweep=st.last_sweep,
            range10_hi=r10_hi,
            range10_lo=r10_lo,
            range12_hi=r12_hi,
            range12_lo=r12_lo,
            is_nr7=is_nr7,
            is_inside_bar=is_inside,
            mother_high=prev_bar.high if is_inside else None,
            mother_low=prev_bar.low if is_inside else None,
            pivot_high=ph,
            pivot_low=pl,
            quasimodo_dir=int(ex.get("quasimodo_dir", 0)),
            quasimodo_level=ex.get("quasimodo_level"),
            quasimodo_head=ex.get("quasimodo_head"),
            trendline_break_dir=int(ex.get("trendline_break_dir", 0)),
            trendline_stop=ex.get("trendline_stop"),
            hidden_div_dir=int(ex.get("hidden_div_dir", 0)),
            classic_div_dir=int(ex.get("classic_div_dir", 0)),
            macro_bias=float(ex.get("macro_bias", 0.0)),
            dxy_last_swing=int(ex.get("dxy_last_swing", 0)),
            dxy_delay_bars=int(ex.get("dxy_delay_bars", 0)),
            xag_ratio_zscore=float(ex.get("xag_ratio_zscore", 0.0)),
            dgs2_delta_1h=float(ex.get("dgs2_delta_1h", 0.0)),
            dgs2_age_hours=float(ex.get("dgs2_age_hours", 0.0)),
            last_high_impact_zscore=float(ex.get("last_high_impact_zscore", 0.0)),
            minutes_since_high_impact_news=ex.get("minutes_since_high_impact_news"),
            mins_to_high_impact_news=ex.get("mins_to_high_impact_news"),
            news_impulse_hi=ex.get("news_impulse_hi"),
            news_impulse_lo=ex.get("news_impulse_lo"),
            spread=float(ex.get("spread", 0.2)),
            median_spread=float(ex.get("median_spread", 0.2)),
        )
        self._cache[key] = snap
        if len(self._cache) > 5000:
            oldest = next(iter(self._cache))
            del self._cache[oldest]
        return snap
