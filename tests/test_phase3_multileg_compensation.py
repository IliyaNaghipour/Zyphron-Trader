"""Phase 3 acceptance tests: real executable & verified multi-leg compensation."""
from __future__ import annotations

import pytest

from brokers.base import BrokerPosition
from core.execution_coordinator import ExecutionCoordinator
from core.execution_fsm import (
    BrokerExecutionEvent,
    BrokerExecutionEventType,
    ExecutionFSM,
)
from storage import order_lifecycle_repo
from storage.db import Database


class _MockAdapter:
    def __init__(self, positions: list[BrokerPosition], fail_close: bool = False):
        self.positions = list(positions)
        self.fail_close = fail_close
        self.cancelled: list[str] = []
        self.closed: list[tuple[int, int | None]] = []

    def get_open_positions(self) -> list[BrokerPosition]:
        return list(self.positions)

    def cancel_order(self, cid: str) -> None:
        self.cancelled.append(cid)

    def close_position(self, pid: int, volume_cents: int | None = None) -> None:
        self.closed.append((pid, volume_cents))
        if not self.fail_close:
            self.positions = [p for p in self.positions if p.broker_position_id != pid]


@pytest.mark.asyncio
async def test_phase3_multileg_scenarios_a_through_f(tmp_path):
    db = Database(tmp_path / "phase3_demo.db")
    db.init_schema()
    fsm = ExecutionFSM()
    fsm.mark_reconciled()
    coord = ExecutionCoordinator(fsm=fsm, db=db, repo=order_lifecycle_repo)
    alerts: list[str] = []

    # Scenario A: All legs filled -> action NONE
    coord.register_order(client_order_id="GA-L1", correlation_id="CA", requested_volume=100, position_group_id="GA", symbol="XAUUSD", side=1)
    coord.register_order(client_order_id="GA-L2", correlation_id="CA", requested_volume=100, position_group_id="GA", symbol="XAUUSD", side=1)
    coord.handle_event(BrokerExecutionEvent(event_type=BrokerExecutionEventType.FULL_FILL, client_order_id="GA-L1", deal_id="DA1", executed_volume=100, fill_price=2650.0))
    coord.handle_event(BrokerExecutionEvent(event_type=BrokerExecutionEventType.FULL_FILL, client_order_id="GA-L2", deal_id="DA2", executed_volume=100, fill_price=2650.0))
    res_a = await coord.execute_multileg_compensation("GA", _MockAdapter([]))
    assert res_a.action == "NONE" and res_a.verified is True

    # Scenario B: L1 filled, L2 rejected -> flatten L1 and verify closed
    coord.register_order(client_order_id="GB-L1", correlation_id="CB", requested_volume=100, position_group_id="GB", symbol="XAUUSD", side=1)
    coord.register_order(client_order_id="GB-L2", correlation_id="CB", requested_volume=100, position_group_id="GB", symbol="XAUUSD", side=1)
    coord.handle_event(BrokerExecutionEvent(event_type=BrokerExecutionEventType.FULL_FILL, client_order_id="GB-L1", deal_id="DB1", executed_volume=100, fill_price=2650.0))
    coord.handle_event(BrokerExecutionEvent(event_type=BrokerExecutionEventType.REJECTED, client_order_id="GB-L2"))
    ad_b = _MockAdapter([BrokerPosition(10, "GB-L1", "XAUUSD", 1, 100, 2650.0, 2645.0, 2660.0)])
    res_b = await coord.execute_multileg_compensation("GB", ad_b, alert_cb=alerts.append)
    assert res_b.action == "FLATTEN_ORPHAN_LEG"
    assert res_b.status == "VERIFIED"
    assert res_b.opposite_side == -1
    assert res_b.flattened_volume == 100
    assert ad_b.closed == [(10, 100)]

    # Duplicate compensation call skipped idempotently
    res_dup = await coord.execute_multileg_compensation("GB", ad_b)
    assert res_dup.status == "DUPLICATE_SKIPPED"

    # Scenario C: L1 accepted, L2 timeout (UNKNOWN) -> NEVER blindly flatten!
    coord.register_order(client_order_id="GC-L1", correlation_id="CC", requested_volume=100, position_group_id="GC", symbol="XAUUSD", side=1)
    coord.register_order(client_order_id="GC-L2", correlation_id="CC", requested_volume=100, position_group_id="GC", symbol="XAUUSD", side=1)
    coord.handle_event(BrokerExecutionEvent(event_type=BrokerExecutionEventType.ACCEPTED, client_order_id="GC-L1"))
    coord.handle_event(BrokerExecutionEvent(event_type=BrokerExecutionEventType.SUBMITTED, client_order_id="GC-L2"))
    coord.handle_event(BrokerExecutionEvent(event_type=BrokerExecutionEventType.TIMEOUT, client_order_id="GC-L2"))
    ad_c = _MockAdapter([])
    res_c = await coord.execute_multileg_compensation("GC", ad_c, alert_cb=alerts.append)
    assert res_c.action == "RECONCILE_SINGLE_LEG"
    assert res_c.status == "RECONCILING"
    assert res_c.verified is False
    assert ad_c.closed == []

    # Failed close verification -> FAILED with alert
    coord.register_order(client_order_id="GD-L1", correlation_id="CD", requested_volume=100, position_group_id="GD", symbol="XAUUSD", side=-1)
    coord.register_order(client_order_id="GD-L2", correlation_id="CD", requested_volume=100, position_group_id="GD", symbol="XAUUSD", side=-1)
    coord.handle_event(BrokerExecutionEvent(event_type=BrokerExecutionEventType.PARTIAL_FILL, client_order_id="GD-L1", deal_id="DD1", executed_volume=50, fill_price=2650.0))
    coord.handle_event(BrokerExecutionEvent(event_type=BrokerExecutionEventType.REJECTED, client_order_id="GD-L2"))
    ad_d = _MockAdapter([BrokerPosition(20, "GD-L1", "XAUUSD", -1, 50, 2650.0, 2655.0, 2640.0)], fail_close=True)
    res_d = await coord.execute_multileg_compensation("GD", ad_d, max_retries=2, alert_cb=alerts.append)
    assert res_d.status == "FAILED"
    assert res_d.verified is False
    assert res_d.attempts == 2
    assert any("CRITICAL" in a for a in alerts)

    # Verify durable compensation audit trail
    stored = order_lifecycle_repo.list_compensation_actions(db)
    assert len(stored) >= 4
    db.close()
