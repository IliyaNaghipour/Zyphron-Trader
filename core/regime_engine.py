"""Online 4-state Regime Classifier with 2-bar hysteresis and 0-bar BLACKOUT."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional

from core.indicators import chop, ker, tv_adx, tv_atr


class Regime(str, Enum):
    TRENDING = "TRENDING"
    RANGING = "RANGING"
    HIGH_VOL_BREAKOUT = "HIGH_VOL_BREAKOUT"
    BLACKOUT = "BLACKOUT"


REGIME_MULTIPLIERS: dict[Regime, dict[str, float]] = {
    Regime.TRENDING: {"S1_SMC": 1.0, "S2_SESSION": 0.5, "S3_MR": 0.0, "S4_TREND": 1.0},
    Regime.RANGING: {"S1_SMC": 0.0, "S2_SESSION": 0.0, "S3_MR": 1.0, "S4_TREND": 0.0},
    Regime.HIGH_VOL_BREAKOUT: {"S1_SMC": 0.5, "S2_SESSION": 1.0, "S3_MR": 0.0, "S4_TREND": 0.5},
    Regime.BLACKOUT: {"S1_SMC": 0.0, "S2_SESSION": 0.0, "S3_MR": 0.0, "S4_TREND": 0.0},
}


@dataclass(slots=True)
class RegimeSnapshot:
    regime: Regime
    chop_val: float
    adx_val: float
    ker_val: float
    atr_pct_rank: float


def strategy_multiplier(regime: Regime, strategy_id: str) -> float:
    return REGIME_MULTIPLIERS.get(regime, {}).get(strategy_id, 0.0)


def _atr_percentile_rank(atr_series: list[Optional[float]], window: int = 100) -> float:
    vals = [v for v in atr_series[-window:] if v is not None]
    if len(vals) < 2:
        return 50.0
    cur = vals[-1]
    below = sum(1 for v in vals[:-1] if v <= cur)
    return 100.0 * below / (len(vals) - 1)


class RegimeClassifier:
    """Classifies market regime on closed bars with 2-bar hysteresis and instant BLACKOUT."""

    def __init__(self, hysteresis_bars: int = 2) -> None:
        self.hysteresis_bars = hysteresis_bars
        self.current_regime: Regime = Regime.RANGING
        self._last_non_blackout: Regime = Regime.RANGING
        self._pending_regime: Optional[Regime] = None
        self._pending_count: int = 0

    def classify_metrics(
        self,
        chop_val: float,
        adx_val: float,
        ker_val: float,
        atr_pct_rank: float,
        blackout_active: bool = False,
    ) -> RegimeSnapshot:
        if blackout_active:
            self.current_regime = Regime.BLACKOUT
            self._pending_regime = None
            self._pending_count = 0
            return RegimeSnapshot(Regime.BLACKOUT, chop_val, adx_val, ker_val, atr_pct_rank)

        if self.current_regime == Regime.BLACKOUT:
            self.current_regime = self._last_non_blackout

        candidate = self._eval_candidate(self.current_regime, chop_val, adx_val, ker_val, atr_pct_rank)
        if candidate != self.current_regime:
            if candidate == self._pending_regime:
                self._pending_count += 1
            else:
                self._pending_regime = candidate
                self._pending_count = 1
            if self._pending_count >= self.hysteresis_bars:
                self.current_regime = candidate
                self._last_non_blackout = candidate
                self._pending_regime = None
                self._pending_count = 0
        else:
            self._pending_regime = None
            self._pending_count = 0

        return RegimeSnapshot(self.current_regime, chop_val, adx_val, ker_val, atr_pct_rank)

    def _eval_candidate(
        self,
        cur: Regime,
        chop_val: float,
        adx_val: float,
        ker_val: float,
        atr_pct_rank: float,
    ) -> Regime:
        if atr_pct_rank >= 80.0 and chop_val <= 38.2 and ker_val >= 0.45:
            return Regime.HIGH_VOL_BREAKOUT
        if adx_val >= 25.0 and chop_val <= 45.0 and ker_val >= 0.35:
            return Regime.TRENDING
        if chop_val >= 61.8 and adx_val <= 22.0 and atr_pct_rank <= 65.0:
            return Regime.RANGING

        # Stay in current regime unless exit thresholds are breached
        if cur == Regime.TRENDING and (chop_val > 55.0 or adx_val < 20.0):
            return Regime.RANGING
        if cur == Regime.RANGING and (chop_val < 50.0 or atr_pct_rank > 75.0):
            return Regime.HIGH_VOL_BREAKOUT if atr_pct_rank >= 75.0 else Regime.TRENDING
        return cur

    def update_bars(
        self,
        highs: list[float],
        lows: list[float],
        closes: list[float],
        blackout_active: bool = False,
    ) -> RegimeSnapshot:
        ch = chop(highs, lows, closes, 14)[-1]
        adx = tv_adx(highs, lows, closes, 14)[-1]
        kr = ker(closes, 10)[-1]
        atr_s = tv_atr(highs, lows, closes, 14)
        rank = _atr_percentile_rank(atr_s, 100)
        return self.classify_metrics(
            chop_val=ch if ch is not None else 50.0,
            adx_val=adx if adx is not None else 20.0,
            ker_val=kr if kr is not None else 0.3,
            atr_pct_rank=rank,
            blackout_active=blackout_active,
        )
