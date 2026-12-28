"""Empirical Gate 2 Challenger probes: boundary inputs, differential math, multi-user stress, rollback & broker edge cases."""
from __future__ import annotations

import asyncio
import json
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
from brokers.ctrader_adapter import SymbolSpec
from brokers.ctrader_scaling import calc_protocol_volume_cents
from brokers.session_manager import UserSessionManager, UserTradingSession
from config.settings import Settings
from core.execution_fsm import ExecutionFSM
from core.prop_guard import PropFirmCircuitBreaker
from core.risk_calculator import compute_trade_preview, validate_sl_tp
from storage import brokers_repo
from storage.crypto_vault import SecretVault
from storage.db import Database


def _make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    env = str(overrides.get("PIP_ENV", "DEMO")).upper()
    prefix = "live" if env == "LIVE" else "demo"
    kw: dict[str, Any] = dict(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / f"{prefix}_challenger.db"),
        APP_DOMAIN="zafroon.zyphron.ir",
        TELEGRAM_BOT_TOKEN="123456:TEST_BOT_TOKEN",
        TELEGRAM_ADMIN_ID="999000111",
        TELEGRAM_WEBHOOK_SECRET="whsec_" + ("c" * 32),
        BROKER_MASTER_KEY="test-master-key-32-bytes-minimum!",
        ALLOW_PUBLIC_USERS=True,
    )
    kw.update(overrides)
    return Settings(**kw)


