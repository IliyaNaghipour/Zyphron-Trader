"""Tests for PIP_UNIFIED high-confluence master strategy and core purity."""
from __future__ import annotations

import ast
from pathlib import Path

from core.quant_brain.feature_engine import QuantFeatureBar
from core.quant_brain.unified_strategy import UnifiedConfluenceStrategy


def _make_feat(**overrides) -> QuantFeatureBar:
    base = dict(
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
    base.update(overrides)
    return QuantFeatureBar(**base)


def test_unified_strategy_core_purity() -> None:
    src = Path("core/quant_brain/unified_strategy.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    forbidden = {"ctrader_open_api", "fastapi", "aiogram", "pandas", "talib"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden


def test_unified_strategy_triggers_on_high_confluence() -> None:
    strat = UnifiedConfluenceStrategy()
    prev = _make_feat(low=2649.5, close=2650.5)
    cur = _make_feat()
    ev = strat.evaluate(cur, prev, news_blocked=False, timeframe="15m")
    assert ev.strategy_id == "PIP_UNIFIED"
    assert ev.direction == 1
    assert ev.confluence_score >= 70.0
    assert ev.agreeing_modules >= 2
    assert ev.sl_price < ev.entry_price < ev.tp1_price < ev.tp2_price
    assert ev.filter_reason is None


def test_unified_strategy_blocks_news_and_single_module_and_macro_veto() -> None:
    strat = UnifiedConfluenceStrategy()
    prev = _make_feat()
    cur = _make_feat()

    # News blocked
    ev_news = strat.evaluate(cur, prev, news_blocked=True, news_reason="TIER1_WINDOW:CPI")
    assert ev_news.direction == 0
    assert ev_news.filter_reason == "TIER1_WINDOW:CPI"

    # Strong opposing macro veto
    cur_macro_veto = _make_feat(macro_bias=-60.0)
    ev_macro = strat.evaluate(cur_macro_veto, prev, news_blocked=False)
    assert ev_macro.direction == 0
    assert ev_macro.filter_reason is not None and "MACRO_VETO" in ev_macro.filter_reason

    # Only 1 weak module (not enough confluence)
    cur_weak = _make_feat(
        is_killzone=False,
        bos_dir=0,
        fvg_dir=0,
        sweep_dir=0,
        donchian_break=0,
        ema_trend=0,
        htf_1h_trend=0,
        htf_4h_trend=0,
    )
    ev_weak = strat.evaluate(cur_weak, prev, news_blocked=False)
    assert ev_weak.direction == 0
    assert ev_weak.filter_reason is not None


def test_unified_strategy_manual_min_confirmations_1_to_5() -> None:
    prev = _make_feat(low=2649.5, close=2650.5)
    # 2 agreeing modules (TREND_MOMENTUM + SMC_STRUCTURE) with no sweep/flag/donchian
    cur_2 = _make_feat(
        sweep_dir=0,
        wick_sweep_dir=0,
        donchian_break=0,
        flag_dir=0,
        struct_bias=0,
        magnetic_target_kind="NONE",
        near_sr_dir=0,
        range_pos=0.25,
        is_mid_range=False,
    )
    # Requiring 2 confirmations passes
    ev_pass_2 = UnifiedConfluenceStrategy(min_confirmations=2).evaluate(cur_2, prev, timeframe="15m")
    assert ev_pass_2.min_confirmations == 2
    assert ev_pass_2.agreeing_modules == 2
    assert ev_pass_2.direction == 1
    assert ev_pass_2.filter_reason is None

    # Requiring 3 confirmations blocks with LOW_CONFLUENCE_MODULES:2/3
    ev_block_3 = UnifiedConfluenceStrategy(min_confirmations=3).evaluate(cur_2, prev, timeframe="15m")
    assert ev_block_3.min_confirmations == 3
    assert ev_block_3.direction == 0
    assert ev_block_3.filter_reason == "LOW_CONFLUENCE_MODULES:2/3"

    # Requiring 5 confirmations blocks with LOW_CONFLUENCE_MODULES:2/5
    ev_block_5 = UnifiedConfluenceStrategy(min_confirmations=5).evaluate(cur_2, prev, timeframe="15m")
    assert ev_block_5.min_confirmations == 5
    assert ev_block_5.direction == 0
    assert ev_block_5.filter_reason == "LOW_CONFLUENCE_MODULES:2/5"

    # Clamping bounds (0 -> 1, 9 -> 5)
    assert UnifiedConfluenceStrategy(min_confirmations=0).min_confirmations == 1
    assert UnifiedConfluenceStrategy(min_confirmations=9).min_confirmations == 5


def test_unified_settings_endpoint_persists_and_validates(tmp_path) -> None:
    from fastapi.testclient import TestClient

    from api.auth_tma import create_session_jwt
    from api.server import create_app
    from config.settings import Settings

    db_file = tmp_path / "demo_settings.db"
    cfg = Settings(
        PIP_ENV="DEMO",
        DB_PATH=str(db_file),
        JWT_SECRET="test_secret_key_min_16_chars",
        BROKER_MASTER_KEY="test_broker_master_key_16",
        TELEGRAM_ADMIN_ID="123456",
    )
    app = create_app(cfg)
    tok = create_session_jwt(123456, cfg.JWT_SECRET, ttl_sec=3600, role="admin")
    headers = {"Authorization": f"Bearer {tok}"}

    with TestClient(app) as client:
        # /api/health alias returns 200 ok
        hr = client.get("/api/health")
        assert hr.status_code == 200
        assert hr.json()["status"] == "ok"

        # Default is 3
        st0 = client.get("/api/v2/unified/status", headers=headers)
        assert st0.status_code == 200
        assert st0.json()["min_confirmations"] == 3

        # Reject out-of-range and invalid types
        assert client.post("/api/v2/unified/settings", json={"min_confirmations": 0}, headers=headers).status_code == 400
        assert client.post("/api/v2/unified/settings", json={"min_confirmations": 6}, headers=headers).status_code == 400
        assert client.post("/api/v2/unified/settings", json={"min_confirmations": True}, headers=headers).status_code == 400

        # Persist valid value 2 and confirm GET returns it
        res = client.post("/api/v2/unified/settings", json={"min_confirmations": 2}, headers=headers)
        assert res.status_code == 200
        assert res.json() == {"ok": True, "min_confirmations": 2}

        st1 = client.get("/api/v2/unified/status", headers=headers)
        assert st1.status_code == 200
        assert st1.json()["min_confirmations"] == 2
