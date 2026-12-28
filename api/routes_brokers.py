"""Multi-user self-service Broker Connections API router (/api/v2/brokers)."""

from typing import Annotated, Any, Callable, Literal, Optional
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from api.auth_tma import create_oauth_state_jwt
from brokers.crypto_adapter import CryptoExchangeAdapter
from brokers.ctrader_adapter import fetch_ctrader_accounts
from brokers.ctrader_oauth import build_authorize_url
from storage import brokers_repo


class CTraderCreateRequest(BaseModel):
    connection_id: Optional[str] = None
    label: str = Field(default="My cTrader", min_length=1, max_length=60)
    env: Literal["DEMO", "LIVE"] = "DEMO"
    client_id: str = Field(min_length=4, max_length=200)
    client_secret: str = Field(min_length=4, max_length=300)
    account_mode: Literal["HEDGING", "NETTING"] = "HEDGING"


class CTraderSelectAccountRequest(BaseModel):
    account_id: str = Field(min_length=1, max_length=40)
    broker_title: str = Field(default="", max_length=120)
    account_mode: Literal["HEDGING", "NETTING"] = "HEDGING"
    env: Optional[Literal["DEMO", "LIVE"]] = None
    activate: bool = True


class CryptoCreateRequest(BaseModel):
    exchange: Literal["BINANCE", "BYBIT"]
    env: Literal["TESTNET", "MAINNET"] = "TESTNET"
    market_type: Literal["SPOT", "FUTURES"] = "FUTURES"
    label: str = Field(default="", max_length=60)
    api_key: str = Field(min_length=6, max_length=256)
    api_secret: str = Field(min_length=6, max_length=256)
    activate: bool = True


def _redirect_uri(request: Request) -> str:
    cfg = request.app.state.settings
    return cfg.CTRADER_REDIRECT_URI or f"https://{cfg.APP_DOMAIN}/ctrader/callback"


