"""Pure-Python ExecutionCoordinator: single authoritative lifecycle, reconciliation & multi-leg compensation."""
from __future__ import annotations

import asyncio
import inspect
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from core.execution_fsm import (
    BrokerExecutionEvent,
    BrokerExecutionEventType,
    DealFillRecord,
    ExecutionFSM,
    OrderLifecycleState,
    OrderLifecycleTracker,
    plan_multileg_compensation,
)


@dataclass(slots=True, frozen=True)
class ReconciliationReport:
    ok: bool
    status: str  # "RECONCILED" | "BROKER_UNAVAILABLE" | "DISCREPANCY_QUARANTINED"
    matched_orders: int
    missing_local_orders: tuple[str, ...]
    orphan_positions: tuple[str, ...]
    replayed_deals: int
    discrepancies: tuple[str, ...]
    quarantined_position_ids: tuple[str, ...]


@dataclass(slots=True, frozen=True)
class CompensationExecutionResult:
    compensation_id: str
    position_group_id: str
    action: str
    status: str  # "NONE" | "RECONCILING" | "EXECUTING" | "VERIFIED" | "FAILED" | "DUPLICATE_SKIPPED"
    cancelled_orders: tuple[str, ...]
    flattened_volume: float
    opposite_side: int
    verified: bool
    attempts: int
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "compensation_id": self.compensation_id,
            "position_group_id": self.position_group_id,
            "action": self.action,
            "status": self.status,
            "cancelled_orders": list(self.cancelled_orders),
            "flattened_volume": self.flattened_volume,
            "opposite_side": self.opposite_side,
            "verified": self.verified,
            "attempts": self.attempts,
            "reason": self.reason,
        }


async def _maybe_await(res: Any) -> Any:
    if inspect.isawaitable(res):
        return await res
    return res


