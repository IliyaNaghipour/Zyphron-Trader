"""Zyphron 3.0 Phase 1: Critical financial execution, OrderLifecycleTracker & multi-leg tests."""
from __future__ import annotations

import pytest

from core.adaptive_capital import compute_adaptive_capital_profile
from core.execution_fsm import (
    DealFillRecord,
    ExecutionFSM,
    OrderLifecycleState,
    OrderLifecycleTracker,
    make_client_order_id,
    plan_multileg_compensation,
)
from core.execution_service import make_correlation_id, validate_and_normalize_sltp
from core.risk_calculator import compute_fx_quote_to_acct
from core.risk_engine import RiskEngine


def test_min_lot_exceeds_risk_budget_and_fx_conversion() -> None:
    # $55 Gold with $6 SL -> 0.01 lot = $6 risk > $3.60 MICRO cap -> REJECTED!
    acp = compute_adaptive_capital_profile(equity=55.0, symbol="XAUUSD", sl_dist=6.0)
    assert acp.allowed is False
    assert acp.reject_reason is not None and "MICRO_SL_EXCEEDS_CAPITAL_CAP" in acp.reject_reason

    # Non-USD quote conversion (USDJPY quote JPY -> acct USD) must not return 1.0
    fx = compute_fx_quote_to_acct("USDJPY", 150.0)
    assert 0.004 < fx < 0.02

    # Volume rounding recalculates monetary risk accurately
    acp_std = compute_adaptive_capital_profile(equity=1000.0, symbol="XAUUSD", sl_dist=4.0, base_risk_pct=1.0)
    assert acp_std.lot_size == 0.02  # floor(10/400) = 0.02
    assert acp_std.est_risk_usd == pytest.approx(8.0)


def test_order_lifecycle_partial_fills_dedup_and_timeout_unknown() -> None:
    cid = make_client_order_id("GRP123456", "L1")
    corr = make_correlation_id("XAUUSD", "15m", 1_798_000_000_000, "PIP_UNIFIED")
    assert len(cid) <= 50
    assert corr.startswith("CID-UNIFIED-XAUUSD-15m-")

    trk = OrderLifecycleTracker(client_order_id=cid, correlation_id=corr, requested_volume=0.03)
    assert trk.state == OrderLifecycleState.CREATED
    trk.transition(OrderLifecycleState.SENT, "rpc_send", ts_utc=100)
    trk.transition(OrderLifecycleState.ACCEPTED, "broker_ack", ts_utc=101)

    # Partial fill #1
    assert trk.apply_deal(DealFillRecord("D1", 0.01, 3500.0, commission=0.07, ts_utc=102)) is True
    assert trk.state == OrderLifecycleState.PARTIALLY_FILLED
    assert trk.remaining_volume == pytest.approx(0.02)

    # Duplicate deal event D1 must be ignored idempotently!
    assert trk.apply_deal(DealFillRecord("D1", 0.01, 3500.0, commission=0.07, ts_utc=102)) is False
    assert trk.filled_volume == pytest.approx(0.01)

    # Timeout moves to UNKNOWN (never treated as unfilled!)
    trk.mark_timeout("NETWORK_TIMEOUT")
    assert trk.state == OrderLifecycleState.UNKNOWN
    trk.transition(OrderLifecycleState.RECONCILING, "startup_reconcile", ts_utc=120)

    # Remaining fill #2 completes order with weighted average price
    assert trk.apply_deal(DealFillRecord("D2", 0.02, 3503.0, commission=0.14, ts_utc=121)) is True
    assert trk.state == OrderLifecycleState.FILLED
    assert trk.remaining_volume == pytest.approx(0.0)
    assert trk.avg_fill_price == pytest.approx(3502.0)
    assert trk.actual_commission == pytest.approx(0.21)


def test_multileg_compensation_plan_and_sl_validation() -> None:
    l1 = OrderLifecycleTracker("G1-L1", "CID-1", 0.01)
    l2 = OrderLifecycleTracker("G1-L2", "CID-1", 0.01)
    l1.apply_deal(DealFillRecord("D10", 0.01, 3500.0))
    l2.transition(OrderLifecycleState.SENT)
    l2.transition(OrderLifecycleState.REJECTED, "INSUFFICIENT_MARGIN")

    plan = plan_multileg_compensation("G1", [l1, l2])
    assert plan.action == "FLATTEN_ORPHAN_LEG"
    assert plan.filled_legs == ("G1-L1",)
    assert plan.failed_legs == ("G1-L2",)

    # Unknown leg triggers RECONCILE_SINGLE_LEG (never blind flatten)
    l3 = OrderLifecycleTracker("G2-L2", "CID-2", 0.01)
    l3.transition(OrderLifecycleState.SENT)
    l3.mark_timeout()
    plan_u = plan_multileg_compensation("G2", [l1, l3])
    assert plan_u.action == "RECONCILE_SINGLE_LEG"

    # Never flip wrong-side SL
    ok, err, sl_n, _tp_n = validate_and_normalize_sltp(1, 3500.0, 3505.0, 3510.0)
    assert ok is False and err == "BUY_SL_MUST_BE_BELOW_ENTRY" and sl_n is None

    # Reconciliation gate blocks orders until reconciled
    fsm = ExecutionFSM()
    assert fsm.trading_enabled is False
    with pytest.raises(RuntimeError, match="Reconciliation"):
        fsm.submit_entry("G1")
    fsm.mark_reconciled()
    fsm.submit_entry("G1")
    assert fsm.trading_enabled is True