def test_probe_differential_fx_crypto_jpy_sizing_and_pnl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("api.routes_v2.check_rollover_blackout", lambda _dt: SimpleNamespace(allowed=True, reason="OK"))
    quotes = {
        "USDJPY": (149.99, 150.01, 1_700_000_000_000),
        "GBPUSD": (1.2699, 1.2701, 1_700_000_000_000),
        "EURUSD": (1.0849, 1.0851, 1_700_000_000_000),
        "XAUUSD": (2649.8, 2650.2, 1_700_000_000_000),
        "BTCUSDT": (94995.0, 95005.0, 1_700_000_000_000),
        "SOLUSDT": (149.95, 150.05, 1_700_000_000_000),
    }

    # Differential check: compute_trade_preview RISK_PCT -> calc_unrealized_pnl at SL/TP matches exact_risk_usd
    cases = [
        ("XAUUSD", 1, 2650.0, 2637.5, 2675.0, 100.0),
        ("XAGUSD", -1, 30.50, 30.90, 29.70, 100.0),
        ("EURUSD", 1, 1.0850, 1.0825, 1.0900, 100.0),
        ("USDJPY", -1, 150.00, 150.50, 149.00, 100.0),
        ("GBPJPY", 1, 190.50, 190.00, 191.50, 100.0),
        ("EURGBP", -1, 0.8550, 0.8570, 0.8510, 100.0),
        ("BTCUSDT", 1, 95_000.0, 94_000.0, 97_000.0, 100.0),
        ("ETHUSDT", -1, 3_000.0, 3_100.0, 2_800.0, 100.0),
        ("SOLUSDT", 1, 150.0, 145.0, 160.0, 100.0),
        ("PAXGUSDT", 1, 2650.0, 2625.0, 2700.0, 100.0),
    ]
    for sym, direction, entry, sl, tp, target_usd in cases:
        p = compute_trade_preview(
            symbol=sym,
            direction=direction,
            entry_price=entry,
            sl_price=sl,
            tp_price=tp,
            equity=10_000.0,
            sizing_mode="RISK_PCT",
            risk_pct=1.0,
            live_quotes=quotes,
        )
        assert p.valid is True, f"{sym} invalid: {p.error}"
        assert 0.0 < p.exact_risk_usd <= target_usd + 1e-2

        # Differential check against calc_protocol_volume_cents
        from core.risk_calculator import get_symbol_meta

        meta = get_symbol_meta(sym)
        step = 1 if meta.is_crypto else (5_000 if sym.startswith("XAG") else (100 if sym.startswith("XAU") else 100_000))
        min_v = 100 if meta.is_crypto else step
        max_v = 10_000_000 if (meta.is_crypto or sym.startswith("XAU")) else (50_000_000 if sym.startswith("XAG") else 100_000_000)
        cents = calc_protocol_volume_cents(
            equity=10_000.0,
            risk_pct=0.01,
            sl_dist=abs(entry - sl),
            fx_quote_to_acct=p.fx_quote_to_acct,
            step_volume=step,
            min_volume=min_v,
            max_volume=max_v,
            cents_per_unit=float(meta.lot_size_cents) / meta.contract_size,
        )
        assert p.volume_cents == cents, f"{sym}: {p.volume_cents} != {cents}"

        # Differential check against calc_unrealized_pnl (for USDJPY, FX changes slightly at SL vs entry price)
        pnl_at_sl = calc_unrealized_pnl(sym, entry, sl, direction, p.recommended_lots, live_quotes=quotes)
        if sym == "USDJPY":
            expected_sl_pnl = (sl - entry) * direction * p.recommended_lots * 100_000.0 / sl
            assert pnl_at_sl == pytest.approx(expected_sl_pnl, abs=0.05)
        else:
            assert pnl_at_sl == pytest.approx(-p.exact_risk_usd, abs=0.25)

    # API integration check: USDJPY & BTCUSDT quick-order + positions unrealized_pnl
    cfg = _make_settings(tmp_path)
    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)
    with TestClient(app) as client:
        tok = create_session_jwt(999000111, app.state.jwt_secret, role="admin")
        hdr = {"Authorization": f"Bearer {tok}"}
        captured: list[OrderRequest] = []

        class _StubAdapter:
            connected = True
            reconciled = True
            account_mode = "NETTING"
            symbol_specs = {
                "USDJPY": SymbolSpec(1, "USDJPY", 3, lot_size=10_000_000, min_volume=100_000, max_volume=100_000_000, step_volume=100_000),
                "BTCUSDT": SymbolSpec(2, "BTCUSDT", 2, lot_size=10_000, min_volume=100, max_volume=10_000_000, step_volume=1),
            }
            _last_prices = {"USDJPY": 150.0, "BTCUSDT": 95_000.0}

            def get_open_positions(self):
                return [
                    BrokerPosition(1, "c1", "USDJPY", 1, 10_000_000, 150.0, 150.2, None),
                    BrokerPosition(2, "c2", "BTCUSDT", 1, 5_000, 95_000.0, 95_100.0, None),
                ]

            def get_pending_orders(self):
                return []

            def get_equity(self):
                return 10_000.0

            async def submit_market_order_rpc(self, req: OrderRequest):
                captured.append(req)
                return {"ok": True, "status": "FILLED"}

        app.state.adapter = _StubAdapter()
        app.state.fsm.mark_reconciled()
        app.state.control_state["shadow"] = False
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        app.state.market_data.on_live_spot("USDJPY", 151.49, 151.51, now_ms)
        app.state.market_data.on_live_spot("BTCUSDT", 95_995.0, 96_005.0, now_ms)

        tok_jpy = client.post(
            "/api/v2/trade-preview",
            headers=hdr,
            json={"symbol": "USDJPY", "direction": "BUY", "sizing_mode": "RISK_PCT", "risk_pct": 1.0, "sl_price": 151.00},
        ).json()["confirm_token"]
        r_jpy = client.post(
            "/api/v2/quick-order",
            headers=hdr,
            json={"symbol": "USDJPY", "direction": "BUY", "risk_pct": 1.0, "sl_price": 151.00, "confirm_token": tok_jpy},
        )
        assert r_jpy.status_code == 200
        # Equity 10,000 * 1% = $100 risk / (0.50 JPY * (1/151.50)) = ~30,300 units = 0.30 lots = 3_000_000 cents
        assert captured[-1].volume_cents == 3_000_000

        r_pos = client.get("/api/v2/positions", headers=hdr)
        assert r_pos.status_code == 200
        pos_map = {p["symbol"]: p for p in r_pos.json()["positions"]}
        # BUY positions are marked-to-market at exit-side BID (151.49, not mid 151.50)
        assert pos_map["USDJPY"]["unrealized_pnl"] == pytest.approx((1.49 * 100_000.0) / 151.49, abs=0.2)
        # BUY positions are marked-to-market at exit-side BID (95,995.0, not mid 96,000.0)
        assert pos_map["BTCUSDT"]["unrealized_pnl"] == pytest.approx((95_995.0 - 95_000.0) * 0.5, abs=0.2)


