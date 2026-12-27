"""Multi-user self-service Broker Connection tests (Vault, Auth, cTrader OAuth state, Binance/Bybit, WS isolation)."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from api.auth_tma import create_session_jwt, verify_oauth_state_jwt
from api.server import create_app
from brokers.crypto_adapter import CryptoExchangeAdapter
from brokers.ctrader_oauth import OAuthTokenPair
from config.settings import Settings
from core.execution_fsm import ExecutionFSM
from storage import brokers_repo
from storage.crypto_vault import SecretVault, mask_secret
from storage.db import Database


def _signed_init_data(bot_token: str, user_id: int, username: str = "trader") -> str:
    payload = {
        "auth_date": str(int(time.time())),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "signature": "sig_v8_multi",
        "user": json.dumps(
            {"id": user_id, "first_name": f"User{user_id}", "username": username},
            separators=(",", ":"),
        ),
    }
    dcs = "\n".join(f"{k}={payload[k]}" for k in sorted(payload.keys()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    payload["hash"] = hmac.new(secret_key, dcs.encode(), hashlib.sha256).hexdigest()
    return urlencode(payload)


def _make_settings(tmp_path: Path, allow_public: bool = True) -> Settings:
    return Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "demo_multiuser.db"),
        APP_DOMAIN="zafroon.zyphron.ir",
        TELEGRAM_BOT_TOKEN="123456:TEST_BOT_TOKEN",
        TELEGRAM_ADMIN_ID="999000111",
        TELEGRAM_WEBHOOK_SECRET="whsec_" + ("a" * 32),
        BROKER_MASTER_KEY="test-master-key-32-bytes-minimum!",
        ALLOW_PUBLIC_USERS=allow_public,
    )


def test_secret_vault_roundtrip_and_masking() -> None:
    v1 = SecretVault("my-secret-passphrase")
    v2 = SecretVault("different-passphrase")
    blob = {"client_id": "app12345", "client_secret": "super_secret_xyz"}
    enc = v1.encrypt_json(blob)
    assert "super_secret_xyz" not in enc
    assert v1.decrypt_json(enc) == blob
    with pytest.raises(ValueError):
        v2.decrypt_json(enc)
    assert mask_secret("1234567890", 4).endswith("7890")
    assert mask_secret("ab", 4) == "••"


def test_brokers_repo_user_isolation(tmp_path: Path) -> None:
    db = Database(tmp_path / "demo_repo.db")
    db.init_schema()
    vault = SecretVault("repo-test-key")
    brokers_repo.upsert_user(db, 1001, username="alice", first_name="Alice")
    brokers_repo.upsert_user(db, 1002, username="bob", first_name="Bob")

    c1 = brokers_repo.create_connection(
        db,
        vault,
        user_id=1001,
        broker_type="CTRADER",
        env="DEMO",
        label="Alice cTrader",
        account_mode="HEDGING",
        market_type="FOREX",
        creds={"client_id": "cid_alice", "client_secret": "sec_alice"},
    )
    assert c1["masked_creds"]["client_secret"].endswith("lice")
    assert brokers_repo.list_connections_for_user(db, vault, 1002) == []
    assert brokers_repo.get_connection_for_user(db, vault, c1["id"], 1002) is None
    assert brokers_repo.delete_connection(db, c1["id"], 1002) is False
    assert brokers_repo.delete_connection(db, c1["id"], 1001) is True
    db.close()


def test_multiuser_auth_admin_gates_and_ctrader_self_service_flow(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path, allow_public=True)
    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)

    with TestClient(app) as client:
        # 1. Non-admin Telegram user logs in via /api/auth/tma
        init_u2 = _signed_init_data(cfg.TELEGRAM_BOT_TOKEN, 222333444, "bob_fx")
        r_login = client.post("/api/auth/tma", json={"init_data": init_u2})
        assert r_login.status_code == 200
        tok_u2 = r_login.json()["access_token"]
        assert r_login.json()["user"]["role"] == "user"
        hdr_u2 = {"Authorization": f"Bearer {tok_u2}"}

        # 2. User can access /api/status & /api/v2/brokers, but NOT admin-only heavy routes
        r_st = client.get("/api/status", headers=hdr_u2)
        assert r_st.status_code == 200
        assert r_st.json()["user_id"] == 222333444
        assert r_st.json()["broker_connected"] is False
        assert client.get("/api/v2/system/health-deep", headers=hdr_u2).status_code == 403
        assert client.post("/api/v2/learning/run", headers=hdr_u2).status_code == 403
        assert client.post("/api/v1/predictive/train", headers=hdr_u2).status_code == 403

        # 3. User creates personal cTrader connection with their Client ID + Secret
        r_ct = client.post(
            "/api/v2/brokers/ctrader",
            headers=hdr_u2,
            json={
                "label": "Bob IC Markets",
                "env": "DEMO",
                "client_id": "bob_cid_999",
                "client_secret": "bob_secret_888",
                "account_mode": "HEDGING",
            },
        )
        assert r_ct.status_code == 200
        conn_id = r_ct.json()["connection"]["id"]
        auth_url = r_ct.json()["authorize_url"]
        parsed_qs = parse_qs(urlparse(auth_url).query)
        assert parsed_qs["client_id"] == ["bob_cid_999"]
        state_tok = parsed_qs["state"][0]
        uid_s, cid_s = verify_oauth_state_jwt(state_tok, app.state.jwt_secret)
        assert uid_s == 222333444 and cid_s == conn_id

        # 4. Callback uses user's own client_id/client_secret and returns HTML confirmation
        pair = OAuthTokenPair("bob_acc_tok", "bob_ref_tok", 2_628_000, 9_999_999_999)
        with patch("api.server.exchange_code_for_tokens", new=AsyncMock(return_value=pair)) as mock_ex:
            r_cb = client.get(f"/ctrader/callback?code=code_bob&state={state_tok}")
            assert r_cb.status_code == 200
            assert "text/html" in r_cb.headers["content-type"]
            assert "cTrader Authorized" in r_cb.text
            mock_ex.assert_awaited_once()
            assert mock_ex.call_args.kwargs["client_id"] == "bob_cid_999"
            assert mock_ex.call_args.kwargs["client_secret"] == "bob_secret_888"

        # 5. Fetch cTrader accounts for this user's token
        fake_accounts = [
            {
                "ctid_trader_account_id": "778899",
                "trader_login": "9051234",
                "is_live": False,
                "broker_title": "IC Markets",
                "deposit_currency": "USD",
            }
        ]
        with patch("api.routes_brokers.fetch_ctrader_accounts", new=AsyncMock(return_value=fake_accounts)):
            r_accs = client.get(f"/api/v2/brokers/ctrader/{conn_id}/accounts", headers=hdr_u2)
        assert r_accs.status_code == 200
        assert r_accs.json()["accounts"][0]["ctid_trader_account_id"] == "778899"

        # 6. Select account & activate (mocking broker account verification & CTraderAdapter.start_async)
        with patch("api.routes_brokers.fetch_ctrader_accounts", new=AsyncMock(return_value=fake_accounts)), \
             patch("brokers.session_manager.CTraderAdapter.start_async", new=AsyncMock(return_value=None)):
            r_sel = client.post(
                f"/api/v2/brokers/ctrader/{conn_id}/select-account",
                headers=hdr_u2,
                json={"account_id": "778899", "broker_title": "IC Markets", "account_mode": "HEDGING", "activate": True},
            )
        assert r_sel.status_code == 200
        assert r_sel.json()["activated"] is True
        assert r_sel.json()["connection"]["account_id"] == "778899"

        # 7. Admin user (different JWT) does NOT see Bob's broker connection
        admin_tok = create_session_jwt(999000111, app.state.jwt_secret, role="admin")
        r_admin_list = client.get("/api/v2/brokers", headers={"Authorization": f"Bearer {admin_tok}"})
        assert r_admin_list.status_code == 200
        assert r_admin_list.json()["connections"] == []


def test_crypto_adapter_binance_and_bybit_verification_and_orders(tmp_path: Path) -> None:
    async def _run() -> None:
        db = Database(tmp_path / "demo_crypto.db")
        db.init_schema()
        fsm = ExecutionFSM()

        def _binance_handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/fapi/v2/account":
                assert req.headers.get("X-MBX-APIKEY") == "bn_key_123"
                assert "signature=" in str(req.url.query)
                return httpx.Response(200, json={"totalWalletBalance": "1250.50", "totalMarginBalance": "1260.00"})
            if req.url.path == "/fapi/v2/positionRisk":
                return httpx.Response(200, json=[])
            if req.url.path == "/fapi/v1/openOrders":
                return httpx.Response(200, json=[])
            if req.url.path == "/fapi/v1/ticker/bookTicker":
                return httpx.Response(200, json=[{"symbol": "BTCUSDT", "bidPrice": "95000.0", "askPrice": "95010.0"}])
            if req.url.path == "/fapi/v1/order":
                return httpx.Response(200, json={"orderId": 556677, "avgPrice": "95005.0"})
            return httpx.Response(404)

        bn = CryptoExchangeAdapter(
            db=db,
            fsm=fsm,
            exchange="BINANCE",
            env="TESTNET",
            market_type="FUTURES",
            api_key="bn_key_123",
            api_secret="bn_sec_456",
            transport=httpx.MockTransport(_binance_handler),
        )
        ver = await bn.verify_and_fetch_account()
        assert ver["ok"] is True and ver["equity"] == pytest.approx(1260.0)
        await bn.sync_account_state()
        assert fsm.trading_enabled is True
        from brokers.base import OrderRequest

        res = await bn.submit_market_order_rpc(
            OrderRequest("ord1", "g1", "MANUAL", "BTCUSDT", 1, 100, 94000.0, 96000.0)
        )
        assert res["ok"] is True and res["order_id"] == 556677
        await bn.stop_async()

        def _bybit_handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/v5/account/wallet-balance":
                assert req.headers.get("X-BAPI-API-KEY") == "bb_key_123"
                return httpx.Response(
                    200,
                    json={"retCode": 0, "result": {"list": [{"totalEquity": "840.25", "totalWalletBalance": "840.00"}]}},
                )
            return httpx.Response(200, json={"retCode": 0, "result": {"list": []}})

        bb = CryptoExchangeAdapter(
            db=db,
            fsm=ExecutionFSM(),
            exchange="BYBIT",
            env="TESTNET",
            market_type="FUTURES",
            api_key="bb_key_123",
            api_secret="bb_sec_456",
            transport=httpx.MockTransport(_bybit_handler),
        )
        ver_bb = await bb.verify_and_fetch_account()
        assert ver_bb["ok"] is True and ver_bb["equity"] == pytest.approx(840.25)
        await bb.stop_async()
        db.close()

    import asyncio

    asyncio.run(_run())


def test_ws_user_isolation_and_crypto_watchlist(tmp_path: Path) -> None:
    cfg = _make_settings(tmp_path, allow_public=True)
    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)

    with TestClient(app) as client:
        tok_u1 = create_session_jwt(111111, app.state.jwt_secret, role="user")
        tok_u2 = create_session_jwt(222222, app.state.jwt_secret, role="user")
        brokers_repo.upsert_user(app.state.db, 111111, username="u1", first_name="U1")
        brokers_repo.upsert_user(app.state.db, 222222, username="u2", first_name="U2")

        # User 2 connects Binance Testnet -> Watchlist includes Crypto group for User 2
        with patch("brokers.crypto_adapter.CryptoExchangeAdapter.verify_and_fetch_account", new=AsyncMock(return_value={"ok": True, "balance": 500.0, "equity": 500.0, "account_id": "bn-1"})), \
             patch("brokers.crypto_adapter.CryptoExchangeAdapter.start_async", new=AsyncMock(return_value=None)):
            r_cr = client.post(
                "/api/v2/brokers/crypto",
                headers={"Authorization": f"Bearer {tok_u2}"},
                json={"exchange": "BINANCE", "env": "TESTNET", "market_type": "FUTURES", "api_key": "k123456", "api_secret": "s123456", "activate": True},
            )
            assert r_cr.status_code == 200 and r_cr.json()["activated"] is True

        wl_u1 = client.get("/api/v2/watchlist", headers={"Authorization": f"Bearer {tok_u1}"}).json()
        wl_u2 = client.get("/api/v2/watchlist", headers={"Authorization": f"Bearer {tok_u2}"}).json()
        assert [g["name"] for g in wl_u1["groups"]] == ["Metals", "Forex"]
        assert [g["name"] for g in wl_u2["groups"]] == ["Metals", "Forex", "Crypto"]

        # Private WS positions update for user 222222 goes ONLY to user 222222
        with client.websocket_connect(f"/ws/live?token={tok_u1}") as ws1, client.websocket_connect(
            f"/ws/live?token={tok_u2}"
        ) as ws2:
            assert ws1.receive_json()["type"] == "hello"
            assert ws2.receive_json()["type"] == "hello"

            assert client.portal is not None
            client.portal.call(
                app.state.ws_hub.broadcast_positions_update,
                [{"symbol": "BTCUSDT"}],
                500.0,
                True,
                True,
                None,
                222222,
            )
            msg2 = ws2.receive_json()
            assert msg2["type"] == "positions_update" and msg2["payload"]["equity"] == 500.0
            ws1_obj = next(ws for ws, uid in app.state.ws_hub.client_users.items() if uid == 111111)
            client.portal.call(app.state.ws_hub.send_to, ws1_obj, {"type": "ping"})
            msg1 = ws1.receive_json()
            assert msg1["type"] == "ping"
