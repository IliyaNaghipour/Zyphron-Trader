"""Family 3: Trend & Momentum strategies (S15 - S19)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from core.feature_cache import FeatureSnapshot
from core.strategies.base import BaseCatalogStrategy, MarketContext, StrategySignal
from core.strategies.catalog.smc_ict import _make_sig, _valid_atr
from core.strategies.registry import register_strategy

NY_TZ = ZoneInfo("America/New_York")


@register_strategy("S15", "Dual EMA + ADX + H4 Slope", "TREND_MOMENTUM", ("15m",), ("TRENDING",), "SHADOW")
class S15DualEmaAdxStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.ema9 is None or snap.ema20 is None or snap.ema50 is None or snap.ema200 is None or snap.adx14 is None:
            return None
        if snap.adx14 <= 25.0 or abs(snap.close - snap.ema20) > 1.5 * atr:
            return None
        if snap.ema9 > snap.ema20 and snap.ema50 > snap.ema200 and snap.h4_slope >= 0:
            return _make_sig(1, snap.close, 1.5 * atr, 1.5, 3.0, 0.5, 71.0, "S15_DUAL_EMA_LONG", "OVEREXTENDED_EMA20", 30)
        if snap.ema9 < snap.ema20 and snap.ema50 < snap.ema200 and snap.h4_slope <= 0:
            return _make_sig(-1, snap.close, 1.5 * atr, 1.5, 3.0, 0.5, 71.0, "S15_DUAL_EMA_SHORT", "OVEREXTENDED_EMA20", 30)
        return None


@register_strategy("S16", "Donchian Turtle (Regime-Gated)", "TREND_MOMENTUM", ("1h",), ("TRENDING", "HIGH_VOL_BREAKOUT"), "SHADOW")
class S16DonchianTurtleStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.donchian20_hi is None or snap.donchian20_lo is None or snap.ker10 is None:
            return None
        if (snap.chop14 is not None and snap.chop14 > 50.0) or snap.ker10 <= 0.45:
            return None
        if snap.close >= snap.donchian20_hi and snap.prev_close < snap.donchian20_hi:
            return _make_sig(1, snap.close, 2.0 * atr, 2.0, 3.5, 0.4, 70.0, "S16_TURTLE_LONG", "CHOP_GT_50", 40)
        if snap.close <= snap.donchian20_lo and snap.prev_close > snap.donchian20_lo:
            return _make_sig(-1, snap.close, 2.0 * atr, 2.0, 3.5, 0.4, 70.0, "S16_TURTLE_SHORT", "CHOP_GT_50", 40)
        return None


@register_strategy("S17", "Supertrend Pullback + HTF", "TREND_MOMENTUM", ("15m",), ("TRENDING",), "SHADOW")
class S17SupertrendPullbackStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.supertrend_val is None or snap.supertrend_dir == 0:
            return None
        if snap.htf_trend != 0 and snap.htf_trend != snap.supertrend_dir:
            return None
        dist = abs(snap.close - snap.supertrend_val)
        if dist <= 0.3 * atr:
            d = snap.supertrend_dir
            if (d == 1 and snap.close > snap.open) or (d == -1 and snap.close < snap.open):
                return _make_sig(d, snap.close, dist + 0.3 * atr, 1.5, 2.5, 0.5, 69.0, "S17_SUPERTREND_PB", "ST_FLIP", 24)
        return None


@register_strategy("S18", "Daily VWAP Trend Pullback", "TREND_MOMENTUM", ("5m", "15m"), ("TRENDING",), "SHADOW")
class S18DailyVwapPullbackStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.session_vwap is None or snap.ema50 is None or snap.adx14 is None:
            return None
        dt_ny = datetime.fromtimestamp(snap.bar_time / 1000.0, tz=timezone.utc).astimezone(NY_TZ)
        if dt_ny.hour >= 15:
            return None
        if snap.adx14 <= 22.0:
            return None
        if snap.close > snap.ema50 and snap.low <= snap.session_vwap and snap.close > snap.session_vwap:
            return _make_sig(1, snap.close, 1.0 * atr, 1.5, 2.5, 0.5, 68.0, "S18_VWAP_PB_LONG", "AFTER_15_NY", 20)
        if snap.close < snap.ema50 and snap.high >= snap.session_vwap and snap.close < snap.session_vwap:
            return _make_sig(-1, snap.close, 1.0 * atr, 1.5, 2.5, 0.5, 68.0, "S18_VWAP_PB_SHORT", "AFTER_15_NY", 20)
        return None


@register_strategy("S19", "Hidden RSI/MACD Divergence", "TREND_MOMENTUM", ("15m", "1h"), ("TRENDING",), "SHADOW")
class S19HiddenDivStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.rsi14 is None or snap.macd_hist is None or snap.macd_hist_prev is None:
            return None
        if snap.hidden_div_dir == 1 and snap.rsi14 < 70.0 and snap.macd_hist > snap.macd_hist_prev:
            return _make_sig(1, snap.close, 0.8 * atr, 1.5, 2.5, 0.5, 66.0, "S19_HIDDEN_DIV_LONG", "RSI_OVERBOUGHT", 24)
        if snap.hidden_div_dir == -1 and snap.rsi14 > 30.0 and snap.macd_hist < snap.macd_hist_prev:
            return _make_sig(-1, snap.close, 0.8 * atr, 1.5, 2.5, 0.5, 66.0, "S19_HIDDEN_DIV_SHORT", "RSI_OVERSOLD", 24)
        return None
