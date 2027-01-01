"""5-state Execution FSM, 10-state OrderLifecycleTracker, normalized broker events, reconciliation gate & <=50-char clientOrderId."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import math
import time
from typing import Any

from core.models import FsmState


class BrokerExecutionEventType(str, Enum):
    SUBMITTED = "SUBMITTED"
    ACCEPTED = "ACCEPTED"
    PARTIAL_FILL = "PARTIAL_FILL"
    FULL_FILL = "FULL_FILL"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    TIMEOUT = "TIMEOUT"
    LATE_ACK = "LATE_ACK"
    LATE_FILL = "LATE_FILL"
    DISCONNECTED = "DISCONNECTED"
    RECONNECTED = "RECONNECTED"
    RECONCILE_SNAPSHOT = "RECONCILE_SNAPSHOT"


@dataclass(slots=True, frozen=True)
class BrokerExecutionEvent:
    """Normalized broker execution event shared across adapters, coordinator, and persistence."""

    event_type: BrokerExecutionEventType
    client_order_id: str = ""
    broker_order_id: str | None = None
    deal_id: str | None = None
    position_group_id: str = ""
    correlation_id: str = ""
    symbol: str = ""
    side: int = 0  # 1=BUY, -1=SELL, 0=UNKNOWN
    requested_volume: float = 0.0
    executed_volume: float = 0.0
    fill_price: float = 0.0
    commission: float = 0.0
    swap: float = 0.0
    broker_ts_ms: int = 0
    reason: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.event_type, BrokerExecutionEventType):
            object.__setattr__(self, "event_type", BrokerExecutionEventType(str(self.event_type).upper()))
        if self.side not in (-1, 0, 1):
            raise ValueError(f"Invalid side: {self.side}")
        if self.executed_volume < 0 or not math.isfinite(self.executed_volume):
            raise ValueError(f"Invalid executed_volume: {self.executed_volume}")
        if self.requested_volume < 0 or not math.isfinite(self.requested_volume):
            raise ValueError(f"Invalid requested_volume: {self.requested_volume}")
        if self.fill_price < 0 or not math.isfinite(self.fill_price):
            raise ValueError(f"Invalid fill_price: {self.fill_price}")
        if not math.isfinite(self.commission) or not math.isfinite(self.swap):
            raise ValueError("commission and swap must be finite")


class OrderLifecycleState(str, Enum):
    CREATED = "CREATED"
    SENT = "SENT"
    ACCEPTED = "ACCEPTED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    UNKNOWN = "UNKNOWN"
    RECONCILING = "RECONCILING"


_VALID_ORDER_TRANSITIONS: dict[OrderLifecycleState, frozenset[OrderLifecycleState]] = {
    OrderLifecycleState.CREATED: frozenset({
        OrderLifecycleState.SENT,
        OrderLifecycleState.REJECTED,
        OrderLifecycleState.CANCELLED,
    }),
    OrderLifecycleState.SENT: frozenset({
        OrderLifecycleState.ACCEPTED,
        OrderLifecycleState.PARTIALLY_FILLED,
        OrderLifecycleState.FILLED,
        OrderLifecycleState.REJECTED,
        OrderLifecycleState.CANCELLED,
        OrderLifecycleState.EXPIRED,
        OrderLifecycleState.UNKNOWN,
        OrderLifecycleState.RECONCILING,
    }),
    OrderLifecycleState.ACCEPTED: frozenset({
        OrderLifecycleState.PARTIALLY_FILLED,
        OrderLifecycleState.FILLED,
        OrderLifecycleState.CANCELLED,
        OrderLifecycleState.EXPIRED,
        OrderLifecycleState.REJECTED,
        OrderLifecycleState.UNKNOWN,
        OrderLifecycleState.RECONCILING,
    }),
    OrderLifecycleState.PARTIALLY_FILLED: frozenset({
        OrderLifecycleState.PARTIALLY_FILLED,
        OrderLifecycleState.FILLED,
        OrderLifecycleState.CANCELLED,
        OrderLifecycleState.EXPIRED,
        OrderLifecycleState.UNKNOWN,
        OrderLifecycleState.RECONCILING,
    }),
    OrderLifecycleState.UNKNOWN: frozenset({
        OrderLifecycleState.RECONCILING,
        OrderLifecycleState.ACCEPTED,
        OrderLifecycleState.PARTIALLY_FILLED,
        OrderLifecycleState.FILLED,
        OrderLifecycleState.REJECTED,
        OrderLifecycleState.CANCELLED,
        OrderLifecycleState.EXPIRED,
    }),
    OrderLifecycleState.RECONCILING: frozenset({
        OrderLifecycleState.ACCEPTED,
        OrderLifecycleState.PARTIALLY_FILLED,
        OrderLifecycleState.FILLED,
        OrderLifecycleState.REJECTED,
        OrderLifecycleState.CANCELLED,
        OrderLifecycleState.EXPIRED,
        OrderLifecycleState.UNKNOWN,
    }),
    OrderLifecycleState.FILLED: frozenset({
        OrderLifecycleState.RECONCILING,
    }),
    OrderLifecycleState.REJECTED: frozenset(),
    OrderLifecycleState.CANCELLED: frozenset(),
    OrderLifecycleState.EXPIRED: frozenset(),
}


@dataclass(slots=True, frozen=True)
class DealFillRecord:
    deal_id: str
    volume: float
    fill_price: float
    commission: float = 0.0
    swap: float = 0.0
    ts_utc: int = 0


@dataclass(slots=True)
class OrderLifecycleTracker:
    """Authoritative per-order lifecycle tracker with idempotent deal deduplication."""

    client_order_id: str
    correlation_id: str
    requested_volume: float
    state: OrderLifecycleState = OrderLifecycleState.CREATED
    broker_order_id: str | None = None
    position_group_id: str = ""
    symbol: str = ""
    side: int = 0
    filled_volume: float = 0.0
    avg_fill_price: float = 0.0
    actual_commission: float = 0.0
    actual_swap: float = 0.0
    reconciliation_status: str = "NONE"
    deals: dict[str, DealFillRecord] = field(default_factory=dict)
    history: list[tuple[OrderLifecycleState, int, str]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if len(self.client_order_id) > 50:
            raise ValueError(f"clientOrderId exceeds 50 chars: {self.client_order_id}")
        if self.requested_volume <= 0:
            raise ValueError("requested_volume must be > 0")
        if not self.history:
            self.history.append((self.state, int(time.time()), "init"))

    @property
    def remaining_volume(self) -> float:
        return round(max(0.0, self.requested_volume - self.filled_volume), 8)

    @property
    def has_real_exposure(self) -> bool:
        return self.filled_volume > 1e-12

    def transition(self, new_state: OrderLifecycleState, reason: str = "", ts_utc: int | None = None) -> None:
        if new_state == self.state:
            return
        # Safely ignore stale out-of-order submit/ACK events arriving after forward progress.
        if new_state == OrderLifecycleState.SENT and self.state != OrderLifecycleState.CREATED:
            return
        if new_state == OrderLifecycleState.ACCEPTED and self.state in (
            OrderLifecycleState.PARTIALLY_FILLED,
            OrderLifecycleState.FILLED,
            OrderLifecycleState.RECONCILING,
            OrderLifecycleState.CANCELLED,
            OrderLifecycleState.EXPIRED,
        ):
            return
        if new_state not in _VALID_ORDER_TRANSITIONS[self.state]:
            raise RuntimeError(f"Invalid order transition {self.state.value} -> {new_state.value}")
        self.state = new_state
        self.history.append((new_state, int(ts_utc if ts_utc is not None else time.time()), reason))

    def mark_timeout(self, reason: str = "BROKER_TIMEOUT", ts_utc: int | None = None) -> None:
        """Timeout NEVER proves unfilled: move into UNKNOWN so reconciliation verifies broker state."""
        if self.state in (OrderLifecycleState.SENT, OrderLifecycleState.ACCEPTED, OrderLifecycleState.PARTIALLY_FILLED):
            self.transition(OrderLifecycleState.UNKNOWN, reason, ts_utc)

    def apply_deal(self, deal: DealFillRecord) -> bool:
        """Idempotently record a broker fill deal; returns False if duplicate deal_id."""
        if deal.deal_id in self.deals:
            return False
        if deal.volume <= 0 or deal.fill_price <= 0:
            raise ValueError("Deal volume and fill_price must be positive")
        prev_notional = self.avg_fill_price * self.filled_volume
        self.deals[deal.deal_id] = deal
        self.filled_volume = round(self.filled_volume + deal.volume, 8)
        self.avg_fill_price = round((prev_notional + deal.fill_price * deal.volume) / self.filled_volume, 8)
        self.actual_commission = round(self.actual_commission + deal.commission, 6)
        self.actual_swap = round(self.actual_swap + deal.swap, 6)
        if self.state == OrderLifecycleState.CREATED:
            self.transition(OrderLifecycleState.SENT, "implicit_broker_deal", deal.ts_utc or None)
        if self.filled_volume > self.requested_volume + 1e-8:
            self.reconciliation_status = "OVERFILL_RECONCILE_REQUIRED"
            if self.state in (
                OrderLifecycleState.SENT,
                OrderLifecycleState.ACCEPTED,
                OrderLifecycleState.PARTIALLY_FILLED,
                OrderLifecycleState.FILLED,
                OrderLifecycleState.UNKNOWN,
            ):
                self.transition(OrderLifecycleState.RECONCILING, f"OVERFILL_DETECTED:{deal.deal_id}", deal.ts_utc or None)
            else:
                self.history.append((self.state, int(deal.ts_utc or time.time()), f"OVERFILL_DETECTED:{deal.deal_id}"))
            return True
        # Late fill arriving after CANCELLED/EXPIRED preserves real exposure and flags reconciliation.
        if self.state in (OrderLifecycleState.CANCELLED, OrderLifecycleState.EXPIRED, OrderLifecycleState.REJECTED):
            self.reconciliation_status = "LATE_FILL_ON_TERMINAL_STATE"
            self.history.append((self.state, int(deal.ts_utc or time.time()), f"late_deal:{deal.deal_id}"))
            return True
        target = OrderLifecycleState.FILLED if self.remaining_volume <= 1e-8 else OrderLifecycleState.PARTIALLY_FILLED
        if target != self.state:
            self.transition(target, f"deal:{deal.deal_id}", deal.ts_utc or None)
        return True

    def apply_event(self, ev: BrokerExecutionEvent) -> bool:
        """Apply a normalized BrokerExecutionEvent deterministically. Returns True if state/deals changed."""
        ts_s = int(ev.broker_ts_ms // 1000) if ev.broker_ts_ms > 10_000_000_000 else (int(ev.broker_ts_ms) or None)
        if ev.broker_order_id and not self.broker_order_id:
            self.broker_order_id = str(ev.broker_order_id)
        if ev.position_group_id and not self.position_group_id:
            self.position_group_id = str(ev.position_group_id)
        if ev.symbol and not self.symbol:
            self.symbol = str(ev.symbol).upper()
        if ev.side in (-1, 1) and self.side == 0:
            self.side = int(ev.side)

        et = ev.event_type
        if et == BrokerExecutionEventType.SUBMITTED:
            prev = self.state
            self.transition(OrderLifecycleState.SENT, ev.reason or "submitted", ts_s)
            return self.state != prev
        if et in (BrokerExecutionEventType.ACCEPTED, BrokerExecutionEventType.LATE_ACK):
            prev = self.state
            if self.state == OrderLifecycleState.CREATED:
                self.transition(OrderLifecycleState.SENT, "implicit_submit_on_ack", ts_s)
            self.transition(OrderLifecycleState.ACCEPTED, ev.reason or et.value.lower(), ts_s)
            return self.state != prev
        if et in (
            BrokerExecutionEventType.PARTIAL_FILL,
            BrokerExecutionEventType.FULL_FILL,
            BrokerExecutionEventType.LATE_FILL,
        ):
            if not ev.deal_id or ev.executed_volume <= 0 or ev.fill_price <= 0:
                return False
            return self.apply_deal(
                DealFillRecord(
                    deal_id=str(ev.deal_id),
                    volume=float(ev.executed_volume),
                    fill_price=float(ev.fill_price),
                    commission=float(ev.commission),
                    swap=float(ev.swap),
                    ts_utc=int(ts_s or time.time()),
                )
            )
        if et == BrokerExecutionEventType.REJECTED:
            if self.filled_volume > 1e-12:
                self.reconciliation_status = "REJECTED_WITH_PRIOR_FILL"
                self.transition(OrderLifecycleState.RECONCILING, ev.reason or "rejected_with_fill", ts_s)
                return True
            prev = self.state
            if self.state not in (OrderLifecycleState.FILLED, OrderLifecycleState.CANCELLED, OrderLifecycleState.EXPIRED):
                self.transition(OrderLifecycleState.REJECTED, ev.reason or "rejected", ts_s)
            return self.state != prev
        if et == BrokerExecutionEventType.CANCELLED:
            prev = self.state
            if self.state not in (OrderLifecycleState.FILLED, OrderLifecycleState.REJECTED, OrderLifecycleState.EXPIRED):
                self.transition(OrderLifecycleState.CANCELLED, ev.reason or "cancelled", ts_s)
            return self.state != prev
        if et == BrokerExecutionEventType.EXPIRED:
            prev = self.state
            if self.state not in (OrderLifecycleState.FILLED, OrderLifecycleState.REJECTED, OrderLifecycleState.CANCELLED):
                self.transition(OrderLifecycleState.EXPIRED, ev.reason or "expired", ts_s)
            return self.state != prev
        if et in (BrokerExecutionEventType.TIMEOUT, BrokerExecutionEventType.DISCONNECTED):
            prev = self.state
            self.mark_timeout(ev.reason or et.value, ts_s)
            return self.state != prev
        if et == BrokerExecutionEventType.RECONCILE_SNAPSHOT:
            if self.state == OrderLifecycleState.UNKNOWN:
                self.transition(OrderLifecycleState.RECONCILING, ev.reason or "reconcile_snapshot", ts_s)
                return True
        return False

    def to_record(self) -> dict[str, Any]:
        return {
            "client_order_id": self.client_order_id,
            "correlation_id": self.correlation_id,
            "position_group_id": self.position_group_id,
            "broker_order_id": self.broker_order_id,
            "symbol": self.symbol,
            "side": int(self.side),
            "requested_volume": float(self.requested_volume),
            "filled_volume": float(self.filled_volume),
            "avg_fill_price": float(self.avg_fill_price),
            "actual_commission": float(self.actual_commission),
            "actual_swap": float(self.actual_swap),
            "state": self.state.value,
            "reconciliation_status": self.reconciliation_status,
            "history": [(s.value, int(t), str(r)) for s, t, r in self.history],
        }

    @classmethod
    def from_record(cls, rec: dict[str, Any], deals: list[DealFillRecord] | None = None) -> "OrderLifecycleTracker":
        hist_raw = rec.get("history") or []
        hist: list[tuple[OrderLifecycleState, int, str]] = []
        for item in hist_raw:
            try:
                hist.append((OrderLifecycleState(str(item[0])), int(item[1]), str(item[2])))
            except Exception:
                continue
        deals_map = {d.deal_id: d for d in (deals or [])}
        return cls(
            client_order_id=str(rec["client_order_id"]),
            correlation_id=str(rec.get("correlation_id") or ""),
            requested_volume=max(1e-8, float(rec.get("requested_volume") or 1e-8)),
            state=OrderLifecycleState(str(rec.get("state") or OrderLifecycleState.CREATED.value)),
            broker_order_id=(str(rec["broker_order_id"]) if rec.get("broker_order_id") else None),
            position_group_id=str(rec.get("position_group_id") or ""),
            symbol=str(rec.get("symbol") or ""),
            side=int(rec.get("side") or 0),
            filled_volume=float(rec.get("filled_volume") or 0.0),
            avg_fill_price=float(rec.get("avg_fill_price") or 0.0),
            actual_commission=float(rec.get("actual_commission") or 0.0),
            actual_swap=float(rec.get("actual_swap") or 0.0),
            reconciliation_status=str(rec.get("reconciliation_status") or "NONE"),
            deals=deals_map,
            history=hist,
        )


@dataclass(slots=True, frozen=True)
class MultiLegCompensationPlan:
    position_group_id: str
    action: str  # "NONE" | "RECONCILE_SINGLE_LEG" | "FLATTEN_ORPHAN_LEG"
    filled_legs: tuple[str, ...]
    failed_legs: tuple[str, ...]
    reason: str


def plan_multileg_compensation(
    position_group_id: str,
    legs: list[OrderLifecycleTracker],
) -> MultiLegCompensationPlan:
    """Determine explicit recovery action when one leg fills and another leg fails/unknown."""
    filled = tuple(l.client_order_id for l in legs if l.filled_volume > 0)
    failed = tuple(
        l.client_order_id
        for l in legs
        if l.state in (OrderLifecycleState.REJECTED, OrderLifecycleState.CANCELLED, OrderLifecycleState.EXPIRED, OrderLifecycleState.UNKNOWN)
    )
    if filled and failed:
        has_unknown = any(l.state == OrderLifecycleState.UNKNOWN for l in legs)
        if has_unknown:
            return MultiLegCompensationPlan(
                position_group_id=position_group_id,
                action="RECONCILE_SINGLE_LEG",
                filled_legs=filled,
                failed_legs=failed,
                reason="PARTIAL_GROUP_WITH_UNKNOWN_LEG_REQUIRES_BROKER_RECONCILE",
            )
        return MultiLegCompensationPlan(
            position_group_id=position_group_id,
            action="FLATTEN_ORPHAN_LEG",
            filled_legs=filled,
            failed_legs=failed,
            reason="ONE_LEG_FILLED_ANOTHER_LEG_FAILED_MANAGE_REAL_EXPOSURE",
        )
    return MultiLegCompensationPlan(
        position_group_id=position_group_id,
        action="NONE",
        filled_legs=filled,
        failed_legs=failed,
        reason="ALL_LEGS_CONSISTENT",
    )


def make_client_order_id(position_group_id: str, leg_tag: str) -> str:
    cid = f"{position_group_id}-{leg_tag}"
    if len(cid) > 50:
        raise ValueError(f"clientOrderId exceeds 50 chars: {cid}")
    return cid


class ExecutionFSM:
    def __init__(self) -> None:
        self.state: FsmState = FsmState.IDLE
        self.trading_enabled: bool = False
        self.active_group_id: str | None = None

    def mark_reconciled(self) -> None:
        self.trading_enabled = True

    def halt_trading(self) -> None:
        self.trading_enabled = False

    def submit_entry(self, position_group_id: str) -> None:
        if not self.trading_enabled:
            raise RuntimeError("Trading gate locked until Startup Reconciliation completes")
        if self.state != FsmState.IDLE:
            raise RuntimeError(f"Invalid transition submit_entry from {self.state}")
        self.active_group_id = position_group_id
        self.state = FsmState.ENTRY_PENDING

    def on_entry_filled(self) -> None:
        if self.state != FsmState.ENTRY_PENDING:
            raise RuntimeError(f"Invalid transition on_entry_filled from {self.state}")
        self.state = FsmState.POSITION_OPEN

    def on_tp1_filled(self) -> None:
        if self.state not in (FsmState.POSITION_OPEN, FsmState.ENTRY_PENDING):
            raise RuntimeError(f"Invalid transition on_tp1_filled from {self.state}")
        self.state = FsmState.EXIT_PENDING

    def on_position_closed(self) -> None:
        if self.state not in (FsmState.POSITION_OPEN, FsmState.EXIT_PENDING, FsmState.ENTRY_PENDING):
            raise RuntimeError(f"Invalid transition on_position_closed from {self.state}")
        self.state = FsmState.POSITION_CLOSED

    def reset_idle(self) -> None:
        self.active_group_id = None
        self.state = FsmState.IDLE
