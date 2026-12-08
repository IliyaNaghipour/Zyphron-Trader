"""Stepped De-risking, Page-Hinkley structural drift detector, and Execution Drift monitor."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Optional


@dataclass(slots=True)
class DeriskState:
    tier: int
    risk_mult: float
    max_heat_pct: float
    min_ob_score: float
    allow_counter_macro: bool
    safe_halt: bool


class SteppedDerisker:
    """4-tier drawdown de-risking with recovery hysteresis; SAFE_HALT requires manual Telegram unlock."""

    def __init__(self, max_dd_pct: float = 8.0, max_daily_loss_pct: float = 2.5) -> None:
        self.max_dd_pct = max_dd_pct
        self.max_daily_loss_pct = max_daily_loss_pct
        self.tier: int = 0
        self.safe_halt: bool = False
        self._clean_trades: int = 0
        self._tier2_peak_dd: float = 0.0

    def unlock_manual(self) -> None:
        self.safe_halt = False
        self.tier = 1
        self._clean_trades = 0

    def update(self, cur_dd_pct: float, daily_loss_pct: float = 0.0, trade_clean: bool = False) -> DeriskState:
        if trade_clean:
            self._clean_trades += 1
        else:
            self._clean_trades = 0

        if cur_dd_pct >= self.max_dd_pct or daily_loss_pct >= self.max_daily_loss_pct:
            self.safe_halt = True
            self.tier = 3

        if self.safe_halt:
            return DeriskState(3, 0.0, 0.0, 100.0, False, True)

        if cur_dd_pct >= 5.0:
            self.tier = max(self.tier, 2)
            self._tier2_peak_dd = max(self._tier2_peak_dd, cur_dd_pct)
        elif cur_dd_pct >= 3.0:
            if self.tier < 1:
                self.tier = 1
            elif self.tier == 2 and (cur_dd_pct < 3.5 or (self._clean_trades >= 10 and cur_dd_pct <= 0.5 * self._tier2_peak_dd)):
                self.tier = 1
        else:
            if self.tier == 2 and cur_dd_pct < 3.5:
                self.tier = 1
            if self.tier == 1 and cur_dd_pct < 2.0 and self._clean_trades >= 3:
                self.tier = 0

        if self.tier == 0:
            return DeriskState(0, 1.0, 3.0, 55.0, True, False)
        if self.tier == 1:
            return DeriskState(1, 0.70, 2.0, 65.0, True, False)
        return DeriskState(2, 0.40, 1.0, 65.0, False, False)


class PageHinkleyDown:
    """Detect structural downward drift in a strategy's R-multiple stream (Runbook 3.3)."""

    def __init__(
        self,
        min_instances: int = 30,
        delta: float = 0.05,
        threshold: float = 8.0,
        alpha: float = 0.9999,
    ) -> None:
        self.min_instances = min_instances
        self.delta = delta
        self.threshold = threshold
        self.alpha = alpha
        self.reset()

    def reset(self) -> None:
        self.n: int = 0
        self.mean: float = 0.0
        self.sum_down: float = 0.0
        self.drift_detected: bool = False

    def update(self, r_multiple: float) -> bool:
        self.n += 1
        self.mean += (r_multiple - self.mean) / self.n
        self.sum_down = max(0.0, self.alpha * self.sum_down + (self.mean - r_multiple - self.delta))
        self.drift_detected = (self.n >= self.min_instances) and (self.sum_down > self.threshold)
        return self.drift_detected


class DriftManager:
    """Tracks independent PageHinkleyDown detectors per strategy_id -> SHADOW_ONLY isolation."""

    def __init__(self, threshold: float = 8.0) -> None:
        self.threshold = threshold
        self.detectors: dict[str, PageHinkleyDown] = {}
        self.shadow_only: set[str] = set()

    def record_trade(self, strategy_id: str, r_multiple: float) -> bool:
        det = self.detectors.setdefault(strategy_id, PageHinkleyDown(threshold=self.threshold))
        if det.update(r_multiple):
            self.shadow_only.add(strategy_id)
            return True
        return False


class ExecutionDriftMonitor:
    """Alerts if rolling 20-trade live slippage or spread exceeds 1.8x backtest baseline."""

    def __init__(self, baseline_slippage: float, baseline_spread: float, window: int = 20, mult: float = 1.8) -> None:
        self.baseline_slippage = baseline_slippage
        self.baseline_spread = baseline_spread
        self.mult = mult
        self._slips: deque[float] = deque(maxlen=window)
        self._spreads: deque[float] = deque(maxlen=window)

    def record(self, slippage: float, spread: float) -> Optional[str]:
        self._slips.append(slippage)
        self._spreads.append(spread)
        if len(self._slips) < self._slips.maxlen:  # type: ignore[arg-type]
            return None
        avg_slip = sum(self._slips) / len(self._slips)
        avg_spread = sum(self._spreads) / len(self._spreads)
        if self.baseline_slippage > 0 and avg_slip > self.mult * self.baseline_slippage:
            return f"SLIPPAGE_DRIFT:{avg_slip:.4f}>{self.mult}x"
        if self.baseline_spread > 0 and avg_spread > self.mult * self.baseline_spread:
            return f"SPREAD_DRIFT:{avg_spread:.4f}>{self.mult}x"
        return None
