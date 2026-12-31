"""Comprehensive tests covering all 10 Roadmap Stages."""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from api.auth_tma import create_session_jwt
from api.market_data import MarketDataService
from api.news_scheduler import NewsMacroScheduler
from api.server import calc_unrealized_pnl, create_app
from backtest.unified_calibrator import calibrate_unified_strategy
from brokers.base import BrokerPosition
from config.settings import Settings
from core.models import Bar
from core.position_manager import PositionAutoManager
from core.quant_brain.online_learner import OnlineAdaptiveLearner
from fundamental.fred_alfred import FredAlfredClient
from scripts.live_readiness_check import evaluate_readiness
from storage import repositories as repo
from storage.db import Database


def _make_bars(n: int = 600, base_px: float = 2650.0) -> list[Bar]:
    t0 = int(datetime(2026, 9, 1, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
    out: list[Bar] = []
    px = base_px
    for i in range(n):
        step = 1.6 if (i % 14) < 8 else -1.9
        o = px
        c = px + step
        h = max(o, c) + 1.1
        lo = min(o, c) - 1.1
        out.append(Bar(t0 + i * 900_000, o, h, lo, c, 100.0, "15m"))
        px = c
    return out


def test_stage1_calendar_cache_and_fred_observations(tmp_path) -> None:
    db = Database(tmp_path / "s1.db")
    db.init_schema()
    now_s = int(time.time())
    repo.set_state(db, "last_calendar_fetch_utc", now_s)
    with db.write() as c:
        c.execute(
            "INSERT INTO economic_events(event_uid,source,name,country,currency,impact,tier,release_at_utc,available_at_utc) VALUES (?,?,?,?,?,?,?,?,?)",
            ("u1", "ff", "NFP", "USD", "USD", "HIGH", 1, now_s + 3600, now_s),
        )
    sched = NewsMacroScheduler(Settings(PIP_ENV="BACKTEST", DB_PATH=str(tmp_path / "s1.db")), db, SimpleNamespace(macro_snapshot=None))
    sched._last_gdelt_ts = time.monotonic()
    sched._fed_rss = SimpleNamespace(poll=lambda: SimpleNamespace(not_modified=True, titles=[]))
    snap = asyncio.run(sched.run_once())
    assert snap["calendar_last_ok_utc"] == now_s
    assert snap["calendar_upcoming_count"] == 1

    # FRED holiday "." value resilience
    fake_http = SimpleNamespace(
        get=lambda url, params=None: SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                "observations": [
                    {"date": "2026-12-10", "value": "."},
                    {"date": "2026-12-09", "value": "4.25"},
                    {"date": "2026-12-08", "value": "4.10"},
                ]
            },
        )
    )
    fc = FredAlfredClient("dummy", client=fake_http)
    obs = fc.fetch_observations("DGS2")
    assert [o.value for o in obs] == [4.10, 4.25]


def test_stage2_unified_calibrator(tmp_path) -> None:
    db = Database(tmp_path / "cal.db")
    db.init_schema()
    bars = _make_bars(800)
    rep = calibrate_unified_strategy(bars, db=db)
    assert rep["status"] == "COMPLETED"
    assert rep["best_profile"] in ("BALANCED", "SMC_HEAVY", "TREND_HEAVY")
    assert repo.get_state(db, "unified_calibrated_params") is not None


def test_stage3_jpy_pnl_and_stage4_pos_manager_v2() -> None:
    # JPY PnL divides by current_price
    jpy_pnl = calc_unrealized_pnl("USDJPY", 150.00, 151.00, 1, 0.01)
    assert abs(jpy_pnl - round((1.0 * 1000.0) / 151.0, 2)) < 1e-6

    pm = PositionAutoManager()
    # 0.01 lot (volume == min_volume): Partial TP1 MUST NOT trigger
    act1 = pm.evaluate_position_v2(
        1, 2650.0, 2640.0, 2675.0, 1, 2666.0, volume_cents=100, min_volume=100, atr=3.0, be_buffer=0.2, auto_be=True, trailing=True
    )
    assert act1.close_half is False
    assert act1.new_sl is not None and act1.new_sl >= 2650.2

    # 0.03 lot (40% partial = 0.012 >= min_volume 0.01): Partial TP1 triggers once at >= 1.5R
    act2 = pm.evaluate_position_v2(
        2, 2650.0, 2640.0, 2675.0, 1, 2666.0, volume_cents=300, min_volume=100, atr=3.0, be_buffer=0.2, auto_be=True, trailing=True
    )
    assert act2.close_half is True
    act2_again = pm.evaluate_position_v2(
        2, 2650.0, 2640.0, 2675.0, 1, 2667.0, volume_cents=180, min_volume=100, atr=3.0, be_buffer=0.2, auto_be=True, trailing=True
    )
    assert act2_again.close_half is False


