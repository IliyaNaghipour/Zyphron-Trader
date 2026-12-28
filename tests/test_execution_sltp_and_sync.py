"""Unit & integration tests for bidirectional execution, SL/TP integrity, balance sync & proposal lifecycle."""
from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

from fastapi.testclient import TestClient

from api.auth_tma import create_session_jwt
from api.server import create_app
from brokers.base import BrokerPosition, OrderRequest
from brokers.ctrader_adapter import CTraderAdapter, SymbolSpec
from config.settings import Settings
from core.execution_fsm import ExecutionFSM
from core.execution_service import (
    check_proposal_price_drift,
    resolve_entry_reference_price,
    resolve_exit_reference_price,
    validate_and_normalize_sltp,
)
from storage import quant_repo
from storage.db import Database


class _FakeReactor:
    def __init__(self) -> None:
        self.sent: list[tuple[object, str | None]] = []

    def callFromThread(self, fn, *args, **kwargs):
        return fn(*args, **kwargs)


class _FakeClient:
    def __init__(self, on_send=None) -> None:
        self.sent: list[tuple[object, str | None]] = []
        self._on_send = on_send

    def send(self, msg, clientMsgId=None):
        self.sent.append((msg, clientMsgId))
        if self._on_send is not None:
            self._on_send(msg, clientMsgId)
        return SimpleNamespace(addErrback=lambda _cb: None)


def _make_adapter(tmp_path, on_positions_changed=None):
    db = Database(str(tmp_path / "exec_demo.db"))
    db.init_schema()
    fsm = ExecutionFSM()
    fsm.mark_reconciled()
    cfg = Settings(
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "exec_demo.db"),
        CTRADER_CLIENT_ID="cid",
        CTRADER_CLIENT_SECRET="sec",
        CTRADER_ACCOUNT_ID="12345",
        TELEGRAM_BOT_TOKEN="",
        TELEGRAM_ADMIN_ID="1001",
    )
    ad = CTraderAdapter(
        settings=cfg,
        db=db,
        fsm=fsm,
        on_positions_changed=on_positions_changed,
    )
    ad.symbol_specs["XAUUSD"] = SymbolSpec(symbol_id=1, name="XAUUSD", digits=2, pip_position=1, lot_size=10_000, min_volume=100, step_volume=100, sl_distance=10, tick_size=0.01)
    ad.symbol_id_to_name[1] = "XAUUSD"
    ad._last_bids["XAUUSD"] = 3000.00
    ad._last_asks["XAUUSD"] = 3000.40
    ad._last_prices["XAUUSD"] = 3000.20
    ad.balance = 1000.0
    ad.equity = 1000.0
    return ad, db


def test_execution_service_buy_sell_references_and_validation() -> None:
    assert resolve_entry_reference_price(1, 3000.0, 3000.5, 3000.25) == 3000.5
    assert resolve_entry_reference_price(-1, 3000.0, 3000.5, 3000.25) == 3000.0
    assert resolve_exit_reference_price(1, 3000.0, 3000.5, 3000.25) == 3000.0
    assert resolve_exit_reference_price(-1, 3000.0, 3000.5, 3000.25) == 3000.5

    # BUY rejects SL above entry and TP below entry
    ok, err, _, _ = validate_and_normalize_sltp(1, 3000.5, 3002.0, 3010.0)
    assert not ok and err == "BUY_SL_MUST_BE_BELOW_ENTRY"
    ok, err, _, _ = validate_and_normalize_sltp(1, 3000.5, 2995.0, 2999.0)
    assert not ok and err == "BUY_TP_MUST_BE_ABOVE_ENTRY"

    # SELL rejects SL below entry and TP above entry
    ok, err, _, _ = validate_and_normalize_sltp(-1, 3000.0, 2998.0, 2990.0)
    assert not ok and err == "SELL_SL_MUST_BE_ABOVE_ENTRY"
    ok, err, _, _ = validate_and_normalize_sltp(-1, 3000.0, 3005.0, 3002.0)
    assert not ok and err == "SELL_TP_MUST_BE_BELOW_ENTRY"

    # Min SL distance pushes SL outward on proper side
    ok, _, sl, tp = validate_and_normalize_sltp(1, 3000.5, 3000.4, 3010.0, min_sl_dist=1.0, digits=2)
    assert ok and sl == 2999.5 and tp == 3010.0

    # Proposal price drift
    ok, dr, reason = check_proposal_price_drift(1, 3000.0, 3001.0, 2995.0, max_drift_r=0.45)
    assert ok and dr == 0.2 and reason == "OK"
    ok, _, reason = check_proposal_price_drift(1, 3000.0, 2994.0, 2995.0, max_drift_r=0.45)
    assert not ok and reason == "PROPOSAL_SL_ALREADY_BREACHED"
    ok, _, reason = check_proposal_price_drift(-1, 3000.0, 2996.0, 3005.0, max_drift_r=0.45)
    assert not ok and reason.startswith("PRICE_DRIFT_TOO_HIGH")


