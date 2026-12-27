"""Tests for Milestone M2: BUG-01..BUG-06, BUG-08, R2-1, R2-2, R2-3."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from api.auth_tma import create_session_jwt
from api.news_scheduler import fetch_ff_calendar_async
from api.server import calc_unrealized_pnl, create_app
from bot.handlers import TwoStepConfirmManager, build_dispatcher
from brokers.base import BrokerPosition, OrderRequest
from brokers.crypto_adapter import CryptoExchangeAdapter
from brokers.ctrader_adapter import CTraderAdapter, SymbolSpec
from brokers.session_manager import UserSessionManager
from config.settings import Settings
from core.execution_fsm import ExecutionFSM
from core.models import Bar
from storage import brokers_repo, quant_repo, repositories as repo
from storage.crypto_vault import SecretVault
from storage.db import Database


def _make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    env = str(overrides.get("PIP_ENV", "DEMO")).upper()
    prefix = "live" if env == "LIVE" else "demo"
    kw: dict[str, Any] = dict(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / f"{prefix}_audit.db"),
        APP_DOMAIN="zafroon.zyphron.ir",
        TELEGRAM_BOT_TOKEN="123456:TEST_BOT_TOKEN",
        TELEGRAM_ADMIN_ID="999000111",
        TELEGRAM_WEBHOOK_SECRET="whsec_" + ("x" * 32),
        BROKER_MASTER_KEY="test-master-key-32-bytes-minimum!",
        ALLOW_PUBLIC_USERS=True,
    )
    kw.update(overrides)
    return Settings(**kw)


def test_bug01_multiuser_api_isolation_and_ctrader_ledger(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path, PIP_ENV="LIVE", MICRO_LIVE_TRADES_GATE=5, MICRO_LIVE_MAX_LOTS=0.01)
    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)

    with TestClient(app) as client:
        admin_tok = create_session_jwt(999000111, app.state.jwt_secret, role="admin")
        user_tok = create_session_jwt(222333444, app.state.jwt_secret, role="user")
        brokers_repo.upsert_user(app.state.db, 222333444, username="bob", first_name="Bob")
        hdr_admin = {"Authorization": f"Bearer {admin_tok}"}
        hdr_user = {"Authorization": f"Bearer {user_tok}"}

        # Insert global admin execution + proposal
        repo.insert_execution(
            app.state.db,
            {
                "broker_deal_id": 10001,
                "client_order_id": "ADMIN-S1",
                "leg_tag": "SINGLE",
                "trade_side": "BUY",
                "exec_type": "TP1",
                "exec_price": 2650.0,
                "volume_cents": 100,
                "is_closing": 1,
                "gross_profit": 50.0,
                "commission": -1.0,
                "swap": 0.0,
                "pnl_conv_fee": 0.0,
                "net_profit": 49.0,
                "exec_ts_ms": 1_700_000_000_000,
                "is_orphan": 0,
            },
        )
        quant_repo.insert_trade_proposal(
            app.state.db,
            {
                "proposal_id": "PROP-ADMIN-1",
                "symbol": "XAUUSD",
                "timeframe": "15m",
                "strategy_id": "PIP_UNIFIED",
                "direction": 1,
                "entry_price": 2650.0,
                "sl_price": 2640.0,
                "tp1_price": 2665.0,
                "tp2_price": 2680.0,
                "rr_ratio": 2.0,
                "confidence": 85.0,
                "macro_bias": 1.0,
                "news_guard_ok": True,
                "reasons": ["Test"],
                "status": "PENDING",
                "created_at_utc": 1_700_000_000,
                "expires_at_utc": 1_900_000_000,
            },
        )

        # Legacy single-admin OAuth endpoint removed (410 Gone); admin-only endpoints reject non-admin with 403
        assert client.get("/api/ctrader/auth-url", headers=hdr_user).status_code == 410
        assert client.get("/api/v2/readiness", headers=hdr_user).status_code == 403
        assert client.post("/api/v2/proposals/PROP-ADMIN-1/execute", headers=hdr_user).status_code == 403
        assert client.post("/api/v2/proposals/PROP-ADMIN-1/dismiss", headers=hdr_user).status_code == 403
        assert client.get("/api/v2/proposals", headers=hdr_user).json()["proposals"] == []
        assert len(client.get("/api/v2/proposals", headers=hdr_admin).json()["proposals"]) == 1

        # User sees isolated empty ledger (not admin's $49 execution)
        assert client.get("/api/v2/analytics/attribution", headers=hdr_user).json()["attribution"] == []
        csv_u = client.get("/api/v2/journal/export.csv", headers=hdr_user).text
        assert "10001" not in csv_u
        assert client.get("/api/v2/audit/reconciliation", headers=hdr_user).json()["total_executions"] == 0
        assert client.get("/api/v2/account/profile", headers=hdr_user).json()["closed_trades_count"] == 0

        # Personal CTraderAdapter._record_deal writes ONLY to user_executions, NOT global executions
        conn = brokers_repo.create_connection(
            app.state.db,
            app.state.vault,
            user_id=222333444,
            broker_type="CTRADER",
            env="DEMO",
            label="Bob CT",
            account_mode="HEDGING",
            market_type="FOREX",
            creds={"client_id": "cid", "client_secret": "csec"},
            account_id="777",
        )
        ct = CTraderAdapter(
            settings=cfg,
            db=app.state.db,
            fsm=ExecutionFSM(),
            connection_id=conn["id"],
            user_id=222333444,
            vault=app.state.vault,
        )
        ct.symbol_id_to_name[41] = "XAUUSD"
        deal = SimpleNamespace(
            dealId=888999,
            symbolId=41,
            positionId=55,
            executionPrice=2660.0,
            filledVolume=100,
            tradeSide=2,
            commission=-2,
            moneyDigits=2,
            executionTimestamp=1_700_000_100_000,
            closePositionDetail=SimpleNamespace(grossProfit=2500, swap=0, ByteSize=lambda: 4),
        )
        asyncio.run(ct._record_deal(deal))
        assert len(brokers_repo.list_user_executions(app.state.db, 222333444)) == 1
        assert len(repo.get_recent_executions(app.state.db)) == 1  # Still only admin's 10001
        assert client.get("/api/v2/account/profile", headers=hdr_user).json()["closed_trades_count"] == 1


def test_bug01_quick_order_broadcasts_only_to_caller_user(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("api.routes_v2.check_rollover_blackout", lambda _dt: SimpleNamespace(allowed=True, reason="OK"))
    cfg = _make_settings(tmp_path, PIP_ENV="DEMO")
    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)

    with TestClient(app) as client:
        tok_u2 = create_session_jwt(222333444, app.state.jwt_secret, role="user")
        brokers_repo.upsert_user(app.state.db, 222333444, username="bob", first_name="Bob")

        class _UserAdapter:
            connected = True
            reconciled = True
            symbol_specs = {"XAUUSD": SymbolSpec(symbol_id=41, name="XAUUSD", digits=2, lot_size=10_000, min_volume=100, step_volume=100)}
            _last_prices = {"XAUUSD": 2650.0}

            def get_open_positions(self):
                return []

            def get_pending_orders(self):
                return []

            def get_equity(self):
                return 5000.0

            def submit_two_leg_entry(self, *_a):
                return ["U2-L1", "U2-L2"]

        fsm_u2 = ExecutionFSM()
        fsm_u2.mark_reconciled()
        from brokers.session_manager import UserTradingSession
        from core.prop_guard import PropFirmCircuitBreaker

        app.state.session_manager.sessions[222333444] = UserTradingSession(
            user_id=222333444,
            connection_id="brk_u2",
            broker_type="CTRADER",
            env="DEMO",
            account_mode="HEDGING",
            market_type="FOREX",
            account_id="777",
            label="Bob",
            adapter=_UserAdapter(),
            fsm=fsm_u2,
            prop_breaker=PropFirmCircuitBreaker(),
            control_state={"paused": False, "shadow": False},
        )

        called_admin: list[bool] = []
        called_user: list[int] = []

        async def _fake_admin_bc() -> None:
            called_admin.append(True)

        async def _fake_user_bc(uid: int, _ad: Any) -> None:
            called_user.append(uid)

        app.state.broadcast_positions = _fake_admin_bc
        app.state.broadcast_positions_for_user = _fake_user_bc

        tok_c = client.post(
            "/api/v2/trade-preview",
            headers={"Authorization": f"Bearer {tok_u2}"},
            json={"symbol": "XAUUSD", "direction": "BUY", "sizing_mode": "RISK_PCT", "risk_pct": 0.5, "entry_price": 2650.0, "sl_price": 2640.0},
        ).json()["confirm_token"]
        r = client.post(
            "/api/v2/quick-order",
            headers={"Authorization": f"Bearer {tok_u2}"},
            json={"symbol": "XAUUSD", "direction": "BUY", "risk_pct": 0.5, "sl_price": 2640.0, "confirm_token": tok_c},
        )
        assert r.status_code == 200
        assert called_user == [222333444]
        assert called_admin == []


def test_bug02_session_manager_non_destructive_validation_and_rollback(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = _make_settings(tmp_path)
        db = Database(cfg.DB_PATH)
        db.init_schema()
        vault = SecretVault(cfg.BROKER_MASTER_KEY)
        brokers_repo.upsert_user(db, 1001, username="alice", first_name="Alice")

        mgr = UserSessionManager(settings=cfg, db=db, vault=vault)
        # Seed a working active session
        working_adapter = MagicMock()
        working_adapter.stop_async = AsyncMock()
        from brokers.session_manager import UserTradingSession
        from core.prop_guard import PropFirmCircuitBreaker

        mgr.sessions[1001] = UserTradingSession(
            user_id=1001,
            connection_id="brk_working",
            broker_type="BINANCE",
            env="TESTNET",
            account_mode="FUTURES",
            market_type="FUTURES",
            account_id="bn-1",
            label="Working",
            adapter=working_adapter,
            fsm=ExecutionFSM(),
            prop_breaker=PropFirmCircuitBreaker(),
        )

        # Create broken cTrader connection without tokens
        no_tok = brokers_repo.create_connection(
            db, vault, user_id=1001, broker_type="CTRADER", env="DEMO",
            label="NoTok", account_mode="HEDGING", market_type="FOREX",
            creds={"client_id": "cid", "client_secret": "sec"},
        )
        with pytest.raises(ValueError, match="OAuth"):
            await mgr.activate_connection(1001, no_tok["id"])
        # Working session must STILL be intact and not stopped!
        assert 1001 in mgr.sessions
        working_adapter.stop_async.assert_not_awaited()

        # Create Binance connection whose start_async fails -> stops leaked adapter & does NOT set is_active=1
        bad_bn = brokers_repo.create_connection(
            db, vault, user_id=1001, broker_type="BINANCE", env="TESTNET",
            label="BadBN", account_mode="FUTURES", market_type="FUTURES",
            creds={"api_key": "k123456", "api_secret": "s123456"},
        )
        with patch("brokers.session_manager.CryptoExchangeAdapter.start_async", new=AsyncMock(side_effect=RuntimeError("auth failed"))), \
             patch("brokers.session_manager.CryptoExchangeAdapter.stop_async", new=AsyncMock()) as mock_stop:
            with pytest.raises(RuntimeError, match="auth failed"):
                await mgr.activate_connection(1001, bad_bn["id"])
            mock_stop.assert_awaited_once()

        c_after = brokers_repo.get_connection_for_user(db, vault, bad_bn["id"], 1001)
        assert c_after is not None
        assert c_after["status"] == "ERROR"
        assert c_after["is_active"] is False
        db.close()

    asyncio.run(_run())


def test_bug03_usdjpy_crypto_sizing_sl_validation_and_pnl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("api.routes_v2.check_rollover_blackout", lambda _dt: SimpleNamespace(allowed=False, reason="ROLLOVER"))
    # Unrealized PnL accuracy
    assert calc_unrealized_pnl("BTCUSDT", 90_000.0, 91_000.0, 1, 0.5) == pytest.approx(500.0)
    assert calc_unrealized_pnl("USDJPY", 150.0, 151.5, 1, 1.0) == pytest.approx((1.5 * 100_000.0) / 151.5, abs=0.05)
    assert calc_unrealized_pnl("XAUUSD", 2650.0, 2660.0, 1, 0.1) == pytest.approx(100.0)

    cfg = _make_settings(tmp_path)
    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)

    with TestClient(app) as client:
        tok = create_session_jwt(999000111, app.state.jwt_secret, role="admin")
        hdr = {"Authorization": f"Bearer {tok}"}

        captured_reqs: list[OrderRequest] = []

        class _StubAdapter:
            connected = True
            reconciled = True
            account_mode = "NETTING"
            symbol_specs = {
                "USDJPY": SymbolSpec(symbol_id=1, name="USDJPY", digits=3, lot_size=10_000_000, min_volume=100_000, max_volume=100_000_000, step_volume=100_000),
                "BTCUSDT": SymbolSpec(symbol_id=2, name="BTCUSDT", digits=2, lot_size=10_000, min_volume=100, max_volume=10_000_000, step_volume=1),
            }
            _last_prices = {"USDJPY": 150.0, "BTCUSDT": 95_000.0}

            def __init__(self) -> None:
                self.pos = BrokerPosition(55, "c55", "BTCUSDT", 1, 200, 95_000.0, 95_100.0, 97_000.0)

            def get_open_positions(self):
                return [self.pos]

            def get_pending_orders(self):
                return []

            def get_equity(self):
                return 10_000.0

            async def submit_market_order_rpc(self, req: OrderRequest):
                captured_reqs.append(req)
                return {"ok": True, "status": "FILLED"}

            async def close_position_rpc(self, pid: int, vol: int | None = None):
                return {"ok": True, "closed": vol}

            async def amend_sl_tp_rpc(self, pid: int, sl: float | None, tp: float | None, **_kw):
                return {"ok": True}

        app.state.adapter = _StubAdapter()
        app.state.fsm.mark_reconciled()
        app.state.control_state["shadow"] = False
        app.state.market_data.on_live_spot("BTCUSDT", 94_995.0, 95_005.0, int(datetime.now(timezone.utc).timestamp() * 1000))
        app.state.market_data.on_live_spot("USDJPY", 149.99, 150.01, int(datetime.now(timezone.utc).timestamp() * 1000))

        # Crypto exempt from rollover blackout! Invalid SL side rejected with 400!
        tok_btc_bad = client.post(
            "/api/v2/trade-preview",
            headers=hdr,
            json={"symbol": "BTCUSDT", "direction": "BUY", "sizing_mode": "RISK_PCT", "risk_pct": 1.0, "entry_price": 95000.0, "sl_price": 96000.0},
        ).json().get("confirm_token", "bad")
        r_bad_sl = client.post(
            "/api/v2/quick-order",
            headers=hdr,
            json={"symbol": "BTCUSDT", "direction": "BUY", "risk_pct": 1.0, "sl_price": 96_000.0, "confirm_token": tok_btc_bad},
        )
        assert r_bad_sl.status_code == 400

        # Valid Crypto quick order even during FX rollover blackout
        tok_btc_ok = client.post(
            "/api/v2/trade-preview",
            headers=hdr,
            json={"symbol": "BTCUSDT", "direction": "BUY", "sizing_mode": "RISK_PCT", "risk_pct": 1.0, "sl_price": 94000.0},
        ).json()["confirm_token"]
        r_btc = client.post(
            "/api/v2/quick-order",
            headers=hdr,
            json={"symbol": "BTCUSDT", "direction": "BUY", "risk_pct": 1.0, "sl_price": 94_000.0, "confirm_token": tok_btc_ok},
        )
        assert r_btc.status_code == 200
        # Equity 10,000 * 1% = $100 risk / $1000 SL = 0.1 BTC = 1000 volume_cents
        assert captured_reqs[-1].volume_cents == 1000

        # close-half & move-be use RPC + step_volume
        r_half = client.post("/api/v2/positions/55/close-half", headers=hdr)
        assert r_half.status_code == 200 and r_half.json()["closed_volume_cents"] == 100
        r_be = client.post("/api/v2/positions/55/move-be", headers=hdr)
        assert r_be.status_code == 200 and r_be.json()["new_sl"] == 95_000.0

        # Pending order SL validation
        r_pend_bad = client.post(
            "/api/v2/orders/pending",
            headers=hdr,
            json={"symbol": "BTCUSDT", "direction": "BUY", "order_type": "LIMIT", "lots": 0.01, "target_price": 90_000.0, "sl_price": 91_000.0},
        )
        assert r_pend_bad.status_code == 400


def test_bug04_crypto_adapter_binance_sl_reduce_and_bybit_stop(tmp_path: Path) -> None:
    async def _run() -> None:
        db = Database(tmp_path / "crypto_b04.db")
        db.init_schema()
        brokers_repo.upsert_user(db, 1001, username="alice", first_name="Alice")

        bn_orders: list[dict[str, str]] = []

        def _bn_handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/fapi/v2/account":
                return httpx.Response(200, json={"totalWalletBalance": "1000", "totalMarginBalance": "1000"})
            if req.url.path == "/fapi/v2/positionRisk":
                return httpx.Response(200, json=[{"symbol": "BTCUSDT", "positionSide": "BOTH", "positionAmt": "0.05", "entryPrice": "95000"}])
            if req.url.path == "/fapi/v1/openOrders":
                return httpx.Response(200, json=[])
            if req.url.path == "/fapi/v1/ticker/bookTicker":
                return httpx.Response(200, json=[{"symbol": "BTCUSDT", "bidPrice": "95000", "askPrice": "95010"}])
            if req.url.path == "/fapi/v1/order":
                from urllib.parse import parse_qs
                q = {k: v[0] for k, v in parse_qs(req.url.query.decode()).items()}
                bn_orders.append(q)
                if q.get("type") == "STOP_MARKET":
                    return httpx.Response(400, json={"code": -2021, "msg": "Order would immediately trigger"})
                return httpx.Response(200, json={"orderId": 101, "avgPrice": "95005"})
            return httpx.Response(404)

        bn = CryptoExchangeAdapter(
            db=db, fsm=ExecutionFSM(), exchange="BINANCE", env="TESTNET", market_type="FUTURES",
            api_key="k", api_secret="s", user_id=1001, connection_id="c_bn",
            transport=httpx.MockTransport(_bn_handler),
        )
        await bn.sync_account_state()
        assert len(bn.get_open_positions()) == 1
        pid = bn.get_open_positions()[0].broker_position_id

        # Entry with SL+TP places companion STOP_MARKET & TAKE_PROFIT_MARKET and reports SL warning cleanly
        res = await bn.submit_market_order_rpc(OrderRequest("cid1", "g1", "MANUAL", "BTCUSDT", 1, 100, 94000.0, 96000.0))
        assert res["ok"] is True
        assert res["sl_placed"] is False and res["tp_placed"] is True
        assert "SL order placement failed" in res["warning"]
        types_sent = [o["type"] for o in bn_orders]
        assert types_sent == ["MARKET", "STOP_MARKET", "TAKE_PROFIT_MARKET"]

        # close_position_rpc includes reduceOnly="true"
        bn_orders.clear()
        cres = await bn.close_position_rpc(pid)
        assert cres["ok"] is True
        assert bn_orders[0]["reduceOnly"] == "true"
        await bn.stop_async()

        # Bybit STOP pending order & non-JSON guard
        bb_bodies: list[dict[str, Any]] = []

        def _bb_handler(req: httpx.Request) -> httpx.Response:
            import json
            if req.url.path == "/v5/account/wallet-balance":
                return httpx.Response(200, json={"retCode": 0, "result": {"list": [{"totalEquity": "1000", "totalWalletBalance": "1000"}]}})
            if req.url.path.startswith("/v5/position/list"):
                return httpx.Response(200, json={"retCode": 0, "result": {"list": [{"symbol": "ETHUSDT", "side": "Buy", "size": "0.5", "avgPrice": "3000", "positionIdx": 1}]}})
            if req.url.path.startswith("/v5/order/realtime") or req.url.path.startswith("/v5/market/tickers"):
                return httpx.Response(200, json={"retCode": 0, "result": {"list": []}})
            if req.url.path == "/v5/order/create":
                bb_bodies.append(json.loads(req.content.decode()))
                return httpx.Response(200, json={"retCode": 0, "result": {"orderId": "bb-ord-1"}})
            if req.url.path == "/v5/position/trading-stop":
                return httpx.Response(502, content=b"<html>Cloudflare 502</html>", headers={"content-type": "text/html"})
            return httpx.Response(404)

        bb = CryptoExchangeAdapter(
            db=db, fsm=ExecutionFSM(), exchange="BYBIT", env="TESTNET", market_type="FUTURES",
            api_key="k", api_secret="s", user_id=1001, connection_id="c_bb",
            transport=httpx.MockTransport(_bb_handler),
        )
        await bb.sync_account_state()
        bb_pid = bb.get_open_positions()[0].broker_position_id
        pres = await bb.submit_pending_order_rpc("g2", "MANUAL", "SOLUSDT", 1, "STOP", 1000, 155.1234, 150.0, 165.0)
        assert pres["ok"] is True
        assert bb_bodies[0]["orderFilter"] == "Order"
        assert bb_bodies[0]["triggerPrice"] == "155.12"
        assert bb_bodies[0]["triggerDirection"] == 1

        # Non-JSON 502 handled gracefully without JSONDecodeError
        ares = await bb.amend_sl_tp_rpc(bb_pid, 2950.0, 3200.0)
        assert ares["ok"] is False and "non-JSON" in ares["description"]
        await bb.stop_async()
        db.close()

    asyncio.run(_run())


def test_bug05_news_scheduler_survives_nextweek_404() -> None:
    async def _fake_get(self_client: Any, url: str, **_kw: Any) -> httpx.Response:
        if "thisweek" in url:
            return httpx.Response(
                200,
                json=[{"title": "US CPI m/m", "country": "USD", "impact": "High", "date": "2026-12-18T13:30:00Z"}],
                request=httpx.Request("GET", url),
            )
        return httpx.Response(404, text="Not Found", request=httpx.Request("GET", url))

    with patch("httpx.AsyncClient.get", new=_fake_get):
        evs = asyncio.run(fetch_ff_calendar_async())
    assert len(evs) == 1
    assert evs[0].name == "US CPI m/m"


def test_bug06_ctrader_cleanup_and_select_account_validation(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = _make_settings(tmp_path)
        db = Database(cfg.DB_PATH)
        db.init_schema()
        fsm = ExecutionFSM()
        fsm.mark_reconciled()

        class _RejectClient:
            def send(self, _m: Any, **_kw: Any) -> None:
                return None

            def stopService(self) -> None:
                return None

        adapter = CTraderAdapter(
            settings=cfg, db=db, fsm=fsm,
            client_factory=lambda **_kw: _RejectClient(),
            reactor_ref=SimpleNamespace(callFromThread=lambda fn, *a, **k: fn(*a, **k)),
        )
        adapter._loop = asyncio.get_running_loop()
        adapter._client = _RejectClient()
        adapter._reactor = SimpleNamespace(callFromThread=lambda fn, *a, **k: fn(*a, **k))
        adapter._last_prices["XAUUSD"] = 2650.0

        # Simulate rejection on _rpc -> _pending_orders & _planned_prices cleaned up
        class ProtoOAExecutionEvent:
            executionType = 7
            errorCode = "MARKET_CLOSED"

        async def _fake_rpc_reject(*_a, **_kw):
            return ProtoOAExecutionEvent()

        adapter._rpc = _fake_rpc_reject  # type: ignore[method-assign]
        res = await adapter.submit_market_order_rpc(OrderRequest("cid-rej", "g1", "S1", "XAUUSD", 1, 100, 2640.0))
        assert res["ok"] is False
        assert "cid-rej" not in adapter._pending_orders
        assert "cid-rej" not in adapter._planned_prices

        # stop_async fails pending futures cleanly instead of hanging
        fut = asyncio.get_running_loop().create_future()
        adapter._order_waiters["w1"] = fut
        await adapter.stop_async()
        assert fut.done() and isinstance(fut.exception(), ConnectionError)
        db.close()

    asyncio.run(_run())

    # select-account rejects when OAuth tokens missing
    cfg = _make_settings(tmp_path)
    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)
    with TestClient(app) as client:
        tok = create_session_jwt(999000111, app.state.jwt_secret, role="admin")
        hdr = {"Authorization": f"Bearer {tok}"}
        c_res = client.post(
            "/api/v2/brokers/ctrader",
            headers=hdr,
            json={"label": "NoOAuth", "env": "DEMO", "client_id": "cid123", "client_secret": "sec123"},
        ).json()
        cid = c_res["connection"]["id"]
        r_sel = client.post(
            f"/api/v2/brokers/ctrader/{cid}/select-account",
            headers=hdr,
            json={"account_id": "12345", "activate": False},
        )
        assert r_sel.status_code == 400


def test_r2_trade_preview_guardrails_probe_and_telegram_commands(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path)
    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)

    with TestClient(app) as client:
        tok = create_session_jwt(999000111, app.state.jwt_secret, role="admin")
        hdr = {"Authorization": f"Bearer {tok}"}
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        app.state.market_data.on_live_spot("USDJPY", 149.99, 150.01, now_ms)
        app.state.market_data.on_live_spot("BTCUSDT", 94_995.0, 95_005.0, now_ms)

        # R2-1: POST /api/v2/trade-preview
        r_prev = client.post(
            "/api/v2/trade-preview",
            headers=hdr,
            json={
                "symbol": "USDJPY",
                "direction": "BUY",
                "sizing_mode": "RISK_PCT",
                "risk_pct": 1.0,
                "sl_price": 149.01,
                "tp_price": 152.01,
            },
        )
        assert r_prev.status_code == 200
        pj = r_prev.json()
        assert pj["valid"] is True
        assert pj["rr_ratio"] == pytest.approx(2.0, abs=0.05)
        assert pj["fx_quote_to_acct"] == pytest.approx(1.0 / 150.01, rel=0.01)

        # R2-2: GET /api/v2/market/guardrails
        r_gr = client.get("/api/v2/market/guardrails?symbol=BTCUSDT", headers=hdr)
        assert r_gr.status_code == 200
        gj = r_gr.json()
        assert gj["is_crypto"] is True
        assert gj["market_open"] is True
        assert gj["rollover_blocked"] is False
        assert gj["weekend_stage"] == 0

        # R2-2: POST /api/v2/brokers/{conn_id}/probe (read-only)
        with patch("brokers.crypto_adapter.CryptoExchangeAdapter.verify_and_fetch_account", new=AsyncMock(return_value={"ok": True, "balance": 1200.0, "equity": 1250.0, "account_id": "bn-1"})), \
             patch("brokers.crypto_adapter.CryptoExchangeAdapter.start_async", new=AsyncMock(return_value=None)):
            c_bn = client.post(
                "/api/v2/brokers/crypto",
                headers=hdr,
                json={"exchange": "BINANCE", "env": "TESTNET", "market_type": "FUTURES", "api_key": "k123456", "api_secret": "s123456", "activate": False},
            ).json()["connection"]["id"]
            r_probe = client.post(f"/api/v2/brokers/{c_bn}/probe", headers=hdr)
            assert r_probe.status_code == 200
            pr = r_probe.json()
            assert pr["ok"] is True and pr["equity"] == 1250.0 and "latency_ms" in pr

    # R2-3 & BUG-01: TwoStepConfirmManager user scoping + Telegram /risk & /brokers & per-user isolation
    mgr = TwoStepConfirmManager()
    t_u1 = mgr.create("FLATTEN_ALL", now=100.0, user_id=1001)
    assert mgr.confirm(t_u1, now=105.0, user_id=2002) is None  # wrong user rejected
    assert mgr.confirm(t_u1, now=105.0, user_id=1001) == "FLATTEN_ALL"

    # Test Telegram Dispatcher handlers (/risk, /brokers, /autotrade isolation)
    async def _run_tg() -> None:
        db = Database(tmp_path / "demo_tg.db")
        db.init_schema()
        vault = SecretVault("test-master-key-32-bytes-minimum!")
        brokers_repo.upsert_user(db, 999000111, role="admin", is_approved=True)
        brokers_repo.upsert_user(db, 555666, username="alice", first_name="Alice", is_approved=True)
        brokers_repo.create_connection(
            db, vault, user_id=555666, broker_type="BINANCE", env="TESTNET",
            label="Alice Binance", account_mode="FUTURES", market_type="FUTURES",
            creds={"api_key": "k123456", "api_secret": "s123456"}, status="CONNECTED",
        )
        admin_state = {"paused": False, "shadow": False, "auto_trade": True}
        sm = UserSessionManager(settings=_make_settings(tmp_path), db=db, vault=vault)
        from brokers.session_manager import UserTradingSession
        from core.prop_guard import PropFirmCircuitBreaker

        alice_ad = MagicMock()
        alice_ad.get_equity.return_value = 3456.78
        alice_ad.get_open_positions.return_value = [BrokerPosition(1, "c1", "BTCUSDT", 1, 100, 95000.0, 94000.0, None)]
        alice_fsm = ExecutionFSM()
        alice_fsm.mark_reconciled()
        sm.sessions[555666] = UserTradingSession(
            user_id=555666, connection_id="brk_alice", broker_type="BINANCE", env="TESTNET",
            account_mode="FUTURES", market_type="FUTURES", account_id="bn-1", label="Alice Binance",
            adapter=alice_ad, fsm=alice_fsm, prop_breaker=PropFirmCircuitBreaker(),
            control_state={"paused": False, "shadow": False, "auto_trade": False},
        )
        dp = build_dispatcher(
            admin_id=999000111,
            webapp_url="https://zafroon.zyphron.ir",
            confirm_mgr=mgr,
            state_ref=admin_state,
            db=db,
            session_manager=sm,
            vault=vault,
        )
        router = dp.sub_routers[0]
        handlers = {h.callback.__name__: h.callback for h in router.message.handlers}

        answers: list[str] = []

        class _FakeMsg:
            def __init__(self, uid: int) -> None:
                self.from_user = SimpleNamespace(id=uid)

            async def answer(self, text: str, **_kw: Any) -> None:
                answers.append(text)

        # Alice runs /autotrade -> mutates Alice's state, NOT admin's
        await handlers["cmd_autotrade"](_FakeMsg(555666))
        assert sm.sessions[555666].control_state["auto_trade"] is True
        assert admin_state["auto_trade"] is True

        # Alice runs /risk -> sees Alice's $3456.78 equity and 1 position
        await handlers["cmd_risk"](_FakeMsg(555666))
        assert "$3456.78" in answers[-1] and "Positions: 1" in answers[-1]

        # Alice runs /brokers -> sees Alice Binance profile
        await handlers["cmd_brokers"](_FakeMsg(555666))
        assert "Alice Binance" in answers[-1]
        db.close()

    asyncio.run(_run_tg())

    # Verify deploy_to_server.sh has EXIT trap and LF endings
    deploy_bytes = Path("scripts/deploy_to_server.sh").read_bytes()
    assert b"\r\n" not in deploy_bytes
    assert b"trap 'systemctl start pip-core.service || true' EXIT" in deploy_bytes
