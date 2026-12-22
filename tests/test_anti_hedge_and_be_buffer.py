"""Tests for hard Anti-Hedge lock, opposite pending cancellation, pyramiding guard, and real BE buffer."""
from __future__ import annotations

from core.models import Signal
from core.portfolio_risk import (
    OpenExposure,
    PortfolioRiskManager,
    compute_real_be_buffer,
    find_opposite_pending_ids,
    is_position_risk_free,
)
from core.position_manager import is_sl_at_risk_free


def _sig(sym: str = "XAUUSD", direction: int = 1) -> Signal:
    return Signal("PIP_SCALP", sym, direction, "SCALP", 2700.0, 2690.0 if direction == 1 else 2710.0, 2715.0 if direction == 1 else 2685.0, None, 1_700_000_000_000)


def test_blocks_buy_when_sell_is_open_even_if_risk_free() -> None:
    prm = PortfolioRiskManager()
    open_sell_rf = [OpenExposure("XAUUSD", "PIP_UNIFIED", -1, 0.5, open_r=1.4, is_risk_free=True)]
    res = prm.evaluate(_sig("XAUUSD", 1), 0.5, open_sell_rf, require_risk_free_for_pyramid=True)
    assert not res.approved
    assert res.reason == "NO_HEDGE_OPPOSITE_OPEN"


def test_blocks_when_opposite_pending_order_exists_or_requests_cancel() -> None:
    prm = PortfolioRiskManager()
    pend_sell = [OpenExposure("XAUUSD", "PENDING", -1, 0.0, order_id=42)]
    blocked = prm.evaluate(_sig("XAUUSD", 1), 0.5, [], pending_orders=pend_sell, allow_cancel_opposite_pending=False)
    assert not blocked.approved
    assert blocked.reason == "NO_HEDGE_OPPOSITE_PENDING"
    assert blocked.cancel_pending_ids == (42,)

    allowed = prm.evaluate(_sig("XAUUSD", 1), 0.5, [], pending_orders=pend_sell, allow_cancel_opposite_pending=True)
    assert allowed.approved
    assert allowed.cancel_pending_ids == (42,)
    assert find_opposite_pending_ids("XAUUSD", 1, pend_sell) == [42]


def test_pyramiding_blocked_until_existing_position_is_risk_free() -> None:
    prm = PortfolioRiskManager()
    open_buy_risky = [OpenExposure("XAUUSD", "PIP_UNIFIED", 1, 0.5, is_risk_free=False)]
    r1 = prm.evaluate(_sig("XAUUSD", 1), 0.5, open_buy_risky, require_risk_free_for_pyramid=True)
    assert not r1.approved
    assert r1.reason == "PYRAMID_WAIT_RISK_FREE"

    open_buy_rf = [OpenExposure("XAUUSD", "PIP_UNIFIED", 1, 0.5, is_risk_free=True)]
    r2 = prm.evaluate(_sig("XAUUSD", 1), 0.5, open_buy_rf, require_risk_free_for_pyramid=True)
    assert r2.approved


def test_real_be_buffer_covers_spread_and_commission() -> None:
    buf_xau = compute_real_be_buffer("XAUUSD", live_spread=0.28, commission_usd_per_lot_rt=7.0)
    # Must cover at least spread (0.28) + comm (0.07) + slippage (0.10) = 0.45
    assert buf_xau >= 0.45
    assert not is_position_risk_free(1, 2700.0, 2700.10, buf_xau)
    assert is_position_risk_free(1, 2700.0, 2700.50, buf_xau)
    assert is_position_risk_free(-1, 2700.0, 2699.50, buf_xau)
    assert is_sl_at_risk_free(-1, 2700.0, 2699.50, buf_xau)
    assert not is_sl_at_risk_free(-1, 2700.0, 2699.90, buf_xau)