def test_probe_boundary_inputs_risk_calculator() -> None:
    # NaN / Inf / non-positive rejections
    for bad in (float("nan"), float("inf"), float("-inf"), 0.0, -10.0):
        ok, _ = validate_sl_tp(1, bad, 90.0, 110.0)
        assert ok is False
        ok2, _ = validate_sl_tp(1, 100.0, bad, 110.0)
        assert ok2 is False
        p_bad = compute_trade_preview(symbol="XAUUSD", direction=1, entry_price=2650.0, sl_price=2640.0, equity=bad)
        assert p_bad.valid is False

    # Sub-rounding SL distance (entry=1.0000000001, sl=1.0) must NOT raise ZeroDivisionError
    p_tiny = compute_trade_preview(
        symbol="EURUSD",
        direction=1,
        entry_price=1.0000000001,
        sl_price=1.0,
        equity=10_000.0,
    )
    assert p_tiny.valid is False
    assert p_tiny.error is not None


def test_probe_multiuser_isolation_stress(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("api.routes_v2.check_rollover_blackout", lambda _dt: SimpleNamespace(allowed=True, reason="OK"))
    cfg = _make_settings(tmp_path, PIP_ENV="LIVE", MICRO_LIVE_TRADES_GATE=5, MICRO_LIVE_MAX_LOTS=0.01)
    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)

    with TestClient(app) as client:
        tok_a = create_session_jwt(1001, app.state.jwt_secret, role="user")
        tok_b = create_session_jwt(2002, app.state.jwt_secret, role="user")
        tok_adm = create_session_jwt(999000111, app.state.jwt_secret, role="admin")
        hdr_a = {"Authorization": f"Bearer {tok_a}"}
        hdr_b = {"Authorization": f"Bearer {tok_b}"}
        hdr_adm = {"Authorization": f"Bearer {tok_adm}"}
        brokers_repo.upsert_user(app.state.db, 1001, username="alice", first_name="Alice")
        brokers_repo.upsert_user(app.state.db, 2002, username="bob", first_name="Bob")

        # User B creates a crypto connection; User A cannot read, probe, activate, disconnect, or delete it
        with patch("brokers.crypto_adapter.CryptoExchangeAdapter.verify_and_fetch_account", new=AsyncMock(return_value={"ok": True, "balance": 500.0, "equity": 500.0, "account_id": "bn-b"})):
            r_b = client.post(
                "/api/v2/brokers/crypto",
                headers=hdr_b,
                json={"exchange": "BINANCE", "env": "TESTNET", "market_type": "FUTURES", "api_key": "k_bob_1234", "api_secret": "s_bob_1234", "activate": False},
            )
            assert r_b.status_code == 200
            conn_b = r_b.json()["connection"]["id"]

        assert client.get("/api/v2/brokers", headers=hdr_a).json()["connections"] == []
        assert client.post(f"/api/v2/brokers/{conn_b}/probe", headers=hdr_a).status_code == 404
        assert client.post(f"/api/v2/brokers/{conn_b}/activate", headers=hdr_a).status_code == 400
        assert client.delete(f"/api/v2/brokers/{conn_b}", headers=hdr_a).status_code == 404

        # Non-admin users without personal session see isolated empty state (never admin's adapter)
        class _AdminStub:
            connected = True
            reconciled = True
            def get_open_positions(self):
                return [BrokerPosition(99, "ADM-1", "XAUUSD", 1, 100, 2650.0, 2640.0, None)]
            def get_pending_orders(self):
                return [{"order_id": 77, "symbol": "XAUUSD"}]
            def get_equity(self):
                return 50_000.0

        app.state.adapter = _AdminStub()
        assert client.get("/api/v2/positions", headers=hdr_a).json()["positions"] == []
        assert client.get("/api/v2/orders/pending", headers=hdr_a).json()["orders"] == []
        assert client.get("/api/v2/prop-guard", headers=hdr_a).json()["current_equity"] == 0.0
        assert client.get("/api/v2/analytics/equity-curve", headers=hdr_a).json()["snapshots"] == []
        assert len(client.get("/api/v2/positions", headers=hdr_adm).json()["positions"]) == 1

        # WebSocket private order_error isolation
        with client.websocket_connect(f"/ws/live?token={tok_a}") as ws_a, client.websocket_connect(f"/ws/live?token={tok_b}") as ws_b:
            assert ws_a.receive_json()["type"] == "hello"
            assert ws_b.receive_json()["type"] == "hello"
            assert client.portal is not None
            client.portal.call(app.state.ws_hub.broadcast_order_error, "ERR_B", "Secret Bob Error", 2002)
            assert ws_b.receive_json()["payload"]["code"] == "ERR_B"
            ws_a_obj = next(ws for ws, uid in app.state.ws_hub.client_users.items() if uid == 1001)
            client.portal.call(app.state.ws_hub.send_to, ws_a_obj, {"type": "ping"})
            assert ws_a.receive_json()["type"] == "ping"