def test_ctrader_amend_preserves_untouched_sl_tp_and_no_optimistic_mutation(tmp_path) -> None:
    ad, db = _make_adapter(tmp_path)
    pos = BrokerPosition(
        broker_position_id=77,
        client_order_id="cid-77",
        symbol="XAUUSD",
        direction=1,
        volume_cents=100,
        entry_price=3000.0,
        stop_loss=2990.0,
        take_profit=3020.0,
        open_ts_ms=1700000000000,
    )
    ad._open_positions[77] = pos

    client = _FakeClient()
    ad._client = client
    ad._reactor = _FakeReactor()

    # Non-RPC amend_sl_tp MUST preserve TP=3020.0 and MUST NOT mutate local SL before broker ACK
    ad.amend_sl_tp(77, sl=2995.0, tp=None)
    assert len(client.sent) == 1
    msg, _ = client.sent[0]
    assert msg.stopLoss == 2995.0
    assert msg.takeProfit == 3020.0  # preserved!
    assert ad._open_positions[77].stop_loss == 2990.0  # not optimistically mutated!

    # RPC amend_sl_tp_rpc with sl=None preserves SL=2990.0 when updating TP
    async def _run():
        ad._loop = asyncio.get_running_loop()

        def _respond(_m, cid):
            if cid and cid in ad._pending_rpc:
                fut = ad._pending_rpc[cid]
                if not fut.done():
                    ad._loop.call_soon_threadsafe(fut.set_result, SimpleNamespace(__class__=object))

        ad._client = _FakeClient(on_send=_respond)
        res = await ad.amend_sl_tp_rpc(77, sl=None, tp=3030.0)
        assert res["ok"] is True
        sent_msg, _ = ad._client.sent[0]
        assert sent_msg.stopLoss == 2990.0
        assert sent_msg.takeProfit == 3030.0
        assert ad._open_positions[77].stop_loss == 2990.0
        assert ad._open_positions[77].take_profit == 3030.0

    asyncio.run(_run())
    db.close()


def test_ctrader_trader_updated_and_exit_side_equity(tmp_path) -> None:
    calls: list[int] = []
    ad, db = _make_adapter(tmp_path, on_positions_changed=lambda: calls.append(1))
    ad._open_positions[1] = BrokerPosition(1, "c1", "XAUUSD", 1, 100, 3000.0, 2990.0, 3020.0, 1700000000000)
    ad._last_bids["XAUUSD"] = 3005.0
    ad._last_asks["XAUUSD"] = 3005.4
    # BUY valued at BID (3005.0): (3005.0 - 3000.0) * 0.01 * 100 = +5.00
    assert ad.get_equity() == 1005.0
    assert ad.get_balance() == 1000.0

    # ProtoOATraderUpdatedEvent must trigger on_positions_changed
    class ProtoOATraderUpdatedEvent:
        trader = SimpleNamespace(balance=102500, moneyDigits=2, leverageInCents=10000)

    asyncio.run(ad._dispatch_message(ProtoOATraderUpdatedEvent()))
    assert ad.balance == 1025.0
    assert len(calls) == 1
    db.close()


