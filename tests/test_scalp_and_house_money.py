"""Tests for GoldScalpStrategy, HouseMoneyManager, and real Spot XAUUSD backtest integration."""
from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from api.auth_tma import create_session_jwt
from api.server import create_app
from backtest.real_spot_backtest import run_real_spot_backtest
from config.settings import Settings
from core.house_money import HouseMoneyManager
from core.models import Bar
from core.quant_brain.feature_engine import QuantFeatureBar
from core.quant_brain.scalp_strategy import GoldScalpStrategy
from storage import repositories as repo


def _scalp_feat(**overrides) -> QuantFeatureBar:
    base = dict(
        idx=250,
        ts_ms=1_797_000_000_000,
        open=3700.0,
        high=3703.0,
        low=3699.0,
        close=3702.0,
        volume=100.0,
        utc_hour=14,
        day_of_week=2,
        session="NEWYORK",
        is_killzone=True,
        ema20=3701.0,
        ema50=3698.0,
        ema200=3690.0,
        ema_trend=1,
        rsi14=54.0,
        atr14=2.5,
        atr_pct=0.07,
        adx14=24.0,
        chop14=45.0,
        ker10=0.4,
        bb_pos=0.20,
        donchian_break=0,
        sweep_dir=0,
        bos_dir=0,
        fvg_dir=0,
        regime="TRENDING",
        htf_1h_trend=1,
        htf_4h_trend=1,
        macro_bias=10.0,
        pdh=3720.0,
        pdl=3680.0,
        near_pdh_pdl=0,
        range_pos=0.25,
        range_zone="DISCOUNT",
        is_mid_range=False,
        htf_15m_trend=1,
        htf_15m_warm=True,
        mtf_consensus_score=80.0,
        dist_ema20_atr=0.40,
    )
    base.update(overrides)
    return QuantFeatureBar(**base)