def create_brokers_router(require_jwt: Callable[..., dict]) -> APIRouter:
    router = APIRouter(prefix="/api/v2/brokers")

    @router.get("")
    async def list_brokers(
        request: Request,
        user: Annotated[dict, Depends(require_jwt)],
    ) -> dict[str, Any]:
        uid = int(user["user_id"])
        db = request.app.state.db
        vault = request.app.state.vault
        cfg = request.app.state.settings
        mgr = request.app.state.session_manager

        conns = brokers_repo.list_connections_for_user(db, vault, uid)
        sess = mgr.get_session(uid)
        active_id = sess.connection_id if sess is not None else None
        for c in conns:
            if sess is not None and c["id"] == sess.connection_id:
                c["live_connected"] = bool(getattr(sess.adapter, "connected", False))
                c["live_reconciled"] = bool(getattr(sess.adapter, "reconciled", False))
                c["live_equity"] = float(sess.adapter.get_equity()) if sess.adapter else None
                c["live_balance"] = (
                    float(sess.adapter.get_balance())
                    if (sess.adapter and hasattr(sess.adapter, "get_balance"))
                    else (float(getattr(sess.adapter, "balance", 0.0) or sess.adapter.get_equity()) if sess.adapter else None)
                )
            else:
                c["live_connected"] = False
                c["live_reconciled"] = False
                c["live_equity"] = None
                c["live_balance"] = None

        return {
            "connections": conns,
            "active_connection_id": active_id,
            "redirect_uri": _redirect_uri(request),
            "max_sessions": int(cfg.MAX_ACTIVE_BROKER_SESSIONS),
            "active_sessions_count": len(mgr.sessions),
        }

    @router.post("/ctrader")
    async def create_or_update_ctrader(
        request: Request,
        body: CTraderCreateRequest,
        user: Annotated[dict, Depends(require_jwt)],
    ) -> dict[str, Any]:
        uid = int(user["user_id"])
        db = request.app.state.db
        vault = request.app.state.vault
        jwt_secret = request.app.state.jwt_secret
        redir = _redirect_uri(request)

        creds = {
            "client_id": body.client_id.strip(),
            "client_secret": body.client_secret.strip(),
        }
        if body.connection_id:
            conn = brokers_repo.update_connection(
                db,
                vault,
                body.connection_id,
                uid,
                label=body.label.strip(),
                env=body.env,
                account_mode=body.account_mode,
                creds=creds,
                status="PENDING_AUTH",
                last_error=None,
            )
            if conn is None:
                raise HTTPException(status_code=404, detail="Connection not found")
        else:
            conn = brokers_repo.create_connection(
                db,
                vault,
                user_id=uid,
                broker_type="CTRADER",
                env=body.env,
                label=body.label.strip(),
                account_mode=body.account_mode,
                market_type="FOREX",
                creds=creds,
                status="PENDING_AUTH",
            )

        state_tok = create_oauth_state_jwt(uid, conn["id"], jwt_secret, ttl_sec=600)
        auth_url = build_authorize_url(creds["client_id"], redir, state=state_tok)
        return {
            "connection": conn,
            "authorize_url": auth_url,
            "redirect_uri": redir,
        }

    @router.get("/ctrader/{conn_id}/auth-url")
    async def refresh_ctrader_auth_url(
        request: Request,
        conn_id: str,
        user: Annotated[dict, Depends(require_jwt)],
    ) -> dict[str, Any]:
        uid = int(user["user_id"])
        db = request.app.state.db
        vault = request.app.state.vault
        jwt_secret = request.app.state.jwt_secret
        conn = brokers_repo.load_connection_secrets(db, vault, conn_id, uid)
        if conn is None or conn["broker_type"] != "CTRADER":
            raise HTTPException(status_code=404, detail="cTrader connection not found")
        redir = _redirect_uri(request)
        state_tok = create_oauth_state_jwt(uid, conn_id, jwt_secret, ttl_sec=600)
        auth_url = build_authorize_url(str(conn["creds"]["client_id"]), redir, state=state_tok)
        return {"authorize_url": auth_url, "redirect_uri": redir}

    @router.get("/ctrader/{conn_id}/accounts")
    async def list_ctrader_accounts(
        request: Request,
        conn_id: str,
        user: Annotated[dict, Depends(require_jwt)],
    ) -> dict[str, Any]:
        uid = int(user["user_id"])
        db = request.app.state.db
        vault = request.app.state.vault
        conn = brokers_repo.load_connection_secrets(db, vault, conn_id, uid)
        if conn is None or conn["broker_type"] != "CTRADER":
            raise HTTPException(status_code=404, detail="cTrader connection not found")
        tokens = conn.get("tokens")
        if not tokens or not tokens.get("access_token"):
            raise HTTPException(status_code=400, detail="OAuth authorization not completed yet")
        creds = conn["creds"]
        try:
            accounts = await fetch_ctrader_accounts(
                client_id=str(creds["client_id"]),
                client_secret=str(creds["client_secret"]),
                access_token=str(tokens["access_token"]),
                env=str(conn["env"]),
            )
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Failed to fetch cTrader accounts: {exc}") from exc
        return {"accounts": accounts}

    @router.post("/ctrader/{conn_id}/select-account")
    async def select_ctrader_account(
        request: Request,
        conn_id: str,
        body: CTraderSelectAccountRequest,
        user: Annotated[dict, Depends(require_jwt)],
    ) -> dict[str, Any]:
        uid = int(user["user_id"])
        db = request.app.state.db
        vault = request.app.state.vault
        mgr = request.app.state.session_manager

        conn = brokers_repo.load_connection_secrets(db, vault, conn_id, uid)
        if conn is None or conn["broker_type"] != "CTRADER":
            raise HTTPException(status_code=404, detail="cTrader connection not found")
        tokens = conn.get("tokens")
        if not tokens or not tokens.get("access_token"):
            raise HTTPException(status_code=400, detail="OAuth authorization not completed yet")

        target_account_id = body.account_id.strip()
        creds = conn.get("creds") or {}
        try:
            broker_accounts = await fetch_ctrader_accounts(
                client_id=str(creds.get("client_id") or ""),
                client_secret=str(creds.get("client_secret") or ""),
                access_token=str(tokens["access_token"]),
                env=str(conn["env"]),
            )
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Failed to verify cTrader account from broker: {exc}") from exc

        matched = next(
            (
                a for a in broker_accounts
                if str(a.get("ctid_trader_account_id") or "") == target_account_id
            ),
            None,
        )
        if matched is None:
            raise HTTPException(
                status_code=403,
                detail="Account not found on authorized cTrader token",
            )

        verified_env: Literal["DEMO", "LIVE"] = "LIVE" if bool(matched.get("is_live")) else "DEMO"
        if body.env is not None and body.env != verified_env:
            raise HTTPException(
                status_code=400,
                detail=f"ENV_MISMATCH: account is {verified_env}, not {body.env}",
            )

        broker_title = (body.broker_title or str(matched.get("broker_title") or "")).strip()
        updated = brokers_repo.update_connection(
            db,
            vault,
            conn_id,
            uid,
            env=verified_env,
            account_id=target_account_id,
            broker_title=broker_title,
            account_mode=body.account_mode,
            status="AUTHORIZED",
            last_error=None,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="cTrader connection not found")

        activated = False
        if body.activate:
            try:
                await mgr.activate_connection(uid, conn_id, skip_market_bootstrap=True)
                activated = True
                updated = brokers_repo.get_connection_for_user(db, vault, conn_id, uid) or updated
            except Exception as exc:
                raise HTTPException(status_code=502, detail=f"Account saved but connection failed: {exc}") from exc

        return {"connection": updated, "activated": activated}

    @router.post("/crypto")
    async def create_and_verify_crypto(
        request: Request,
        body: CryptoCreateRequest,
        user: Annotated[dict, Depends(require_jwt)],
    ) -> dict[str, Any]:
        uid = int(user["user_id"])
        db = request.app.state.db
        vault = request.app.state.vault
        mgr = request.app.state.session_manager
        from core.execution_fsm import ExecutionFSM

        probe = CryptoExchangeAdapter(
            db=db,
            fsm=ExecutionFSM(),
            exchange=body.exchange,
            env=body.env,
            market_type=body.market_type,
            api_key=body.api_key.strip(),
            api_secret=body.api_secret.strip(),
        )
        try:
            verify_res = await probe.verify_and_fetch_account()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            await probe.stop_async()

        label = body.label.strip() or f"{body.exchange.title()} {body.market_type.title()} ({body.env})"
        conn = brokers_repo.create_connection(
            db,
            vault,
            user_id=uid,
            broker_type=body.exchange,
            env=body.env,
            label=label,
            account_mode=body.market_type,
            market_type=body.market_type,
            creds={"api_key": body.api_key.strip(), "api_secret": body.api_secret.strip()},
            account_id=str(verify_res.get("account_id", "")),
            broker_title=f"{body.exchange} {body.market_type} ({body.env})",
            status="AUTHORIZED",
        )

        activated = False
        if body.activate:
            try:
                await mgr.activate_connection(uid, conn["id"], skip_market_bootstrap=True)
                activated = True
                conn = brokers_repo.get_connection_for_user(db, vault, conn["id"], uid) or conn
            except Exception as exc:
                raise HTTPException(status_code=502, detail=f"Saved credentials but activation failed: {exc}") from exc

        return {
            "connection": conn,
            "verification": verify_res,
            "activated": activated,
        }

    @router.post("/{conn_id}/activate")
    async def activate_broker(
        request: Request,
        conn_id: str,
        user: Annotated[dict, Depends(require_jwt)],
    ) -> dict[str, Any]:
        uid = int(user["user_id"])
        db = request.app.state.db
        vault = request.app.state.vault
        mgr = request.app.state.session_manager
        try:
            sess = await mgr.activate_connection(uid, conn_id, skip_market_bootstrap=True)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Activation failed: {exc}") from exc

        conn = brokers_repo.get_connection_for_user(db, vault, conn_id, uid)
        return {
            "ok": True,
            "connection": conn,
            "broker_type": sess.broker_type,
            "env": sess.env,
        }

    @router.post("/{conn_id}/probe")
    async def probe_broker(
        request: Request,
        conn_id: str,
        user: Annotated[dict, Depends(require_jwt)],
    ) -> dict[str, Any]:
        """Read-only connectivity, auth, and latency probe without placing any orders."""
        uid = int(user["user_id"])
        db = request.app.state.db
        vault = request.app.state.vault
        mgr = request.app.state.session_manager

        conn = brokers_repo.load_connection_secrets(db, vault, conn_id, uid)
        if conn is None:
            raise HTTPException(status_code=404, detail="Connection not found")

        meta = brokers_repo.get_connection_for_user(db, vault, conn_id, uid) or {}
        oauth_days = meta.get("oauth_days_remaining")
        broker_type = str(conn["broker_type"]).upper()
        env = str(conn["env"]).upper()
        creds = conn["creds"]
        sess = mgr.get_session(uid)
        is_active_sess = sess is not None and sess.connection_id == conn_id
        t0 = time.monotonic()

        if broker_type == "CTRADER":
            tokens = conn.get("tokens")
            if not tokens or not tokens.get("access_token"):
                return {
                    "ok": False,
                    "connection_id": conn_id,
                    "broker_type": broker_type,
                    "env": env,
                    "latency_ms": int((time.monotonic() - t0) * 1000),
                    "account_count": 0,
                    "connected": False,
                    "reconciled": False,
                    "oauth_days_remaining": oauth_days,
                    "detail": "OAuth authorization not completed yet",
                }
            try:
                accounts = await fetch_ctrader_accounts(
                    client_id=str(creds.get("client_id", "")),
                    client_secret=str(creds.get("client_secret", "")),
                    access_token=str(tokens["access_token"]),
                    env=env,
                    timeout=8.0,
                )
                latency_ms = int((time.monotonic() - t0) * 1000)
                bal = float(getattr(sess.adapter, "balance", 0.0)) if (is_active_sess and sess.adapter) else None
                eq = float(sess.adapter.get_equity()) if (is_active_sess and sess.adapter) else None
                return {
                    "ok": True,
                    "connection_id": conn_id,
                    "broker_type": broker_type,
                    "env": env,
                    "latency_ms": latency_ms,
                    "account_count": len(accounts),
                    "balance": bal,
                    "equity": eq,
                    "connected": bool(getattr(sess.adapter, "connected", False)) if is_active_sess else False,
                    "reconciled": bool(getattr(sess.adapter, "reconciled", False)) if is_active_sess else False,
                    "oauth_days_remaining": oauth_days,
                    "detail": f"Verified {len(accounts)} cTrader account(s)",
                }
            except Exception as exc:
                return {
                    "ok": False,
                    "connection_id": conn_id,
                    "broker_type": broker_type,
                    "env": env,
                    "latency_ms": int((time.monotonic() - t0) * 1000),
                    "connected": bool(getattr(sess.adapter, "connected", False)) if is_active_sess else False,
                    "reconciled": bool(getattr(sess.adapter, "reconciled", False)) if is_active_sess else False,
                    "oauth_days_remaining": oauth_days,
                    "detail": f"Probe failed: {exc}",
                }

        from core.execution_fsm import ExecutionFSM

        probe = CryptoExchangeAdapter(
            db=db,
            fsm=ExecutionFSM(),
            exchange=broker_type,  # type: ignore[arg-type]
            env=env,  # type: ignore[arg-type]
            market_type=str(conn["market_type"]).upper(),  # type: ignore[arg-type]
            api_key=str(creds.get("api_key", "")),
            api_secret=str(creds.get("api_secret", "")),
        )
        try:
            ver = await probe.verify_and_fetch_account()
            latency_ms = int((time.monotonic() - t0) * 1000)
            return {
                "ok": True,
                "connection_id": conn_id,
                "broker_type": broker_type,
                "env": env,
                "latency_ms": latency_ms,
                "account_count": 1,
                "balance": float(ver.get("balance", 0.0)),
                "equity": float(ver.get("equity", 0.0)),
                "connected": bool(getattr(sess.adapter, "connected", False)) if is_active_sess else True,
                "reconciled": bool(getattr(sess.adapter, "reconciled", False)) if is_active_sess else False,
                "oauth_days_remaining": None,
                "detail": f"{broker_type} {conn['market_type']} ({env}) authenticated",
            }
        except Exception as exc:
            return {
                "ok": False,
                "connection_id": conn_id,
                "broker_type": broker_type,
                "env": env,
                "latency_ms": int((time.monotonic() - t0) * 1000),
                "connected": bool(getattr(sess.adapter, "connected", False)) if is_active_sess else False,
                "reconciled": bool(getattr(sess.adapter, "reconciled", False)) if is_active_sess else False,
                "oauth_days_remaining": None,
                "detail": f"Probe failed: {exc}",
            }
        finally:
            await probe.stop_async()

    @router.post("/{conn_id}/disconnect")
    async def disconnect_broker(
        request: Request,
        conn_id: str,
        user: Annotated[dict, Depends(require_jwt)],
    ) -> dict[str, Any]:
        uid = int(user["user_id"])
        db = request.app.state.db
        vault = request.app.state.vault
        mgr = request.app.state.session_manager
        sess = mgr.get_session(uid)
        if sess is not None and sess.connection_id == conn_id:
            await mgr.disconnect_user(uid, mark_inactive_db=True)
        else:
            brokers_repo.update_connection(db, vault, conn_id, uid, status="DISCONNECTED")
        return {"ok": True}

    @router.delete("/{conn_id}")
    async def delete_broker(
        request: Request,
        conn_id: str,
        user: Annotated[dict, Depends(require_jwt)],
    ) -> dict[str, Any]:
        uid = int(user["user_id"])
        db = request.app.state.db
        mgr = request.app.state.session_manager
        sess = mgr.get_session(uid)
        if sess is not None and sess.connection_id == conn_id:
            await mgr.disconnect_user(uid, mark_inactive_db=True)
        deleted = brokers_repo.delete_connection(db, conn_id, uid)
        if not deleted:
            raise HTTPException(status_code=404, detail="Connection not found")
        return {"ok": True, "deleted_id": conn_id}

    return router
