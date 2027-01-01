"""Exit Gate 5: Safe integration tests for PREDICTIVE_HEATMAP in PIP_UNIFIED (SHADOW vs ACTIVE)."""
from __future__ import annotations

from pathlib import Path

from core.quant_brain.feature_engine import QuantFeatureBar
from core.quant_brain.unified_strategy import UnifiedConfluenceStrategy
from predictive_engine.integration_gate import apply_predictive_gate
from storage import quant_repo
from storage.db import Database


def _sample_feat() -> QuantFeatureBar:
    return QuantFeatureBar(
        idx=250,
        ts_ms=1_797_000_000_000,
        open=2650.0,
        high=2655.0,
        low=2649.0,
        close=2654.0,
        volume=100.0,
        utc_hour=14,
        day_of_week=1,
        session="NEWYORK",
        is_killzone=True,
        ema20=2651.0,
        ema50=2648.0,
        ema200=2640.0,
        ema_trend=1,
        rsi14=58.0,
        atr14=4.0,
        atr_pct=0.15,
        adx14=24.0,
        chop14=45.0,
        ker10=0.4,
        bb_pos=0.4,
        donchian_break=1,
        sweep_dir=1,
        bos_dir=1,
        fvg_dir=1,
        regime="TRENDING",
        htf_1h_trend=1,
        htf_4h_trend=1,
        macro_bias=25.0,
        pdh=2660.0,
        pdl=2640.0,
        near_pdh_pdl=0,
    )


def _sample_heatmap(p_bull: float, p_bear: float, model_ready: bool = True, oos_brier: float = 0.21) -> dict:
    dom_dir = 1 if p_bull >= p_bear else -1
    return {
        "model_ready": model_ready,
        "news_damped": False,
        "probabilities": {"bull": p_bull, "bear": p_bear, "neutral": max(0.02, 1.0 - p_bull - p_bear)},
        "metrics": {"oos_brier": oos_brier, "oos_ece": 0.03, "inference_ms": 5.0},
        "peak_density_target": 2661.5,
        "path_a": {"direction": dom_dir, "label": "BULL" if dom_dir == 1 else "BEAR", "prob": max(p_bull, p_bear)},
    }


def test_shadow_mode_never_alters_pip_unified_and_logs_to_sqlite(tmp_path: Path) -> None:
    strat = UnifiedConfluenceStrategy()
    prev = _sample_feat()
    cur = _sample_feat()
    ev_base = strat.evaluate(cur, prev, news_blocked=False, timeframe="15m", symbol="XAUUSD")

    # Even with strong opposing forecast, SHADOW mode must NOT alter direction, score, SL, TP, or lot_multiplier
    ev_copy = strat.evaluate(cur, prev, news_blocked=False, timeframe="15m", symbol="XAUUSD")
    gate = apply_predictive_gate(
        ev_copy,
        _sample_heatmap(p_bull=0.12, p_bear=0.80),
        enable_autotrade=False,
        proposal_id="UNI-XAUUSD-1",
    )
    assert gate.evaluation.direction == ev_base.direction == 1
    assert gate.evaluation.confluence_score == ev_base.confluence_score
    assert gate.evaluation.sl_price == ev_base.sl_price
    assert gate.evaluation.tp1_price == ev_base.tp1_price
    assert gate.lot_multiplier == 1.0
    assert gate.vetoed is False
    assert any(m.module == "PREDICTIVE_HEATMAP" and "[SHADOW]" in m.detail for m in gate.evaluation.modules)

    db = Database(tmp_path / "demo_shadow.db")
    db.init_schema()
    quant_repo.insert_predictive_shadow_log(db, gate.shadow_record)
    assert quant_repo.update_latest_predictive_shadow_outcome(db, "XAUUSD", 1.5) is True
    summary = quant_repo.get_predictive_shadow_summary(db, "XAUUSD")
    assert summary["total_logged"] == 1
    assert summary["resolved_trades"] == 1
    db.close()


