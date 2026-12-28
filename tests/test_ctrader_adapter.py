"""Phase 6 tests: cTrader Twisted bridge, rate limiter, handshake, Hedging/Netting, OAuth & Chaos 1-4."""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from api.server import create_app
from bot.handlers import TwoStepConfirmManager, build_dispatcher
from bot.notifier import TelegramNotifier
from brokers.base import OrderRequest
from brokers.ctrader_adapter import CTraderAdapter, SymbolSpec, TokenBucketRateLimiter
from brokers.ctrader_oauth import OAuthTokenManager, OAuthTokenPair
from config.settings import Settings
from core.execution_fsm import ExecutionFSM
from storage import repositories as repo
from storage.db import Database


class _FakeReactor:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, Any, dict[str, Any]]] = []

    def callFromThread(self, fn: Any, *args: Any, **kwargs: Any) -> None:
        self.calls.append((fn, args, kwargs))
        fn(*args, **kwargs)


class _FakeClient:
    def __init__(self, adapter_ref: dict[str, CTraderAdapter], responders: dict[str, Any]) -> None:
        self.adapter_ref = adapter_ref
        self.responders = responders
        self.sent: list[tuple[str, Any, dict[str, Any]]] = []

    def send(self, msg: Any, **kwargs: Any) -> None:
        name = type(msg).__name__
        self.sent.append((name, msg, kwargs))
        cid = kwargs.get("clientMsgId")
        if name in self.responders:
            res = self.responders[name](msg)
            if cid is not None:
                res.clientMsgId = cid
            self.adapter_ref["a"]._on_twisted_message(self, res)

    def stopService(self) -> None:
        return None


def _make_settings(tmp_path: Path, mode: str = "HEDGING", app_domain: str = "") -> Settings:
    return Settings(
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "demo_ledger.db"),
        APP_DOMAIN=app_domain,
        CTRADER_CLIENT_ID="cid",
        CTRADER_CLIENT_SECRET="csec",
        CTRADER_ACCOUNT_ID="123456",
        CTRADER_ACCOUNT_MODE=mode,
        TELEGRAM_ADMIN_ID="805602761",
        TELEGRAM_BOT_TOKEN="999:testtoken",
        TELEGRAM_WEBHOOK_SECRET="sec123",
    )


def test_dual_token_bucket_rate_limiter() -> None:
    rl = TokenBucketRateLimiter(non_hist_rate=40.0, hist_rate=4.0)
    # 40 non-historical allowed at t=0, 41st rejected
    assert all(rl.try_acquire(historical=False, now=100.0) for _ in range(40))
    assert rl.try_acquire(historical=False, now=100.0) is False
    # 4 historical allowed at t=0, 5th rejected
    assert all(rl.try_acquire(historical=True, now=100.0) for _ in range(4))
    assert rl.try_acquire(historical=True, now=100.0) is False
    # After 0.25s, 1 historical token refills
    assert rl.try_acquire(historical=True, now=100.25) is True


