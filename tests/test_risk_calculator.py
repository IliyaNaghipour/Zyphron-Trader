"""Unit tests for core.risk_calculator and extended brokers.ctrader_scaling."""
from __future__ import annotations

import pytest

from brokers.ctrader_scaling import calc_protocol_volume_cents
from core.risk_calculator import (
    SymbolMeta,
    TradePreview,
    compute_fx_quote_to_acct,
    compute_trade_preview,
    get_symbol_meta,
    is_crypto_symbol,
    validate_sl_tp,
)


def test_symbol_classification_and_meta() -> None:
    assert is_crypto_symbol("BTCUSDT") is True
    assert is_crypto_symbol("ETHUSDT") is True
    assert is_crypto_symbol("SOLUSDT") is True
    assert is_crypto_symbol("PAXGUSDT") is True
    assert is_crypto_symbol("XAUUSD") is False
    assert is_crypto_symbol("EURUSD") is False
    assert is_crypto_symbol("USDJPY") is False

    xau = get_symbol_meta("XAUUSD")
    assert xau == SymbolMeta("XAUUSD", 2, 0.1, 100.0, 10_000, False)

    xag = get_symbol_meta("XAGUSD")
    assert xag == SymbolMeta("XAGUSD", 3, 0.01, 5000.0, 500_000, False)

    eur = get_symbol_meta("EURUSD")
    assert eur == SymbolMeta("EURUSD", 5, 0.0001, 100_000.0, 10_000_000, False)

    jpy = get_symbol_meta("USDJPY")
    assert jpy == SymbolMeta("USDJPY", 3, 0.01, 100_000.0, 10_000_000, False)

    btc = get_symbol_meta("BTCUSDT")
    assert btc.is_crypto is True
    assert btc.digits == 2
    assert btc.contract_size == 1.0
    assert btc.lot_size_cents == 10_000
    assert btc.pip_size in (0.01, 1.0)


def test_fx_quote_to_acct_conversions() -> None:
    assert compute_fx_quote_to_acct("EURUSD", 1.0850) == pytest.approx(1.0)
    assert compute_fx_quote_to_acct("GBPUSD", 1.2700) == pytest.approx(1.0)
    assert compute_fx_quote_to_acct("XAUUSD", 2650.0) == pytest.approx(1.0)
    assert compute_fx_quote_to_acct("BTCUSDT", 90_000.0) == pytest.approx(1.0)

    # USD-base pair: USDJPY at 150 -> 1 JPY = 1 / 150 USD
    assert compute_fx_quote_to_acct("USDJPY", 150.0) == pytest.approx(1.0 / 150.0)
    assert compute_fx_quote_to_acct("USDCAD", 1.38) == pytest.approx(1.0 / 1.38)

    # Cross pairs using live_quotes
    quotes = {
        "USDJPY": (154.90, 155.10, 1_700_000_000_000),
        "GBPUSD": (1.2690, 1.2710, 1_700_000_000_000),
    }
    assert compute_fx_quote_to_acct("GBPJPY", 196.0, live_quotes=quotes) == pytest.approx(1.0 / 155.0)
    assert compute_fx_quote_to_acct("EURJPY", 168.0, live_quotes=quotes) == pytest.approx(1.0 / 155.0)
    assert compute_fx_quote_to_acct("EURGBP", 0.855, live_quotes=quotes) == pytest.approx(1.27)

    # Cross pair fallback when live_quotes is absent
    assert compute_fx_quote_to_acct("GBPJPY", 190.0) == pytest.approx(1.0 / 150.0)
    assert compute_fx_quote_to_acct("EURGBP", 0.855) == pytest.approx(1.27)


def test_validate_sl_tp_strict_sides_and_min_dist() -> None:
    # Valid BUY
    assert validate_sl_tp(1, 2650.0, 2640.0, 2670.0) == (True, None)
    # Invalid BUY SL >= entry
    ok, err = validate_sl_tp(1, 2650.0, 2650.0, 2670.0)
    assert ok is False and err is not None
    ok, err = validate_sl_tp(1, 2650.0, 2655.0, 2670.0)
    assert ok is False and err is not None
    # Invalid BUY TP <= entry
    ok, err = validate_sl_tp(1, 2650.0, 2640.0, 2650.0)
    assert ok is False and err is not None
    ok, err = validate_sl_tp(1, 2650.0, 2640.0, 2645.0)
    assert ok is False and err is not None

    # Valid SELL
    assert validate_sl_tp(-1, 2650.0, 2660.0, 2630.0) == (True, None)
    # Invalid SELL SL <= entry
    ok, err = validate_sl_tp(-1, 2650.0, 2645.0, 2630.0)
    assert ok is False and err is not None
    # Invalid SELL TP >= entry
    ok, err = validate_sl_tp(-1, 2650.0, 2660.0, 2655.0)
    assert ok is False and err is not None

    # min_dist enforcement
    ok, err = validate_sl_tp(1, 2650.0, 2649.5, 2660.0, min_dist=1.0)
    assert ok is False and err is not None
    assert validate_sl_tp(1, 2650.0, 2649.0, 2660.0, min_dist=1.0) == (True, None)


