"""Tests for Zyphron 3.5 Universal CapitalRouter & 6-Module Zero-Contradiction Orchestrator."""
from __future__ import annotations

from core.adaptive_capital import compute_adaptive_capital_profile
from core.capital_router import route_capital_for_trade
from core.orchestrator import (
    MarketCycleSnapshot,
    PredictiveMetaAnalyst,
    QuantMathEngine,
    StrategyCandidate,
    UnifiedOrchestrator,
)
from core.quant_brain.feature_engine import QuantFeatureBar
from fundamental.models import EconomicEvent


def _feat(**overrides) -> QuantFeatureBar:
    kw = dict(
        idx=10, ts_ms=1_704_103_200_000, open=2050.0, high=2056.0, low=2049.0, close=2055.0,
        volume=100.0, utc_hour=13, day_of_week=1, session="NEWYORK", is_killzone=True,
        ema20=2051.0, ema50=2045.0, ema200=2030.0, ema_trend=1, rsi14=56.0, atr14=5.0,
        atr_pct=0.0024, adx14=24.0, chop14=45.0, ker10=0.6, bb_pos=0.35, donchian_break=0,
        sweep_dir=1, bos_dir=1, fvg_dir=0, regime="TRENDING", htf_1h_trend=1, htf_4h_trend=1,
        htf_d1_trend=1, htf_1h_warm=True, htf_4h_warm=True, htf_d1_warm=True,
        range_pos=0.25, range_zone="DISCOUNT", is_mid_range=False, near_sr_dir=1, safe_sl_long=2049.0,
    )
    kw.update(overrides)
    return QuantFeatureBar(**kw)


