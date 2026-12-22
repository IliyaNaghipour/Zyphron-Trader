"""Family 6: Fundamental & Intermarket strategies (S30 - S34) — strictly PIT-safe."""
from __future__ import annotations

from typing import Optional

from core.feature_cache import FeatureSnapshot
from core.strategies.base import BaseCatalogStrategy, MarketContext, StrategySignal
from core.strategies.catalog.smc_ict import _make_sig, _valid_atr
from core.strategies.registry import register_strategy


@register_strategy("S30", "DXY/XAUUSD SMT Divergence", "MACRO_INTERMARKET", ("15m",), ("TRENDING", "RANGING"), "SHADOW")
class S30DxySmtDivergenceStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.dxy_delay_bars > 2 or snap.dxy_last_swing == 0:
            return None
        if snap.last_choch == 1 and snap.dxy_last_swing == 1:
            return _make_sig(1, snap.close, 1.1 * atr, 1.5, 2.8, 0.5, 69.0, "S30_SMT_LONG", "DXY_FEED_STALE", 24)
        if snap.last_choch == -1 and snap.dxy_last_swing == -1:
            return _make_sig(-1, snap.close, 1.1 * atr, 1.5, 2.8, 0.5, 69.0, "S30_SMT_SHORT", "DXY_FEED_STALE", 24)
        return None


@register_strategy("S31", "Post-News Pullback (15-45m)", "MACRO_INTERMARKET", ("5m",), ("HIGH_VOL_BREAKOUT", "TRENDING"), "SHADOW")
class S31PostNewsPullbackStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.minutes_since_high_impact_news is None:
            return None
        if not (15.0 <= snap.minutes_since_high_impact_news <= 45.0):
            return None
        if abs(snap.last_high_impact_zscore) < 1.5 or snap.spread > 1.8 * max(1e-6, snap.median_spread):
            return None
        if snap.news_impulse_hi is None or snap.news_impulse_lo is None:
            return None
        rng = snap.news_impulse_hi - snap.news_impulse_lo
        if rng <= 0:
            return None
        # Positive USD surprise -> bearish XAUUSD (-1); Negative -> bullish (+1)
        d = -1 if snap.last_high_impact_zscore > 0 else 1
        fib38 = snap.news_impulse_hi - 0.382 * rng if d == 1 else snap.news_impulse_lo + 0.382 * rng
        fib62 = snap.news_impulse_hi - 0.618 * rng if d == 1 else snap.news_impulse_lo + 0.618 * rng
        lo_z, hi_z = min(fib38, fib62), max(fib38, fib62)
        if lo_z <= snap.close <= hi_z:
            return _make_sig(d, snap.close, 0.6 * atr, 1.5, 2.5, 0.5, 72.0, "S31_POST_NEWS_PB", "SPREAD_WIDE", 18)
        return None


@register_strategy("S32", "Delta DGS2 Yield Shock Gold", "MACRO_INTERMARKET", ("15m",), ("TRENDING", "HIGH_VOL_BREAKOUT"), "SHADOW")
class S32Dgs2YieldShockStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.dgs2_age_hours > 24.0:
            return None
        if abs(snap.dgs2_delta_1h) < 0.05:  # 5 bps
            return None
        # Falling yields -> bullish Gold (+1); Rising yields -> bearish Gold (-1)
        d = 1 if snap.dgs2_delta_1h < 0 else -1
        if snap.last_bos == d:
            return _make_sig(d, snap.close, 1.3 * atr, 1.5, 3.0, 0.5, 68.0, "S32_DGS2_SHOCK", "FRED_STALE_24H", 24)
        return None


@register_strategy("S33", "XAU/XAG Ratio Divergence", "MACRO_INTERMARKET", ("15m", "1h"), ("RANGING", "TRENDING"), "SHADOW")
class S33XauXagRatioStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or abs(snap.xag_ratio_zscore) <= 2.0:
            return None
        if not (snap.active_obs or snap.active_fvgs):
            return None
        # High ratio (Gold expensive vs Silver) -> short XAUUSD (-1); Low ratio -> long (+1)
        d = -1 if snap.xag_ratio_zscore > 2.0 else 1
        return _make_sig(d, snap.close, 1.2 * atr, 1.4, 2.5, 0.5, 66.0, "S33_XAU_XAG_RATIO", "NO_XAG_DATA", 24)


@register_strategy("S34", "MacroBias + H1 BOS Alignment", "MACRO_INTERMARKET", ("1h",), ("TRENDING",), "SHADOW")
class S34MacroBiasBosStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.ema20 is None or abs(snap.macro_bias) < 0.6:
            return None
        d = 1 if snap.macro_bias >= 0.6 else -1
        if snap.last_bos == d and abs(snap.close - snap.ema20) <= 0.5 * atr:
            return _make_sig(d, snap.close, 1.5 * atr, 1.5, 3.5, 0.5, 73.0, "S34_MACRO_H1_BOS", "MACRO_FLIP", 36)
        return None
