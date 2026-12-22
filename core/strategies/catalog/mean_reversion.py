"""Family 4: Mean Reversion strategies (S20 - S24)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from core.feature_cache import FeatureSnapshot
from core.strategies.base import BaseCatalogStrategy, MarketContext, StrategySignal
from core.strategies.catalog.smc_ict import _make_sig, _valid_atr
from core.strategies.registry import register_strategy


@register_strategy("S20", "VWAP +-2/3 StdDev Reversion", "MEAN_REVERSION", ("15m",), ("RANGING",), "SHADOW")
class S20VwapStdDevReversionStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.session_vwap is None or snap.vwap_std2_up is None or snap.vwap_std2_dn is None:
            return None
        if (snap.adx14 is not None and snap.adx14 >= 20.0) or (snap.chop14 is not None and snap.chop14 <= 55.0):
            return None
        if snap.high >= snap.vwap_std2_up and snap.close < snap.vwap_std2_up:
            return _make_sig(-1, snap.close, 0.8 * atr, 1.2, 2.0, 0.6, 67.0, "S20_VWAP_STD_SHORT", "REGIME_TRENDING", 18)
        if snap.low <= snap.vwap_std2_dn and snap.close > snap.vwap_std2_dn:
            return _make_sig(1, snap.close, 0.8 * atr, 1.2, 2.0, 0.6, 67.0, "S20_VWAP_STD_LONG", "REGIME_TRENDING", 18)
        return None


@register_strategy("S21", "Low-Vol Asian Range Fade", "MEAN_REVERSION", ("5m", "15m"), ("RANGING",), "SHADOW")
class S21AsianRangeFadeStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.asia_hi is None or snap.asia_lo is None or snap.rsi14 is None:
            return None
        dt = datetime.fromtimestamp(snap.bar_time / 1000.0, tz=timezone.utc)
        if not (0 <= dt.hour < 5 or (dt.hour == 5 and dt.minute <= 30)):
            return None
        if snap.high >= snap.asia_hi and snap.rsi14 > 68.0:
            return _make_sig(-1, snap.close, 0.7 * atr, 1.2, 2.0, 0.5, 65.0, "S21_ASIA_FADE_SHORT", "EXIT_PRE_LONDON", 16)
        if snap.low <= snap.asia_lo and snap.rsi14 < 32.0:
            return _make_sig(1, snap.close, 0.7 * atr, 1.2, 2.0, 0.5, 65.0, "S21_ASIA_FADE_LONG", "EXIT_PRE_LONDON", 16)
        return None


@register_strategy("S22", "Classic RSI Div on Keltner Edge", "MEAN_REVERSION", ("15m",), ("RANGING",), "SHADOW")
class S22RsiDivKeltnerStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.kc_upper is None or snap.kc_lower is None:
            return None
        if snap.adx14 is not None and snap.adx14 > 30.0:
            return None
        if snap.classic_div_dir == -1 and snap.high > snap.kc_upper and snap.close < snap.kc_upper:
            return _make_sig(-1, snap.close, 0.5 * atr, 1.4, 2.2, 0.5, 66.0, "S22_KELTNER_DIV_SHORT", "ADX_GT_30", 18)
        if snap.classic_div_dir == 1 and snap.low < snap.kc_lower and snap.close > snap.kc_lower:
            return _make_sig(1, snap.close, 0.5 * atr, 1.4, 2.2, 0.5, 66.0, "S22_KELTNER_DIV_LONG", "ADX_GT_30", 18)
        return None


@register_strategy("S23", "Range Fakeout (Close-Inside)", "MEAN_REVERSION", ("15m",), ("RANGING",), "SHADOW")
class S23RangeFakeoutStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.range12_hi is None or snap.range12_lo is None:
            return None
        if snap.chop14 is not None and snap.chop14 <= 58.0:
            return None
        if snap.prev_high > snap.range12_hi and snap.close < snap.range12_hi:
            return _make_sig(-1, snap.close, max(0.3 * atr, snap.prev_high - snap.close + 0.2 * atr), 1.3, 2.2, 0.5, 66.0, "S23_FAKEOUT_SHORT", "TIME_STOP_16", 16)
        if snap.prev_low < snap.range12_lo and snap.close > snap.range12_lo:
            return _make_sig(1, snap.close, max(0.3 * atr, snap.close - snap.prev_low + 0.2 * atr), 1.3, 2.2, 0.5, 66.0, "S23_FAKEOUT_LONG", "TIME_STOP_16", 16)
        return None


@register_strategy("S24", "No-News >2.5 ATR Spike Fade", "MEAN_REVERSION", ("5m", "15m"), ("RANGING", "TRENDING"), "SHADOW")
class S24SpikeFadeStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None:
            return None
        if snap.minutes_since_high_impact_news is not None and snap.minutes_since_high_impact_news < 60.0:
            return None
        prev_rng = snap.prev_high - snap.prev_low
        cur_rng = max(1e-9, snap.high - snap.low)
        if prev_rng <= 2.5 * atr:
            return None
        upper_wick = (snap.high - max(snap.open, snap.close)) / cur_rng
        lower_wick = (min(snap.open, snap.close) - snap.low) / cur_rng
        if snap.prev_close > snap.prev_open and upper_wick > 0.4:
            return _make_sig(-1, snap.close, max(0.25 * atr, snap.high - snap.close + 0.2 * atr), 1.2, 2.0, 0.5, 64.0, "S24_SPIKE_FADE_SHORT", "ACTIVE_NEWS", 12)
        if snap.prev_close < snap.prev_open and lower_wick > 0.4:
            return _make_sig(1, snap.close, max(0.25 * atr, snap.close - snap.low + 0.2 * atr), 1.2, 2.0, 0.5, 64.0, "S24_SPIKE_FADE_LONG", "ACTIVE_NEWS", 12)
        return None
