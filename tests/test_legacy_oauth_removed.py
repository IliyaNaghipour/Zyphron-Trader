"""Phase 1 TDD (RED -> GREEN): Legacy OAuth without signed state MUST be rejected/removed."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

import api.server as server_mod
from api.auth_tma import create_session_jwt
from api.server import create_app
from config.settings import Settings


def test_legacy_oauth_callback_without_state_rejected(tmp_path: Path, monkeypatch) -> None:
    exch_mock = AsyncMock()
    monkeypatch.setattr(server_mod, "exchange_code_for_tokens", exch_mock)

    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "demo_oauth.db"),
        TELEGRAM_ADMIN_ID="999",
        TELEGRAM_WEBHOOK_SECRET="test-webhook-secret-32-bytes-min!",
        JWT_SECRET="test-jwt-secret-32-bytes-minimum!",
        BROKER_MASTER_KEY="test-broker-master-key-32-bytes!",
        CTRADER_CLIENT_ID="cid_test",
        CTRADER_CLIENT_SECRET="csec_test",
    )
    app = create_app(settings=cfg, enable_live_feed=False)
    tok = create_session_jwt(999, cfg.JWT_SECRET, ttl_sec=600, role="admin")
    hdr = {"Authorization": f"Bearer {tok}"}

    with TestClient(app) as client:
        r_no_state = client.get("/ctrader/callback?code=attacker_code")
        assert r_no_state.status_code == 400, r_no_state.text
        assert exch_mock.await_count == 0

        r_forged = client.get("/ctrader/callback?code=attacker_code&state=forged.jwt.token")
        assert r_forged.status_code == 400, r_forged.text
        assert exch_mock.await_count == 0

        r_legacy_url = client.get("/api/ctrader/auth-url", headers=hdr)
        assert r_legacy_url.status_code == 410, r_legacy_url.text
