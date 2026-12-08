"""aiogram v3 Dispatcher locked to TELEGRAM_ADMIN_ID with 2-step 30s safety confirmations."""
from __future__ import annotations

import secrets
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware, Dispatcher, F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, TelegramObject, WebAppInfo


class AdminOnlyMiddleware(BaseMiddleware):
    """Rejects every Telegram update whose user.id != TELEGRAM_ADMIN_ID."""

    def __init__(self, admin_id: int) -> None:
        self.admin_id = admin_id

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        if user is None or int(user.id) != self.admin_id:
            return None
        return await handler(event, data)


@dataclass(slots=True)
class _PendingAction:
    action: str
    expires_at: float


class TwoStepConfirmManager:
    """30-second one-time confirmation gate for PAUSE_NEW_ENTRIES, SHADOW_ONLY, RISK_CHANGE, FLATTEN_ALL."""

    ALLOWED_ACTIONS = {"PAUSE_NEW_ENTRIES", "SHADOW_ONLY", "RISK_CHANGE", "FLATTEN_ALL"}

    def __init__(self, ttl_sec: float = 30.0) -> None:
        self.ttl_sec = ttl_sec
        self._tokens: dict[str, _PendingAction] = {}

    def create(self, action: str, now: float | None = None) -> str:
        if action not in self.ALLOWED_ACTIONS:
            raise ValueError(f"Unsupported action: {action}")
        t = now if now is not None else time.monotonic()
        token = secrets.token_hex(6)
        self._tokens[token] = _PendingAction(action=action, expires_at=t + self.ttl_sec)
        return token

    def confirm(self, token: str, now: float | None = None) -> str | None:
        t = now if now is not None else time.monotonic()
        pending = self._tokens.pop(token, None)
        if pending is None or t > pending.expires_at:
            return None
        return pending.action


def build_dispatcher(
    admin_id: int,
    webapp_url: str,
    confirm_mgr: TwoStepConfirmManager | None = None,
    state_ref: dict[str, Any] | None = None,
) -> Dispatcher:
    dp = Dispatcher()
    mgr = confirm_mgr or TwoStepConfirmManager()
    state = state_ref if state_ref is not None else {"paused": False, "shadow": False}

    router = Router()
    router.message.middleware(AdminOnlyMiddleware(admin_id))
    router.callback_query.middleware(AdminOnlyMiddleware(admin_id))

    @router.message(Command("start"))
    async def cmd_start(msg: Message) -> None:
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="Open PIP 5.3 Terminal", web_app=WebAppInfo(url=webapp_url))]
            ]
        )
        await msg.answer("PIP Core 5.3 ready.", reply_markup=kb)

    @router.message(Command("status"))
    async def cmd_status(msg: Message) -> None:
        await msg.answer(f"paused={state.get('paused', False)} shadow={state.get('shadow', False)}")

    @router.message(Command("stats"))
    async def cmd_stats(msg: Message) -> None:
        await msg.answer("Stats endpoint active. Open Mini App for full Net P/L & Drawdown breakdown.")

    @router.message(Command("mtf"))
    async def cmd_mtf(msg: Message) -> None:
        await msg.answer("7TF Matrix: 1m | 5m | 15m | 1H | 4H | 1D | 1M")

    async def _ask_confirm(msg: Message, action: str, label: str) -> None:
        tok = mgr.create(action)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text=f"Confirm {label} (30s)", callback_data=f"cfm:{tok}")]]
        )
        await msg.answer(f"2-Step Confirmation required for {action}:", reply_markup=kb)

    @router.message(Command("pause"))
    async def cmd_pause(msg: Message) -> None:
        await _ask_confirm(msg, "PAUSE_NEW_ENTRIES", "PAUSE")

    @router.message(Command("shadow"))
    async def cmd_shadow(msg: Message) -> None:
        await _ask_confirm(msg, "SHADOW_ONLY", "SHADOW")

    @router.message(Command("flatten"))
    async def cmd_flatten(msg: Message) -> None:
        await _ask_confirm(msg, "FLATTEN_ALL", "FLATTEN ALL")

    @router.callback_query(F.data.startswith("cfm:"))
    async def on_confirm(cb: CallbackQuery) -> None:
        tok = (cb.data or "").split(":", 1)[1]
        action = mgr.confirm(tok)
        if action is None:
            await cb.answer("Expired or invalid confirmation.", show_alert=True)
            return
        if action == "PAUSE_NEW_ENTRIES":
            state["paused"] = True
        elif action == "SHADOW_ONLY":
            state["shadow"] = True
        elif action == "FLATTEN_ALL":
            state["flatten_requested"] = True
        await cb.answer(f"Executed: {action}", show_alert=True)

    dp.include_router(router)
    return dp
