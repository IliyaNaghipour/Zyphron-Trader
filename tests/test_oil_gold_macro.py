"""Tests for Oil-Gold intermarket macro metrics & backward-compatible macro_scorer."""
from __future__ import annotations

from core.models import Bar
from fundamental.macro_proxies import align_oil_bars_pit, compute_oil_gold_metrics
from fundamental.macro_scorer import compute_macro_bias


def test_oil_gold_metrics_inflation_tailwind_and_crunch() -> None:
    gold_up = [2000.0 + i * 5.0 for i in range(30)]
    oil_up = [70.0 + i * 0.4 for i in range(30)]
    m_up = compute_oil_gold_metrics(gold_up, oil_up)
    assert m_up.available is True
    assert m_up.oil_chg_5d_pct > 0
    assert m_up.gold_oil_ratio > 0
    assert m_up.oil_macro_bias > 0

    oil_dn = [85.0 - i * 0.8 for i in range(30)]
    m_dn = compute_oil_gold_metrics(gold_up, oil_dn)
    assert m_dn.available is True
    assert m_dn.oil_chg_5d_pct < -3.0
    assert m_dn.regime == "RISK_OFF_CRUNCH"


def test_align_oil_bars_pit_no_lookahead() -> None:
    oil_bars = [
        Bar(1000, 70.0, 71.0, 69.5, 70.5, 10.0, "1H"),
        Bar(3000, 71.0, 75.0, 70.0, 74.0, 10.0, "1H"),
    ]
    aligned = align_oil_bars_pit([500, 1000, 2000, 3000, 4000], oil_bars)
    assert aligned == [0.0, 70.5, 70.5, 74.0, 74.0]


def test_macro_scorer_backward_compatible_and_oil_blended() -> None:
    base = compute_macro_bias(dfii10_chg_5d=-0.20, dxy_intraday_pct=-0.5, dgs2_chg_5d=-0.10)
    with_oil_zero = compute_macro_bias(
        dfii10_chg_5d=-0.20, dxy_intraday_pct=-0.5, dgs2_chg_5d=-0.10,
        oil_chg_5d_pct=0.0, oil_intraday_pct=0.0, gold_oil_ratio_z=0.0,
    )
    assert base.score == with_oil_zero.score

    with_oil_bull = compute_macro_bias(
        dfii10_chg_5d=0.0, dxy_intraday_pct=0.0, dgs2_chg_5d=0.0,
        oil_chg_5d_pct=6.0, oil_intraday_pct=2.5, gold_oil_ratio_z=-2.0,
    )
    assert with_oil_bull.score > 10.0