def test_xauusd_eurusd_usdjpy_match_calc_protocol_volume_cents() -> None:
    # XAUUSD: matches test_runbook_xauusd_volume_and_split
    p_xau = compute_trade_preview(
        symbol="XAUUSD",
        direction=1,
        entry_price=2650.0,
        sl_price=2637.5,
        tp_price=2675.0,
        equity=10_000.0,
        sizing_mode="RISK_PCT",
        risk_pct=1.0,
    )
    assert isinstance(p_xau, TradePreview)
    assert p_xau.valid is True
    assert p_xau.volume_cents == calc_protocol_volume_cents(
        equity=10_000.0,
        risk_pct=0.01,
        sl_dist=12.50,
        fx_quote_to_acct=1.0,
        step_volume=100,
        min_volume=100,
        max_volume=10_000_000,
    ) == 800
    assert p_xau.recommended_lots == pytest.approx(0.08)
    assert p_xau.exact_risk_usd == pytest.approx(100.0)
    assert p_xau.sl_pips == pytest.approx(125.0)
    assert p_xau.tp_pips == pytest.approx(250.0)
    assert p_xau.rr_ratio == pytest.approx(2.0)
    assert p_xau.pip_value_per_lot == pytest.approx(10.0)

    # USDJPY: matches test_runbook_usdjpy_volume_and_split
    p_jpy = compute_trade_preview(
        symbol="USDJPY",
        direction=1,
        entry_price=150.00,
        sl_price=149.70,
        tp_price=150.60,
        equity=10_000.0,
        sizing_mode="RISK_PCT",
        risk_pct=1.0,
    )
    assert p_jpy.valid is True
    assert p_jpy.fx_quote_to_acct == pytest.approx(1.0 / 150.0)
    assert p_jpy.volume_cents == calc_protocol_volume_cents(
        equity=10_000.0,
        risk_pct=0.01,
        sl_dist=0.30,
        fx_quote_to_acct=1.0 / 150.0,
        step_volume=100_000,
        min_volume=100_000,
        max_volume=100_000_000,
    ) == 5_000_000
    assert p_jpy.recommended_lots == pytest.approx(0.50)
    assert p_jpy.exact_risk_usd == pytest.approx(100.0)
    assert p_jpy.sl_pips == pytest.approx(30.0)
    assert p_jpy.pip_value_per_lot == pytest.approx(1000.0 / 150.0, rel=1e-4)

    # EURUSD
    p_eur = compute_trade_preview(
        symbol="EURUSD",
        direction=-1,
        entry_price=1.0850,
        sl_price=1.0870,
        tp_price=1.0810,
        equity=10_000.0,
        sizing_mode="RISK_PCT",
        risk_pct=0.5,
    )
    assert p_eur.valid is True
    assert p_eur.volume_cents == calc_protocol_volume_cents(
        equity=10_000.0,
        risk_pct=0.005,
        sl_dist=0.0020,
        fx_quote_to_acct=1.0,
        step_volume=100_000,
        min_volume=100_000,
        max_volume=100_000_000,
    ) == 2_500_000
    assert p_eur.recommended_lots == pytest.approx(0.25)
    assert p_eur.exact_risk_usd == pytest.approx(50.0)
    assert p_eur.sl_pips == pytest.approx(20.0)
    assert p_eur.rr_ratio == pytest.approx(2.0)


