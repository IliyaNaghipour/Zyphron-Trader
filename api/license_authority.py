"""FastAPI Genesis License Authority router + client heartbeat enforcement."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import logging
import platform
import secrets
import socket
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
import httpx
from pydantic import BaseModel, Field

from core.license_guard import (
    GENESIS_PUBLIC_KEY_B64,
    LicensePayload,
    compute_node_fingerprint,
    derive_public_key_b64,
    sign_license,
    token_sha256,
    verify_license_offline,
)
from storage import license_repo

log = logging.getLogger("zyphron.license")


class LicenseVerifyBody(BaseModel):
    license_key: str = Field(..., min_length=10, max_length=4096)
    node_id: str = Field(default="", max_length=64)
    hostname: str = Field(default="", max_length=128)
    app_domain: str = Field(default="", max_length=192)
    pip_env: str = Field(default="", max_length=32)
    app_version: str = Field(default="5.3.0", max_length=32)


class LicenseIssueBody(BaseModel):
    licensee: str = Field(..., min_length=2, max_length=128)
    tier: str = Field(default="STANDARD", max_length=32)
    allowed_hosts: list[str] = Field(default_factory=list)
    max_nodes: int = Field(default=1, ge=1, le=100)
    expires_days: int | None = Field(default=365, ge=1, le=3650)
    notes: str = Field(default="", max_length=500)


class LicenseRevokeBody(BaseModel):
    reason: str = Field(default="REVOKED_BY_OPERATOR", max_length=256)


def _extract_client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",", 1)[0].strip()[:64]
    if request.client and request.client.host:
        return request.client.host[:64]
    return ""


def _require_admin(claims: dict[str, Any], request: Request) -> None:
    admin_id = int(getattr(request.app.state, "admin_id", 0) or 0)
    uid = int(claims.get("user_id", 0) or 0)
    if claims.get("role") != "admin" and not (admin_id > 0 and uid == admin_id):
        raise HTTPException(status_code=403, detail="Admin privilege required")


def create_license_router(require_jwt: Callable[..., dict[str, Any]]) -> APIRouter:
    router = APIRouter(tags=["genesis-license"])

    @router.post("/api/v2/license/verify")
    async def verify_license_endpoint(body: LicenseVerifyBody, request: Request) -> dict[str, Any]:
        checked_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        cfg = request.app.state.settings
        pub_key = getattr(request.app.state, "genesis_public_key_b64", GENESIS_PUBLIC_KEY_B64)
        res = verify_license_offline(
            body.license_key,
            public_key_b64=pub_key,
            current_host=body.app_domain,
        )
        if not res.valid or res.payload is None:
            return {
                "authorized": False,
                "status": "DENIED",
                "reason": res.reason,
                "checked_at_utc": checked_at,
                "next_heartbeat_sec": int(cfg.LICENSE_HEARTBEAT_INTERVAL_SEC),
            }

        db = request.app.state.db
        pl = res.payload
        grant = license_repo.get_grant(db, pl.license_id)
        if grant is None:
            return {
                "authorized": False,
                "status": "UNREGISTERED",
                "reason": "LICENSE_NOT_REGISTERED",
                "license_id": pl.license_id,
                "checked_at_utc": checked_at,
                "next_heartbeat_sec": int(cfg.LICENSE_HEARTBEAT_INTERVAL_SEC),
            }

        client_ip = _extract_client_ip(request)
        node_id = body.node_id.strip() or f"anon-{client_ip or 'unknown'}"

        if grant["token_sha256"] != token_sha256(body.license_key):
            return {
                "authorized": False,
                "status": "DENIED",
                "reason": "TOKEN_HASH_MISMATCH",
                "license_id": pl.license_id,
                "checked_at_utc": checked_at,
                "next_heartbeat_sec": int(cfg.LICENSE_HEARTBEAT_INTERVAL_SEC),
            }

        if grant["status"] != "ACTIVE":
            license_repo.record_heartbeat(
                db,
                license_id=pl.license_id,
                node_id=node_id,
                hostname=body.hostname,
                app_domain=body.app_domain,
                pip_env=body.pip_env,
                app_version=body.app_version,
                client_ip=client_ip,
                last_status="DENIED_REVOKED",
            )
            return {
                "authorized": False,
                "status": grant["status"],
                "reason": grant.get("revoke_reason") or "LICENSE_REVOKED",
                "license_id": pl.license_id,
                "checked_at_utc": checked_at,
                "next_heartbeat_sec": int(cfg.LICENSE_HEARTBEAT_INTERVAL_SEC),
            }

        max_nodes = int(grant["max_nodes"])
        if not license_repo.has_node(db, pl.license_id, node_id):
            existing = license_repo.count_distinct_nodes(db, pl.license_id)
            if existing >= max_nodes:
                license_repo.record_heartbeat(
                    db,
                    license_id=pl.license_id,
                    node_id=node_id,
                    hostname=body.hostname,
                    app_domain=body.app_domain,
                    pip_env=body.pip_env,
                    app_version=body.app_version,
                    client_ip=client_ip,
                    last_status="DENIED_MAX_NODES",
                )
                return {
                    "authorized": False,
                    "status": "DENIED",
                    "reason": f"MAX_NODES_EXCEEDED ({existing}/{max_nodes})",
                    "license_id": pl.license_id,
                    "checked_at_utc": checked_at,
                    "next_heartbeat_sec": int(cfg.LICENSE_HEARTBEAT_INTERVAL_SEC),
                }

        license_repo.record_heartbeat(
            db,
            license_id=pl.license_id,
            node_id=node_id,
            hostname=body.hostname,
            app_domain=body.app_domain,
            pip_env=body.pip_env,
            app_version=body.app_version,
            client_ip=client_ip,
            last_status="AUTHORIZED",
        )
        return {
            "authorized": True,
            "status": "ACTIVE",
            "reason": "OK",
            "license_id": pl.license_id,
            "licensee": grant["licensee"],
            "tier": grant["tier"],
            "expires_at_utc": grant["expires_at_utc"],
            "checked_at_utc": checked_at,
            "next_heartbeat_sec": int(cfg.LICENSE_HEARTBEAT_INTERVAL_SEC),
        }

    @router.get("/api/v2/admin/licenses")
    async def admin_list_licenses(
        request: Request,
        claims: dict[str, Any] = Depends(require_jwt),
    ) -> dict[str, Any]:
        _require_admin(claims, request)
        grants = license_repo.list_grants_with_nodes(request.app.state.db)
        return {
            "authority_mode": request.app.state.settings.LICENSE_AUTHORITY_MODE,
            "total_grants": len(grants),
            "grants": grants,
        }

    @router.post("/api/v2/admin/licenses/issue")
    async def admin_issue_license(
        body: LicenseIssueBody,
        request: Request,
        claims: dict[str, Any] = Depends(require_jwt),
    ) -> dict[str, Any]:
        _require_admin(claims, request)
        cfg = request.app.state.settings
        if cfg.LICENSE_AUTHORITY_MODE != "AUTHORITY":
            raise HTTPException(status_code=403, detail="Node is not configured as Genesis AUTHORITY")
        priv_key = (cfg.ZYPHRON_GENESIS_PRIVATE_KEY_B64 or "").strip()
        if not priv_key:
            raise HTTPException(status_code=503, detail="ZYPHRON_GENESIS_PRIVATE_KEY_B64 not configured")

        expected_pub = getattr(request.app.state, "genesis_public_key_b64", GENESIS_PUBLIC_KEY_B64)
        if derive_public_key_b64(priv_key) != expected_pub:
            raise HTTPException(status_code=500, detail="Genesis private key does not match public key")

        now = datetime.now(timezone.utc)
        expires_iso = (
            (now + timedelta(days=int(body.expires_days))).isoformat().replace("+00:00", "Z")
            if body.expires_days is not None
            else None
        )
        license_id = f"ZYP-{secrets.token_hex(6).upper()}"
        payload = LicensePayload(
            license_id=license_id,
            licensee=body.licensee.strip(),
            tier=body.tier.strip().upper(),
            allowed_hosts=tuple(body.allowed_hosts),
            max_nodes=int(body.max_nodes),
            issued_at_utc=now.isoformat().replace("+00:00", "Z"),
            expires_at_utc=expires_iso,
            notes=body.notes.strip(),
        )
        token = sign_license(payload, priv_key)
        grant = license_repo.create_grant(
            request.app.state.db,
            license_id=license_id,
            licensee=payload.licensee,
            tier=payload.tier,
            allowed_hosts=list(payload.allowed_hosts),
            max_nodes=payload.max_nodes,
            issued_at_utc=payload.issued_at_utc,
            expires_at_utc=payload.expires_at_utc,
            token_sha256_hex=token_sha256(token),
            notes=payload.notes,
        )
        return {
            "license_id": license_id,
            "token": token,
            "grant": grant,
        }

    @router.post("/api/v2/admin/licenses/{license_id}/revoke")
    async def admin_revoke_license(
        license_id: str,
        body: LicenseRevokeBody,
        request: Request,
        claims: dict[str, Any] = Depends(require_jwt),
    ) -> dict[str, Any]:
        _require_admin(claims, request)
        ok = license_repo.revoke_grant(request.app.state.db, license_id, body.reason)
        if not ok:
            raise HTTPException(status_code=404, detail="License not found")
        return {"ok": True, "license_id": license_id, "status": "REVOKED", "reason": body.reason}

    @router.post("/api/v2/admin/licenses/{license_id}/reinstate")
    async def admin_reinstate_license(
        license_id: str,
        request: Request,
        claims: dict[str, Any] = Depends(require_jwt),
    ) -> dict[str, Any]:
        _require_admin(claims, request)
        ok = license_repo.reinstate_grant(request.app.state.db, license_id)
        if not ok:
            raise HTTPException(status_code=404, detail="License not found")
        return {"ok": True, "license_id": license_id, "status": "ACTIVE"}

    return router


async def verify_client_license_online(
    *,
    license_key: str,
    authority_url: str,
    app_domain: str,
    pip_env: str,
    app_version: str = "5.3.0",
    public_key_b64: str = GENESIS_PUBLIC_KEY_B64,
    timeout_sec: float = 12.0,
) -> tuple[bool, str, dict[str, Any]]:
    """Verify license locally with Ed25519 and remotely with the central Genesis Authority."""
    local = verify_license_offline(
        license_key,
        public_key_b64=public_key_b64,
        current_host=app_domain,
    )
    if not local.valid:
        return False, local.reason, {}

    body = {
        "license_key": license_key.strip(),
        "node_id": compute_node_fingerprint(app_domain),
        "hostname": f"{socket.gethostname()} ({platform.system()})",
        "app_domain": app_domain,
        "pip_env": pip_env,
        "app_version": app_version,
    }
    try:
        async with httpx.AsyncClient(timeout=timeout_sec) as client:
            resp = await client.post(authority_url, json=body)
        if resp.status_code >= 400:
            return False, f"AUTHORITY_HTTP_{resp.status_code}", {}
        data = resp.json()
        if not bool(data.get("authorized")):
            return False, str(data.get("reason") or "AUTHORITY_DENIED"), data
        return True, "OK", data
    except Exception as exc:
        return False, f"AUTHORITY_UNREACHABLE: {exc}", {}


async def run_license_heartbeat_loop(app: Any) -> None:
    """Periodic Genesis heartbeat for CLIENT nodes; locks node remotely if revoked."""
    cfg = app.state.settings
    interval = max(60, int(cfg.LICENSE_HEARTBEAT_INTERVAL_SEC))
    while True:
        await asyncio.sleep(interval)
        ok, reason, _ = await verify_client_license_online(
            license_key=cfg.ZYPHRON_LICENSE_KEY,
            authority_url=cfg.LICENSE_AUTHORITY_URL,
            app_domain=cfg.APP_DOMAIN,
            pip_env=cfg.PIP_ENV,
            public_key_b64=getattr(app.state, "genesis_public_key_b64", GENESIS_PUBLIC_KEY_B64),
        )
        if not ok:
            app.state.license_authorized = False
            app.state.license_error = reason
            log.error("Genesis license revoked or denied: %s — halting node.", reason)
        else:
            app.state.license_authorized = True
            app.state.license_error = None
