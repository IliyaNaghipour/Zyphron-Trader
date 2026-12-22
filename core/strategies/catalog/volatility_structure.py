"""Family 5: Volatility & Price Structure strategies (S25 - S29)."""
from __future__ import annotations

from typing import Optional

from core.feature_cache import FeatureSnapshot
from core.strategies.base import BaseCatalogStrategy, MarketContext, StrategySignal
from core.strategies.catalog.smc_ict import _make_sig, _valid_atr
from core.strategies.registry import register_strategy


@register_strategy("S25", "ATR Channel Volatility Expansion", "VOLATILITY_STRUCTURE", ("15m",), ("HIGH_VOL_BREAKOUT",), "SHADOW")
class S25AtrChannelExpansionStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.ema20 is None or snap.atr14_sma60 is None:
            return None
        if snap.spread > 2.0 * max(1e-6, snap.median_spread):
            return None
        if atr >= 0.85 * snap.atr14_sma60:
            return None
        up = snap.ema20 + 1.8 * atr
        lo = snap.ema20 - 1.8 * atr
        if snap.close > up and snap.htf_trend >= 0:
            return _make_sig(1, snap.close, max(0.5 * atr, snap.close - snap.ema20), 1.5, 2.5, 0.5, 67.0, "S25_ATR_EXP_LONG", "SPREAD_HIGH", 24)
        if snap.close < lo and snap.htf_trend <= 0:
            return _make_sig(-1, snap.close, max(0.5 * atr, snap.ema20 - snap.close), 1.5, 2.5, 0.5, 67.0, "S25_ATR_EXP_SHORT", "SPREAD_HIGH", 24)
        return None


@register_strategy("S26", "Quasimodo (Over & Under)", "VOLATILITY_STRUCTURE", ("15m", "1h"), ("TRENDING", "RANGING"), "SHADOW")
class S26QuasimodoStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.quasimodo_dir == 0 or snap.quasimodo_level is None or snap.quasimodo_head is None:
            return None
        d = snap.quasimodo_dir
        if d == -1 and abs(snap.close - snap.quasimodo_level) <= 0.4 * atr and snap.close < snap.quasimodo_head:
            return _make_sig(-1, snap.close, (snap.quasimodo_head - snap.close) + 0.2 * atr, 1.8, 3.2, 0.5, 70.0, "S26_QM_SHORT", "HEAD_BROKEN", 30)
        if d == 1 and abs(snap.close - snap.quasimodo_level) <= 0.4 * atr and snap.close > snap.quasimodo_head:
            return _make_sig(1, snap.close, (snap.close - snap.quasimodo_head) + 0.2 * atr, 1.8, 3.2, 0.5, 70.0, "S26_QM_LONG", "HEAD_BROKEN", 30)
        return None


@register_strategy("S27", "Confirmed Pivot Trendline Break", "VOLATILITY_STRUCTURE", ("15m",), ("TRENDING", "HIGH_VOL_BREAKOUT"), "SHADOW")
class S27PivotTrendlineBreakStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.trendline_break_dir == 0:
            return None
        d = snap.trendline_break_dir
        sl_dist = abs(snap.close - snap.trendline_stop) if snap.trendline_stop is not None else 1.2 * atr
        sl_dist = max(0.4 * atr, min(2.5 * atr, sl_dist))
        return _make_sig(d, snap.close, sl_dist, 1.5, 2.5, 0.5, 68.0, "S27_TL_BREAK", "WEAK_MOMENTUM", 24)


@register_strategy("S28", "Weekly/Daily Pivot + Pinbar", "VOLATILITY_STRUCTURE", ("15m",), ("TRENDING", "RANGING"), "SHADOW")
class S28PivotPinbarStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.daily_pivot is None:
            return None
        body = abs(snap.close - snap.open)
        upper_wick = snap.high - max(snap.open, snap.close)
        lower_wick = min(snap.open, snap.close) - snap.low
        levels = [x for x in (snap.daily_pivot, snap.daily_r1, snap.daily_s1, snap.weekly_pivot) if x is not None]
        near_level = any(abs(snap.low - lv) <= 0.25 * atr or abs(snap.high - lv) <= 0.25 * atr for lv in levels)
        if not near_level:
            return None
        if lower_wick >= max(0.1 * atr, 2.0 * body) and snap.htf_trend >= 0:
            return _make_sig(1, snap.close, (snap.close - snap.low) + 0.2 * atr, 1.5, 2.5, 0.5, 66.0, "S28_PIVOT_PIN_LONG", "WEAK_CLOSE", 20)
        if upper_wick >= max(0.1 * atr, 2.0 * body) and snap.htf_trend <= 0:
            return _make_sig(-1, snap.close, (snap.high - snap.close) + 0.2 * atr, 1.5, 2.5, 0.5, 66.0, "S28_PIVOT_PIN_SHORT", "WEAK_CLOSE", 20)
        return None


@register_strategy("S29", "CHOP Regime Shift Early Entry", "VOLATILITY_STRUCTURE", ("15m",), ("HIGH_VOL_BREAKOUT",), "SHADOW")
class S29ChopRegimeShiftStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.chop14 is None or snap.chop14_prev is None or snap.adx14 is None or snap.adx14_prev is None:
            return None
        if snap.range10_hi is None or snap.range10_lo is None:
            return None
        if snap.chop14_prev > 61.8 and snap.chop14 < 50.0 and snap.adx14_prev < 18.0 and snap.adx14 > 22.0:
            if snap.close > snap.range10_hi:
                return _make_sig(1, snap.close, 1.3 * atr, 1.5, 3.0, 0.5, 70.0, "S29_CHOP_SHIFT_LONG", "CHOP_GT_55", 28)
            if snap.close < snap.range10_lo:
                return _make_sig(-1, snap.close, 1.3 * atr, 1.5, 3.0, 0.5, 70.0, "S29_CHOP_SHIFT_SHORT", "CHOP_GT_55", 28)
        return None