def test_crypto_sizing_and_cents_per_unit() -> None:
    # 1.0 BTC coin = 10_000 internal cents (no 100x under-sizing!)
    vol_btc = calc_protocol_volume_cents(
        equity=10_000.0,
        risk_pct=0.01,
        sl_dist=1000.0,
        fx_quote_to_acct=1.0,
        step_volume=1,
        min_volume=100,
        max_volume=10_000_000,
        cents_per_unit=10_000.0,
    )
    assert vol_btc == 1_000  # 0.10 BTC ($100 risk / $1000 SL)

    p_btc = compute_trade_preview(
        symbol="BTCUSDT",
        direction=1,
        entry_price=90_000.0,
        sl_price=89_000.0,
        tp_price=92_000.0,
        equity=10_000.0,
        sizing_mode="RISK_PCT",
        risk_pct=1.0,
    )
    assert p_btc.valid is True
    assert p_btc.volume_cents == vol_btc == 1_000
    assert p_btc.recommended_lots == pytest.approx(0.10)
    assert p_btc.exact_risk_usd == pytest.approx(100.0)

    # ETHUSDT 1.0 coin = 10_000 internal cents
    p_eth = compute_trade_preview(
        symbol="ETHUSDT",
        direction=-1,
        entry_price=3_000.0,
        sl_price=3_100.0,
        tp_price=2_700.0,
        equity=10_000.0,
        sizing_mode="RISK_PCT",
        risk_pct=1.0,
    )
    assert p_eth.valid is True
    assert p_eth.volume_cents == 10_000
    assert p_eth.recommended_lots == pytest.approx(1.0)
    assert p_eth.exact_risk_usd == pytest.approx(100.0)
    assert p_eth.rr_ratio == pytest.approx(3.0)


def test_lots_mode_and_gbpjpy_cross() -> None:
    quotes = {"USDJPY": (150.0, 150.0, 1_700_000_000_000)}
    p = compute_trade_preview(
        symbol="GBPJPY",
        direction=1,
        entry_price=190.00,
        sl_price=189.50,
        tp_price=191.00,
        equity=10_000.0,
        sizing_mode="LOTS",
        lots=0.30,
        live_quotes=quotes,
    )
    assert p.valid is True
    assert p.volume_cents == 3_000_000
    assert p.recommended_lots == pytest.approx(0.30)
    # 0.30 * 100_000 * 0.50 * (1/150) = 100.0 USD
    assert p.exact_risk_usd == pytest.approx(100.0)
    assert p.risk_pct == pytest.approx(1.0)

    # Crypto LOTS mode: 1.0 BTC = 10_000 volume_cents
    p_crypto_lots = compute_trade_preview(
        symbol="BTCUSDT",
        direction=1,
        entry_price=90_000.0,
        sl_price=89_500.0,
        equity=25_000.0,
        sizing_mode="LOTS",
        lots=0.25,
    )
    assert p_crypto_lots.valid is True
    assert p_crypto_lots.volume_cents == 2_500
    assert p_crypto_lots.exact_risk_usd == pytest.approx(125.0)
    assert p_crypto_lots.risk_pct == pytest.approx(0.5)


def test_warnings_heat_exposure_spread_rr_and_micro_clamp() -> None:
    # High spread (>15% SL), low R:R (<1.0), heat > cap, USD exposure > cap
    p = compute_trade_preview(
        symbol="XAUUSD",
        direction=1,
        entry_price=2650.0,
        sl_price=2640.0,
        tp_price=2655.0,  # R:R = 0.5 < 1.0
        equity=10_000.0,
        sizing_mode="RISK_PCT",
        risk_pct=1.0,
        bid=2649.0,
        ask=2651.0,  # spread = 2.0 = 20% of 10.0 SL
        open_exposures=[("EURUSD", 1, 2.5)],  # short USD 2.5%, +1.0% => 3.5% heat & 3.5% USD exp
        max_portfolio_heat_pct=3.0,
        max_usd_exposure_pct=2.0,
    )
    assert p.valid is True
    assert p.spread_pts == pytest.approx(2.0)
    assert p.spread_pct_of_sl == pytest.approx(20.0)
    assert p.portfolio_heat_after_pct == pytest.approx(3.5)
    assert p.usd_exposure_after_pct == pytest.approx(3.5)
    joined = " | ".join(p.warnings)
    assert "High spread" in joined
    assert "Low R:R" in joined
    assert "Portfolio heat" in joined
    assert "Net USD exposure" in joined

    # Micro lot clamp warning when target risk is below min_volume
    p_micro = compute_trade_preview(
        symbol="XAUUSD",
        direction=1,
        entry_price=2650.0,
        sl_price=2600.0,  # $50 SL => $50 risk per 0.01 min lot
        equity=1_000.0,
        sizing_mode="RISK_PCT",
        risk_pct=0.5,  # target $5 < $50 min
    )
    assert p_micro.valid is True
    assert p_micro.volume_cents == 100
    assert p_micro.recommended_lots == pytest.approx(0.01)
    assert any("below minimum" in w for w in p_micro.warnings)


def test_invalid_preview_returns_structured_error() -> None:
    p = compute_trade_preview(
        symbol="XAUUSD",
        direction=1,
        entry_price=2650.0,
        sl_price=2660.0,  # invalid BUY SL above entry
        tp_price=2680.0,
    )
    assert p.valid is False
    assert p.error is not None and "below entry" in p.error
    assert p.volume_cents == 0
