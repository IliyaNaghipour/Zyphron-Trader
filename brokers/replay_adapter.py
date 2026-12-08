"""Tick-by-tick Bid/Ask ReplayAdapter matching live execution semantics."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from brokers.base import BrokerAdapter, BrokerPosition, FillEvent, OrderRequest
from core.models import Tick


@dataclass(slots=True)
class _OpenLeg:
    broker_position_id: int
    req: OrderRequest
    entry_price: float
    stop_loss: float
    take_profit: Optional[float]
    accumulated_swap: float = 0.0


class ReplayAdapter(BrokerAdapter):
    """Simulates tick-by-tick Bid/Ask fills, news slippage, commission, and Wed 3x swap."""

    def __init__(
        self,
        initial_balance: float = 10_000.0,
        commission_per_million: float = 30.0,
        news_slippage_extra: float = 0.0,
        point_value: float = 1.0,
        swap_long_daily: float = -2.0,
        swap_short_daily: float = 0.5,
        rollover_3days_weekday: int = 2,  # Wednesday
    ) -> None:
        self.balance = initial_balance
        self.equity = initial_balance
        self.commission_per_million = commission_per_million
        self.news_slippage_extra = news_slippage_extra
        self.point_value = point_value
        self.swap_long_daily = swap_long_daily
        self.swap_short_daily = swap_short_daily
        self.rollover_3days_weekday = rollover_3days_weekday

        self.connected = False
        self.last_tick: Optional[Tick] = None
        self.news_shock_active = False
        self._pending: list[OrderRequest] = []
        self._open: dict[int, _OpenLeg] = {}
        self.fills: list[FillEvent] = []
        self._next_pos_id = 1
        self._next_deal_id = 1
        self._last_swap_date: Optional[tuple[int, int, int]] = None

    def connect(self) -> None:
        self.connected = True

    def disconnect(self) -> None:
        self.connected = False

    def submit_order(self, req: OrderRequest) -> None:
        self._pending.append(req)
        if self.last_tick is not None:
            self._fill_pending(self.last_tick)

    def cancel_order(self, client_order_id: str) -> None:
        self._pending = [o for o in self._pending if o.client_order_id != client_order_id]

    def close_position(self, broker_position_id: int, volume_cents: Optional[int] = None) -> None:
        leg = self._open.get(broker_position_id)
        if leg is None or self.last_tick is None:
            return
        exit_px = self.last_tick.bid if leg.req.direction == 1 else self.last_tick.ask
        self._close_leg(leg, exit_px, self.last_tick.ts_ms, "MANUAL")

    def amend_sl_tp(self, broker_position_id: int, sl: Optional[float], tp: Optional[float]) -> None:
        leg = self._open.get(broker_position_id)
        if leg is None:
            return
        if sl is not None:
            leg.stop_loss = sl
        if tp is not None:
            leg.take_profit = tp

    def reconcile(self) -> list[BrokerPosition]:
        return self.get_open_positions()

    def get_equity(self) -> float:
        return self.equity

    def get_open_positions(self) -> list[BrokerPosition]:
        return [
            BrokerPosition(
                broker_position_id=leg.broker_position_id,
                client_order_id=leg.req.client_order_id,
                symbol=leg.req.symbol,
                direction=leg.req.direction,
                volume_cents=leg.req.volume_cents,
                entry_price=leg.entry_price,
                stop_loss=leg.stop_loss,
                take_profit=leg.take_profit,
            )
            for leg in self._open.values()
        ]

    @staticmethod
    def is_pit_available(available_at_utc: int, tick_utc_sec: int) -> bool:
        return available_at_utc <= tick_utc_sec

    def _calc_comm(self, price: float, volume_cents: int) -> float:
        units = volume_cents / 100.0
        notional = price * units * self.point_value
        return notional * (self.commission_per_million / 1_000_000.0)

    def _fill_pending(self, tick: Tick) -> None:
        for req in self._pending:
            slip = self.news_slippage_extra if self.news_shock_active else 0.0
            fill_px = (tick.ask + slip) if req.direction == 1 else (tick.bid - slip)
            comm = self._calc_comm(fill_px, req.volume_cents)
            self.balance -= comm
            pos_id = self._next_pos_id
            self._next_pos_id += 1
            deal_id = self._next_deal_id
            self._next_deal_id += 1
            self._open[pos_id] = _OpenLeg(
                broker_position_id=pos_id,
                req=req,
                entry_price=fill_px,
                stop_loss=req.stop_loss,
                take_profit=req.take_profit,
            )
            self.fills.append(
                FillEvent(
                    deal_id=deal_id,
                    client_order_id=req.client_order_id,
                    position_group_id=req.position_group_id,
                    leg_tag=req.leg_tag,
                    exec_type="ENTRY",
                    exec_price=fill_px,
                    volume_cents=req.volume_cents,
                    is_closing=False,
                    gross_profit=0.0,
                    commission=comm,
                    swap=0.0,
                    net_profit=-comm,
                    exec_ts_ms=tick.ts_ms,
                )
            )
        self._pending.clear()

    def _close_leg(self, leg: _OpenLeg, exit_px: float, ts_ms: int, exec_type: str) -> None:
        units = leg.req.volume_cents / 100.0
        gross = (
            (exit_px - leg.entry_price) * units * self.point_value
            if leg.req.direction == 1
            else (leg.entry_price - exit_px) * units * self.point_value
        )
        comm = self._calc_comm(exit_px, leg.req.volume_cents)
        net = gross - comm + leg.accumulated_swap
        self.balance += gross - comm + leg.accumulated_swap
        deal_id = self._next_deal_id
        self._next_deal_id += 1
        self.fills.append(
            FillEvent(
                deal_id=deal_id,
                client_order_id=leg.req.client_order_id,
                position_group_id=leg.req.position_group_id,
                leg_tag=leg.req.leg_tag,
                exec_type=exec_type,
                exec_price=exit_px,
                volume_cents=leg.req.volume_cents,
                is_closing=True,
                gross_profit=gross,
                commission=comm,
                swap=leg.accumulated_swap,
                net_profit=net,
                exec_ts_ms=ts_ms,
            )
        )
        del self._open[leg.broker_position_id]

    def apply_daily_swap(self, ts_utc: datetime) -> None:
        d_key = (ts_utc.year, ts_utc.month, ts_utc.day)
        if self._last_swap_date == d_key:
            return
        self._last_swap_date = d_key
        mult = 3.0 if ts_utc.weekday() == self.rollover_3days_weekday else 1.0
        for leg in self._open.values():
            units = leg.req.volume_cents / 100.0
            rate = self.swap_long_daily if leg.req.direction == 1 else self.swap_short_daily
            leg.accumulated_swap += rate * mult * (units / 100.0)

    def on_tick(self, tick: Tick) -> None:
        self.last_tick = tick
        if self._pending:
            self._fill_pending(tick)

        dt = datetime.fromtimestamp(tick.ts_ms / 1000.0, tz=timezone.utc)
        if dt.hour == 22 and dt.minute == 0:
            self.apply_daily_swap(dt)

        for pos_id in list(self._open.keys()):
            leg = self._open[pos_id]
            if leg.req.direction == 1:
                if tick.bid <= leg.stop_loss:
                    self._close_leg(leg, tick.bid, tick.ts_ms, "SL")
                elif leg.take_profit is not None and tick.bid >= leg.take_profit:
                    et = "TP1" if "L1" in leg.req.leg_tag else "TP2"
                    self._close_leg(leg, tick.bid, tick.ts_ms, et)
            else:
                if tick.ask >= leg.stop_loss:
                    self._close_leg(leg, tick.ask, tick.ts_ms, "SL")
                elif leg.take_profit is not None and tick.ask <= leg.take_profit:
                    et = "TP1" if "L1" in leg.req.leg_tag else "TP2"
                    self._close_leg(leg, tick.ask, tick.ts_ms, et)

        floating = 0.0
        for leg in self._open.values():
            units = leg.req.volume_cents / 100.0
            if leg.req.direction == 1:
                floating += (tick.bid - leg.entry_price) * units * self.point_value + leg.accumulated_swap
            else:
                floating += (leg.entry_price - tick.ask) * units * self.point_value + leg.accumulated_swap
        self.equity = self.balance + floating
