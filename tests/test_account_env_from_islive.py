"""Phase 1 TDD (RED -> GREEN): cTrader account env MUST be derived from broker is_live, never client body."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

import api.routes_brokers as routes_brokers
from api.auth_tma import create_session_jwt
from api.server import create_app
from config.settings import Settings
from storage import brokers_repo


def test_select_account_derives_env_from_broker_islive(tmp_path: Path, monkeypatch) -> None:
    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "demo_islive.db"),
        TELEGRAM_ADMIN_ID="999",
        TELEGRAM_WEBHOOK_SECRET="test-webhook-secret-32-bytes-min!",
        JWT_SECRET="test-jwt-secret-32-bytes-minimum!",
        BROKER_MASTER_KEY="test-broker-master-key-32-bytes!",
    )
    app = create_app(settings=cfg, enable_live_feed=False)
    tok = create_session_jwt(999, cfg.JWT_SECRET, ttl_sec=600, role="admin")
    hdr = {"Authorization": f"Bearer {tok}"}

    monkeypatch.setattr(
        routes_brokers,
        "fetch_ctrader_accounts",
        AsyncMock(
            return_value=[
                {
                    "ctid_trader_account_id": "555001",
                    "trader_login": "9001",
                    "is_live": True,
                    "broker_title": "IC Markets",
                    "deposit_currency": "USD",
                }
            ]
        ),
    )

    with TestClient(app) as client:
        brokers_repo.upsert_user(app.state.db, 999, role="admin", is_approved=True)
        conn = brokers_repo.create_connection(
            app.state.db,
            app.state.vault,
            user_id=999,
            broker_type="CTRADER",
            env="DEMO",
            label="Test cTrader",
            account_mode="HEDGING",
            market_type="FOREX",
            creds={"client_id": "cid123", "client_secret": "csec123"},
        )
        brokers_repo.save_ctrader_tokens(app.state.db, app.state.vault, conn["id"], 999, "acc_tok", "ref_tok", 2_000_000_000)

        # Spoofing DEMO for a LIVE account must fail 400 ENV_MISMATCH
        r_spoof = client.post(
            f"/api/v2/brokers/ctrader/{conn['id']}/select-account",
            headers=hdr,
            json={"account_id": "555001", "env": "DEMO", "activate": False},
        )
        assert r_spoof.status_code == 400, r_spoof.text
        assert "ENV_MISMATCH" in r_spoof.text

        # Account ID not owned by this OAuth token must fail 403
        r_foreign = client.post(
            f"/api/v2/brokers/ctrader/{conn['id']}/select-account",
            headers=hdr,
            json={"account_id": "999999", "activate": False},
        )
        assert r_foreign.status_code == 403, r_foreign.text

        # Omitting env derives LIVE strictly from broker is_live=True
        r_ok = client.post(
            f"/api/v2/brokers/ctrader/{conn['id']}/select-account",
            headers=hdr,
            json={"account_id": "555001", "activate": False},
        )
        assert r_ok.status_code == 200, r_ok.text
        assert r_ok.json()["connection"]["env"] == "LIVE"