def test_ctrader_build_order_rejects_wrong_side_sl(tmp_path) -> None:
    ad, db = _make_adapter(tmp_path)
    req = OrderRequest("G1-S1", "G1", "TEST", "XAUUSD", 1, 100, stop_loss=3005.0, take_profit=3010.0)
    raised = False
    try:
        ad.build_market_order_proto(req, current_price=3000.40)
    except ValueError:
        raised = True
    assert raised
    db.close()


def test_proposals_auto_expire_and_account_sync_endpoints(tmp_path) -> None:
    db_path = str(tmp_path / "api_sync_demo.db")
    cfg = Settings(
        PIP_ENV="DEMO",
        DB_PATH=db_path,
        JWT_SECRET="test-secret-key-32-bytes-minimum-ok!",
        TELEGRAM_ADMIN_ID="1001",
        TELEGRAM_BOT_TOKEN="",
        CTRADER_CLIENT_ID="",
        CTRADER_CLIENT_SECRET="",
        CTRADER_ACCOUNT_ID="",
    )
    app = create_app(settings=cfg, csv_path="data/nonexistent.csv", enable_live_feed=False)
    tok = create_session_jwt(1001, cfg.JWT_SECRET, ttl_sec=3600, role="admin")
    hdrs = {"Authorization": f"Bearer {tok}"}

    with TestClient(app) as client:
        now_s = int(time.time())
        # Insert 1 expired and 1 active proposal
        quant_repo.insert_trade_proposal(
            app.state.db,
            {
                "proposal_id": "EXP-1",
                "symbol": "XAUUSD",
                "timeframe": "15m",
                "strategy_id": "PIP_UNIFIED",
                "direction": 1,
                "entry_price": 3000.0,
                "sl_price": 2990.0,
                "tp1_price": 3015.0,
                "rr_ratio": 1.5,
                "confidence": 80.0,
                "status": "PENDING",
                "created_at_utc": now_s - 3600,
                "expires_at_utc": now_s - 10,
            },
        )
        quant_repo.insert_trade_proposal(
            app.state.db,
            {
                "proposal_id": "ACT-1",
                "symbol": "XAUUSD",
                "timeframe": "15m",
                "strategy_id": "PIP_UNIFIED",
                "direction": 1,
                "entry_price": 3000.0,
                "sl_price": 2990.0,
                "tp1_price": 3015.0,
                "rr_ratio": 1.5,
                "confidence": 82.0,
                "status": "PENDING",
                "created_at_utc": now_s - 60,
                "expires_at_utc": now_s + 1740,
            },
        )
        r = client.get("/api/v2/proposals?status=PENDING", headers=hdrs)
        assert r.status_code == 200
        body = r.json()
        ids = [p["proposal_id"] for p in body["proposals"]]
        assert ids == ["ACT-1"]
        act = body["proposals"][0]
        assert act["age_sec"] >= 59
        assert 1700 <= act["remaining_sec"] <= 1745

        # Expired row should now have status EXPIRED in DB
        all_rows = quant_repo.list_trade_proposals(app.state.db, status="EXPIRED")
        assert any(p["proposal_id"] == "EXP-1" for p in all_rows)

        # Verify unified balance/equity fields across /api/status and /api/v2/positions
        class _DummyAdapter:
            connected = True
            reconciled = True
            symbol_specs = {"XAUUSD": SymbolSpec(1, "XAUUSD", 2, 1, 10_000, 100, 10_000_000, 100, 0, tick_size=0.01)}

            def get_balance(self):
                return 500.0

            def get_equity(self):
                return 510.0

            def get_open_positions(self):
                return [BrokerPosition(1, "c1", "XAUUSD", 1, 100, 3000.0, 2990.0, 3020.0, now_s * 1000)]

            def get_pending_orders(self):
                return []

        app.state.adapter = _DummyAdapter()
        app.state.market_data.live_quotes["XAUUSD"] = (3010.0, 3010.4, now_s * 1000)

        st = client.get("/api/status", headers=hdrs).json()
        pos = client.get("/api/v2/positions", headers=hdrs).json()
        assert st["balance"] == pos["balance"] == 500.0
        assert st["equity"] == pos["equity"] == 510.0
        assert st["unrealized_pnl"] == pos["unrealized_pnl"] == 10.0
        assert pos["positions"][0]["open_ts_ms"] == now_s * 1000
