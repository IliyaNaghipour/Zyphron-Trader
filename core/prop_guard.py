"""Pure-Python Prop-Firm Daily Loss, Max Trailing Drawdown & Daily Profit Target Circuit Breaker."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

VALID_DAILY_TARGET_MODES: tuple[str, ...] = ("HARD_STOP", "TRAIL_LOCK")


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
    daily_profit_usd: float = 0.0
    daily_profit_pct: float = 0.0
    daily_profit_target_usd: float = 0.0
    daily_profit_target_mode: str = "HARD_STOP"
    daily_profit_peak_usd: float = 0.0
    daily_target_reached: bool = False
    daily_trail_floor_usd: float = 0.0
    daily_trail_lock_pct: float = 0.75
    profit_target_realism_warning: Optional[str] = None
    risk_scale_multiplier: float = 1.0


class PropFirmCircuitBreaker:
    """Monitors real account equity vs daily loss, trailing drawdown & daily profit target caps."""

    def __init__(
        self,
        max_daily_loss_pct: float = 2.5,
        max_dd_pct: float = 8.0,
        min_daily_loss_usd: float = 0.0,
        min_max_dd_usd: float = 0.0,
        small_account_threshold_usd: float = 600.0,
        daily_profit_target_usd: float = 0.0,
        daily_profit_target_mode: str = "HARD_STOP",
        daily_profit_trail_lock_pct: float = 0.75,
        adaptive_micro_floor: bool = False,
    ) -> None:
        self.max_daily_loss_pct = float(max_daily_loss_pct)
        self.max_dd_pct = float(max_dd_pct)
        self.min_daily_loss_usd = max(0.0, float(min_daily_loss_usd))
        self.min_max_dd_usd = max(0.0, float(min_max_dd_usd))
        self.small_account_threshold_usd = max(0.0, float(small_account_threshold_usd))
        self.daily_profit_target_usd = max(0.0, float(daily_profit_target_usd))
        mode_u = (daily_profit_target_mode or "HARD_STOP").strip().upper()
        self.daily_profit_target_mode = mode_u if mode_u in VALID_DAILY_TARGET_MODES else "HARD_STOP"
        self.daily_profit_trail_lock_pct = max(0.25, min(0.95, float(daily_profit_trail_lock_pct)))
        self.adaptive_micro_floor = bool(adaptive_micro_floor)

        self.day_utc: str = ""
        self.start_equity: float = 0.0
        self.peak_equity: float = 0.0
        self.locked: bool = False
        self.lock_reason: Optional[str] = None
        self.daily_profit_peak_usd: float = 0.0
        self.daily_target_reached: bool = False

    def configure_daily_target(
        self,
        target_usd: float,
        mode: str = "HARD_STOP",
        trail_lock_pct: float | None = None,
    ) -> None:
        self.daily_profit_target_usd = max(0.0, float(target_usd))
        mode_u = (mode or self.daily_profit_target_mode).strip().upper()
        if mode_u in VALID_DAILY_TARGET_MODES:
            self.daily_profit_target_mode = mode_u
        if trail_lock_pct is not None:
            self.daily_profit_trail_lock_pct = max(0.25, min(0.95, float(trail_lock_pct)))
        if self.daily_profit_target_usd <= 0.0:
            self.daily_target_reached = False
            if self.lock_reason and "DAILY_PROFIT_" in self.lock_reason:
                self.locked = False
                self.lock_reason = None

    def load_state(
        self,
        day_utc: str,
        start_equity: float,
        peak_equity: float,
        locked: bool = False,
        lock_reason: Optional[str] = None,
        daily_profit_peak_usd: float = 0.0,
        daily_target_reached: bool = False,
        daily_profit_target_usd: float | None = None,
        daily_profit_target_mode: str | None = None,
        daily_profit_trail_lock_pct: float | None = None,
    ) -> None:
        self.day_utc = day_utc
        self.start_equity = float(start_equity)
        self.peak_equity = float(peak_equity)
        self.locked = bool(locked)
        self.lock_reason = lock_reason
        self.daily_profit_peak_usd = max(0.0, float(daily_profit_peak_usd or 0.0))
        self.daily_target_reached = bool(daily_target_reached)
        if daily_profit_target_usd is not None:
            self.daily_profit_target_usd = max(0.0, float(daily_profit_target_usd))
        if daily_profit_target_mode:
            mode_u = str(daily_profit_target_mode).strip().upper()
            if mode_u in VALID_DAILY_TARGET_MODES:
                self.daily_profit_target_mode = mode_u
        if daily_profit_trail_lock_pct is not None:
            self.daily_profit_trail_lock_pct = max(0.25, min(0.95, float(daily_profit_trail_lock_pct)))

    def export_state(self) -> dict[str, Any]:
        return {
            "day_utc": self.day_utc,
            "start_equity": round(self.start_equity, 4),
            "peak_equity": round(self.peak_equity, 4),
            "locked": bool(self.locked),
            "lock_reason": self.lock_reason,
            "daily_profit_peak_usd": round(self.daily_profit_peak_usd, 4),
            "daily_target_reached": bool(self.daily_target_reached),
            "daily_profit_target_usd": round(self.daily_profit_target_usd, 2),
            "daily_profit_target_mode": self.daily_profit_target_mode,
            "daily_profit_trail_lock_pct": round(self.daily_profit_trail_lock_pct, 3),
        }

    def _effective_limits_usd(self) -> tuple[float, float]:
        daily_usd = (self.start_equity * self.max_daily_loss_pct) / 100.0 if self.start_equity > 0 else 0.0
        dd_usd = (self.peak_equity * self.max_dd_pct) / 100.0 if self.peak_equity > 0 else 0.0
        if self.adaptive_micro_floor:
            from core.adaptive_capital import compute_adaptive_capital_profile

            if 0.0 < self.start_equity < 300.0:
                prof = compute_adaptive_capital_profile(
                    equity=self.start_equity, symbol="XAUUSD", sl_dist=3.0
                )
                daily_usd = max(daily_usd, round(prof.max_single_trade_risk_usd * 1.35, 2))
            if 0.0 < self.peak_equity < 300.0:
                prof_pk = compute_adaptive_capital_profile(
                    equity=self.peak_equity, symbol="XAUUSD", sl_dist=3.0
                )
                dd_usd = max(dd_usd, round(prof_pk.max_single_trade_risk_usd * 2.40, 2))
        return daily_usd, dd_usd

    def _compute_realism_warning(self, base_eq: float) -> Optional[str]:
        if self.daily_profit_target_usd <= 0.0 or base_eq <= 0.0:
            return None
        target_pct = (self.daily_profit_target_usd / base_eq) * 100.0
        if target_pct > 10.0:
            rec_lo = round(base_eq * 0.01, 2)
            rec_hi = round(base_eq * 0.05, 2)
            return (
                f"Aggressive daily target: ${self.daily_profit_target_usd:.2f} = {target_pct:.1f}% of equity "
                f"(${base_eq:.2f}). Realistic daily range: ${rec_lo:.2f}-${rec_hi:.2f} (1%-5%)."
            )
        if target_pct > 5.0:
            return (
                f"High daily target: ${self.daily_profit_target_usd:.2f} = {target_pct:.1f}% of equity. "
                f"Recommended <= 5% (${base_eq * 0.05:.2f}) to avoid overtrading."
            )
        return None

    def unlock(self, day_utc: str, current_equity: float, *, reset_peak: bool = False) -> PropGuardStatus:
        """Reset daily lock cleanly; preserve peak_equity on MAX_DD unless reset_peak=True."""
        eq = float(current_equity)
        self.day_utc = day_utc
        if eq > 0:
            self.start_equity = eq
            if reset_peak:
                self.peak_equity = eq
            elif self.peak_equity < eq:
                self.peak_equity = eq
        self.locked = False
        self.lock_reason = None
        self.daily_profit_peak_usd = 0.0
        self.daily_target_reached = False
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
                daily_profit_target_usd=round(self.daily_profit_target_usd, 2),
                daily_profit_target_mode=self.daily_profit_target_mode,
                daily_profit_peak_usd=round(self.daily_profit_peak_usd, 2),
                daily_target_reached=self.daily_target_reached,
                daily_trail_lock_pct=round(self.daily_profit_trail_lock_pct, 3),
                profit_target_realism_warning=self._compute_realism_warning(self.start_equity),
                risk_scale_multiplier=1.0,
            )

        # Roll over UTC day: reset daily baseline, daily profit tracking & daily locks (unless MAX_DD breached)
        if self.day_utc != day_utc:
            self.day_utc = day_utc
            self.start_equity = eq
            self.daily_profit_peak_usd = 0.0
            self.daily_target_reached = False
            if self.peak_equity <= 0:
                self.peak_equity = eq
            if self.lock_reason and (
                "DAILY_LOSS" in self.lock_reason or "DAILY_PROFIT_" in self.lock_reason
            ):
                self.locked = False
                self.lock_reason = None

        if self.start_equity <= 0:
            self.start_equity = eq
        if eq > self.peak_equity:
            self.peak_equity = eq

        daily_pnl_usd = eq - self.start_equity
        daily_profit_usd = max(0.0, daily_pnl_usd)
        daily_profit_pct = (daily_pnl_usd / self.start_equity) * 100.0 if self.start_equity > 0 else 0.0
        if daily_profit_usd > self.daily_profit_peak_usd:
            self.daily_profit_peak_usd = daily_profit_usd

        daily_loss_usd = max(0.0, self.start_equity - eq)
        trailing_dd_usd = max(0.0, self.peak_equity - eq)
        daily_loss_pct = (daily_loss_usd / self.start_equity) * 100.0 if self.start_equity > 0 else 0.0
        trailing_dd_pct = (trailing_dd_usd / self.peak_equity) * 100.0 if self.peak_equity > 0 else 0.0
        daily_limit_usd, dd_limit_usd = self._effective_limits_usd()
        eff_daily_pct = (daily_limit_usd / self.start_equity) * 100.0 if self.start_equity > 0 else self.max_daily_loss_pct
        eff_dd_pct = (dd_limit_usd / self.peak_equity) * 100.0 if self.peak_equity > 0 else self.max_dd_pct

        breached = False
        breach_kind: Optional[str] = None
        trail_floor_usd = 0.0
        risk_scale_mult = 1.0

        # Track daily profit target
        if self.daily_profit_target_usd > 0.0:
            if daily_profit_usd >= self.daily_profit_target_usd:
                self.daily_target_reached = True
            if self.daily_target_reached and self.daily_profit_target_mode == "TRAIL_LOCK":
                trail_floor_usd = round(
                    max(
                        self.daily_profit_target_usd * self.daily_profit_trail_lock_pct,
                        self.daily_profit_peak_usd * self.daily_profit_trail_lock_pct,
                    ),
                    2,
                )
                risk_scale_mult = 0.5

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
            elif self.daily_profit_target_usd > 0.0 and self.daily_target_reached:
                if self.daily_profit_target_mode == "HARD_STOP":
                    self.locked = True
                    self.lock_reason = (
                        f"DAILY_PROFIT_TARGET_REACHED:${daily_profit_usd:.2f}>=${self.daily_profit_target_usd:.2f}"
                    )
                    breached = True
                    breach_kind = "DAILY_PROFIT_TARGET"
                elif self.daily_profit_target_mode == "TRAIL_LOCK" and daily_pnl_usd <= trail_floor_usd:
                    self.locked = True
                    self.lock_reason = (
                        f"DAILY_PROFIT_TRAIL_LOCK_HIT:${daily_pnl_usd:.2f}<=${trail_floor_usd:.2f}"
                        f" (peak=${self.daily_profit_peak_usd:.2f})"
                    )
                    breached = True
                    breach_kind = "DAILY_PROFIT_TRAIL_LOCK"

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
            daily_profit_usd=round(daily_pnl_usd, 2),
            daily_profit_pct=round(daily_profit_pct, 2),
            daily_profit_target_usd=round(self.daily_profit_target_usd, 2),
            daily_profit_target_mode=self.daily_profit_target_mode,
            daily_profit_peak_usd=round(self.daily_profit_peak_usd, 2),
            daily_target_reached=self.daily_target_reached,
            daily_trail_floor_usd=round(trail_floor_usd, 2),
            daily_trail_lock_pct=round(self.daily_profit_trail_lock_pct, 3),
            profit_target_realism_warning=self._compute_realism_warning(self.start_equity),
            risk_scale_multiplier=risk_scale_mult,
        )
