"""Phase 2 acceptance tests: fail-closed startup/reconnect reconciliation gate."""
from __future__ import annotations

from brokers.base import BrokerPosition
from core.execution_coordinator import ExecutionCoordinator
from core.execution_fsm import (
    BrokerExecutionEvent,
    BrokerExecutionEventType,
    ExecutionFSM,
    OrderLifecycleState,
)
from storage import order_lifecycle_repo
from storage.db import Database


def test_phase2_startup_and_reconnect_reconciliation_scenarios(tmp_path):
    db = Database(tmp_path / "phase2_demo.db")
    db.init_schema()
    fsm = ExecutionFSM()
    coord = ExecutionCoordinator(fsm=fsm, db=db, repo=order_lifecycle_repo)
    alerts: list[str] = []

    # Broker unavailable at startup -> fail-closed, risk-reducing allowed
    rep_down = coord.reconcile_with_broker(broker_available=False, alert_cb=alerts.append)
    assert rep_down.ok is False and rep_down.status == "BROKER_UNAVAILABLE"
    assert coord.can_submit_new_entry() == (False, "NOT_RECONCILED")
    assert coord.can_submit_risk_reducing_action() is True
    assert len(alerts) == 1

    # Clean startup unlocks entries
    rep_clean = coord.reconcile_with_broker(broker_open_orders=[], broker_open_positions=[], broker_deals=[])
    assert rep_clean.ok is True and rep_clean.status == "RECONCILED"
    assert coord.can_submit_new_entry() == (True, "OK")

    # Disconnect halts new entries and marks in-flight order UNKNOWN
    coord.register_order(client_order_id="P2-ORD1", correlation_id="C-P2", requested_volume=100, position_group_id="PG2", symbol="XAUUSD", side=1)
    coord.handle_event(BrokerExecutionEvent(event_type=BrokerExecutionEventType.ACCEPTED, client_order_id="P2-ORD1"))
    coord.handle_event(BrokerExecutionEvent(event_type=BrokerExecutionEventType.DISCONNECTED, reason="SOCKET_DROP"))
    assert fsm.trading_enabled is False
    assert coord.trackers["P2-ORD1"].state == OrderLifecycleState.UNKNOWN

    # Reconnect alone does NOT unlock entries
    coord.handle_event(BrokerExecutionEvent(event_type=BrokerExecutionEventType.RECONNECTED))
    assert fsm.trading_enabled is False

    # Unknown broker-side orphan position -> quarantined & halted
    orphan_pos = BrokerPosition(999, "UNKNOWN-EXT-CID", "XAUUSD", 1, 100, 2650.0, 2645.0, 2660.0)
    rep_orphan = coord.reconcile_with_broker(
        broker_open_orders=[], broker_open_positions=[orphan_pos], broker_deals=[], alert_cb=alerts.append
    )
    assert rep_orphan.ok is False
    assert rep_orphan.status == "DISCREPANCY_QUARANTINED"
    assert "UNKNOWN-EXT-CID" in rep_orphan.orphan_positions
    assert coord.can_submit_new_entry()[0] is False
    assert coord.can_submit_risk_reducing_action() is True

    # Failed reconciliation followed by clean recovery (including deal replay)
    rep_ok = coord.reconcile_with_broker(
        broker_open_orders=[{"client_order_id": "P2-ORD1", "order_id": "B-1"}],
        broker_open_positions=[],
        broker_deals=[
            BrokerExecutionEvent(
                event_type=BrokerExecutionEventType.PARTIAL_FILL,
                client_order_id="P2-ORD1",
                deal_id="D-REPLAY",
                executed_volume=40,
                fill_price=2650.0,
                commission=-0.2,
            )
        ],
    )
    assert rep_ok.ok is True
    assert rep_ok.replayed_deals == 1
    assert coord.trackers["P2-ORD1"].filled_volume == 40
    assert coord.can_submit_new_entry() == (True, "OK")
    db.close()
