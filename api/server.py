"""Unified FastAPI + aiogram v3 Webhook + WebSocket + systemd sd_notify server."""
from __future__ import annotations

import asyncio
import os
import secrets
import socket
from contextlib import asynccontextmanager
from typing import Any, Optional

from aiogram import Bot, Dispatcher
from aiogram.types import Update
from fastapi import Depends, FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from api.auth_tma import create_session_jwt, verify_session_jwt, verify_telegram_init_data
from bot.handlers import build_dispatcher
from config.settings import Settings
from storage.db import Database


def sd_notify(payload: str) -> bool:
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return False
    if addr.startswith("@"):
        addr = "\0" + addr[1:]
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
        sock.connect(addr)
        sock.sendall(payload.encode("utf-8"))
    return True


class TmaAuthRequest(BaseModel):
    init_data: str


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    cfg = settings or Settings()
    admin_id = int(cfg.TELEGRAM_ADMIN_ID) if cfg.TELEGRAM_ADMIN_ID.isdigit() else 0
    jwt_secret = cfg.TELEGRAM_WEBHOOK_SECRET or cfg.TELEGRAM_BOT_TOKEN or "dev-secret-change-in-env"

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.ready = False
        app.state.settings = cfg
        app.state.db = Database(cfg.DB_PATH)
        app.state.db.init_schema()
        app.state.control_state = {"paused": False, "shadow": False}

        bot: Optional[Bot] = Bot(token=cfg.TELEGRAM_BOT_TOKEN) if cfg.TELEGRAM_BOT_TOKEN else None
        dp: Optional[Dispatcher] = (
            build_dispatcher(admin_id=admin_id, webapp_url=cfg.WEBAPP_URL or f"https://{cfg.APP_DOMAIN}", state_ref=app.state.control_state)
            if bot is not None
            else None
        )
        app.state.bot = bot
        app.state.dp = dp

        if bot is not None and cfg.APP_DOMAIN and cfg.TELEGRAM_WEBHOOK_SECRET:
            await bot.set_webhook(
                url=f"https://{cfg.APP_DOMAIN}/tg/webhook",
                secret_token=cfg.TELEGRAM_WEBHOOK_SECRET,
                drop_pending_updates=False,
            )

        app.state.ready = True
        sd_notify("READY=1")

        async def _watchdog() -> None:
            while True:
                sd_notify("WATCHDOG=1")
                await asyncio.sleep(15)

        wd_task = asyncio.create_task(_watchdog())
        try:
            yield
        finally:
            wd_task.cancel()
            if bot is not None:
                await bot.session.close()
            app.state.db.close()

    app = FastAPI(title="PIP Core 5.3", version="5.3.0", lifespan=lifespan)

    def _require_jwt(authorization: Optional[str] = Header(default=None)) -> dict:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Missing bearer token")
        token = authorization.split(" ", 1)[1].strip()
        try:
            return verify_session_jwt(token, jwt_secret, admin_id)
        except Exception as exc:
            raise HTTPException(status_code=401, detail=f"Invalid token: {exc}") from exc

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "env": cfg.PIP_ENV}

    @app.get("/ready")
    async def ready(request: Request) -> dict[str, Any]:
        if not getattr(request.app.state, "ready", False):
            raise HTTPException(status_code=503, detail="Reconciliation in progress")
        return {"ready": True, "env": cfg.PIP_ENV}

    @app.post("/tg/webhook")
    async def tg_webhook(
        request: Request,
        x_telegram_bot_api_secret_token: Optional[str] = Header(default=None),
    ) -> dict[str, bool]:
        expected = cfg.TELEGRAM_WEBHOOK_SECRET
        if not expected or not x_telegram_bot_api_secret_token or not secrets.compare_digest(
            x_telegram_bot_api_secret_token, expected
        ):
            raise HTTPException(status_code=403, detail="Invalid webhook secret")

        bot: Optional[Bot] = request.app.state.bot
        dp: Optional[Dispatcher] = request.app.state.dp
        if bot is None or dp is None:
            raise HTTPException(status_code=503, detail="Bot not configured")

        payload = await request.json()
        update = Update.model_validate(payload, context={"bot": bot})
        await dp.feed_update(bot, update)
        return {"ok": True}

    @app.post("/api/auth/tma")
    async def auth_tma(body: TmaAuthRequest) -> dict[str, Any]:
        try:
            user = verify_telegram_init_data(body.init_data, cfg.TELEGRAM_BOT_TOKEN, admin_id)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        token = create_session_jwt(int(user["id"]), jwt_secret, ttl_sec=900)
        return {"access_token": token, "token_type": "bearer", "expires_in": 900}

    @app.get("/api/status")
    async def api_status(_user: dict = Depends(_require_jwt)) -> dict[str, Any]:
        return {
            "env": cfg.PIP_ENV,
            "mode": cfg.STRATEGY_MODE,
            "ready": getattr(app.state, "ready", False),
            "control": getattr(app.state, "control_state", {}),
        }

    @app.websocket("/ws/live")
    async def ws_live(websocket: WebSocket, token: str = "") -> None:
        try:
            verify_session_jwt(token, jwt_secret, admin_id)
        except Exception:
            await websocket.close(code=4401)
            return
        await websocket.accept()
        try:
            await websocket.send_json({"type": "hello", "env": cfg.PIP_ENV})
            while True:
                await asyncio.sleep(5)
                await websocket.send_json({"type": "ping"})
        except WebSocketDisconnect:
            return

    return app


app = create_app()
