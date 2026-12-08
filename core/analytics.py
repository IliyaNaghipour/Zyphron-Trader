"""Risk Engine 2.0 sizing, Net P/L TradeStats, and independent DrawdownState (Pine lines 297-617)."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

BE_EPS: float = 1e-8


@dataclass(slots=True)
class RiskSizingResult:
    ok: bool
    qty: float
    planned_risk_money: float
    notional_acct: float
    margin_acct: float
    block_reason: str = ""


def calc_position_size(
    direction: int,
    entry_price: float,
    sl_price: float,
    equity: float,
    acct_fx_rate: float = 1.0,
    risk_pct: float = 1.0,
    qty_step: float = 0.01,
    min_qty: float = 0.01,
    max_qty: float = 100.0,
    max_notional: float = 1_000_000.0,
    leverage: float = 20.0,
    max_margin_pct: float = 100.0,
    point_value: float = 1.0,
    tick_size: float = 0.01,
) -> RiskSizingResult:
    if point_value <= 0:
        return RiskSizingResult(False, 0.0, 0.0, 0.0, 0.0, "INVALID_POINTVALUE")
    if tick_size <= 0:
        return RiskSizingResult(False, 0.0, 0.0, 0.0, 0.0, "INVALID_MINTICK")
    if acct_fx_rate <= 0:
        return RiskSizingResult(False, 0.0, 0.0, 0.0, 0.0, "INVALID_FX_RATE")
    if equity <= 0:
        return RiskSizingResult(False, 0.0, 0.0, 0.0, 0.0, "NON_POSITIVE_EQUITY")
    if entry_price <= 0 or sl_price <= 0:
        return RiskSizingResult(False, 0.0, 0.0, 0.0, 0.0, "INVALID_PRICE")
    if (direction == 1 and sl_price >= entry_price) or (direction == -1 and sl_price <= entry_price):
        return RiskSizingResult(False, 0.0, 0.0, 0.0, 0.0, "INVALID_SL_DIRECTION")
    if qty_step <= 0 or leverage <= 0:
        return RiskSizingResult(False, 0.0, 0.0, 0.0, 0.0, "INVALID_SIZE_PARAMS")

    risk_dist = abs(entry_price - sl_price)
    risk_per_unit = risk_dist * point_value * acct_fx_rate
    notional_per_unit = entry_price * point_value * acct_fx_rate
    if risk_per_unit <= 0 or notional_per_unit <= 0:
        return RiskSizingResult(False, 0.0, 0.0, 0.0, 0.0, "CONVERSION_FAILED")

    risk_money = equity * risk_pct / 100.0
    qty_raw = risk_money / risk_per_unit
    qty_by_notional = max_notional / notional_per_unit
    margin_per_unit = notional_per_unit / leverage
    qty_by_margin = (equity * max_margin_pct / 100.0) / margin_per_unit if margin_per_unit > 0 else 0.0
    qty_limited = min(qty_raw, max_qty, qty_by_notional, qty_by_margin)
    qty_floored = math.floor(qty_limited / qty_step + 1e-12) * qty_step
    qty_floored = round(qty_floored, 8)
    if qty_floored < min_qty:
        return RiskSizingResult(False, 0.0, 0.0, 0.0, 0.0, "QTY_BELOW_MIN")

    return RiskSizingResult(
        ok=True,
        qty=qty_floored,
        planned_risk_money=qty_floored * risk_per_unit,
        notional_acct=qty_floored * notional_per_unit,
        margin_acct=qty_floored * margin_per_unit,
        block_reason="",
    )


@dataclass(slots=True)
class ClosedTradeSummary:
    direction: int
    setup_source: str
    gross_pl: float
    commission: float
    net_pl: float
    final_r: Optional[float]
    tp1_executed: bool = False
    tp2_executed: bool = False
    sl_executed: bool = False
    other_executed: bool = False


@dataclass(slots=True)
class TradeStats:
    total_trades: int = 0
    wins: int = 0
    losses: int = 0
    breakeven: int = 0
    long_trades: int = 0
    long_wins: int = 0
    short_trades: int = 0
    short_wins: int = 0
    tp1_positions: int = 0
    tp2_positions: int = 0
    sl_full_positions: int = 0
    sl_after_tp1_positions: int = 0
    other_close_positions: int = 0
    ob_trades: int = 0
    ob_wins: int = 0
    x123_trades: int = 0
    x123_wins: int = 0
    gross_before_comm: float = 0.0
    total_commission: float = 0.0
    net_profit: float = 0.0
    gross_win_net: float = 0.0
    gross_loss_net: float = 0.0
    total_r: float = 0.0
    r_count: int = 0
    ob_net_profit: float = 0.0
    x123_net_profit: float = 0.0
    cur_consec_wins: int = 0
    max_consec_wins: int = 0
    cur_consec_losses: int = 0
    max_consec_losses: int = 0

    @property
    def win_rate_pct(self) -> float:
        return (self.wins / self.total_trades * 100.0) if self.total_trades > 0 else 0.0

    @property
    def profit_factor(self) -> Optional[float]:
        return (self.gross_win_net / self.gross_loss_net) if self.gross_loss_net > 0 else None

    @property
    def expectancy(self) -> float:
        return (self.net_profit / self.total_trades) if self.total_trades > 0 else 0.0

    @property
    def avg_r(self) -> float:
        return (self.total_r / self.r_count) if self.r_count > 0 else 0.0


def update_stats_on_close(st: TradeStats, pos: ClosedTradeSummary) -> None:
    st.total_trades += 1
    st.gross_before_comm += pos.gross_pl
    st.total_commission += pos.commission
    st.net_profit += pos.net_pl

    is_win = pos.net_pl > BE_EPS
    is_loss = pos.net_pl < -BE_EPS
    if is_win:
        st.wins += 1
        st.gross_win_net += pos.net_pl
        st.cur_consec_wins += 1
        st.cur_consec_losses = 0
        st.max_consec_wins = max(st.max_consec_wins, st.cur_consec_wins)
    elif is_loss:
        st.losses += 1
        st.gross_loss_net += -pos.net_pl
        st.cur_consec_losses += 1
        st.cur_consec_wins = 0
        st.max_consec_losses = max(st.max_consec_losses, st.cur_consec_losses)
    else:
        st.breakeven += 1
        st.cur_consec_wins = 0
        st.cur_consec_losses = 0

    if pos.direction == 1:
        st.long_trades += 1
        if is_win:
            st.long_wins += 1
    else:
        st.short_trades += 1
        if is_win:
            st.short_wins += 1

    if pos.tp1_executed:
        st.tp1_positions += 1
    if pos.tp2_executed:
        st.tp2_positions += 1
    if pos.sl_executed:
        if pos.tp1_executed:
            st.sl_after_tp1_positions += 1
        else:
            st.sl_full_positions += 1
    if pos.other_executed:
        st.other_close_positions += 1

    if pos.final_r is not None:
        st.total_r += pos.final_r
        st.r_count += 1

    if pos.setup_source.startswith("OB"):
        st.ob_trades += 1
        st.ob_net_profit += pos.net_pl
        if is_win:
            st.ob_wins += 1
    elif pos.setup_source == "123":
        st.x123_trades += 1
        st.x123_net_profit += pos.net_pl
        if is_win:
            st.x123_wins += 1


@dataclass(slots=True)
class DrawdownState:
    peak_eq: Optional[float] = None
    cur_abs_dd: float = 0.0
    cur_pct_dd: float = 0.0
    max_abs_dd: float = 0.0
    max_pct_dd: float = 0.0
    in_drawdown: bool = False
    dd_start_bar: Optional[int] = None
    cur_dd_duration: int = 0
    max_dd_duration: int = 0
    last_recovery_bars: int = 0
    max_recovery_bars: int = 0


def update_drawdown(dd: DrawdownState, equity: float, cur_bar: int) -> None:
    if dd.peak_eq is None:
        dd.peak_eq = equity
    if equity >= dd.peak_eq:
        if dd.in_drawdown and dd.dd_start_bar is not None:
            rec_bars = cur_bar - dd.dd_start_bar
            dd.last_recovery_bars = rec_bars
            dd.max_recovery_bars = max(dd.max_recovery_bars, rec_bars)
            dd.in_drawdown = False
            dd.dd_start_bar = None
            dd.cur_dd_duration = 0
        dd.peak_eq = equity
        dd.cur_abs_dd = 0.0
        dd.cur_pct_dd = 0.0
    else:
        abs_dd = dd.peak_eq - equity
        pct_dd = (abs_dd / dd.peak_eq * 100.0) if dd.peak_eq > 0 else 0.0
        dd.cur_abs_dd = abs_dd
        dd.cur_pct_dd = pct_dd
        dd.max_abs_dd = max(dd.max_abs_dd, abs_dd)
        dd.max_pct_dd = max(dd.max_pct_dd, pct_dd)
        if not dd.in_drawdown:
            dd.in_drawdown = True
            dd.dd_start_bar = cur_bar
        assert dd.dd_start_bar is not None
        dd.cur_dd_duration = cur_bar - dd.dd_start_bar + 1
        dd.max_dd_duration = max(dd.max_dd_duration, dd.cur_dd_duration)