def test_probe_two_step_confirm_cross_user_and_expiry() -> None:
    mgr = TwoStepConfirmManager(ttl_sec=30.0)
    with pytest.raises(ValueError):
        mgr.create("DROP_DATABASE")

    tok = mgr.create("FLATTEN_ALL", now=100.0, user_id=1001)
    # Cross-user and anonymous rejections do NOT consume the token
    assert mgr.confirm(tok, now=105.0, user_id=2002) is None
    assert mgr.confirm(tok, now=105.0, user_id=None) is None
    # Exact boundary expiry: now == 130.0 is valid, now == 130.001 is expired
    assert mgr.confirm(tok, now=130.0, user_id=1001) == "FLATTEN_ALL"
    # Replay rejected
    assert mgr.confirm(tok, now=130.0, user_id=1001) is None

    tok_exp = mgr.create("RISK_CHANGE", now=200.0, user_id=1001)
    assert mgr.confirm(tok_exp, now=230.001, user_id=1001) is None


def test_probe_ff_calendar_nextweek_resilience() -> None:
    ev_row = [{"title": "US NFP", "country": "USD", "impact": "High", "date": "2026-12-18T13:30:00Z"}]

    # 1. thisweek 200 + nextweek ConnectTimeout -> keeps thisweek
    async def _timeout_next(_self: Any, url: str, **_kw: Any) -> httpx.Response:
        if "thisweek" in url:
            return httpx.Response(200, json=ev_row, request=httpx.Request("GET", url))
        raise httpx.ConnectTimeout("timeout", request=httpx.Request("GET", url))

    with patch("httpx.AsyncClient.get", new=_timeout_next):
        evs = asyncio.run(fetch_ff_calendar_async())
    assert len(evs) == 1 and evs[0].name == "US NFP"

    # 2. thisweek 200 HTML "Request Denied" + nextweek 200 JSON -> falls back to nextweek
    async def _denied_this_ok_next(_self: Any, url: str, **_kw: Any) -> httpx.Response:
        if "thisweek" in url:
            return httpx.Response(200, text="<html>Request Denied</html>", headers={"content-type": "text/html"}, request=httpx.Request("GET", url))
        return httpx.Response(200, json=ev_row, request=httpx.Request("GET", url))

    with patch("httpx.AsyncClient.get", new=_denied_this_ok_next):
        evs2 = asyncio.run(fetch_ff_calendar_async())
    assert len(evs2) == 1 and evs2[0].name == "US NFP"

    # 3. thisweek 429 + nextweek 404 -> raises 429 error so backoff triggers
    async def _429_and_404(_self: Any, url: str, **_kw: Any) -> httpx.Response:
        code = 429 if "thisweek" in url else 404
        return httpx.Response(code, text="err", request=httpx.Request("GET", url))

    with patch("httpx.AsyncClient.get", new=_429_and_404):
        with pytest.raises(httpx.HTTPStatusError, match="429"):
            asyncio.run(fetch_ff_calendar_async())