def test_core_scalp_and_house_money_purity() -> None:
    forbidden = {"ctrader_open_api", "fastapi", "aiogram", "pandas", "talib"}
    for path in ("core/house_money.py", "core/quant_brain/scalp_strategy.py"):
        tree = ast.parse(Path(path).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden


def test_house_money_principal_lock_scaling_and_drawdown_brake() -> None:
    hm = HouseMoneyManager(base_lot=0.01, step_profit_usd=40.0, max_lot=0.05, vault_pct=0.50, brake_drawdown_pct=0.25)
    hm.ensure_baseline(100.0)
    assert hm.principal_floor_usd == 100.0

    # Before free cushion >= $40, lot stays strictly 0.01
    d0 = hm.record_closed_trade(30.0)  # locked=+15 (floor=115), free_cushion=+15
    assert hm.principal_floor_usd == 115.0
    assert hm.free_cushion_usd == 15.0
    assert d0.lots == 0.01

    # Reach +$100 profit total (+70 more -> locked=+50, free=+50 >= $40!)
    d1 = hm.record_closed_trade(70.0)
    assert hm.principal_floor_usd == 150.0
    assert hm.free_cushion_usd == 50.0
    # Use small sl_dist=2.0 -> 25% of $50 cushion = $12.50 > $2 risk/step -> scales to 0.02 lot!
    dec_scale = hm.evaluate_lot(200.0, sl_dist=2.0, usd_per_point_per_lot=100.0)
    assert dec_scale.lots == 0.02
    assert dec_scale.mode == "HOUSE_MONEY_SCALING"

    # Consecutive losses or >25% drop in free cushion activates brake -> reverts immediately to 0.01 lot!
    hm.record_closed_trade(-10.0)
    hm.record_closed_trade(-10.0)
    dec_brake = hm.evaluate_lot(180.0, sl_dist=2.0, usd_per_point_per_lot=100.0)
    assert dec_brake.brake_active is True
    assert dec_brake.lots == 0.01
    assert dec_brake.mode == "BRAKE_ACTIVE"


def test_gold_scalp_strategy_early_rf_targets_and_blocks() -> None:
    strat = GoldScalpStrategy()
    prev = _scalp_feat(low=3699.5, close=3700.2)
    cur = _scalp_feat()
    sc = strat.evaluate(cur, prev, timeframe="5m", symbol="XAUUSD")
    assert sc.direction == 1
    assert sc.setup_name == "SCALP_EMA20_PULLBACK"
    # Early RF check: tp1 < tp2 < tp3 and be_lock_price strictly in profit above entry!
    assert sc.entry_price < sc.be_lock_price < sc.tp1_price < sc.tp2_price < sc.tp3_price

    # Illiquid midnight hour blocked cleanly (V3 Peak Killzones)
    sc_off = strat.evaluate(_scalp_feat(utc_hour=22), prev, timeframe="5m", symbol="XAUUSD")
    assert sc_off.direction == 0
    assert sc_off.filter_reason is not None and "OUTSIDE_KILLZONE" in sc_off.filter_reason

    # Low ATR compression blocked on XAUUSD, and H4 mismatch / BB in TRENDING blocked
    sc_low_atr = strat.evaluate(_scalp_feat(atr14=1.1), prev, timeframe="5m", symbol="XAUUSD")
    assert sc_low_atr.direction == 0
    assert sc_low_atr.filter_reason is not None and "LOW_ATR" in sc_low_atr.filter_reason

    # V4 blocks conflicting HTF when weighted MTF consensus drops below 35.0
    sc_h4_mis = strat.evaluate(_scalp_feat(htf_4h_trend=-1, mtf_consensus_score=10.0), prev, timeframe="5m", symbol="XAUUSD")
    assert sc_h4_mis.direction == 0

    sc_bb_trend = strat.evaluate(
        _scalp_feat(regime="TRENDING", bb_pos=-0.88, rsi14=30.0, close=3702.0, open=3700.0, htf_1h_trend=0, htf_4h_trend=0, mtf_consensus_score=0.0),
        prev,
        timeframe="5m",
        symbol="XAUUSD",
    )
    assert sc_bb_trend.direction == 0
    # V3 disables SCALP_BB_MR by default; verify opt-in behavior explicitly
    strat_mr = GoldScalpStrategy(enable_bb_mr=True, allowed_regimes=("TRENDING", "VOLATILE", "RANGING"), min_mtf_consensus=0.0)
    sc_bb_range = strat_mr.evaluate(
        _scalp_feat(regime="RANGING", bb_pos=-0.88, rsi14=30.0, close=3702.0, open=3700.0, htf_1h_trend=0, htf_4h_trend=0, htf_15m_trend=1, mtf_consensus_score=0.0),
        prev,
        timeframe="5m",
        symbol="XAUUSD",
    )
    assert sc_bb_range.direction == 1
    assert sc_bb_range.setup_name == "SCALP_BB_MR"


def test_scalp_endpoint_house_money_api_and_e2e_execution(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr("api.server.check_rollover_blackout", lambda _dt: SimpleNamespace(allowed=True, reason="OK"))
    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        LICENSE_ENFORCE=False,
        DB_PATH=str(tmp_path / "demo_scalp.db"),
        TELEGRAM_ADMIN_ID="805602761",
        TELEGRAM_BOT_TOKEN="",
        TELEGRAM_WEBHOOK_SECRET="z" * 32,
        BROKER_MASTER_KEY="test-master-key-32-bytes-minimum!",
        JWT_SECRET="test-jwt-secret-32-bytes-minimum!",
        SCALP_TRADE_ENABLED=True,
        TF_MIN_LIVE_EQUITY_USD={"5m": 200.0, "15m": 500.0, "30m": 750.0, "1H": 1000.0, "4H": 2000.0},
    )
    tok = create_session_jwt(805602761, cfg.JWT_SECRET, ttl_sec=600)
    hdr = {"Authorization": f"Bearer {tok}"}
    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)

    submitted_reqs: list[SimpleNamespace] = []

    class _MockAd:
        connected = True
        reconciled = True
        symbol_specs = {"XAUUSD": SimpleNamespace(lot_size=10_000, step_volume=100, min_volume=100, digits=2)}

        def get_open_positions(self):
            return []

        def get_equity(self) -> float:
            return 250.0

        async def submit_market_order_rpc(self, req):
            submitted_reqs.append(req)
            return {"ok": True}

    t0 = 1_797_100_000_000
    bars_5m = [Bar(t0 + i * 300_000, 3700.0, 3702.0, 3698.0, 3700.5, 50.0, "5m") for i in range(240)]

    with TestClient(app) as client:
        app.state.adapter = _MockAd()
        app.state.fsm.mark_reconciled()
        app.state.control_state["shadow"] = False
        app.state.market_data.load_bars_batch("XAUUSD", "5m", bars_5m)
        from storage import repositories as _repo
        _repo.set_state(app.state.db, "iterative_training_report_2020", {})

        r_hm = client.get("/api/v2/house-money", headers=hdr)
        assert r_hm.status_code == 200
        assert r_hm.json()["principal_floor_usd"] == 250.0
        assert r_hm.json()["lots"] == 0.01

        # Safe default: scalp_trade starts False -> toggles True -> False -> True
        r_tog = client.post("/api/control/scalp-trade", headers=hdr)
        assert r_tog.status_code == 200
        assert r_tog.json()["scalp_trade"] is True
        r_tog2 = client.post("/api/control/scalp-trade", headers=hdr)
        assert r_tog2.json()["scalp_trade"] is False
        r_tog3 = client.post("/api/control/scalp-trade", headers=hdr)
        assert r_tog3.json()["scalp_trade"] is True

        # Trigger scalp evaluation directly via patched GoldScalpStrategy
        orig_eval = GoldScalpStrategy.evaluate
        monkeypatch.setattr(
            "core.quant_brain.scalp_strategy.GoldScalpStrategy.evaluate",
            lambda self, c, p, **kw: orig_eval(
                self, _scalp_feat(), _scalp_feat(low=3699.5, close=3700.2), **kw
            ),
        )
        client.portal.call(app.state.evaluate_scalp_strategy, "XAUUSD", "5m", bars_5m[-1].ts_ms + 300_000)
        assert len(submitted_reqs) == 1
        assert submitted_reqs[0].strategy_id == "PIP_SCALP"
        assert submitted_reqs[0].client_order_id.startswith("SC")

        # Backtest runner works gracefully on synthetic 5m/15m CSVs
        p15 = tmp_path / "x15.csv"
        p5 = tmp_path / "x5.csv"
        p15.write_text(
            "timestamp,open,high,low,close,volume\n"
            + "\n".join(f"{t0 + i * 900_000},3700,3703,3698,3701,10" for i in range(260)),
            encoding="utf-8",
        )
        p5.write_text(
            "timestamp,open,high,low,close,volume\n"
            + "\n".join(f"{t0 + i * 300_000},3700,3703,3698,3701,10" for i in range(300)),
            encoding="utf-8",
        )
        bt = run_real_spot_backtest(p15, p5, start_equity=200.0, db=app.state.db)
        assert bt["status"] == "COMPLETED"
        r_bt = client.get("/api/v2/backtest/real-report", headers=hdr)
        assert r_bt.status_code == 200
        assert r_bt.json()["report"]["status"] == "COMPLETED"


