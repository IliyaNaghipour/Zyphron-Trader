"""Tests for ZyphronTrade Genesis License Authority and Ed25519 runtime gate."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from api.license_authority import create_license_router
from api.server import create_app
from config.settings import Settings
from core.license_guard import (
    GENESIS_PUBLIC_KEY_B64,
    LicensePayload,
    derive_public_key_b64,
    generate_ed25519_keypair,
    sign_license,
    token_sha256,
    verify_license_offline,
)
from storage.db import Database
from storage import license_repo


def test_ed25519_sign_verify_and_tamper_detection() -> None:
    priv, pub = generate_ed25519_keypair()
    assert derive_public_key_b64(priv) == pub

    now = datetime(2027, 1, 1, 12, 0, tzinfo=timezone.utc)
    payload = LicensePayload(
        license_id="ZYP-TEST0001",
        licensee="Alice Trading Desk",
        tier="PRO",
        allowed_hosts=("alice.example.com", "*.zyphron.ir"),
        max_nodes=2,
        issued_at_utc=now.isoformat().replace("+00:00", "Z"),
        expires_at_utc=(now + timedelta(days=30)).isoformat().replace("+00:00", "Z"),
        notes="test grant",
    )
    tok = sign_license(payload, priv)

    ok = verify_license_offline(tok, public_key_b64=pub, current_host="alice.example.com", now_utc=now)
    assert ok.valid is True
    assert ok.reason == "OK"
    assert ok.payload is not None and ok.payload.license_id == "ZYP-TEST0001"

    ok_sub = verify_license_offline(tok, public_key_b64=pub, current_host="node1.zyphron.ir", now_utc=now)
    assert ok_sub.valid is True

    bad_host = verify_license_offline(tok, public_key_b64=pub, current_host="evil.example.org", now_utc=now)
    assert bad_host.valid is False
    assert bad_host.reason == "HOST_NOT_ALLOWED"

    expired = verify_license_offline(
        tok,
        public_key_b64=pub,
        current_host="alice.example.com",
        now_utc=now + timedelta(days=31),
    )
    assert expired.valid is False
    assert expired.reason == "LICENSE_EXPIRED"

    _, wrong_pub = generate_ed25519_keypair()
    wrong_key = verify_license_offline(tok, public_key_b64=wrong_pub, current_host="alice.example.com", now_utc=now)
    assert wrong_key.valid is False
    assert wrong_key.reason == "INVALID_SIGNATURE"

    tampered = tok[:-2] + ("AA" if not tok.endswith("AA") else "BB")
    bad_sig = verify_license_offline(tampered, public_key_b64=pub, current_host="alice.example.com", now_utc=now)
    assert bad_sig.valid is False
    assert bad_sig.reason == "INVALID_SIGNATURE"


def _make_authority_app(tmp_path: Path) -> tuple[FastAPI, str, str, dict[str, str]]:
    priv, pub = generate_ed25519_keypair()
    db = Database(tmp_path / "authority_demo.db")
    db.init_schema()
    app = FastAPI()
    app.state.db = db
    app.state.admin_id = 1001
    app.state.genesis_public_key_b64 = pub
    app.state.settings = Settings(
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "authority_demo.db"),
        LICENSE_AUTHORITY_MODE="AUTHORITY",
        LICENSE_ENFORCE=True,
        ZYPHRON_GENESIS_PRIVATE_KEY_B64=priv,
    )
    role_box = {"role": "admin", "user_id": 1001}

    def _fake_jwt() -> dict:
        return dict(role_box)

    app.include_router(create_license_router(_fake_jwt))
    return app, priv, pub, role_box


def test_genesis_authority_lifecycle_and_node_monitoring(tmp_path: Path) -> None:
    app, priv, pub, role_box = _make_authority_app(tmp_path)
    client = TestClient(app)

    # Non-admin denied on admin endpoints
    role_box["role"] = "user"
    role_box["user_id"] = 2002
    assert client.get("/api/v2/admin/licenses").status_code == 403
    assert client.post("/api/v2/admin/licenses/issue", json={"licensee": "Bob"}).status_code == 403

    # Admin issues license
    role_box["role"] = "admin"
    role_box["user_id"] = 1001
    issue_resp = client.post(
        "/api/v2/admin/licenses/issue",
        json={"licensee": "Bob Server", "tier": "PRO", "allowed_hosts": ["bob.example.com"], "max_nodes": 1, "expires_days": 90},
    )
    assert issue_resp.status_code == 200, issue_resp.text
    issued = issue_resp.json()
    lic_id = issued["license_id"]
    token = issued["token"]

    # Unregistered valid-signature token rejected
    unreg_tok = sign_license(
        LicensePayload(license_id="ZYP-UNREG01", licensee="Ghost", allowed_hosts=(), max_nodes=1),
        priv,
    )
    r_unreg = client.post("/api/v2/license/verify", json={"license_key": unreg_tok, "node_id": "n0"})
    assert r_unreg.json()["authorized"] is False
    assert r_unreg.json()["reason"] == "LICENSE_NOT_REGISTERED"

    # Authorized node 1 succeeds & records heartbeat
    r_ok = client.post(
        "/api/v2/license/verify",
        json={
            "license_key": token,
            "node_id": "node-1",
            "hostname": "bob-vps",
            "app_domain": "bob.example.com",
            "pip_env": "DEMO",
        },
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["authorized"] is True
    assert r_ok.json()["license_id"] == lic_id

    # Second distinct node exceeds max_nodes=1
    r_max = client.post(
        "/api/v2/license/verify",
        json={
            "license_key": token,
            "node_id": "node-2",
            "hostname": "copycat-vps",
            "app_domain": "bob.example.com",
            "pip_env": "LIVE",
        },
    )
    assert r_max.json()["authorized"] is False
    assert "MAX_NODES_EXCEEDED" in r_max.json()["reason"]

    # Monitoring list shows both nodes
    listing = client.get("/api/v2/admin/licenses").json()
    assert listing["total_grants"] == 1
    grant = listing["grants"][0]
    assert grant["license_id"] == lic_id
    assert grant["active_nodes_count"] == 2
    statuses = {n["node_id"]: n["last_status"] for n in grant["nodes"]}
    assert statuses["node-1"] == "AUTHORIZED"
    assert statuses["node-2"] == "DENIED_MAX_NODES"

    # Revoke blocks node 1 immediately
    rev = client.post(f"/api/v2/admin/licenses/{lic_id}/revoke", json={"reason": "POLICY_VIOLATION"})
    assert rev.status_code == 200
    r_rev = client.post(
        "/api/v2/license/verify",
        json={"license_key": token, "node_id": "node-1", "app_domain": "bob.example.com"},
    )
    assert r_rev.json()["authorized"] is False
    assert r_rev.json()["reason"] == "POLICY_VIOLATION"

    # Reinstate restores node 1
    re = client.post(f"/api/v2/admin/licenses/{lic_id}/reinstate")
    assert re.status_code == 200
    r_re = client.post(
        "/api/v2/license/verify",
        json={"license_key": token, "node_id": "node-1", "app_domain": "bob.example.com"},
    )
    assert r_re.json()["authorized"] is True
    app.state.db.close()


def test_middleware_locks_routes_when_license_revoked(tmp_path: Path) -> None:
    cfg = Settings(
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "demo_locked.db"),
        BROKER_MASTER_KEY="x" * 24,
        JWT_SECRET="y" * 24,
    )
    app = create_app(cfg)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        app.state.license_authorized = False
        app.state.license_error = "LICENSE_REVOKED"
        assert client.get("/health").status_code == 200
        blocked = client.get("/api/v2/admin/licenses")
        assert blocked.status_code == 403
        assert blocked.json()["detail"] == "ZYPHRON_LICENSE_LOCKED"
        assert blocked.json()["reason"] == "LICENSE_REVOKED"


def test_embedded_genesis_public_key_is_valid_ed25519() -> None:
    res = verify_license_offline("", public_key_b64=GENESIS_PUBLIC_KEY_B64)
    assert res.valid is False
    assert res.reason == "MISSING_LICENSE_KEY"


def test_storage_grant_hash_roundtrip(tmp_path: Path) -> None:
    db = Database(tmp_path / "demo_store.db")
    db.init_schema()
    priv, _ = generate_ed25519_keypair()
    tok = sign_license(LicensePayload(license_id="ZYP-HASH01", licensee="StoreTest"), priv)
    grant = license_repo.create_grant(
        db,
        license_id="ZYP-HASH01",
        licensee="StoreTest",
        tier="STANDARD",
        allowed_hosts=[],
        max_nodes=1,
        issued_at_utc="2027-01-01T00:00:00Z",
        expires_at_utc=None,
        token_sha256_hex=token_sha256(tok),
    )
    assert grant["status"] == "ACTIVE"
    assert grant["token_sha256"] == token_sha256(tok)
    db.close()