def test_probe_crypto_adapter_precision_sl_tp_reduce_only(tmp_path: Path) -> None:
    async def _run() -> None:
        db = Database(tmp_path / "demo_cp.db")
        db.init_schema()
        brokers_repo.upsert_user(db, 1001, username="alice")

        # Binance Spot: close_position_rpc must NOT send reduceOnly; custom 4-digit symbol precision respected
        spot_reqs: list[dict[str, str]] = []

        def _spot_handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/api/v3/account":
                return httpx.Response(200, json={"balances": [{"asset": "USDT", "free": "500", "locked": "0"}]})
            if req.url.path == "/api/v3/ticker/bookTicker":
                return httpx.Response(200, json=[{"symbol": "SOLUSDT", "bidPrice": "150.12", "askPrice": "150.14"}])
            if req.url.path == "/api/v3/order":
                from urllib.parse import parse_qs

                q = {k: v[0] for k, v in parse_qs(req.url.query.decode()).items()}
                spot_reqs.append(q)
                return httpx.Response(200, json={"orderId": 77, "price": "150.13"})
            return httpx.Response(404)

        spot = CryptoExchangeAdapter(
            db=db, fsm=ExecutionFSM(), exchange="BINANCE", env="MAINNET", market_type="SPOT",
            api_key="k", api_secret="s", user_id=1001, connection_id="c_spot",
            transport=httpx.MockTransport(_spot_handler),
        )
        spot.symbol_specs["XRPUSDT"] = SymbolSpec(99, "XRPUSDT", digits=4, lot_size=10_000, min_volume=100, step_volume=10)
        assert spot._fmt_price("XRPUSDT", 0.54326) == "0.5433"
        assert spot._qty_str("SOLUSDT", 155) == "0.015"  # floored to step_volume=10
        assert spot._qty_str("BTCUSDT", 10_000) == "1"

        await spot.sync_account_state()
        spot._open_positions[1] = BrokerPosition(1, "s1", "SOLUSDT", 1, 1000, 150.0, 0.0, None)
        res_close = await spot.close_position_rpc(1)
        assert res_close["ok"] is True
        assert "reduceOnly" not in spot_reqs[0]
        await spot.stop_async()

        # Bybit Futures: hedge-mode positionIdx fallback on retCode 10001 + user_executions recorded
        bb_stop_calls: list[int] = []

        def _bb_handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/v5/account/wallet-balance":
                return httpx.Response(200, json={"retCode": 0, "result": {"list": [{"totalEquity": "1000", "totalWalletBalance": "1000"}]}})
            if req.url.path.startswith("/v5/position/list"):
                return httpx.Response(200, json={"retCode": 0, "result": {"list": [{"symbol": "BTCUSDT", "side": "Buy", "size": "0.1", "avgPrice": "95000", "positionIdx": 0}]}})
            if req.url.path.startswith("/v5/order/realtime") or req.url.path.startswith("/v5/market/tickers"):
                return httpx.Response(200, json={"retCode": 0, "result": {"list": []}})
            if req.url.path == "/v5/position/trading-stop":
                body = json.loads(req.content.decode())
                bb_stop_calls.append(int(body["positionIdx"]))
                if body["positionIdx"] == 0:
                    return httpx.Response(200, json={"retCode": 10001, "retMsg": "position idx not match position mode"})
                return httpx.Response(200, json={"retCode": 0, "retMsg": "OK"})
            if req.url.path == "/v5/order/create":
                return httpx.Response(200, json={"retCode": 0, "result": {"orderId": "bb-fill-1"}})
            return httpx.Response(404)

        bb = CryptoExchangeAdapter(
            db=db, fsm=ExecutionFSM(), exchange="BYBIT", env="TESTNET", market_type="FUTURES",
            api_key="k", api_secret="s", user_id=1001, connection_id="c_bb",
            transport=httpx.MockTransport(_bb_handler),
        )
        await bb.sync_account_state()
        pid = bb.get_open_positions()[0].broker_position_id
        ares = await bb.amend_sl_tp_rpc(pid, 94_000.0, 97_000.0)
        assert ares["ok"] is True
        assert bb_stop_calls == [0, 1]

        mres = await bb.submit_market_order_rpc(OrderRequest("bb-cid-1", "g1", "MANUAL", "BTCUSDT", 1, 100, 94_000.0))
        assert mres["ok"] is True
        assert len(brokers_repo.list_user_executions(db, 1001)) >= 1
        await bb.stop_async()
        db.close()

    asyncio.run(_run())