def test_opening_blackout_margin_status_and_manual_tp_attach(tmp_path: Path) -> None:
    from datetime import datetime, timezone
    from brokers.base import BrokerPosition
    from brokers.ctrader_adapter import CTraderAdapter, SymbolSpec
    from core.execution_fsm import ExecutionFSM
    from core.microstructure import check_opening_range_blackout
    from storage.db import Database

    # London 08:02 BST/GMT (summer: 07:02 UTC; winter: 08:02 UTC) -> check 2026-12-17 08:02 UTC (= 08:02 Europe/London)
    assert check_opening_range_blackout(datetime(2026, 12, 17, 8, 2, tzinfo=timezone.utc)).allowed is False
    # NY 09:35 ET (winter 14:35 UTC) -> blocked
    assert check_opening_range_blackout(datetime(2026, 12, 17, 14, 35, tzinfo=timezone.utc)).allowed is False
    # Normal active hour -> allowed
    assert check_opening_range_blackout(datetime(2026, 12, 17, 15, 15, tzinfo=timezone.utc)).allowed is True

    db = Database(str(tmp_path / "margin_demo.db"))
    db.init_schema()
    ad = CTraderAdapter(Settings(PIP_ENV="DEMO", DB_PATH=str(tmp_path / "margin_demo.db")), db, ExecutionFSM())
    ad.leverage_in_cents = 10_000  # 1:100
    ad.balance = 70.0
    ad.symbol_specs["XAUUSD"] = SymbolSpec(symbol_id=41, name="XAUUSD", digits=2, lot_size=10_000, min_volume=100, step_volume=100, max_volume=10_000_000)
    ad._last_prices["XAUUSD"] = 3700.0
    # 0.01 lot Gold @ $3700 with 1:100 = $37 margin!
    est = ad.estimate_order_margin("XAUUSD", 100, 3700.0)
    assert est == 37.0
    ad._open_positions[1] = BrokerPosition(1, "C1", "XAUUSD", 1, 100, 3700.0, 3692.0, 3724.0)
    ms = ad.get_margin_status()
    assert ms["used_margin"] == 37.0
    assert ms["free_margin"] == 33.0
    db.close()

    # Manual TP1-3 attach endpoint test
    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "demo_manual_tp.db"),
        TELEGRAM_ADMIN_ID="805602761",
        TELEGRAM_BOT_TOKEN="",
        TELEGRAM_WEBHOOK_SECRET="m" * 32,
    )
    tok = create_session_jwt(805602761, "m" * 32, ttl_sec=600)
    hdr = {"Authorization": f"Bearer {tok}"}
    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)

    amended: list[tuple] = []

    class _ManAd:
        connected = True
        reconciled = True
        symbol_specs = {"XAUUSD": SimpleNamespace(digits=2, lot_size=10_000)}

        def get_open_positions(self):
            return [BrokerPosition(77, "MAN-1", "XAUUSD", 1, 100, 3700.0, 3695.0, None)]

        def get_pending_orders(self):
            return []

        def get_equity(self) -> float:
            return 200.0

        async def amend_sl_tp_rpc(self, pid, sl, tp):
            amended.append((pid, sl, tp))
            return {"ok": True}

    with TestClient(app) as client:
        app.state.adapter = _ManAd()
        r = client.post("/api/v2/positions/77/attach-tp-plan", headers=hdr)
        assert r.status_code == 200
        j = r.json()
        assert j["tp1_price"] == 3706.0
        assert j["tp2_price"] == 3710.0
        assert j["tp3_price"] == 3715.0
        assert amended[-1] == (77, 3695.0, 3715.0)

