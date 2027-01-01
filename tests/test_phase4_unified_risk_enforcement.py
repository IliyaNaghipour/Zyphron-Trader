"""Phase 4 acceptance tests: UnifiedRiskService across symbols, 11 capital tiers, FX, and zero max(0.25) cap lifting."""
from __future__ import annotations

from pathlib import Path

import pytest

from core.risk_service import UnifiedRiskRequest, evaluate_unified_order_risk

TIERS = [50, 55, 100, 250, 500, 1000, 5000, 10000, 25000, 50000, 100000]


def test_phase4_no_max_025_cap_lifting_anywhere_in_execution_paths():
    root = Path(__file__).resolve().parents[1]
    for rel in ("api/server.py", "api/routes_v2.py", "bot/handlers.py"):
        txt = (root / rel).read_text(encoding="utf-8")
        assert "max(0.25," not in txt, f"Found forbidden risk-cap lift in {rel}"
    handlers_txt = (root / "bot" / "handlers.py").read_text(encoding="utf-8")
    assert "enforce_quote_age=False" not in handlers_txt
    assert "evaluate_unified_order_risk" in handlers_txt


@pytest.mark.parametrize("equity", TIERS)
@pytest.mark.parametrize("symbol,entry,sl,spread", [
    ("XAUUSD", 2650.0, 2645.0, 0.30),
    ("EURUSD", 1.0850, 1.0830, 0.0001),
    ("GBPUSD", 1.2700, 1.2675, 0.00015),
    ("USDJPY", 150.00, 149.70, 0.015),
])
def test_phase4_final_risk_never_exceeds_applicable_cap(equity, symbol, entry, sl, spread):
    now_s = 1700000000.0
    dec = evaluate_unified_order_risk(
        UnifiedRiskRequest(
            symbol=symbol,
            direction=1,
            entry_price=entry,
            sl_price=sl,
            tp_price=None,
            equity=float(equity),
            spread_usd=spread,
            quote_ts_ms=now_s * 1000.0,
            now_sec=now_s,
            enforce_quote_age=True,
        )
    )
    if dec.approved:
        assert dec.final_risk_pct <= dec.effective_cap_pct + 1e-4
        assert dec.volume_cents >= 1


def test_phase4_rejects_missing_stale_quote_and_missing_fx():
    now_s = 1700000000.0
    # Missing quote timestamp
    r_miss = evaluate_unified_order_risk(
        UnifiedRiskRequest(symbol="XAUUSD", direction=1, entry_price=2650.0, sl_price=2645.0, tp_price=2660.0, equity=1000.0, quote_ts_ms=None, now_sec=now_s)
    )
    assert not r_miss.approved and r_miss.reason == "MISSING_QUOTE"

    # Stale quote (> 10s)
    r_stale = evaluate_unified_order_risk(
        UnifiedRiskRequest(symbol="XAUUSD", direction=1, entry_price=2650.0, sl_price=2645.0, tp_price=2660.0, equity=1000.0, quote_ts_ms=(now_s - 30.0) * 1000.0, now_sec=now_s)
    )
    assert not r_stale.approved and r_stale.reason == "STALE_QUOTE"

    # Unknown quote/account currency conversion -> never silently 1.0
    r_fx = evaluate_unified_order_risk(
        UnifiedRiskRequest(symbol="XYZABC", direction=1, entry_price=10.0, sl_price=9.5, tp_price=11.0, equity=1000.0, account_currency="USD", quote_ts_ms=now_s * 1000.0, now_sec=now_s)
    )
    assert not r_fx.approved and r_fx.reason.startswith("MISSING_FX_CONVERSION")

    # Non-USD account currency (EUR) converts accurately
    r_eur = evaluate_unified_order_risk(
        UnifiedRiskRequest(
            symbol="XAUUSD", direction=1, entry_price=2650.0, sl_price=2645.0, tp_price=2660.0,
            equity=1000.0, account_currency="EUR", spread_usd=0.25,
            quote_ts_ms=now_s * 1000.0, now_sec=now_s,
            live_quotes={"EURUSD": (1.08, 1.08, int(now_s * 1000))},
        )
    )
    assert r_eur.approved is True
    assert r_eur.fx_quote_to_acct == pytest.approx(1.0 / 1.08, rel=1e-3)
