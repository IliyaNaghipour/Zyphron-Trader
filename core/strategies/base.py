"""BaseStrategy interface for S1-S4 and BaseCatalogStrategy v2 interface for S5-S34."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional

from core.feature_cache import FeatureSnapshot
from core.models import Bar, Signal


class BaseStrategy(ABC):
    strategy_id: str = "BASE"

    @abstractmethod
    def on_bar(self, bar: Bar, htf_trend: int = 0) -> Optional[Signal]:
        """Process a newly closed bar and optionally emit a Signal."""


@dataclass(slots=True, frozen=True)
class StrategySignal:
    direction: int  # 1 or -1
    entry_price: float
    sl_price: float
    tp1_price: float
    tp2_price: Optional[float]
    tp1_pct: float
    confidence: float  # 0..100
    reason_code: str
    invalidation_rule: str
    time_stop_bars: int = 30


@dataclass(slots=True)
class MarketContext:
    symbol: str = "XAUUSD"
    h4_trend: int = 0
    h1_trend: int = 0
    spread: float = 0.2
    median_spread: float = 0.2
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True, frozen=True)
class StrategyMeta:
    strategy_id: str
    name: str
    family: str
    timeframes: tuple[str, ...]
    allowed_regimes: tuple[str, ...]
    default_mode: str = "SHADOW"


class BaseCatalogStrategy(ABC):
    meta: StrategyMeta

    @abstractmethod
    def evaluate(self, snap: FeatureSnapshot, ctx: MarketContext) -> Optional[StrategySignal]:
        """Evaluate a closed-bar FeatureSnapshot without lookahead."""