class ExecutionCoordinator:
    """Single authoritative owner of order lifecycle, startup reconciliation, and multi-leg compensation.

    Pure Python (zero forbidden imports): accepts optional persistence db + repo duck-type.
    """

    def __init__(
        self,
        fsm: ExecutionFSM,
        *,
        db: Any = None,
        repo: Any = None,
    ) -> None:
        self.fsm = fsm
        self.db = db
        self.repo = repo
        self._lock = threading.RLock()
        self.trackers: dict[str, OrderLifecycleTracker] = {}
        self.last_reconciliation: ReconciliationReport | None = None
        self.quarantined_positions: set[str] = set()
        self._compensation_states: dict[str, str] = {}

    def _persist_tracker(self, tracker: OrderLifecycleTracker) -> None:
        if self.db is not None and self.repo is not None:
            self.repo.upsert_order_tracker(self.db, tracker)

    def _persist_deal(self, client_order_id: str, deal: DealFillRecord) -> None:
        if self.db is not None and self.repo is not None:
            self.repo.record_order_deal_idempotent(self.db, client_order_id, deal)

    def _persist_compensation(self, res: CompensationExecutionResult) -> None:
        if self.db is not None and self.repo is not None:
            self.repo.upsert_compensation_action(self.db, res.to_dict())

    def restore_from_storage(self) -> int:
        if self.db is None or self.repo is None:
            return 0
        loaded = self.repo.load_all_order_trackers(self.db)
        with self._lock:
            self.trackers.clear()
            self.trackers.update(loaded)
        return len(loaded)

    def can_submit_new_entry(self) -> tuple[bool, str]:
        if not self.fsm.trading_enabled:
            return (False, "NOT_RECONCILED")
        if self.quarantined_positions:
            return (False, "QUARANTINED_EXPOSURE")
        return (True, "OK")

    def can_submit_risk_reducing_action(self) -> bool:
        """Closing, reducing, or protecting existing exposure stays available even when entries are halted."""
        return True

    def register_order(
        self,
        *,
        client_order_id: str,
        correlation_id: str,
        requested_volume: float,
        position_group_id: str = "",
        symbol: str = "",
        side: int = 0,
    ) -> OrderLifecycleTracker:
        with self._lock:
            existing = self.trackers.get(client_order_id)
            if existing is not None:
                return existing
            tr = OrderLifecycleTracker(
                client_order_id=client_order_id,
                correlation_id=correlation_id,
                requested_volume=float(requested_volume),
                position_group_id=position_group_id,
                symbol=symbol.upper(),
                side=int(side),
            )
            self.trackers[client_order_id] = tr
            self._persist_tracker(tr)
            return tr

    def handle_event(self, ev: BrokerExecutionEvent) -> bool:
        """Thread-safe, idempotent ingestion of a normalized BrokerExecutionEvent."""
        with self._lock:
            if ev.event_type == BrokerExecutionEventType.DISCONNECTED:
                self.fsm.halt_trading()
                changed_any = False
                for tr in self.trackers.values():
                    if tr.state in (
                        OrderLifecycleState.SENT,
                        OrderLifecycleState.ACCEPTED,
                        OrderLifecycleState.PARTIALLY_FILLED,
                    ):
                        tr.mark_timeout(ev.reason or "BROKER_DISCONNECTED")
                        self._persist_tracker(tr)
                        changed_any = True
                return changed_any

            if ev.event_type == BrokerExecutionEventType.RECONNECTED:
                # Reconnect alone NEVER unlocks entries; reconciliation must run and succeed.
                self.fsm.halt_trading()
                return True

            cid = ev.client_order_id.strip()
            if not cid:
                return False

            tr = self.trackers.get(cid)
            if tr is None:
                if ev.requested_volume <= 0 and ev.executed_volume <= 0:
                    return False
                req_v = max(ev.requested_volume, ev.executed_volume, 1e-8)
                tr = OrderLifecycleTracker(
                    client_order_id=cid,
                    correlation_id=ev.correlation_id or f"RECON-{cid}",
                    requested_volume=float(req_v),
                    position_group_id=ev.position_group_id,
                    symbol=ev.symbol.upper(),
                    side=int(ev.side),
                )
                self.trackers[cid] = tr

            changed = tr.apply_event(ev)
            self._persist_tracker(tr)
            if ev.deal_id and ev.deal_id in tr.deals:
                self._persist_deal(cid, tr.deals[ev.deal_id])
            return changed

    def get_group_trackers(self, position_group_id: str) -> list[OrderLifecycleTracker]:
        with self._lock:
            return [t for t in self.trackers.values() if t.position_group_id == position_group_id]

    def reconcile_with_broker(
        self,
        *,
        broker_open_orders: list[dict[str, Any]] | None = None,
        broker_open_positions: list[Any] | None = None,
        broker_deals: list[BrokerExecutionEvent] | None = None,
        broker_available: bool = True,
        alert_cb: Callable[[str], Any] | None = None,
    ) -> ReconciliationReport:
        """Fail-closed startup/reconnect reconciliation comparing durable local state to broker snapshots."""
        with self._lock:
            if not broker_available:
                self.fsm.halt_trading()
                rep = ReconciliationReport(
                    ok=False,
                    status="BROKER_UNAVAILABLE",
                    matched_orders=0,
                    missing_local_orders=(),
                    orphan_positions=(),
                    replayed_deals=0,
                    discrepancies=("BROKER_UNAVAILABLE_AT_RECONCILE",),
                    quarantined_position_ids=tuple(sorted(self.quarantined_positions)),
                )
                self.last_reconciliation = rep
                if alert_cb is not None:
                    alert_cb("Reconciliation failed: broker unavailable (entries halted, risk-reducing active)")
                return rep

            replayed = 0
            for d_ev in (broker_deals or []):
                if self.handle_event(d_ev):
                    replayed += 1

            matched_orders = 0
            missing_local_orders: list[str] = []
            orphan_positions: list[str] = []
            discrepancies: list[str] = []

            for ord_obj in (broker_open_orders or []):
                cid = str(ord_obj.get("client_order_id") or "").strip()
                oid = str(ord_obj.get("order_id") or "").strip()
                if not cid:
                    if oid:
                        missing_local_orders.append(f"oid:{oid}")
                    continue
                tr = self.trackers.get(cid)
                if tr is None:
                    missing_local_orders.append(cid)
                    discrepancies.append(f"BROKER_ORDER_MISSING_LOCALLY:{cid}")
                    continue
                matched_orders += 1
                if oid and not tr.broker_order_id:
                    tr.broker_order_id = oid
                if tr.state in (OrderLifecycleState.UNKNOWN, OrderLifecycleState.RECONCILING):
                    tr.transition(OrderLifecycleState.ACCEPTED, "reconciled_open_order")
                tr.reconciliation_status = "RECONCILED_OPEN"
                self._persist_tracker(tr)

            for pos in (broker_open_positions or []):
                pid = str(getattr(pos, "broker_position_id", None) or (pos.get("broker_position_id") if isinstance(pos, dict) else ""))
                cid = str(getattr(pos, "client_order_id", None) or (pos.get("client_order_id") if isinstance(pos, dict) else "") or "").strip()
                vol = float(getattr(pos, "volume_cents", None) or (pos.get("volume_cents") if isinstance(pos, dict) else 0) or 0)
                if not cid or cid not in self.trackers:
                    key = cid or f"pos-{pid}"
                    orphan_positions.append(key)
                    self.quarantined_positions.add(key)
                    discrepancies.append(f"ORPHAN_BROKER_POSITION:{key}")
                    continue
                tr = self.trackers[cid]
                if tr.state == OrderLifecycleState.UNKNOWN:
                    tr.transition(OrderLifecycleState.RECONCILING, "reconciled_open_position")
                # Check if broker shows filled position where local tracker has zero volume recorded.
                if vol > 0 and tr.filled_volume <= 0:
                    discrepancies.append(f"POSITION_VOLUME_MISMATCH:{cid}:broker={vol},local={tr.filled_volume}")
                    self.quarantined_positions.add(cid)
                tr.reconciliation_status = "RECONCILED_POSITION" if cid not in self.quarantined_positions else "QUARANTINED"
                self._persist_tracker(tr)

            if discrepancies or missing_local_orders or orphan_positions:
                self.fsm.halt_trading()
                rep = ReconciliationReport(
                    ok=False,
                    status="DISCREPANCY_QUARANTINED",
                    matched_orders=matched_orders,
                    missing_local_orders=tuple(sorted(set(missing_local_orders))),
                    orphan_positions=tuple(sorted(set(orphan_positions))),
                    replayed_deals=replayed,
                    discrepancies=tuple(discrepancies),
                    quarantined_position_ids=tuple(sorted(self.quarantined_positions)),
                )
                self.last_reconciliation = rep
                if alert_cb is not None:
                    alert_cb(f"Reconciliation quarantined {len(rep.discrepancies)} discrepancies: {', '.join(rep.discrepancies[:3])}")
                return rep

            self.quarantined_positions.clear()
            self.fsm.mark_reconciled()
            rep = ReconciliationReport(
                ok=True,
                status="RECONCILED",
                matched_orders=matched_orders,
                missing_local_orders=(),
                orphan_positions=(),
                replayed_deals=replayed,
                discrepancies=(),
                quarantined_position_ids=(),
            )
            self.last_reconciliation = rep
            return rep

    async def execute_multileg_compensation(
        self,
        position_group_id: str,
        adapter: Any,
        *,
        max_retries: int = 3,
        alert_cb: Callable[[str], Any] | None = None,
    ) -> CompensationExecutionResult:
        """Reconcile legs, cancel pending unfilled legs, flatten confirmed orphan exposure, and verify broker state."""
        comp_id = f"COMP-{position_group_id}"
        with self._lock:
            prior_state = self._compensation_states.get(position_group_id)
            if prior_state in ("EXECUTING", "VERIFIED"):
                return CompensationExecutionResult(
                    compensation_id=comp_id,
                    position_group_id=position_group_id,
                    action="NONE",
                    status="DUPLICATE_SKIPPED",
                    cancelled_orders=(),
                    flattened_volume=0.0,
                    opposite_side=0,
                    verified=(prior_state == "VERIFIED"),
                    attempts=0,
                    reason=f"COMPENSATION_ALREADY_{prior_state}",
                )
            self._compensation_states[position_group_id] = "EXECUTING"
            legs = self.get_group_trackers(position_group_id)

        plan = plan_multileg_compensation(position_group_id, legs)

        # Scenario C: NEVER blindly close while any leg is UNKNOWN.
        if any(l.state == OrderLifecycleState.UNKNOWN for l in legs):
            res = CompensationExecutionResult(
                compensation_id=comp_id,
                position_group_id=position_group_id,
                action="RECONCILE_SINGLE_LEG",
                status="RECONCILING",
                cancelled_orders=(),
                flattened_volume=0.0,
                opposite_side=0,
                verified=False,
                attempts=0,
                reason="UNKNOWN_LEG_MUST_RECONCILE_BEFORE_FLATTEN",
            )
            with self._lock:
                self._compensation_states[position_group_id] = "RECONCILING"
            self._persist_compensation(res)
            if alert_cb is not None:
                await _maybe_await(alert_cb(f"Multi-leg {position_group_id} held in RECONCILING due to UNKNOWN leg"))
            return res

        if plan.action == "NONE":
            res = CompensationExecutionResult(
                compensation_id=comp_id,
                position_group_id=position_group_id,
                action="NONE",
                status="NONE",
                cancelled_orders=(),
                flattened_volume=0.0,
                opposite_side=0,
                verified=True,
                attempts=0,
                reason=plan.reason,
            )
            with self._lock:
                self._compensation_states[position_group_id] = "NONE"
            self._persist_compensation(res)
            return res

        cancelled: list[str] = []
        for l in legs:
            if l.filled_volume <= 0 and l.state in (OrderLifecycleState.SENT, OrderLifecycleState.ACCEPTED):
                try:
                    if hasattr(adapter, "cancel_order"):
                        await _maybe_await(adapter.cancel_order(l.client_order_id))
                    l.transition(OrderLifecycleState.CANCELLED, "multileg_compensation_cancel")
                    self._persist_tracker(l)
                    cancelled.append(l.client_order_id)
                except Exception:
                    pass

        filled_legs = [l for l in legs if l.filled_volume > 1e-12]
        if not filled_legs:
            res = CompensationExecutionResult(
                compensation_id=comp_id,
                position_group_id=position_group_id,
                action="CANCEL_PENDING_ONLY",
                status="VERIFIED",
                cancelled_orders=tuple(cancelled),
                flattened_volume=0.0,
                opposite_side=0,
                verified=True,
                attempts=1,
                reason="NO_REAL_EXPOSURE_REMAINING",
            )
            with self._lock:
                self._compensation_states[position_group_id] = "VERIFIED"
            self._persist_compensation(res)
            return res

        opp_side = -int(filled_legs[0].side) if filled_legs[0].side in (1, -1) else 0
        target_vol = round(sum(l.filled_volume for l in filled_legs), 8)
        target_cids = {l.client_order_id for l in filled_legs}

        attempts = 0
        verified = False
        last_err = ""
        for attempt in range(1, max(1, int(max_retries)) + 1):
            attempts = attempt
            open_pos = list(adapter.get_open_positions() or []) if hasattr(adapter, "get_open_positions") else []
            matching = [p for p in open_pos if str(getattr(p, "client_order_id", "")) in target_cids]
            if not matching:
                verified = True
                break
            for p in matching:
                pid = int(getattr(p, "broker_position_id"))
                p_vol = int(getattr(p, "volume_cents", 0) or 0) or None
                try:
                    if hasattr(adapter, "close_position_rpc"):
                        await _maybe_await(adapter.close_position_rpc(pid, p_vol))
                    elif hasattr(adapter, "close_position"):
                        await _maybe_await(adapter.close_position(pid, p_vol))
                except Exception as exc:
                    last_err = str(exc)
            # Verify actual broker state after close attempt
            after_pos = list(adapter.get_open_positions() or []) if hasattr(adapter, "get_open_positions") else []
            remaining = [p for p in after_pos if str(getattr(p, "client_order_id", "")) in target_cids]
            if not remaining:
                verified = True
                break
            await asyncio.sleep(0)

        status = "VERIFIED" if verified else "FAILED"
        reason = "EXPOSURE_REDUCED_AND_VERIFIED" if verified else f"COMPENSATION_VERIFY_FAILED:{last_err or 'POSITION_STILL_OPEN'}"
        res = CompensationExecutionResult(
            compensation_id=comp_id,
            position_group_id=position_group_id,
            action="FLATTEN_ORPHAN_LEG",
            status=status,
            cancelled_orders=tuple(cancelled),
            flattened_volume=target_vol if verified else 0.0,
            opposite_side=opp_side,
            verified=verified,
            attempts=attempts,
            reason=reason,
        )
        with self._lock:
            self._compensation_states[position_group_id] = status
        self._persist_compensation(res)
        if not verified and alert_cb is not None:
            await _maybe_await(alert_cb(f"CRITICAL: Multi-leg compensation FAILED for {position_group_id} ({reason})"))
        return res