def test_active_mode_veto_half_size_and_confluence_boost() -> None:
    strat = UnifiedConfluenceStrategy()
    prev = _sample_feat()
    cur = _sample_feat()

    # 1. Strong opposing >= 0.72 -> full veto
    ev1 = strat.evaluate(cur, prev, news_blocked=False, timeframe="15m", symbol="XAUUSD")
    g1 = apply_predictive_gate(ev1, _sample_heatmap(p_bull=0.15, p_bear=0.75), enable_autotrade=True)
    assert g1.vetoed is True
    assert g1.evaluation.direction == 0
    assert g1.evaluation.filter_reason is not None and "HEATMAP_OPPOSING_VETO" in g1.evaluation.filter_reason

    # 2. Moderate opposing (0.68) -> half-size 0.5x
    ev2 = strat.evaluate(cur, prev, news_blocked=False, timeframe="15m", symbol="XAUUSD")
    g2 = apply_predictive_gate(ev2, _sample_heatmap(p_bull=0.20, p_bear=0.68), enable_autotrade=True)
    assert g2.vetoed is True
    assert g2.evaluation.direction == 1
    assert g2.lot_multiplier == 0.5

    # 3. Aligned (>= 0.60) + News Clear -> Confluence Boost + Dynamic TP1
    ev3 = strat.evaluate(cur, prev, news_blocked=False, timeframe="15m", symbol="XAUUSD")
    base_score = ev3.confluence_score
    g3 = apply_predictive_gate(ev3, _sample_heatmap(p_bull=0.70, p_bear=0.18), enable_autotrade=True, enable_dynamic_tp1=True)
    assert g3.boosted is True
    assert g3.evaluation.confluence_score >= base_score
    assert g3.evaluation.tp1_price == 2661.5
    assert g3.lot_multiplier == 1.0


def test_e2e_server_unified_shadow_and_veto_without_breaking_guards(tmp_path: Path, monkeypatch) -> None:
    import time
    from types import SimpleNamespace
    from fastapi.testclient import TestClient

    monkeypatch.setattr("api.server.check_rollover_blackout", lambda _dt: SimpleNamespace(allowed=True, reason="OK"))
    from api.server import create_app
    from config.settings import Settings
    from core.models import Bar
    from storage import repositories as repo

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        LICENSE_ENFORCE=False,
        DB_PATH=str(tmp_path / "demo_e2e_pred.db"),
        TELEGRAM_ADMIN_ID="805602761",
        TELEGRAM_BOT_TOKEN="",
        TELEGRAM_WEBHOOK_SECRET="sec-test-32bytes-minimum-key-123456",
        BROKER_MASTER_KEY="test-master-key-32-bytes-minimum!",
        JWT_SECRET="test-jwt-secret-32-bytes-minimum!",
        ENABLE_HEATMAP_AUTOTRADE=False,
    )
    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)

    submitted: list[tuple] = []

    class _MockAd:
        connected = True
        reconciled = True
        symbol_specs = {"XAUUSD": SimpleNamespace(lot_size=10_000, step_volume=100, min_volume=100, digits=2)}

        def get_open_positions(self):
            return []

        def get_equity(self) -> float:
            return 1000.0

        def submit_two_leg_entry(self, *args):
            submitted.append(args)
            return ["AT-L1", "AT-L2"]

    def _fake_uni(self, cur, prev, **kwargs):
        from core.quant_brain.unified_strategy import UnifiedEvaluation

        return UnifiedEvaluation(
            strategy_id="PIP_UNIFIED",
            symbol="XAUUSD",
            timeframe="15m",
            ts_ms=cur.ts_ms,
            direction=1,
            confluence_score=80.0,
            agreeing_modules=3,
            regime="TRENDING",
            session="NEWYORK",
            is_killzone=True,
            htf_1h_trend=1,
            htf_4h_trend=1,
            macro_bias=10.0,
            news_guard_ok=True,
            entry_price=2650.0,
            sl_price=2640.0,
            tp1_price=2665.0,
            tp2_price=2675.0,
            rr_ratio=2.5,
            filter_reason=None,
            reasons=["Test setup"],
            modules=[],
        )

    monkeypatch.setattr("core.quant_brain.unified_strategy.UnifiedConfluenceStrategy.evaluate", _fake_uni)

    t0 = 1_797_100_000_000
    bars = [Bar(t0 + i * 900_000, 2650.0, 2652.0, 2648.0, 2650.5, 100.0, "15m") for i in range(240)]

    with TestClient(app) as client:
        app.state.adapter = _MockAd()
        app.state.fsm.mark_reconciled()
        app.state.control_state["shadow"] = False
        app.state.control_state["auto_trade"] = True
        app.state.market_data.load_bars_15m(bars, symbol="XAUUSD")
        _lts = bars[-1].ts_ms
        _h4 = [Bar(_lts - (60 - i) * 14_400_000, 2600.0 + i * 0.5, 2602.0 + i * 0.5, 2599.0 + i * 0.5, 2601.0 + i * 0.5, 500.0, "4H") for i in range(60)]
        _d1 = [Bar(_lts - (60 - i) * 86_400_000, 2500.0 + i * 2.0, 2505.0 + i * 2.0, 2498.0 + i * 2.0, 2502.0 + i * 2.0, 2000.0, "1D") for i in range(60)]
        app.state.market_data.load_bars_batch("XAUUSD", "4H", _h4)
        app.state.market_data.load_bars_batch("XAUUSD", "1D", _d1)
        repo.set_state(app.state.db, "strategy_modes", {"PIP_UNIFIED": "LIVE"})
        repo.set_state(app.state.db, "user_approved_live_tfs", ["15m"])
        repo.set_state(app.state.db, "iterative_training_report_2020", {})

        # Force opposing prediction in SHADOW mode -> trade MUST still execute (0 interference)
        monkeypatch.setattr(
            app.state.predictive_service,
            "predict_heatmap",
            lambda **kw: _sample_heatmap(p_bull=0.10, p_bear=0.80, model_ready=True),
        )
        client.portal.call(app.state.on_bar_closed, "XAUUSD", Bar(bars[-1].ts_ms + 900_000, 2650.0, 2651.0, 2649.0, 2650.5, 50.0, "15m"))
        for _ in range(30):
            if len(submitted) == 1:
                break
            time.sleep(0.05)
        assert len(submitted) == 1
        logs = quant_repo.list_predictive_shadow_logs(app.state.db, "XAUUSD")
        assert len(logs) >= 1
        assert logs[0]["autotrade_active"] == 0
        assert logs[0]["vetoed"] == 0


