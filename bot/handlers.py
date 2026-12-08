"""aiogram v3 Dispatcher locked to TELEGRAM_ADMIN_ID with real /chart, /mtf, /stats & 2-step safety."""
from __future__ import annotations

import secrets
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, ClassVar

import anyio
from aiogram import BaseMiddleware, Dispatcher, F, Router
from aiogram.filters import Command
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    TelegramObject,
    WebAppInfo,
)

from bot.chart_snapshot import render_chart_snapshot_png
from storage import repositories as repo
from storage.db import Database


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

    ALLOWED_ACTIONS: ClassVar[frozenset[str]] = frozenset({
        "PAUSE_NEW_ENTRIES",
        "SHADOW_ONLY",
        "RISK_CHANGE",
        "FLATTEN_ALL",
    })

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
    market_data: Any = None,
    db: Database | None = None,
    env_name: str = "DEMO",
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
        await msg.answer(
            "PIP Core 5.3 ready.\nCommands: /status /stats /mtf /chart /pause /shadow /flatten",
            reply_markup=kb,
        )

    @router.message(Command("status"))
    async def cmd_status(msg: Message) -> None:
        px = market_data.last_price() if market_data is not None else None
        reg = market_data.regime_name if market_data is not None else "N/A"
        await msg.answer(
            f"PIP Core 5.3 [{env_name}]\n"
            f"XAUUSD: {px}\n"
            f"Regime: {reg}\n"
            f"paused={state.get('paused', False)} | shadow={state.get('shadow', False)}"
        )

    @router.message(Command("stats"))
    async def cmd_stats(msg: Message) -> None:
        if market_data is None:
            await msg.answer("Market data not loaded.")
            return
        st = market_data.get_stats_payload()
        await msg.answer(
            f"S1 Stats (Net P/L | XAUUSD 15m)\n"
            f"Trades: {st['total_trades']} (W:{st['wins']} / L:{st['losses']})\n"
            f"WinRate: {st['win_rate_pct']}% | PF: {st['profit_factor']}\n"
            f"Net P/L: ${st['net_profit']} (Comm: ${st['commission']})\n"
            f"MaxDD: ${st['max_abs_dd']} ({st['max_pct_dd']}%)\n"
            f"OB: {st['ob_trades']} | 1-2-3: {st['x123_trades']}"
        )

    @router.message(Command("mtf"))
    async def cmd_mtf(msg: Message) -> None:
        if market_data is None:
            await msg.answer("Market data not loaded.")
            return
        mtf = market_data.get_mtf_payload()
        lines = [f"7TF Matrix ({mtf['symbol']}) | Regime: {mtf['regime']}"]
        for r in mtf["rows"]:
            if r["status"] == "READY":
                arrow = "▲" if r["trend"] == 1 else ("▼" if r["trend"] == -1 else "●")
                lines.append(f"{r['tf']:>3}: {arrow} | EMA {r['ema_dist_pct']:+.2f}% | ATR {r['atr']}")
            else:
                lines.append(f"{r['tf']:>3}: {r['status']}")
        await msg.answer("\n".join(lines))

    @router.message(Command("chart"))
    async def cmd_chart(msg: Message) -> None:
        if market_data is None:
            await msg.answer("Market data not loaded.")
            return
        bars, zones = market_data.get_snapshot_bars_and_zones(limit=80)
        if not bars:
            await msg.answer("No candles loaded yet.")
            return
        png = await anyio.to_thread.run_sync(render_chart_snapshot_png, bars, "XAUUSD 15m (PIP 5.3)", zones)
        await msg.answer_photo(
            photo=BufferedInputFile(png, filename="xauusd_15m.png"),
            caption=f"XAUUSD 15m | Regime: {market_data.regime_name} | Last: {market_data.last_price()}",
        )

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
            state["paused"] = not bool(state.get("paused", False))
        elif action == "SHADOW_ONLY":
            state["shadow"] = not bool(state.get("shadow", False))
        elif action == "FLATTEN_ALL":
            state["flatten_requested"] = True
        if db is not None:
            repo.set_state(db, "control_state", state)
        await cb.answer(f"Executed: {action}", show_alert=True)

    dp.include_router(router)
    return dp