def test_probe_crypto_flatten_all_after_halt_executes_reduce_only_closes(tmp_path: Path) -> None:
    async def _run() -> None:
        db = Database(tmp_path / "demo_flatten.db")
        db.init_schema()
        orders: list[dict[str, str]] = []

        def _bn_handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/fapi/v2/account":
                return httpx.Response(200, json={"totalWalletBalance": "2000", "totalMarginBalance": "2000"})
            if req.url.path == "/fapi/v2/positionRisk":
                return httpx.Response(200, json=[
                    {"symbol": "BTCUSDT", "positionSide": "BOTH", "positionAmt": "0.10", "entryPrice": "95000"},
                    {"symbol": "ETHUSDT", "positionSide": "BOTH", "positionAmt": "-1.00", "entryPrice": "3000"},
                ])
            if req.url.path in ("/fapi/v1/openOrders", "/fapi/v1/ticker/bookTicker"):
                return httpx.Response(200, json=[])
            if req.url.path == "/fapi/v1/order":
                from urllib.parse import parse_qs

                q = {k: v[0] for k, v in parse_qs(req.url.query.decode()).items()}
                orders.append(q)
                return httpx.Response(200, json={"orderId": 200 + len(orders), "avgPrice": "95000"})
            return httpx.Response(404)

        bn = CryptoExchangeAdapter(
            db=db, fsm=ExecutionFSM(), exchange="BINANCE", env="TESTNET", market_type="FUTURES",
            api_key="k", api_secret="s", transport=httpx.MockTransport(_bn_handler),
        )
        await bn.sync_account_state()
        assert len(bn.get_open_positions()) == 2

        closed = bn.flatten_all()
        assert closed == 2
        assert bn.fsm.trading_enabled is False
        await asyncio.sleep(0.05)

        # Emergency FLATTEN_ALL must actually submit reduceOnly closing orders for ALL open positions with unique clientOrderIds
        assert len(orders) == 2
        assert all(o.get("reduceOnly") == "true" for o in orders)
        cids = [o.get("newClientOrderId") for o in orders]
        assert len(set(cids)) == 2
        await bn.stop_async()
        db.close()

    asyncio.run(_run())


def test_probe_session_manager_switch_failure_clears_disconnected_prev_db_state(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = _make_settings(tmp_path)
        db = Database(cfg.DB_PATH)
        db.init_schema()
        vault = SecretVault(cfg.BROKER_MASTER_KEY)
        brokers_repo.upsert_user(db, 1001, username="alice")

        c1 = brokers_repo.create_connection(
            db, vault, user_id=1001, broker_type="BINANCE", env="TESTNET", label="WorkingBN",
            account_mode="FUTURES", market_type="FUTURES", creds={"api_key": "k123456", "api_secret": "s123456"},
        )
        c2 = brokers_repo.create_connection(
            db, vault, user_id=1001, broker_type="BYBIT", env="TESTNET", label="FailingBB",
            account_mode="FUTURES", market_type="FUTURES", creds={"api_key": "k123456", "api_secret": "s123456"},
        )

        mgr = UserSessionManager(settings=cfg, db=db, vault=vault)
        with patch("brokers.session_manager.CryptoExchangeAdapter.start_async", new=AsyncMock(return_value=None)), \
             patch("brokers.session_manager.CryptoExchangeAdapter.stop_async", new=AsyncMock()):
            await mgr.activate_connection(1001, c1["id"])

        with patch("brokers.session_manager.CryptoExchangeAdapter.start_async", new=AsyncMock(side_effect=RuntimeError("bad key"))), \
             patch("brokers.session_manager.CryptoExchangeAdapter.stop_async", new=AsyncMock()):
            with pytest.raises(RuntimeError, match="bad key"):
                await mgr.activate_connection(1001, c2["id"])

        c1_after = brokers_repo.get_connection_for_user(db, vault, c1["id"], 1001)
        c2_after = brokers_repo.get_connection_for_user(db, vault, c2["id"], 1001)
        assert c2_after is not None and c2_after["status"] == "ERROR" and c2_after["is_active"] is False
        assert mgr.get_session(1001) is None
        assert c1_after is not None and c1_after["is_active"] is False
        db.close()

    asyncio.run(_run())