def test_heatmap_4th_confirmation_rescue_unlocks_entry() -> None:
    from core.quant_brain.unified_strategy import UnifiedEvaluation, UnifiedModuleVote
    from predictive_engine.integration_gate import apply_predictive_gate

    ev = UnifiedEvaluation(
        strategy_id="PIP_UNIFIED",
        symbol="XAUUSD",
        timeframe="15m",
        ts_ms=1_797_100_000_000,
        direction=0,
        confluence_score=68.0,
        agreeing_modules=3,
        regime="TRENDING",
        session="NEWYORK",
        is_killzone=True,
        htf_1h_trend=1,
        htf_4h_trend=1,
        macro_bias=10.0,
        news_guard_ok=True,
        entry_price=2650.0,
        sl_price=2640.0,
        tp1_price=2668.0,
        tp2_price=2678.0,
        rr_ratio=2.8,
        filter_reason="LOW_CONFLUENCE_MODULES:3/4",
        reasons=["3 modules aligned"],
        modules=[
            UnifiedModuleVote("TREND_MOMENTUM", 1, 24.0, 24.0, "Bullish EMA20 Pullback"),
            UnifiedModuleVote("V5_AUTO_STRUCTURE", 1, 16.0, 16.0, "V5 TL Break ▲"),
            UnifiedModuleVote("LIQUIDITY_SWEEP", 1, 28.0, 28.0, "Bullish Stop-Hunt Sweep"),
        ],
    )
    hm = _sample_heatmap(p_bull=0.66, p_bear=0.22, model_ready=True)
    hm["verdict"] = "BULL"
    hm["structure_alignment"] = "ALIGNED"
    hm["rr_estimate"] = 1.8

    # SHADOW mode must leave ev completely untouched
    res_shadow = apply_predictive_gate(ev, hm, enable_autotrade=False)
    assert res_shadow.evaluation.direction == 0
    assert res_shadow.evaluation.agreeing_modules == 3

    # ACTIVE mode must rescue the entry as the 4th confirmation
    res_active = apply_predictive_gate(ev, hm, enable_autotrade=True)
    assert res_active.evaluation.direction == 1
    assert res_active.evaluation.agreeing_modules == 4
    assert res_active.evaluation.filter_reason is None
    assert res_active.boosted is True

