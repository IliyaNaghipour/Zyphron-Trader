"""Mandatory Runbook §6.2 numeric scaling & chunking tests."""
from __future__ import annotations

import pytest

from brokers.ctrader_scaling import (
    MAX_TRENDBAR_WINDOW_MS,
    calc_protocol_volume_cents,
    calc_relative_sl_tp,
    chunk_trendbar_range,
    decode_trendbar,
    scale_commission,
    scale_min_commission,
    scale_money,
    scale_spot_price,
    split_two_legs,
)


def test_runbook_xauusd_volume_and_split() -> None:
    vol = calc_protocol_volume_cents(
        equity=10_000.0,
        risk_pct=0.01,
        sl_dist=12.50,
        fx_quote_to_acct=1.0,
        step_volume=100,
        min_volume=100,
        max_volume=10_000_000,
    )
    assert vol == 800  # 0.08 lot
    assert split_two_legs(vol, step_volume=100, min_volume=100) == (400, 400)


def test_runbook_usdjpy_volume_and_split() -> None:
    vol = calc_protocol_volume_cents(
        equity=10_000.0,
        risk_pct=0.01,
        sl_dist=0.30,
        fx_quote_to_acct=1.0 / 150.0,
        step_volume=100_000,
        min_volume=100_000,
        max_volume=100_000_000,
    )
    assert vol == 5_000_000  # 0.50 lot
    assert split_two_legs(vol, step_volume=100_000, min_volume=100_000) == (2_500_000, 2_500_000)


def test_margin_and_min_volume_guards() -> None:
    capped = calc_protocol_volume_cents(
        equity=10_000.0,
        risk_pct=0.01,
        sl_dist=12.50,
        fx_quote_to_acct=1.0,
        step_volume=100,
        min_volume=100,
        max_volume=10_000_000,
        margin_max_cents=550,
    )
    assert capped == 500
    too_small = calc_protocol_volume_cents(
        equity=100.0,
        risk_pct=0.01,
        sl_dist=50.0,
        fx_quote_to_acct=1.0,
        step_volume=100,
        min_volume=100,
        max_volume=10_000_000,
    )
    assert too_small == 0


def test_spot_and_trendbar_decoding() -> None:
    assert scale_spot_price(265_432_100, digits=2) == 2654.32
    bar = decode_trendbar(
        low_raw=265_000_000,
        delta_open=10_000,
        delta_high=50_000,
        delta_low=0,
        delta_close=35_000,
        utc_timestamp_in_minutes=28_000_000,
        volume=120,
        digits=2,
        tf="15m",
    )
    assert bar.ts_ms == 28_000_000 * 60_000
    assert bar.low == 2650.00
    assert bar.open == 2650.10
    assert bar.high == 2650.50
    assert bar.close == 2650.35


def test_money_and_commission_scaling() -> None:
    assert scale_money(123_456, 2) == pytest.approx(1234.56)
    assert scale_money(-500_000, 4) == pytest.approx(-50.0)
    assert scale_commission(3_000_000, 1) == pytest.approx(0.03)
    assert scale_commission(700_000_000, 2) == pytest.approx(7.0)
    assert scale_commission(500, 3) == pytest.approx(0.005)
    assert scale_commission(450_000_000, 4) == pytest.approx(4.5)
    assert scale_min_commission(100_000_000) == pytest.approx(1.0)
    with pytest.raises(ValueError):
        scale_commission(100, 99)


def test_relative_sl_tp_and_7d_chunking() -> None:
    rel_sl, rel_tp = calc_relative_sl_tp(12.50, 25.00)
    assert rel_sl == 1_250_000
    assert rel_tp == 2_500_000
    assert calc_relative_sl_tp(0.30, None) == (30_000, None)

    from_ms = 1_700_000_000_000
    to_ms = from_ms + 16 * 86_400_000  # 16 days -> 7 + 7 + 2
    chunks = chunk_trendbar_range(from_ms, to_ms)
    assert len(chunks) == 3
    assert all((e - s) <= MAX_TRENDBAR_WINDOW_MS for s, e in chunks)
    assert chunks[0][0] == from_ms and chunks[-1][1] == to_ms
