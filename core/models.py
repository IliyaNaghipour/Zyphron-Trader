"""Pure data models. No I/O, broker or telegram imports (Single Brain invariant)."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, IntEnum
from typing import Optional


class Direction(IntEnum):
    LONG = 1
    SHORT = -1


class FsmState(str, Enum):
    IDLE = "IDLE"
    ENTRY_PENDING = "ENTRY_PENDING"
    POSITION_OPEN = "POSITION_OPEN"
    EXIT_PENDING = "EXIT_PENDING"
    POSITION_CLOSED = "POSITION_CLOSED"


class ZoneState(str, Enum):
    CREATED = "CREATED"
    ACTIVE = "ACTIVE"
    MITIGATED = "MITIGATED"
    SWEPT = "SWEPT"
    BROKEN = "BROKEN"
    INVALIDATED = "INVALIDATED"
    EXPIRED = "EXPIRED"


class SwingState(str, Enum):
    ACTIVE = "ACTIVE"
    SWEPT = "SWEPT"
    BROKEN = "BROKEN"
    EXPIRED = "EXPIRED"


@dataclass(slots=True)
class Bar:
    ts_ms: int  # open time, UTC ms
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    tf: str = "1m"


@dataclass(slots=True)
class Tick:
    ts_ms: int
    bid: float
    ask: float


@dataclass(slots=True)
class SwingPoint:
    bar_idx: int
    price: float
    is_high: bool
    state: SwingState = SwingState.ACTIVE


@dataclass(slots=True)
class OBZone:
    zone_id: str
    direction: int
    top: float
    bottom: float
    created_bar: int
    score: float = 0.0
    state: ZoneState = ZoneState.ACTIVE
    retest_count: int = 0


@dataclass(slots=True)
class FVGZone:
    zone_id: str
    direction: int
    top: float
    bottom: float
    created_bar: int
    fill_pct: float = 0.0
    state: ZoneState = ZoneState.CREATED


@dataclass(slots=True)
class Signal:
    strategy_id: str
    symbol: str
    direction: int
    setup_source: str
    planned_entry: float
    stop_loss: float
    tp1_price: float
    tp2_price: Optional[float] = None
    ts_ms: int = 0
    meta: dict = field(default_factory=dict)


@dataclass(slots=True)
class PositionRecord:
    position_group_id: str
    strategy_id: str
    symbol: str
    direction: int
    setup_source: str
    planned_entry: float
    stop_loss: float
    tp1_price: float
    planned_qty_cents: int
    planned_risk_acct: float
    submit_ts_ms: int
    tp2_price: Optional[float] = None
    fsm_state: FsmState = FsmState.IDLE
    actual_entry: Optional[float] = None
    actual_qty_cents: int = 0
    closed_qty_cents: int = 0
    initial_risk_acct: Optional[float] = None
    risk_locked: bool = False
    net_pl: float = 0.0
    final_result: str = "OPEN"
