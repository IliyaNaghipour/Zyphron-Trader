"""cTrader OAuth 2.0 URL builder, <60s code exchange, and atomic 20-day token rotation."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Optional
from urllib.parse import urlencode

import httpx

from storage import brokers_repo
from storage import repositories as repo
from storage.crypto_vault import SecretVault
from storage.db import Database

CTRADER_AUTH_URL = "https://id.ctrader.com/my/settings/openapi/grantingaccess/"
CTRADER_TOKEN_URL = "https://openapi.ctrader.com/apps/token"
DEFAULT_EXPIRES_IN_SEC = 2_628_000  # ~30 days


@dataclass(slots=True)
class OAuthTokenPair:
    access_token: str
    refresh_token: str
    expires_in: int
    expires_at_utc: int


def build_authorize_url(
    client_id: str,
    redirect_uri: str,
    scope: str = "trading",
    state: str | None = None,
) -> str:
    """Build cTrader OAuth consent URL (redirect_uri must be in 2nd row of cTrader portal)."""
    params: dict[str, str] = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": scope,
        "product": "web",
    }
    if state:
        params["state"] = state
    qs = urlencode(params)
    return f"{CTRADER_AUTH_URL}?{qs}"


async def exchange_code_for_tokens(
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    code: str,
    timeout: float = 15.0,
) -> OAuthTokenPair:
    """Exchange short-lived (<60s) authorization code for access + refresh token pair."""
    params = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "client_secret": client_secret,
    }
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.get(CTRADER_TOKEN_URL, params=params)
        resp.raise_for_status()
        payload: dict[str, Any] = resp.json()

    if payload.get("errorCode"):
        raise ValueError(f"cTrader OAuth error {payload.get('errorCode')}: {payload.get('description', '')}")
    access = str(payload.get("accessToken") or payload.get("access_token") or "")
    refresh = str(payload.get("refreshToken") or payload.get("refresh_token") or "")
    if not access or not refresh:
        raise ValueError("cTrader OAuth response missing accessToken or refreshToken")
    expires_in = int(payload.get("expiresIn") or payload.get("expires_in") or DEFAULT_EXPIRES_IN_SEC)
    expires_at = int(time.time()) + expires_in
    return OAuthTokenPair(
        access_token=access,
        refresh_token=refresh,
        expires_in=expires_in,
        expires_at_utc=expires_at,
    )


class OAuthTokenManager:
    """Manages atomic SQLite storage and 20-day rotation schedule for cTrader OAuth tokens.

    Supports both legacy global env-keyed tokens (`oauth_tokens` table) and per-user
    encrypted connection tokens (`broker_connections` table when `connection_id` is set).
    """

    def __init__(
        self,
        db: Database,
        env: str,
        connection_id: str | None = None,
        user_id: int | None = None,
        vault: SecretVault | None = None,
    ) -> None:
        self.db = db
        self.env = env
        self.connection_id = connection_id
        self.user_id = user_id
        self.vault = vault

    def load(self) -> Optional[dict[str, Any]]:
        if self.connection_id and self.vault is not None:
            conn = brokers_repo.load_connection_secrets(self.db, self.vault, self.connection_id, self.user_id)
            if conn and conn.get("tokens"):
                return dict(conn["tokens"])
            return None
        return repo.get_oauth_tokens(self.db, self.env)

    def save_atomic(
        self,
        access_token: str,
        refresh_token: str,
        expires_in: int = DEFAULT_EXPIRES_IN_SEC,
        now_utc: int | None = None,
    ) -> int:
        now = int(time.time()) if now_utc is None else int(now_utc)
        expires_at = now + int(expires_in)
        if self.connection_id and self.user_id is not None and self.vault is not None:
            brokers_repo.save_ctrader_tokens(
                self.db,
                self.vault,
                self.connection_id,
                self.user_id,
                access_token,
                refresh_token,
                expires_at,
            )
            return expires_at
        repo.upsert_oauth_tokens(self.db, self.env, access_token, refresh_token, expires_at)
        return expires_at

    def needs_refresh(
        self,
        now_utc: int | None = None,
        refresh_interval_sec: int = 20 * 86_400,
        min_remaining_sec: int = 5 * 86_400,
    ) -> bool:
        tok = self.load()
        if not tok:
            return False
        now = int(time.time()) if now_utc is None else int(now_utc)
        updated_at = int(tok.get("updated_at_utc", now))
        expires_at = int(tok["expires_at_utc"])
        if now - updated_at >= refresh_interval_sec:
            return True
        return expires_at - now <= min_remaining_sec

    def days_remaining(self, now_utc: int | None = None) -> Optional[float]:
        tok = self.load()
        if not tok:
            return None
        now = int(time.time()) if now_utc is None else int(now_utc)
        return round((int(tok["expires_at_utc"]) - now) / 86_400.0, 2)
