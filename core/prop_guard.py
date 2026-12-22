"""Pure-Python Prop-Firm Daily Loss & Max Trailing Drawdown Circuit Breaker."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(slots=True)
class PropGuardStatus:
    day_utc: str
    start_equity: float
    peak_equity: float
    current_equity: float
    daily_loss_pct: float
    max_daily_loss_pct: float
    trailing_dd_pct: float
    max_dd_pct: float
    locked: bool
    lock_reason: Optional[str]
    breached: bool
    effective_daily_limit_usd: float = 0.0
    effective_dd_limit_usd: float = 0.0
    breach_kind: Optional[str] = None


class PropFirmCircuitBreaker:
    """Monitors real account equity vs daily loss & trailing drawdown caps."""

    def __init__(
        self,
        max_daily_loss_pct: float = 2.5,
        max_dd_pct: float = 8.0,
        min_daily_loss_usd: float = 0.0,
        min_max_dd_usd: float = 0.0,
        small_account_threshold_usd: float = 600.0,
    ) -> None:
        self.max_daily_loss_pct = float(max_daily_loss_pct)
        self.max_dd_pct = float(max_dd_pct)
        self.min_daily_loss_usd = max(0.0, float(min_daily_loss_usd))
        self.min_max_dd_usd = max(0.0, float(min_max_dd_usd))
        self.small_account_threshold_usd = max(0.0, float(small_account_threshold_usd))
        self.day_utc: str = ""
        self.start_equity: float = 0.0
        self.peak_equity: float = 0.0
        self.locked: bool = False
        self.lock_reason: Optional[str] = None

    def load_state(self, day_utc: str, start_equity: float, peak_equity: float, locked: bool = False, lock_reason: Optional[str] = None) -> None:
        self.day_utc = day_utc
        self.start_equity = float(start_equity)
        self.peak_equity = float(peak_equity)
        self.locked = bool(locked)
        self.lock_reason = lock_reason

    def _effective_limits_usd(self) -> tuple[float, float]:
        daily_pct_usd = (self.start_equity * self.max_daily_loss_pct) / 100.0 if self.start_equity > 0 else 0.0
        dd_pct_usd = (self.peak_equity * self.max_dd_pct) / 100.0 if self.peak_equity > 0 else 0.0
        if 0 < self.start_equity < self.small_account_threshold_usd and self.min_daily_loss_usd > 0:
            daily_usd = max(daily_pct_usd, self.min_daily_loss_usd)
        else:
            daily_usd = daily_pct_usd
        if 0 < self.peak_equity < self.small_account_threshold_usd and self.min_max_dd_usd > 0:
            dd_usd = max(dd_pct_usd, self.min_max_dd_usd)
        else:
            dd_usd = dd_pct_usd
        return daily_usd, dd_usd

    def unlock(self, day_utc: str, current_equity: float) -> PropGuardStatus:
        """Reset daily lock & re-anchor baseline to current_equity so trading can resume cleanly."""
        eq = float(current_equity)
        self.day_utc = day_utc
        if eq > 0:
            self.start_equity = eq
            if self.lock_reason and "MAX_DD" in self.lock_reason:
                self.peak_equity = eq
            elif self.peak_equity < eq:
                self.peak_equity = eq
        self.locked = False
        self.lock_reason = None
        return self.evaluate(day_utc, eq)

    def evaluate(self, day_utc: str, current_equity: float) -> PropGuardStatus:
        eq = float(current_equity)
        if eq <= 0:
            daily_usd, dd_usd = self._effective_limits_usd()
            return PropGuardStatus(
                day_utc=day_utc,
                start_equity=self.start_equity,
                peak_equity=self.peak_equity,
                current_equity=eq,
                daily_loss_pct=0.0,
                max_daily_loss_pct=self.max_daily_loss_pct,
                trailing_dd_pct=0.0,
                max_dd_pct=self.max_dd_pct,
                locked=self.locked,
                lock_reason=self.lock_reason,
                breached=False,
                effective_daily_limit_usd=round(daily_usd, 2),
                effective_dd_limit_usd=round(dd_usd, 2),
            )

        # Roll over UTC day: reset daily baseline & daily lock (unless max DD breached)
        if self.day_utc != day_utc:
            self.day_utc = day_utc
            self.start_equity = eq
            if self.peak_equity <= 0:
                self.peak_equity = eq
            if self.lock_reason and "DAILY_LOSS" in self.lock_reason:
                self.locked = False
                self.lock_reason = None

        if self.start_equity <= 0:
            self.start_equity = eq
        if eq > self.peak_equity:
            self.peak_equity = eq

        daily_loss_usd = max(0.0, self.start_equity - eq)
        trailing_dd_usd = max(0.0, self.peak_equity - eq)
        daily_loss_pct = (daily_loss_usd / self.start_equity) * 100.0 if self.start_equity > 0 else 0.0
        trailing_dd_pct = (trailing_dd_usd / self.peak_equity) * 100.0 if self.peak_equity > 0 else 0.0
        daily_limit_usd, dd_limit_usd = self._effective_limits_usd()
        eff_daily_pct = (daily_limit_usd / self.start_equity) * 100.0 if self.start_equity > 0 else self.max_daily_loss_pct
        eff_dd_pct = (dd_limit_usd / self.peak_equity) * 100.0 if self.peak_equity > 0 else self.max_dd_pct

        breached = False
        breach_kind: Optional[str] = None
        if not self.locked:
            if daily_limit_usd > 0 and daily_loss_usd >= daily_limit_usd:
                self.locked = True
                self.lock_reason = f"DAILY_LOSS_BREACH:${daily_loss_usd:.2f}(-{daily_loss_pct:.2f}%)>=${daily_limit_usd:.2f}"
                breached = True
                breach_kind = "DAILY_LOSS"
            elif dd_limit_usd > 0 and trailing_dd_usd >= dd_limit_usd:
                self.locked = True
                self.lock_reason = f"MAX_DD_BREACH:${trailing_dd_usd:.2f}(-{trailing_dd_pct:.2f}%)>=${dd_limit_usd:.2f}"
                breached = True
                breach_kind = "MAX_DD"

        return PropGuardStatus(
            day_utc=self.day_utc,
            start_equity=round(self.start_equity, 2),
            peak_equity=round(self.peak_equity, 2),
            current_equity=round(eq, 2),
            daily_loss_pct=round(daily_loss_pct, 2),
            max_daily_loss_pct=round(eff_daily_pct, 2),
            trailing_dd_pct=round(trailing_dd_pct, 2),
            max_dd_pct=round(eff_dd_pct, 2),
            locked=self.locked,
            lock_reason=self.lock_reason,
            breached=breached,
            effective_daily_limit_usd=round(daily_limit_usd, 2),
            effective_dd_limit_usd=round(dd_limit_usd, 2),
            breach_kind=breach_kind,
        )
