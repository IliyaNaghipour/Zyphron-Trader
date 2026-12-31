"""Four Microstructure Guards: Spread, Rollover, Triple Swap, Weekend Gap."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time
from zoneinfo import ZoneInfo

from core.sessions import in_rollover_blackout, weekend_guard_stage

NY_TZ = ZoneInfo("America/New_York")
LDN_TZ = ZoneInfo("Europe/London")


def check_opening_range_blackout(ts_utc: datetime) -> GuardDecision:
    """Block hyper-volatile 10-minute session open spread/whipsaw windows (DST-aware)."""
    ldn_t = ts_utc.astimezone(LDN_TZ).time()
    if time(8, 0) <= ldn_t < time(8, 10):
        return GuardDecision(False, "OPEN_BLACKOUT_LONDON_0800", "BLOCK")
    ny_t = ts_utc.astimezone(NY_TZ).time()
    if time(8, 20) <= ny_t < time(8, 30):
        return GuardDecision(False, "OPEN_BLACKOUT_COMEX_0820", "BLOCK")
    if time(9, 30) <= ny_t < time(9, 42):
        return GuardDecision(False, "OPEN_BLACKOUT_NYSE_0930", "BLOCK")
    return GuardDecision(True)


@dataclass(slots=True)
class GuardDecision:
    allowed: bool
    reason: str = ""
    action: str = "ALLOW"  # ALLOW | BLOCK | CLOSE_FULL | HALVE_50


def check_spread_guard(
    symbol: str,
    spread: float,
    session_median_60: float,
    sl_dist: float,
) -> GuardDecision:
    if session_median_60 > 0 and spread > 2.5 * session_median_60:
        return GuardDecision(False, "SPREAD_GT_2.5X_MEDIAN", "BLOCK")
    if sl_dist > 0 and spread > 0.12 * sl_dist:
        return GuardDecision(False, "SPREAD_GT_12PCT_SL", "BLOCK")
    if symbol.upper().startswith("XAU") and spread > 0.50:
        return GuardDecision(False, "XAU_SPREAD_GT_0.50", "BLOCK")
    return GuardDecision(True)


def check_rollover_blackout(ts_utc: datetime) -> GuardDecision:
    if in_rollover_blackout(ts_utc):
        return GuardDecision(False, "ROLLOVER_BLACKOUT_1645_1830_ET", "BLOCK")
    return GuardDecision(True)


def check_triple_swap_guard(
    ts_utc: datetime,
    direction: int,
    swap_long: float,
    swap_short: float,
    rollover_3days_weekday: int,  # 0=Mon..6=Sun (2=Wed for XAUUSD, 3=Thu for USDCAD)
    risk_money: float,
    is_open_swing: bool = False,
    open_r: float = 0.0,
) -> GuardDecision:
    ny_dt = ts_utc.astimezone(NY_TZ)
    if ny_dt.weekday() != rollover_3days_weekday:
        return GuardDecision(True)

    swap_rate = swap_long if direction == 1 else swap_short
    # Negative swap means cost to trader
    triple_cost = max(0.0, -swap_rate) * 3.0
    ny_t = ny_dt.time()

    if is_open_swing and ny_t >= time(16, 50) and triple_cost > 0 and open_r < 0.5:
        return GuardDecision(True, "TRIPLE_SWAP_CUT_50", "HALVE_50")

    if ny_t >= time(15, 0) and risk_money > 0 and triple_cost > 0.15 * risk_money:
        return GuardDecision(False, "TRIPLE_SWAP_DEFER_ENTRY", "BLOCK")

    return GuardDecision(True)


def check_weekend_guard(
    ts_utc: datetime,
    strategy_id: str,
    open_r: float = 0.0,
    is_new_entry: bool = True,
) -> GuardDecision:
    stage = weekend_guard_stage(ts_utc)
    if stage == 0:
        return GuardDecision(True)
    if is_new_entry and stage >= 1:
        return GuardDecision(False, "WEEKEND_NO_NEW_ENTRIES", "BLOCK")
    if stage >= 2 and strategy_id in ("S2_SESSION", "S3_MR", "PIP_SCALP"):
        return GuardDecision(False, "WEEKEND_CLOSE_INTRADAY", "CLOSE_FULL")
    if stage >= 3 and strategy_id in ("S1_SMC", "S4_TREND", "PIP_UNIFIED", "PIP_SWING") and open_r < 1.5:
        return GuardDecision(False, "WEEKEND_HALVE_SWING", "HALVE_50")
    return GuardDecision(True)