def test_stage5_structure_and_stage8_online_learner() -> None:
    mds = MarketDataService(csv_path="nonexistent.csv")
    bars = _make_bars(240, base_px=150.0)
    mds.load_bars_15m(bars, symbol="USDJPY")
    payload = mds.get_candles_payload(tf="15m", limit=100, symbol="USDJPY")
    assert "structure" in payload
    assert payload["structure"]["pdh"] is not None
    assert payload["structure"]["pdl"] is not None

    ol = OnlineAdaptiveLearner()
    for _ in range(6):
        ol.record_module_outcomes(["SMC_STRUCTURE", "TREND_MOMENTUM"], 1.5)
    state = ol.export_state()
    ol2 = OnlineAdaptiveLearner()
    ol2.load_state(state)
    mults = ol2.get_module_multipliers()
    assert mults["SMC_STRUCTURE"] > 1.0


def test_stage6_9_10_endpoints_and_readiness(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("api.routes_v2.check_rollover_blackout", lambda _dt: SimpleNamespace(allowed=True, reason="OK"))
    db_path = tmp_path / "demo_rd.db"
    cfg = Settings(
        PIP_ENV="DEMO",
        DB_PATH=str(db_path),
        TELEGRAM_BOT_TOKEN="",
        TELEGRAM_ADMIN_ID="999",
        TELEGRAM_WEBHOOK_SECRET="test-secret-32-bytes-long-enough!",
        FRED_API_KEY="dummy_fred_key",
    )
    app = create_app(settings=cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)

    class _MockAdapter:
        connected = True
        reconciled = True
        symbol_specs = {"XAUUSD": SimpleNamespace(symbol_id=41, digits=2, lot_size=10_000, min_volume=100, step_volume=100, max_volume=10_000_000, sl_distance=0)}

        def get_open_positions(self):
            return []

        def get_pending_orders(self):
            return [{"order_id": 77, "symbol": "XAUUSD", "direction": 1, "order_type": "LIMIT", "target_price": 2600.0}]

        def get_equity(self):
            return 100.0

        async def submit_pending_order_rpc(self, *args, **kwargs):
            return {"ok": True, "client_order_id": "PO1-P1"}

        async def cancel_pending_order_rpc(self, oid: int):
            return {"ok": True, "cancelled_order_id": oid}

    with TestClient(app) as client:
        tok = create_session_jwt(999, cfg.TELEGRAM_WEBHOOK_SECRET, ttl_sec=3600)
        hdrs = {"Authorization": f"Bearer {tok}"}
        app.state.adapter = _MockAdapter()
        app.state.fsm.mark_reconciled()

        rp = client.post(
            "/api/v2/orders/pending",
            headers=hdrs,
            json={"symbol": "XAUUSD", "direction": "BUY", "order_type": "LIMIT", "lots": 0.01, "target_price": 2600.0, "sl_price": 2590.0},
        )
        assert rp.status_code == 200
        assert rp.json()["status"] == "PENDING_SUBMITTED"

        rd = client.delete("/api/v2/orders/pending/77", headers=hdrs)
        assert rd.status_code == 200
        assert rd.json()["cancelled_order_id"] == 77

        rh = client.get("/api/v2/system/health-deep", headers=hdrs)
        assert rh.status_code == 200
        assert rh.json()["fred_active"] is True

        rr = client.get("/api/v2/readiness", headers=hdrs)
        assert rr.status_code == 200
        assert len(rr.json()["gates"]) == 8
        assert any(g["id"] == "shadow_soak_gate" for g in rr.json()["gates"])

        rep_cli = evaluate_readiness(cfg, app.state.db)
        assert len(rep_cli["gates"]) == 8

        from storage import repositories as repo
        inserted = repo.insert_execution(
            app.state.db,
            {
                "broker_deal_id": 999001,
                "position_group_id": "MC_MISSING_PARENT",
                "broker_position_id": 12345,
                "client_order_id": "MC_999",
                "leg_tag": "L1",
                "trade_side": "BUY",
                "exec_type": "ENTRY",
                "exec_price": 2650.0,
                "volume_cents": 100,
                "is_closing": 0,
                "gross_profit": 0.0,
                "commission": -0.07,
                "swap": 0.0,
                "pnl_conv_fee": 0.0,
                "net_profit": -0.07,
                "exec_ts_ms": 1700000000000,
                "is_orphan": 0,
            },
        )
        assert inserted is True
        with app.state.db.read() as c:
            row = c.execute("SELECT position_group_id FROM executions WHERE broker_deal_id = 999001").fetchone()
            assert row is not None
            assert row["position_group_id"] is None
