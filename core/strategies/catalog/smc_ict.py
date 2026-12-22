"""Family 1: SMC / ICT & Liquidity strategies (S5 - S9)."""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from core.feature_cache import FeatureSnapshot
from core.strategies.base import BaseCatalogStrategy, MarketContext, StrategySignal
from core.strategies.registry import register_strategy

NY_TZ = ZoneInfo("America/New_York")


def _valid_atr(snap: FeatureSnapshot) -> Optional[float]:
    if snap.atr14 is None or not math.isfinite(snap.atr14) or snap.atr14 <= 0:
        return None
    return snap.atr14


def _make_sig(
    direction: int,
    entry: float,
    sl_dist: float,
    r1: float,
    r2: float,
    tp1_pct: float,
    conf: float,
    reason: str,
    inv: str,
    time_stop: int = 30,
) -> Optional[StrategySignal]:
    if not (math.isfinite(entry) and math.isfinite(sl_dist)) or sl_dist <= 1e-9:
        return None
    sl = entry - sl_dist * direction
    tp1 = entry + sl_dist * r1 * direction
    tp2 = entry + sl_dist * r2 * direction
    return StrategySignal(
        direction=direction,
        entry_price=entry,
        sl_price=sl,
        tp1_price=tp1,
        tp2_price=tp2,
        tp1_pct=tp1_pct,
        confidence=conf,
        reason_code=reason,
        invalidation_rule=inv,
        time_stop_bars=time_stop,
    )


@register_strategy("S5", "BOS + FVG OTE (62-79%)", "SMC_ICT", ("15m",), ("TRENDING", "HIGH_VOL_BREAKOUT"), "SHADOW")
class S5BosFvgOteStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.last_bos == 0 or not snap.active_fvgs:
            return None
        d = snap.last_bos
        if snap.htf_trend != 0 and snap.htf_trend != d:
            return None
        for fvg in reversed(snap.active_fvgs):
            if fvg["direction"] != d:
                continue
            if fvg["bottom"] <= snap.close <= fvg["top"]:
                return _make_sig(d, snap.close, max(0.5 * atr, abs(snap.close - (fvg["bottom"] if d == 1 else fvg["top"])) + 0.25 * atr), 1.5, 3.0, 0.5, 72.0, "S5_BOS_FVG_OTE", "CLOSE_OUTSIDE_FVG", 30)
        return None


@register_strategy("S6", "PDH/PDL Liquidity Sweep", "SMC_ICT", ("5m", "15m"), ("TRENDING", "RANGING"), "SHADOW")
class S6PdhPdlSweepStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.pdh is None or snap.pdl is None:
            return None
        if snap.mins_to_high_impact_news is not None and snap.mins_to_high_impact_news <= 30:
            return None
        if snap.high > snap.pdh and snap.close < snap.pdh and snap.last_choch <= 0:
            sl_dist = max(0.3 * atr, (snap.high - snap.close) + 0.2 * atr)
            return _make_sig(-1, snap.close, sl_dist, 1.5, 2.5, 0.5, 70.0, "S6_PDH_SWEEP_SHORT", "NEWS_IN_30M", 24)
        if snap.low < snap.pdl and snap.close > snap.pdl and snap.last_choch >= 0:
            sl_dist = max(0.3 * atr, (snap.close - snap.low) + 0.2 * atr)
            return _make_sig(1, snap.close, sl_dist, 1.5, 2.5, 0.5, 70.0, "S6_PDL_SWEEP_LONG", "NEWS_IN_30M", 24)
        return None


@register_strategy("S7", "ICT Silver Bullet (10-11 NY)", "SMC_ICT", ("5m",), ("TRENDING", "HIGH_VOL_BREAKOUT"), "SHADOW")
class S7SilverBulletStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or not snap.active_fvgs:
            return None
        dt_ny = datetime.fromtimestamp(snap.bar_time / 1000.0, tz=timezone.utc).astimezone(NY_TZ)
        if dt_ny.hour != 10:
            return None
        if snap.last_sweep == 0:
            return None
        d = snap.last_sweep
        if snap.htf_trend != 0 and snap.htf_trend != d:
            return None
        for fvg in reversed(snap.active_fvgs):
            if fvg["direction"] == d and fvg["bottom"] <= snap.close <= fvg["top"]:
                return _make_sig(d, snap.close, 0.65 * atr, 1.5, 2.5, 0.5, 74.0, "S7_SILVER_BULLET", "CLOSE_AT_12_NY", 12)
        return None


@register_strategy("S8", "Breaker Block Retest", "SMC_ICT", ("15m",), ("TRENDING",), "SHADOW")
class S8BreakerBlockStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or not snap.breaker_blocks:
            return None
        for blk in reversed(snap.breaker_blocks):
            d = blk["direction"]
            if ctx.h4_trend != 0 and ctx.h4_trend != d:
                continue
            if blk["bottom"] <= snap.close <= blk["top"]:
                return _make_sig(d, snap.close, 0.8 * atr, 1.5, 3.0, 0.5, 68.0, "S8_BREAKER_RETEST", "H4_CONFLICT", 24)
        return None


@register_strategy("S9", "CHoCH + Mitigation Block", "SMC_ICT", ("15m",), ("TRENDING", "HIGH_VOL_BREAKOUT"), "SHADOW")
class S9MitigationBlockStrategy(BaseCatalogStrategy):
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        atr = _valid_atr(snap)
        if atr is None or snap.last_choch == 0 or not snap.mitigation_blocks:
            return None
        if snap.chop14 is not None and snap.chop14 > 61.8:
            return None
        for blk in reversed(snap.mitigation_blocks):
            d = blk["direction"]
            if d == snap.last_choch and blk["bottom"] <= snap.close <= blk["top"]:
                return _make_sig(d, snap.close, 0.75 * atr, 1.5, 2.5, 0.5, 66.0, "S9_MITIGATION_BLOCK", "CHOP_GT_61_8", 24)
        return None
