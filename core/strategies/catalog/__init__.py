"""Auto-registers all 34 strategies (S1-S4 Core LIVE + S5-S34 Catalog SHADOW)."""
from __future__ import annotations

from typing import Optional

from core.feature_cache import FeatureSnapshot
from core.strategies.base import BaseCatalogStrategy, MarketContext, StrategySignal
from core.strategies.catalog import (
    macro_intermarket,  # noqa: F401
    mean_reversion,  # noqa: F401
    session_breakout,  # noqa: F401
    smc_ict,  # noqa: F401
    trend_momentum,  # noqa: F401
    volatility_structure,  # noqa: F401
)
from core.strategies.catalog.smc_ict import _make_sig, _valid_atr
from core.strategies.registry import register_strategy


@register_strategy("S1", "PIP 5.3 SMC OB/123", "CORE", ("15m", "1h"), ("TRENDING", "HIGH_VOL_BREAKOUT"), "LIVE")
class S1CoreWrapper(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or not snap.active_obs or snap.last_bos == 0:
            return None
        d = snap.last_bos
        for ob in reversed(snap.active_obs):
            if ob["direction"] == d and ob["bottom"] <= snap.close <= ob["top"]:
                return _make_sig(d, snap.close, 1.0 * atr, 1.5, 3.0, 0.5, 75.0, "S1_CORE_OB", "ZONE_BROKEN", 32)
        return None


@register_strategy("S2", "Asian Range Breakout", "CORE", ("5m",), ("TRENDING", "HIGH_VOL_BREAKOUT"), "LIVE")
class S2CoreWrapper(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.asia_hi is None or snap.asia_lo is None:
            return None
        if snap.close > snap.asia_hi:
            return _make_sig(1, snap.close, 1.0 * atr, 1.5, 2.5, 0.5, 70.0, "S2_ASIAN_BO_LONG", "FALSE_BREAK", 20)
        if snap.close < snap.asia_lo:
            return _make_sig(-1, snap.close, 1.0 * atr, 1.5, 2.5, 0.5, 70.0, "S2_ASIAN_BO_SHORT", "FALSE_BREAK", 20)
        return None


@register_strategy("S3", "Bollinger/Sweep Mean Reversion", "CORE", ("15m",), ("RANGING",), "LIVE")
class S3CoreWrapper(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.bb_upper is None or snap.bb_lower is None:
            return None
        if snap.regime != "RANGING":
            return None
        if snap.high > snap.bb_upper and snap.close < snap.bb_upper:
            return _make_sig(-1, snap.close, 0.8 * atr, 1.2, 2.0, 0.5, 68.0, "S3_MR_SHORT", "REGIME_SHIFT", 18)
        if snap.low < snap.bb_lower and snap.close > snap.bb_lower:
            return _make_sig(1, snap.close, 0.8 * atr, 1.2, 2.0, 0.5, 68.0, "S3_MR_LONG", "REGIME_SHIFT", 18)
        return None


@register_strategy("S4", "Trend Pullback Momentum", "CORE", ("15m", "1h"), ("TRENDING", "HIGH_VOL_BREAKOUT"), "LIVE")
class S4CoreWrapper(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.ema20 is None or snap.ema50 is None:
            return None
        if snap.close > snap.ema50 and snap.low <= snap.ema20 and snap.close > snap.ema20:
            return _make_sig(1, snap.close, 1.2 * atr, 1.5, 2.5, 0.5, 72.0, "S4_TREND_PB_LONG", "EMA50_BREAK", 24)
        if snap.close < snap.ema50 and snap.high >= snap.ema20 and snap.close < snap.ema20:
            return _make_sig(-1, snap.close, 1.2 * atr, 1.5, 2.5, 0.5, 72.0, "S4_TREND_PB_SHORT", "EMA50_BREAK", 24)
        return None
