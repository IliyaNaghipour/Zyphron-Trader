"""Family 2: Session & Breakout strategies (S10 - S14)."""
from __future__ import annotations

import math
from typing import Optional

from core.feature_cache import FeatureSnapshot
from core.strategies.base import BaseCatalogStrategy, MarketContext, StrategySignal
from core.strategies.catalog.smc_ict import _make_sig, _valid_atr
from core.strategies.registry import register_strategy


@register_strategy("S10", "London 15m ORB", "SESSION_BREAKOUT", ("5m",), ("HIGH_VOL_BREAKOUT", "TRENDING"), "SHADOW")
class S10LondonOrbStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.london_orb15_hi is None or snap.london_orb15_lo is None:
            return None
        orb_w = snap.london_orb15_hi - snap.london_orb15_lo
        if orb_w < 5.0 * max(1e-6, snap.spread) or orb_w > 3.0 * atr:
            return None
        rng = max(1e-9, snap.high - snap.low)
        body_ratio = abs(snap.close - snap.open) / rng
        if body_ratio < 0.6:
            return None
        if snap.close > snap.london_orb15_hi:
            return _make_sig(1, snap.close, min(1.2 * atr, max(0.4 * atr, orb_w * 0.5)), 1.2, 2.2, 0.5, 68.0, "S10_LONDON_ORB_LONG", "ORB_RANGE_TOO_WIDE", 18)
        if snap.close < snap.london_orb15_lo:
            return _make_sig(-1, snap.close, min(1.2 * atr, max(0.4 * atr, orb_w * 0.5)), 1.2, 2.2, 0.5, 68.0, "S10_LONDON_ORB_SHORT", "ORB_RANGE_TOO_WIDE", 18)
        return None


@register_strategy("S11", "New York 15m ORB", "SESSION_BREAKOUT", ("5m",), ("HIGH_VOL_BREAKOUT", "TRENDING"), "SHADOW")
class S11NyOrbStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.ny_orb15_hi is None or snap.ny_orb15_lo is None:
            return None
        if snap.mins_to_high_impact_news is not None and snap.mins_to_high_impact_news <= 15:
            return None
        orb_w = snap.ny_orb15_hi - snap.ny_orb15_lo
        if orb_w <= 0 or orb_w > 3.0 * atr:
            return None
        if snap.close > snap.ny_orb15_hi and snap.htf_trend >= 0:
            return _make_sig(1, snap.close, min(1.2 * atr, max(0.4 * atr, orb_w)), 1.2, 2.2, 0.5, 67.0, "S11_NY_ORB_LONG", "NEWS_IN_15M", 18)
        if snap.close < snap.ny_orb15_lo and snap.htf_trend <= 0:
            return _make_sig(-1, snap.close, min(1.2 * atr, max(0.4 * atr, orb_w)), 1.2, 2.2, 0.5, 67.0, "S11_NY_ORB_SHORT", "NEWS_IN_15M", 18)
        return None


@register_strategy("S12", "PWH/PWL Breakout + Retest", "SESSION_BREAKOUT", ("15m", "1h"), ("TRENDING", "HIGH_VOL_BREAKOUT"), "SHADOW")
class S12PwhPwlBreakoutStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.pwh is None or snap.pwl is None:
            return None
        if snap.prev_close > snap.pwh and snap.low <= snap.pwh and snap.close > snap.pwh:
            return _make_sig(1, snap.close, 0.5 * atr + (snap.close - snap.pwh), 1.5, 3.0, 0.5, 70.0, "S12_PWH_RETEST_LONG", "CLOSE_BACK_INSIDE", 30)
        if snap.prev_close < snap.pwl and snap.high >= snap.pwl and snap.close < snap.pwl:
            return _make_sig(-1, snap.close, 0.5 * atr + (snap.pwl - snap.close), 1.5, 3.0, 0.5, 70.0, "S12_PWL_RETEST_SHORT", "CLOSE_BACK_INSIDE", 30)
        return None


@register_strategy("S13", "TTM Squeeze Breakout", "SESSION_BREAKOUT", ("15m",), ("HIGH_VOL_BREAKOUT",), "SHADOW")
class S13TtmSqueezeStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.ema50 is None or snap.adx14 is None or snap.adx14_prev is None:
            return None
        if snap.rel_volume < 1.1 or snap.adx14 <= snap.adx14_prev:
            return None
        if not snap.squeeze_on and snap.squeeze_bars == 0 and snap.bb_upper is not None and snap.kc_upper is not None:
            if snap.close > snap.ema50 and snap.close > snap.bb_upper:
                return _make_sig(1, snap.close, 1.2 * atr, 1.5, 2.5, 0.5, 69.0, "S13_SQUEEZE_LONG", "LOW_REL_VOL", 24)
            if snap.close < snap.ema50 and snap.bb_lower is not None and snap.close < snap.bb_lower:
                return _make_sig(-1, snap.close, 1.2 * atr, 1.5, 2.5, 0.5, 69.0, "S13_SQUEEZE_SHORT", "LOW_REL_VOL", 24)
        return None


@register_strategy("S14", "Inside Bar NR7 Breakout", "SESSION_BREAKOUT", ("15m", "1h"), ("HIGH_VOL_BREAKOUT", "TRENDING"), "SHADOW")
class S14InsideNr7Strategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or not snap.is_nr7 or not snap.is_inside_bar:
            return None
        if snap.mother_high is None or snap.mother_low is None:
            return None
        m_rng = snap.mother_high - snap.mother_low
        if m_rng <= 0 or m_rng > 2.0 * atr:
            return None
        if snap.htf_trend >= 0 and snap.close > snap.open:
            return _make_sig(1, snap.close, max(0.3 * atr, snap.close - snap.mother_low), 1.5, 2.5, 0.5, 65.0, "S14_NR7_LONG", "MOTHER_GT_2ATR", 20)
        if snap.htf_trend <= 0 and snap.close < snap.open:
            return _make_sig(-1, snap.close, max(0.3 * atr, snap.mother_high - snap.close), 1.5, 2.5, 0.5, 65.0, "S14_NR7_SHORT", "MOTHER_GT_2ATR", 20)
        return None
