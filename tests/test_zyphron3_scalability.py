"""Zyphron 3.0 Phase 6: 11-tier account scalability & $50->$300/month reality tests."""
from __future__ import annotations

from backtest.scalability_benchmark import (
    REFERENCE_TIERS_USD,
    analyze_50_to_300_monthly_scenario,
    evaluate_11_tiers,
)


def test_11_tiers_scalability_and_50_to_300_analysis() -> None:
    rows = evaluate_11_tiers(symbol="XAUUSD", ref_price=3600.0, typical_sl_dist=5.0)
    assert len(rows) == 11
    assert tuple(r.equity_usd for r in rows) == REFERENCE_TIERS_USD
    # $50 cannot safely take a $5 SL on 0.01 lot Gold (10% risk > $3.60 MICRO cap)
    assert rows[0].allowed_with_micro_cap is False
    assert rows[0].min_lot_risk_pct == 10.0
    # $1,000+ is OPTIMAL_STANDARD
    r1k = next(r for r in rows if r.equity_usd == 1000.0)
    assert r1k.adaptive_tier == "STANDARD"
    assert r1k.allowed_with_micro_cap is True

    sc = analyze_50_to_300_monthly_scenario()
    assert sc["monthly_return_required_pct"] == 500.0
    assert sc["risk_assessment"] == "EXTREME_RUIN_RISK"
