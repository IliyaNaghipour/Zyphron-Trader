"""Phase 1 acceptance tests: normalized broker events, lifecycle integrity, and durable SQLite recovery."""
from __future__ import annotations

import pytest

from core.execution_coordinator import ExecutionCoordinator
from core.execution_fsm import (
    BrokerExecutionEvent,
    BrokerExecutionEventType,
    ExecutionFSM,
    OrderLifecycleState,
)
from storage import order_lifecycle_repo
from storage.db import Database


def _new_coord(db_path):
    db = Database(db_path)
    db.init_schema()
    fsm = ExecutionFSM()
    fsm.mark_reconciled()
    coord = ExecutionCoordinator(fsm=fsm, db=db, repo=order_lifecycle_repo)
    return db, coord


def test_phase1_all_11_lifecycle_acceptance_criteria(tmp_path):
    db_path = tmp_path / "phase1_demo.db"
    db, coord = _new_coord(db_path)

    # 1. RPC ACK does NOT mark order as FILLED
    tr = coord.register_order(
        client_order_id="G1-L1", correlation_id="CID-1", requested_volume=1.0,
        position_group_id="G1", symbol="XAUUSD", side=1,
    )
    coord.handle_event(BrokerExecutionEvent(event_type=BrokerExecutionEventType.SUBMITTED, client_order_id="G1-L1"))
    coord.handle_event(BrokerExecutionEvent(event_type=BrokerExecutionEventType.ACCEPTED, client_order_id="G1-L1", broker_order_id="BO-1"))
    assert tr.state == OrderLifecycleState.ACCEPTED
    assert tr.filled_volume == 0.0
    assert not tr.has_real_exposure

    # 2. First partial fill updates actual executed volume
    coord.handle_event(BrokerExecutionEvent(
        event_type=BrokerExecutionEventType.PARTIAL_FILL, client_order_id="G1-L1",
        deal_id="D-1", executed_volume=0.4, fill_price=2650.0, commission=-1.2, swap=0.0, broker_ts_ms=1700000001000,
    ))
    assert tr.state == OrderLifecycleState.PARTIALLY_FILLED
    assert tr.filled_volume == pytest.approx(0.4)
    assert tr.avg_fill_price == pytest.approx(2650.0)
    assert tr.actual_commission == pytest.approx(-1.2)

    # 3. Second partial fill completes the order with weighted avg price
    coord.handle_event(BrokerExecutionEvent(
        event_type=BrokerExecutionEventType.FULL_FILL, client_order_id="G1-L1",
        deal_id="D-2", executed_volume=0.6, fill_price=2652.0, commission=-1.8, swap=-0.5, broker_ts_ms=1700000002000,
    ))
    assert tr.state == OrderLifecycleState.FILLED
    assert tr.filled_volume == pytest.approx(1.0)
    assert tr.avg_fill_price == pytest.approx(2651.2)
    assert tr.actual_commission == pytest.approx(-3.0)
    assert tr.actual_swap == pytest.approx(-0.5)

    # 4. Duplicate deal event does NOT double-count
    dup = coord.handle_event(BrokerExecutionEvent(
        event_type=BrokerExecutionEventType.FULL_FILL, client_order_id="G1-L1",
        deal_id="D-2", executed_volume=0.6, fill_price=2652.0, commission=-1.8, broker_ts_ms=1700000002000,
    ))
    assert dup is False
    assert tr.filled_volume == pytest.approx(1.0)
    assert tr.actual_commission == pytest.approx(-3.0)

    # 5. Out-of-order late ACK does NOT regress FILLED
    coord.handle_event(BrokerExecutionEvent(event_type=BrokerExecutionEventType.LATE_ACK, client_order_id="G1-L1"))
    assert tr.state == OrderLifecycleState.FILLED

    # 6. Overfill triggers RECONCILING
    coord.register_order(client_order_id="G2-S1", correlation_id="CID-2", requested_volume=0.5, position_group_id="G2", symbol="XAUUSD", side=-1)
    coord.handle_event(BrokerExecutionEvent(event_type=BrokerExecutionEventType.SUBMITTED, client_order_id="G2-S1"))
    coord.handle_event(BrokerExecutionEvent(
        event_type=BrokerExecutionEventType.FULL_FILL, client_order_id="G2-S1",
        deal_id="D-OVER", executed_volume=0.7, fill_price=2649.0, commission=-1.0,
    ))
    assert coord.trackers["G2-S1"].state == OrderLifecycleState.RECONCILING
    assert coord.trackers["G2-S1"].reconciliation_status == "OVERFILL_RECONCILE_REQUIRED"

    # 7 & 8. Timeout -> UNKNOWN (never unfilled) and late fill after timeout recorded
    coord.register_order(client_order_id="G3-S1", correlation_id="CID-3", requested_volume=0.3, position_group_id="G3", symbol="EURUSD", side=1)
    coord.handle_event(BrokerExecutionEvent(event_type=BrokerExecutionEventType.SUBMITTED, client_order_id="G3-S1"))
    coord.handle_event(BrokerExecutionEvent(event_type=BrokerExecutionEventType.TIMEOUT, client_order_id="G3-S1", reason="RPC_TIMEOUT"))
    assert coord.trackers["G3-S1"].state == OrderLifecycleState.UNKNOWN
    coord.handle_event(BrokerExecutionEvent(
        event_type=BrokerExecutionEventType.LATE_FILL, client_order_id="G3-S1",
        deal_id="D-LATE", executed_volume=0.3, fill_price=1.0850, commission=-0.7,
    ))
    assert coord.trackers["G3-S1"].state == OrderLifecycleState.FILLED
    assert coord.trackers["G3-S1"].filled_volume == pytest.approx(0.3)

    # 9. Cancellation after partial fill preserves real filled exposure
    coord.register_order(client_order_id="G4-S1", correlation_id="CID-4", requested_volume=1.0, position_group_id="G4", symbol="GBPUSD", side=1)
    coord.handle_event(BrokerExecutionEvent(event_type=BrokerExecutionEventType.SUBMITTED, client_order_id="G4-S1"))
    coord.handle_event(BrokerExecutionEvent(
        event_type=BrokerExecutionEventType.PARTIAL_FILL, client_order_id="G4-S1",
        deal_id="D-PART", executed_volume=0.25, fill_price=1.2700, commission=-0.5,
    ))
    coord.handle_event(BrokerExecutionEvent(event_type=BrokerExecutionEventType.CANCELLED, client_order_id="G4-S1"))
    assert coord.trackers["G4-S1"].state == OrderLifecycleState.CANCELLED
    assert coord.trackers["G4-S1"].filled_volume == pytest.approx(0.25)
    assert coord.trackers["G4-S1"].has_real_exposure is True

    # 10 & 11. Restart reconstructs exact states & reconciliation does not duplicate deals
    db.close()
    db2, coord2 = _new_coord(db_path)
    restored = coord2.restore_from_storage()
    assert restored == 4
    assert coord2.trackers["G1-L1"].state == OrderLifecycleState.FILLED
    assert coord2.trackers["G1-L1"].avg_fill_price == pytest.approx(2651.2)
    assert coord2.trackers["G2-S1"].state == OrderLifecycleState.RECONCILING
    assert coord2.trackers["G4-S1"].filled_volume == pytest.approx(0.25)

    rep = coord2.reconcile_with_broker(
        broker_open_orders=[],
        broker_open_positions=[],
        broker_deals=[
            BrokerExecutionEvent(
                event_type=BrokerExecutionEventType.FULL_FILL, client_order_id="G1-L1",
                deal_id="D-2", executed_volume=0.6, fill_price=2652.0, commission=-1.8,
            )
        ],
    )
    assert rep.ok is True
    assert rep.replayed_deals == 0
    assert coord2.trackers["G1-L1"].filled_volume == pytest.approx(1.0)
    db2.close()