def test_handshake_order_and_reconcile_unlocks_fsm(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = _make_settings(tmp_path)
        db = Database(cfg.DB_PATH)
        db.init_schema()
        OAuthTokenManager(db, "DEMO").save_atomic("acc1", "ref1")
        fsm = ExecutionFSM()
        notifier = TelegramNotifier()
        reactor = _FakeReactor()
        holder: dict[str, CTraderAdapter] = {}

        responders = {
            "ProtoOAApplicationAuthReq": lambda _m: SimpleNamespace(),
            "ProtoOAGetAccountListByAccessTokenReq": lambda _m: SimpleNamespace(ctidTraderAccount=[]),
            "ProtoOAAccountAuthReq": lambda _m: SimpleNamespace(),
            "ProtoOATraderReq": lambda _m: SimpleNamespace(trader=SimpleNamespace(balance=1_000_000, moneyDigits=2)),
            "ProtoOASymbolsListReq": lambda _m: SimpleNamespace(symbol=[SimpleNamespace(symbolName="XAUUSD", symbolId=41)]),
            "ProtoOASymbolByIdReq": lambda _m: SimpleNamespace(
                symbol=[SimpleNamespace(symbolId=41, digits=2, minVolume=100, maxVolume=10_000_000, stepVolume=100)]
            ),
            "ProtoOAReconcileReq": lambda _m: SimpleNamespace(position=[]),
            "ProtoOADealListReq": lambda _m: SimpleNamespace(deal=[]),
            "ProtoOAGetTrendbarsReq": lambda _m: SimpleNamespace(trendbar=[]),
            "ProtoOASubscribeSpotsReq": lambda _m: SimpleNamespace(),
            "ProtoOASubscribeLiveTrendbarReq": lambda _m: SimpleNamespace(),
        }
        fake_client = _FakeClient(holder, responders)
        bars_seen: list[Any] = []
        adapter = CTraderAdapter(
            settings=cfg,
            db=db,
            fsm=fsm,
            notifier=notifier,
            symbols=["XAUUSD"],
            on_bar_closed=lambda _s, b: bars_seen.append(b),
            client_factory=lambda **_kw: fake_client,
            reactor_ref=reactor,
        )
        holder["a"] = adapter

        assert fsm.trading_enabled is False
        await adapter.start_async(asyncio.get_running_loop())
        adapter._on_twisted_connected(fake_client)
        for _ in range(150):
            if adapter.reconciled:
                break
            await asyncio.sleep(0.02)

        sent_names = [n for n, _m, _k in fake_client.sent]
        assert adapter.reconciled is True, f"sent={sent_names} log={notifier.sent_log}"
        assert sent_names.index("ProtoOAApplicationAuthReq") < sent_names.index("ProtoOAGetAccountListByAccessTokenReq")
        assert sent_names.index("ProtoOAAccountAuthReq") < sent_names.index("ProtoOASymbolsListReq")
        assert sent_names.index("ProtoOAReconcileReq") < sent_names.index("ProtoOASubscribeSpotsReq")
        # SubscribeSpots MUST precede SubscribeLiveTrendbar
        assert sent_names.index("ProtoOASubscribeSpotsReq") < sent_names.index("ProtoOASubscribeLiveTrendbarReq")

        assert adapter.reconciled is True
        assert fsm.trading_enabled is True
        assert len(reactor.calls) >= len(sent_names)

        # Live spot ticks across minute boundary produce closed 1m bar
        await adapter._handle_spot_event(SimpleNamespace(symbolId=41, bid=265_000_000, ask=265_020_000, timestamp=60_000))
        await adapter._handle_spot_event(SimpleNamespace(symbolId=41, bid=265_100_000, ask=265_120_000, timestamp=120_000))
        assert len(bars_seen) == 1 and bars_seen[0].tf == "1m"

        await adapter.stop_async()
        db.close()

    asyncio.run(_run())


def test_hedging_vs_netting_and_slippage_amend(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg_h = _make_settings(tmp_path, mode="HEDGING")
        db = Database(cfg_h.DB_PATH)
        db.init_schema()
        fsm = ExecutionFSM()
        fsm.mark_reconciled()
        reactor = _FakeReactor()
        sent: list[Any] = []

        class _CaptureClient:
            def send(self, msg: Any, **_kw: Any) -> None:
                sent.append(msg)

            def stopService(self) -> None:
                return None

        adapter = CTraderAdapter(
            settings=cfg_h,
            db=db,
            fsm=fsm,
            client_factory=lambda **_kw: _CaptureClient(),
            reactor_ref=reactor,
        )
        adapter.symbol_specs["XAUUSD"] = SymbolSpec(symbol_id=41, name="XAUUSD", digits=2, tick_size=0.01)
        adapter.symbol_id_to_name[41] = "XAUUSD"
        adapter._last_prices["XAUUSD"] = 2650.00
        repo.insert_position(
            db,
            {
                "position_group_id": "P53-S1-000001",
                "strategy_id": "S1_SMC",
                "symbol": "XAUUSD",
                "direction": 1,
                "setup_source": "OB+",
                "fsm_state": "ENTRY_PENDING",
                "planned_entry": 2650.00,
                "stop_loss": 2637.50,
                "tp1_price": 2662.50,
                "tp2_price": 2675.00,
                "planned_qty_cents": 800,
                "planned_risk_acct": 100.0,
                "submit_ts_ms": 1_700_000_000_000,
            },
        )
        adapter.connect()

        cids = adapter.submit_two_leg_entry("P53-S1-000001", "S1_SMC", "XAUUSD", 1, 800, 2637.50, 2662.50, 2675.00)
        assert cids == ["P53-S1-000001-L1", "P53-S1-000001-L2"]
        assert len(sent) == 2
        for m in sent:
            assert m.HasField("relativeStopLoss")
            assert not m.HasField("stopLoss")
            assert not m.HasField("takeProfit")
            assert m.volume == 400
            assert len(m.clientOrderId) <= 50

        # Slippage > 2 * tick_size triggers ProtoOAAmendPositionSLTPReq
        sent.clear()
        ev = SimpleNamespace(
            executionType=3,
            order=SimpleNamespace(clientOrderId="P53-S1-000001-L1"),
            position=SimpleNamespace(
                positionId=777,
                price=2650.10,
                stopLoss=2637.60,
                takeProfit=2662.60,
                tradeData=SimpleNamespace(symbolId=41, tradeSide=1, volume=400),
            ),
            deal=SimpleNamespace(
                dealId=9001,
                positionId=777,
                executionPrice=2650.10,
                filledVolume=400,
                tradeSide=1,
                commission=-3,
                moneyDigits=2,
                closePositionDetail=None,
            ),
        )
        await adapter._handle_execution_event(ev)
        await asyncio.sleep(0)
        assert any(type(m).__name__ == "ProtoOAAmendPositionSLTPReq" for m in sent)
        for task in list(asyncio.all_tasks()):
            if task is not asyncio.current_task():
                task.cancel()

        # Netting mode: 1 leg + close_position 50%
        cfg_h.CTRADER_ACCOUNT_MODE = "NETTING"
        sent.clear()
        cids_n = adapter.submit_two_leg_entry("P53-S1-000002", "S1_SMC", "XAUUSD", 1, 800, 2637.50, 2662.50, 2675.00)
        assert cids_n == ["P53-S1-000002-S1"]
        assert len(sent) == 1 and sent[0].volume == 800
        db.close()

    asyncio.run(_run())


def test_chaos_1_and_2_reconcile_and_offline_deal_idempotency(tmp_path: Path) -> None:
    """Chaos 1 (restart + reconcile = 0 duplicate orders) & Chaos 2 (offline fill synced via DealList)."""
    async def _run() -> None:
        cfg = _make_settings(tmp_path)
        db = Database(cfg.DB_PATH)
        db.init_schema()
        notifier = TelegramNotifier()
        fsm = ExecutionFSM()
        holder: dict[str, CTraderAdapter] = {}
        reactor = _FakeReactor()

        deal_obj = SimpleNamespace(
            dealId=555001,
            positionId=888,
            executionPrice=2662.50,
            filledVolume=400,
            tradeSide=2,
            commission=-4,
            moneyDigits=2,
            executionTimestamp=1_700_000_000_000,
            closePositionDetail=SimpleNamespace(grossProfit=5000, swap=-10, ByteSize=lambda: 8),
        )
        responders = {
            "ProtoOAReconcileReq": lambda _m: SimpleNamespace(
                position=[
                    SimpleNamespace(
                        positionId=889,
                        price=2650.0,
                        stopLoss=2637.5,
                        takeProfit=2675.0,
                        tradeData=SimpleNamespace(symbolId=41, tradeSide=1, volume=400, label="S1_SMC"),
                    )
                ]
            ),
            "ProtoOADealListReq": lambda _m: SimpleNamespace(deal=[deal_obj]),
        }
        fake_client = _FakeClient(holder, responders)
        adapter = CTraderAdapter(
            settings=cfg,
            db=db,
            fsm=fsm,
            notifier=notifier,
            client_factory=lambda **_kw: fake_client,
            reactor_ref=reactor,
        )
        adapter.symbol_id_to_name[41] = "XAUUSD"
        holder["a"] = adapter
        await adapter.start_async(asyncio.get_running_loop())

        # Run reconcile twice (Chaos 1 restart): deal insert is idempotent, zero orders sent
        await adapter.async_reconcile()
        await adapter.async_reconcile()
        execs = repo.get_recent_executions(db)
        assert len(execs) == 1
        assert execs[0]["broker_deal_id"] == 555001
        assert execs[0]["is_orphan"] == 0
        assert execs[0]["net_profit"] == pytest.approx(49.86)
        assert len(adapter.get_open_positions()) == 1
        assert not any(n == "ProtoOANewOrderReq" for n, _m, _k in fake_client.sent)
        assert any("[FILL:TP1]" in msg for msg in notifier.sent_log)
        await adapter.stop_async()
        db.close()

    asyncio.run(_run())


def test_chaos_3_oauth_atomic_refresh_and_callback(tmp_path: Path) -> None:
    """Chaos 3: atomic token rotation, legacy callback rejection, and signed multi-user callback."""
    cfg = _make_settings(tmp_path)
    app = create_app(settings=cfg, csv_path="nonexistent.csv")
    with TestClient(app) as client:
        # Missing code or missing state -> 400 (legacy unauthenticated OAuth removed)
        assert client.get("/ctrader/callback").status_code == 400
        assert client.get("/ctrader/callback?code=authcode123").status_code == 400

        from api.auth_tma import create_oauth_state_jwt, create_session_jwt
        from storage import brokers_repo

        brokers_repo.upsert_user(app.state.db, 805602761, role="admin", is_approved=True)
        conn = brokers_repo.create_connection(
            app.state.db,
            app.state.vault,
            user_id=805602761,
            broker_type="CTRADER",
            env="DEMO",
            label="Chaos3 cTrader",
            account_mode="HEDGING",
            market_type="FOREX",
            creds={"client_id": "cid", "client_secret": "csec"},
        )
        state_tok = create_oauth_state_jwt(805602761, conn["id"], app.state.oauth_state_secret)

        pair = OAuthTokenPair(
            access_token="new_access_abc",
            refresh_token="new_refresh_xyz",
            expires_in=2_628_000,
            expires_at_utc=9_999_999_999,
        )
        with patch("api.server.exchange_code_for_tokens", new=AsyncMock(return_value=pair)):
            r = client.get(f"/ctrader/callback?code=authcode123&state={state_tok}")
        assert r.status_code == 200
        assert "cTrader Authorized" in r.text

        loaded_conn = brokers_repo.load_connection_secrets(app.state.db, app.state.vault, conn["id"], 805602761)
        assert loaded_conn is not None and loaded_conn["tokens"] is not None
        assert loaded_conn["tokens"]["access_token"] == "new_access_abc"
        assert loaded_conn["tokens"]["refresh_token"] == "new_refresh_xyz"

        # Legacy global auth-url endpoint removed (410 Gone)
        tok = create_session_jwt(805602761, app.state.jwt_secret, ttl_sec=900)
        r_auth = client.get("/api/ctrader/auth-url", headers={"Authorization": f"Bearer {tok}"})
        assert r_auth.status_code == 410

        # OAuthTokenManager atomic save/load still works
        mgr = OAuthTokenManager(app.state.db, "DEMO")
        mgr.save_atomic("new_access_abc", "new_refresh_xyz", expires_in=2_628_000)
        stored = mgr.load()
        assert stored is not None
        assert stored["access_token"] == "new_access_abc"
        assert stored["refresh_token"] == "new_refresh_xyz"


def test_chaos_4_flatten_all_halts_fsm_and_closes_positions(tmp_path: Path) -> None:
    """Chaos 4: 2-step Telegram FLATTEN_ALL closes all broker positions & halts trading."""
    async def _run() -> None:
        cfg = _make_settings(tmp_path)
        db = Database(cfg.DB_PATH)
        db.init_schema()
        fsm = ExecutionFSM()
        fsm.mark_reconciled()
        reactor = _FakeReactor()
        closed_msgs: list[Any] = []

        class _CloseClient:
            def send(self, msg: Any, **_kw: Any) -> None:
                closed_msgs.append(msg)

            def stopService(self) -> None:
                return None

        adapter = CTraderAdapter(
            settings=cfg,
            db=db,
            fsm=fsm,
            client_factory=lambda **_kw: _CloseClient(),
            reactor_ref=reactor,
        )
        adapter.connect()
        adapter._open_positions[101] = OrderRequest("c1", "g1", "S1", "XAUUSD", 1, 400, 2600.0)  # type: ignore[assignment]
        from brokers.base import BrokerPosition

        adapter._open_positions = {
            101: BrokerPosition(101, "g1-L1", "XAUUSD", 1, 400, 2650.0, 2637.5, 2662.5),
            102: BrokerPosition(102, "g1-L2", "XAUUSD", 1, 400, 2650.0, 2637.5, 2675.0),
        }

        mgr = TwoStepConfirmManager()
        build_dispatcher(admin_id=805602761, webapp_url="https://zafroon.zyphron.ir", confirm_mgr=mgr, db=db, adapter=adapter, fsm=fsm)
        tok = mgr.create("FLATTEN_ALL")
        assert mgr.confirm(tok) == "FLATTEN_ALL"
        closed_cnt = adapter.flatten_all()
        assert closed_cnt == 2
        assert fsm.trading_enabled is False
        assert len(closed_msgs) == 2
        db.close()

    asyncio.run(_run())


def test_handshake_resolves_trader_login_and_fetches_equity(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = _make_settings(tmp_path)
        cfg.CTRADER_ACCOUNT_ID = "9054036"
        db = Database(cfg.DB_PATH)
        db.init_schema()
        OAuthTokenManager(db, "DEMO").save_atomic("acc1", "ref1")
        fsm = ExecutionFSM()
        reactor = _FakeReactor()
        holder: dict[str, CTraderAdapter] = {}

        responders = {
            "ProtoOAApplicationAuthReq": lambda _m: SimpleNamespace(),
            "ProtoOAGetAccountListByAccessTokenReq": lambda _m: SimpleNamespace(
                ctidTraderAccount=[
                    SimpleNamespace(ctidTraderAccountId=44556677, traderLogin=9054036, isLive=False),
                ]
            ),
            "ProtoOAAccountAuthReq": lambda _m: SimpleNamespace(),
            "ProtoOATraderReq": lambda _m: SimpleNamespace(trader=SimpleNamespace(balance=500_000, moneyDigits=2)),
            "ProtoOASymbolsListReq": lambda _m: SimpleNamespace(symbol=[]),
            "ProtoOAReconcileReq": lambda _m: SimpleNamespace(position=[]),
            "ProtoOADealListReq": lambda _m: SimpleNamespace(deal=[]),
        }
        fake_client = _FakeClient(holder, responders)
        adapter = CTraderAdapter(
            settings=cfg,
            db=db,
            fsm=fsm,
            symbols=["XAUUSD"],
            client_factory=lambda **_kw: fake_client,
            reactor_ref=reactor,
        )
        holder["a"] = adapter
        await adapter.start_async(asyncio.get_running_loop())
        await asyncio.sleep(0.05)
        adapter._on_twisted_connected(fake_client)
        for _ in range(40):
            if adapter.reconciled:
                break
            await asyncio.sleep(0.05)

        assert adapter._account_id() == 44556677
        assert adapter.balance == pytest.approx(5000.0)
        assert adapter.equity == pytest.approx(5000.0)
        auth_reqs = [m for n, m, _k in fake_client.sent if n == "ProtoOAAccountAuthReq"]
        assert len(auth_reqs) == 1
        assert auth_reqs[0].ctidTraderAccountId == 44556677
        await adapter.stop_async()
        db.close()

    asyncio.run(_run())


def test_fire_and_forget_attaches_errback_on_deferred(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    db = Database(cfg.DB_PATH)
    db.init_schema()
    fsm = ExecutionFSM()
    errbacks: list[Any] = []

    class _FakeDeferred:
        def addErrback(self, fn: Any) -> None:
            errbacks.append(fn)

    class _DefClient:
        def send(self, _msg: Any, **_kw: Any) -> _FakeDeferred:
            return _FakeDeferred()

        def stopService(self) -> None:
            return None

    adapter = CTraderAdapter(
        settings=cfg,
        db=db,
        fsm=fsm,
        client_factory=lambda **_kw: _DefClient(),
        reactor_ref=_FakeReactor(),
    )
    adapter.connect()
    adapter._dispatch_client_send(SimpleNamespace(), fire_and_forget=True)
    assert len(errbacks) == 1
    assert errbacks[0](RuntimeError("timeout")) is None
    db.close()