def test_capital_router_handles_all_equity_tiers_including_gold() -> None:
    # $10 & $50 with Cent Gold CFD (XAUUSDC) at ANY leverage (even 1:10 and 1:20!) -> works cleanly!
    r_c10 = route_capital_for_trade(equity_usd=10.0, symbol="XAUUSDC", sl_dist=6.0, leverage=10.0, entry_price=2600.0)
    assert r_c10.allowed is True and r_c10.execution_mode == "FRACTIONAL_CFD" and r_c10.post_sl_margin_level_pct >= 100.0
    r_c50 = route_capital_for_trade(equity_usd=50.0, symbol="XAUUSDC", sl_dist=6.0, leverage=20.0, entry_price=2600.0)
    assert r_c50.allowed is True and r_c50.tier == "NANO" and r_c50.est_risk_pct <= 1.5

    # $100 with Micro Gold CFD (XAUUSDM, contract_size=10) at 1:100
    r_m100 = route_capital_for_trade(equity_usd=100.0, symbol="XAUUSDM", sl_dist=6.0, leverage=100.0, entry_price=2600.0)
    assert r_m100.allowed is True and r_m100.execution_mode == "FRACTIONAL_CFD" and r_m100.est_risk_pct <= 1.5

    # Standard XAUUSD at $100 and LOW leverage (1:20) -> MUST be blocked by Margin/Stop-Out Shield!
    r_lowlev = route_capital_for_trade(equity_usd=100.0, symbol="XAUUSD", sl_dist=6.0, leverage=20.0, entry_price=2600.0)
    assert r_lowlev.allowed is False and "MARGIN_OR_STOPOUT_BREACH" in r_lowlev.reason
    assert "XAUUSDC" in r_lowlev.alternatives

    # $60 with standard XAUUSD ($6 SL) at 1:500 -> Sniper Limit 55% retracement cuts risk cleanly!
    r_sniper = route_capital_for_trade(equity_usd=60.0, symbol="XAUUSD", sl_dist=6.0, leverage=500.0, entry_price=2600.0, allow_sniper_limit=True)
    assert r_sniper.allowed is True
    assert r_sniper.execution_mode == "SNIPER_LIMIT"
    assert r_sniper.effective_sl_dist < 6.0
    assert "XAUUSDC" in r_sniper.alternatives

    # $50 with standard XAUUSD ($12 SL) -> blocked safely with XAUUSDC/XAUUSDM alternatives
    r_blk = route_capital_for_trade(equity_usd=50.0, symbol="XAUUSD", sl_dist=12.0, leverage=100.0, allow_sniper_limit=False)
    assert r_blk.allowed is False
    assert r_blk.execution_mode == "BLOCKED"
    assert "XAUUSDC" in r_blk.alternatives

    # $50 with EURUSD at 1:100 -> allowed safely
    r_fx = route_capital_for_trade(equity_usd=50.0, symbol="EURUSD", sl_dist=0.0012, leverage=100.0, entry_price=1.10, base_risk_pct=1.0)
    assert r_fx.allowed is True
    assert r_fx.tier == "NANO"

    # $500 SMALL, $1500 STANDARD, $25000 INSTITUTIONAL (1:1000 does NOT inflate risk!)
    assert route_capital_for_trade(equity_usd=500.0, symbol="XAUUSD", sl_dist=6.0, leverage=200.0).tier == "SMALL"
    r_std = route_capital_for_trade(equity_usd=1500.0, symbol="XAUUSD", sl_dist=6.0, leverage=1000.0)
    assert r_std.tier == "STANDARD" and r_std.tp_mode == "SPLIT_TP2_TP3" and r_std.allowed and r_std.est_risk_pct <= 1.05
    # Dynamic concurrency enforces Portfolio Heat Cap (2.5% / 1.0% = 2; 2.5% / 0.5% = 5)
    r_inst = route_capital_for_trade(equity_usd=25000.0, symbol="XAUUSD", sl_dist=6.0, leverage=100.0, base_risk_pct=1.0)
    assert r_inst.tier == "INSTITUTIONAL" and r_inst.max_concurrent == 2 and r_inst.allowed
    r_inst_half = route_capital_for_trade(equity_usd=25000.0, symbol="XAUUSD", sl_dist=6.0, leverage=100.0, base_risk_pct=0.5)
    assert r_inst_half.tier == "INSTITUTIONAL" and r_inst_half.max_concurrent == 5 and r_inst_half.allowed

    # AdaptiveCapitalProfile exposes XAUUSDC alternative on constrained MICRO XAUUSD
    prof = compute_adaptive_capital_profile(equity=50.0, symbol="XAUUSD", sl_dist=10.0)
    assert prof.allowed is False
    assert "XAUUSDC" in prof.recommended_alternatives

    # UnifiedRiskRequest honors leverage & Stop-Out Shield
    from core.risk_service import UnifiedRiskRequest, evaluate_unified_order_risk
    import time as _t
    now_s = _t.time()
    # Low leverage 1:20 on $1000 XAUUSD (0.01 lot needs $130 = 13% OK; 0.04 lot would exceed 40% cap -> margin capped!)
    rk_ok = evaluate_unified_order_risk(
        UnifiedRiskRequest(
            symbol="XAUUSD", direction=1, entry_price=2600.0, sl_price=2595.0, tp_price=2612.0,
            equity=1000.0, requested_risk_pct=1.5, quote_ts_ms=now_s * 1000.0, now_sec=now_s,
            leverage=20.0, free_margin=1000.0, max_margin_util_pct=40.0,
        )
    )
    assert rk_ok.approved is True and rk_ok.margin_util_pct <= 40.5
    # High-leverage 1:1000 keeps identical risk cap (never inflates lot!)
    rk_1000 = evaluate_unified_order_risk(
        UnifiedRiskRequest(
            symbol="XAUUSD", direction=1, entry_price=2600.0, sl_price=2595.0, tp_price=2612.0,
            equity=1000.0, requested_risk_pct=1.0, quote_ts_ms=now_s * 1000.0, now_sec=now_s,
            leverage=1000.0, free_margin=1000.0,
        )
    )
    assert rk_1000.approved is True and rk_1000.final_risk_pct <= 1.05

    # Default QuantMathEngine disables bleeding PIP_RANGE_SWEEP
    assert QuantMathEngine().enable_range_sweep is False


