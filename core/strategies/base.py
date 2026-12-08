"""BaseStrategy interface for all strategies (S1-S4)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional

from core.models import Bar, Signal


class BaseStrategy(ABC):
    strategy_id: str = "BASE"

    @abstractmethod
    def on_bar(self, bar: Bar, htf_trend: int = 0) -> Optional[Signal]:
        """Process a newly closed bar and optionally emit a Signal."""
