"""5-state Execution FSM, 10-state OrderLifecycleTracker, reconciliation gate & <=50-char clientOrderId."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import time

from core.models import FsmState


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
    ts_utc: int = 0


@dataclass(slots=True)
class OrderLifecycleTracker:
    """Authoritative per-order lifecycle tracker with idempotent deal deduplication."""

    client_order_id: str
    correlation_id: str
    requested_volume: float
    state: OrderLifecycleState = OrderLifecycleState.CREATED
    broker_order_id: str | None = None
    filled_volume: float = 0.0
    avg_fill_price: float = 0.0
    actual_commission: float = 0.0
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

    def transition(self, new_state: OrderLifecycleState, reason: str = "", ts_utc: int | None = None) -> None:
        if new_state == self.state:
            return
        # Safely ignore stale out-of-order broker ACKs arriving after fill/reconciliation.
        if new_state == OrderLifecycleState.ACCEPTED and self.state in (
            OrderLifecycleState.PARTIALLY_FILLED,
            OrderLifecycleState.FILLED,
            OrderLifecycleState.RECONCILING,
        ):
            return
        if new_state not in _VALID_ORDER_TRANSITIONS[self.state]:
            raise RuntimeError(f"Invalid order transition {self.state.value} -> {new_state.value}")
        self.state = new_state
        self.history.append((new_state, int(ts_utc if ts_utc is not None else time.time()), reason))

    def mark_timeout(self, reason: str = "BROKER_TIMEOUT") -> None:
        """Timeout NEVER proves unfilled: move into UNKNOWN so reconciliation verifies broker state."""
        if self.state in (OrderLifecycleState.SENT, OrderLifecycleState.ACCEPTED, OrderLifecycleState.PARTIALLY_FILLED):
            self.transition(OrderLifecycleState.UNKNOWN, reason)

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
        if self.state == OrderLifecycleState.CREATED:
            self.transition(OrderLifecycleState.SENT, "implicit_broker_deal", deal.ts_utc or None)
        if self.filled_volume > self.requested_volume + 1e-8:
            self.transition(OrderLifecycleState.RECONCILING, f"OVERFILL_DETECTED:{deal.deal_id}", deal.ts_utc or None)
            return True
        target = OrderLifecycleState.FILLED if self.remaining_volume <= 1e-8 else OrderLifecycleState.PARTIALLY_FILLED
        if target != self.state:
            self.transition(target, f"deal:{deal.deal_id}", deal.ts_utc or None)
        return True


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