def test_orchestrator_enforces_zero_contradiction_hierarchy() -> None:
    class _FixedQuant(QuantMathEngine):
        def evaluate(self, snap: MarketCycleSnapshot):
            return [
                StrategyCandidate("PIP_UNIFIED", "15m", 1, 2050.0, 2044.0, 2059.0, 2064.4, 2069.2, 75.0, "TRENDING"),
                StrategyCandidate("PIP_SWING", "1H", 1, 2050.0, 2044.0, 2060.2, 2065.6, 2071.6, 72.0, "TRENDING"),
            ]

    orch = UnifiedOrchestrator(quant=_FixedQuant())
    f = _feat()
    p = _feat(idx=9, close=2050.0)

    # 1. Clean cycle -> HTF (1H) beats LTF (15m) automatically
    ok_rep = orch.run_cycle(MarketCycleSnapshot("C1", f.ts_ms, "XAUUSD", "1H", f, p, 0.35, 1500.0, htf_bias_dir=1))
    assert ok_rep.sync_ok is True
    assert ok_rep.approved_intent is not None
    assert ok_rep.approved_intent.timeframe == "1H"
    assert len(ok_rep.approved_intent.intent_id) <= 50

    # 2. Reconciliation gate blocks entries cleanly
    unrec = orch.run_cycle(MarketCycleSnapshot("C2", f.ts_ms, "XAUUSD", "1H", f, p, 0.35, 1500.0, reconciled=False))
    assert unrec.sync_ok is False and unrec.approved_intent is None
    assert "NOT_RECONCILED" in unrec.rejected_reasons

    # 3. Kill switch blocks entries
    ks = orch.run_cycle(MarketCycleSnapshot("C3", f.ts_ms, "XAUUSD", "1H", f, p, 0.35, 1500.0, kill_switch_active=True))
    assert ks.approved_intent is None and "KILL_SWITCH_ACTIVE" in ks.rejected_reasons

    # 4. News hard veto overrides unanimous technical signals
    cur_sec = f.ts_ms // 1000
    nfp = EconomicEvent(
        event_uid="E1", source="BLS", country="US", name="US NFP", currency="USD", impact="HIGH", tier=1,
        release_at_utc=cur_sec + 600, available_at_utc=cur_sec - 3600,
    )
    nv = orch.run_cycle(MarketCycleSnapshot("C4", f.ts_ms, "XAUUSD", "1H", f, p, 0.35, 1500.0, news_events=(nfp,)))
    assert nv.approved_intent is None
    assert nv.module_statuses["news_macro"] == "VETO"

    # 5. Cross-TF Anti-Hedge blocks LONG when SHORT is open on same symbol
    ah = orch.run_cycle(MarketCycleSnapshot(
        "C5", f.ts_ms, "XAUUSD", "1H", f, p, 0.35, 1500.0,
        open_positions=({"symbol": "XAUUSD", "direction": -1},),
    ))
    assert ah.approved_intent is None
    assert any("ANTI_HEDGE_SAME_SYMBOL" in r for r in ah.rejected_reasons)

    # 6. Portfolio Heat Cap prevents over-exposure
    hc = orch.run_cycle(MarketCycleSnapshot(
        "C6", f.ts_ms, "XAUUSD", "1H", f, p, 0.35, 1500.0,
        current_portfolio_heat_pct=2.2,
    ))
    assert hc.approved_intent is None
    assert any("PORTFOLIO_HEAT_CAP" in r for r in hc.rejected_reasons)

    # 7. Active Meta veto blocks low-probability setup
    orch_meta = UnifiedOrchestrator(quant=_FixedQuant(), meta=PredictiveMetaAnalyst(enable_active_veto=True, min_p_win=0.55))
    mv = orch_meta.run_cycle(MarketCycleSnapshot(
        "C7", f.ts_ms, "XAUUSD", "1H", f, p, 0.35, 1500.0,
        heatmap={"model_ready": True, "probabilities": {"bull": 0.35, "bear": 0.65}},
    ))
    assert mv.approved_intent is None
    assert any("META_VETO_LOW_PROB" in r for r in mv.rejected_reasons)

    status = orch.get_sync_status()
    assert set(status["modules"].keys()) == {
        "quant_math", "news_macro", "predictive_meta", "decision_arbiter", "execution", "sync_supervisor"
    }
