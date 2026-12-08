"""5-state Execution FSM, startup reconciliation gate, and <=50-char clientOrderId."""
from __future__ import annotations

from core.models import FsmState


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
