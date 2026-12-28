"""BrokerAdapter abstract interface (Single Brain invariant)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional


@dataclass(slots=True)
class OrderRequest:
    client_order_id: str
    position_group_id: str
    strategy_id: str
    symbol: str
    direction: int  # 1=LONG, -1=SHORT
    volume_cents: int
    stop_loss: float
    take_profit: Optional[float] = None
    leg_tag: str = "SINGLE"


@dataclass(slots=True)
class FillEvent:
    deal_id: int
    client_order_id: str
    position_group_id: str
    leg_tag: str
    exec_type: str  # ENTRY | TP1 | TP2 | SL | MAXHOLD | MANUAL
    exec_price: float
    volume_cents: int
    is_closing: bool
    gross_profit: float
    commission: float
    swap: float
    net_profit: float
    exec_ts_ms: int


@dataclass(slots=True)
class BrokerPosition:
    broker_position_id: int
    client_order_id: str
    symbol: str
    direction: int
    volume_cents: int
    entry_price: float
    stop_loss: float
    take_profit: Optional[float]
    open_ts_ms: int = 0


class BrokerAdapter(ABC):
    @abstractmethod
    def connect(self) -> None:
        ...

    @abstractmethod
    def disconnect(self) -> None:
        ...

    @abstractmethod
    def submit_order(self, req: OrderRequest) -> None:
        ...

    @abstractmethod
    def cancel_order(self, client_order_id: str) -> None:
        ...

    @abstractmethod
    def close_position(self, broker_position_id: int, volume_cents: Optional[int] = None) -> None:
        ...

    @abstractmethod
    def amend_sl_tp(self, broker_position_id: int, sl: Optional[float], tp: Optional[float]) -> None:
        ...

    @abstractmethod
    def reconcile(self) -> list[BrokerPosition]:
        ...

    @abstractmethod
    def get_equity(self) -> float:
        ...

    def get_balance(self) -> float:
        return float(getattr(self, "balance", 0.0) or self.get_equity())

    @abstractmethod
    def get_open_positions(self) -> list[BrokerPosition]:
        ...
