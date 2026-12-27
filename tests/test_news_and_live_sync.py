"""Tests for repaired News/Macro PIT availability, SL/TP clearing, and cTrader error/sync callbacks."""
from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

from fastapi.testclient import TestClient

from api.news_scheduler import NewsMacroScheduler, _repair_future_available_at, _score_fed_headlines
from api.server import create_app
from brokers.base import BrokerPosition
from brokers.ctrader_adapter import CTraderAdapter
from config.settings import Settings
from core.execution_fsm import ExecutionFSM
from storage.db import Database


def test_news_pit_repair_and_macro_scoring(tmp_path) -> None:
    db = Database(tmp_path / "news.db")
    db.init_schema()
    now_sec = int(time.time())
    rel_future = now_sec + 1200  # Tier-1 event in 20 minutes

    # Insert legacy buggy row where available_at_utc == release_at_utc > now_sec
    with db.write() as c:
        c.execute(
            """
            INSERT INTO economic_events(
                event_uid, source, name, country, currency, impact, tier,
                release_at_utc, available_at_utc
            ) VALUES (?,?,?,?,?,?,?,?,?)
            """,
            ("ev1", "forexfactory", "CPI m/m", "USD", "USD", "HIGH", 1, rel_future, rel_future),
        )

    assert _repair_future_available_at(db, now_sec) == 1

    # Mock MarketData with FX quotes for synthetic DXY
    mds = SimpleNamespace(
        live_quotes={
            "EURUSD": (1.0500, 1.0502, now_sec * 1000),
            "GBPUSD": (1.2600, 1.2602, now_sec * 1000),
            "USDJPY": (152.00, 152.02, now_sec * 1000),
        },
        bars_by_symbol_tf={},
    )
    app_state = SimpleNamespace(macro_snapshot=None)
    cfg = Settings(_env_file=None, PIP_ENV="BACKTEST", DB_PATH=str(tmp_path / "news.db"), FRED_API_KEY="")
    sched = NewsMacroScheduler(cfg, db, app_state, market_data=mds)
    # Prevent external network calls in unit test
    sched._last_cal_ts = time.monotonic()
    sched._last_gdelt_ts = time.monotonic()
    sched._latest_headlines = ["Federal Reserve announces rate cut and liquidity support"]
    sched._fed_rss = SimpleNamespace(poll=lambda: SimpleNamespace(not_modified=True, titles=[]))

    snap = asyncio.run(sched.run_once())
    assert snap["news_blocked"] is True
    assert snap["mins_to_tier1"] is not None and 18 <= snap["mins_to_tier1"] <= 20
    assert snap["dxy_proxy"] is not None and snap["dxy_proxy"] > 0
    assert snap["macro_score"] > 0  # Dovish Fed headlines -> positive Gold bias
    assert _score_fed_headlines(["FOMC signals rate hike due to elevated inflation"]) < 0


def test_patch_sltp_clear_and_unified_status(tmp_path) -> None:
    cfg = Settings(
        PIP_ENV="BACKTEST",
        DB_PATH=str(tmp_path / "api.db"),
        TELEGRAM_BOT_TOKEN="",
        TELEGRAM_ADMIN_ID="999",
        TELEGRAM_WEBHOOK_SECRET="test-secret-32-bytes-long-enough!",
    )
    app = create_app(settings=cfg, enable_live_feed=False)

    amended_calls: list[tuple] = []

    class _StubAdapter:
        connected = True
        reconciled = True
        symbol_specs = {}

        def __init__(self) -> None:
            self.pos = BrokerPosition(
                broker_position_id=42,
                client_order_id="MC1",
                symbol="XAUUSD",
                direction=1,
                volume_cents=100,
                entry_price=2650.0,
                stop_loss=2640.0,
                take_profit=2670.0,
            )

        def get_open_positions(self):
            return [self.pos]

        def get_pending_orders(self):
            return []

        def get_equity(self):
            return 1000.0

        def amend_sl_tp(self, pid, sl, tp, clear_sl=False, clear_tp=False):
            amended_calls.append((pid, sl, tp, clear_sl, clear_tp))
            self.pos.stop_loss = 0.0 if clear_sl else (sl if sl is not None else self.pos.stop_loss)
            self.pos.take_profit = None if clear_tp else (tp if tp is not None else self.pos.take_profit)

    with TestClient(app) as client:
        from api.auth_tma import create_session_jwt

        tok = create_session_jwt(999, cfg.TELEGRAM_WEBHOOK_SECRET, ttl_sec=3600)
        hdrs = {"Authorization": f"Bearer {tok}"}
        app.state.adapter = _StubAdapter()

        # Clear SL while keeping TP
        r1 = client.patch("/api/v2/positions/42/sltp", json={"clear_sl": True, "take_profit": 2675.0}, headers=hdrs)
        assert r1.status_code == 200
        assert r1.json()["stop_loss"] is None
        assert r1.json()["take_profit"] == 2675.0
        assert amended_calls[-1] == (42, None, 2675.0, True, False)

        # Clear TP while keeping SL=None
        r2 = client.patch("/api/v2/positions/42/sltp", json={"clear_tp": True}, headers=hdrs)
        assert r2.status_code == 200
        assert r2.json()["take_profit"] is None

        # Unified status endpoint
        ru = client.get("/api/v2/unified/status", headers=hdrs)
        assert ru.status_code == 200
        assert ru.json()["strategy_id"] == "PIP_UNIFIED"
        assert ru.json()["fixed_lot"] == 0.01
        assert ru.json()["max_concurrent_positions"] == 3


def test_ctrader_adapter_order_error_callback(tmp_path) -> None:
    db = Database(tmp_path / "demo_ct.db")
    db.init_schema()
    fsm = ExecutionFSM()
    errors: list[tuple[str, str]] = []
    adapter = CTraderAdapter(
        settings=Settings(PIP_ENV="DEMO", DB_PATH=str(tmp_path / "demo_ct.db")),
        db=db,
        fsm=fsm,
        on_order_error=lambda code, desc: errors.append((code, desc)),
    )

    class ProtoOAOrderErrorEvent:
        errorCode = "NOT_ENOUGH_MONEY"
        description = "Insufficient margin"
        orderId = 0

    asyncio.run(adapter._dispatch_message(ProtoOAOrderErrorEvent()))
    assert errors == [("NOT_ENOUGH_MONEY", "Insufficient margin")]
