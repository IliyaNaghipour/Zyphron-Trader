"""Separated Telegram notifications: Signal / Submitted / Broker Fill / Drift / Health."""
from __future__ import annotations

from typing import Any, Optional


class TelegramNotifier:
    def __init__(self, bot: Any = None, admin_id: int = 0) -> None:
        self.bot = bot
        self.admin_id = admin_id
        self.sent_log: list[str] = []

    async def _send(self, text: str) -> None:
        self.sent_log.append(text)
        if self.bot is not None and self.admin_id:
            await self.bot.send_message(chat_id=self.admin_id, text=text)

    async def notify_signal(self, strategy_id: str, symbol: str, direction: int, entry: float, sl: float) -> None:
        side = "LONG (خرید)" if direction == 1 else "SHORT (فروش)"
        await self._send(f"📡 [SIGNAL] {strategy_id} | {symbol} | {side}\nورود: {entry:.2f} | SL: {sl:.2f}")

    async def notify_order_submitted(self, group_id: str, client_order_id: str, symbol: str, qty_cents: int) -> None:
        await self._send(f"🚀 [SUBMITTED] {group_id} ({client_order_id}) | {symbol} | حجم: {qty_cents}")

    async def notify_broker_fill(self, group_id: str, exec_type: str, price: float, net_pl: Optional[float] = None) -> None:
        extra = f" | سود/زیان: {net_pl:+.2f}$" if net_pl is not None else ""
        await self._send(f"✅ [FILL:{exec_type}] {group_id} @ {price:.2f}{extra}")

    async def notify_hedge_blocked(self, strategy_id: str, symbol: str, direction: int, reason: str, cancelled_pending: int = 0) -> None:
        side = "BUY" if direction == 1 else "SELL"
        extra = f"\n🧹 سفارش معوق خلاف‌جهت لغو شد: {cancelled_pending}" if cancelled_pending > 0 else ""
        await self._send(f"🛡️ [ANTI-HEDGE] {strategy_id} | {symbol} {side} مسدود شد\nعلت: {reason}{extra}")

    async def notify_risk_free(self, symbol: str, pos_id: int, new_sl: float, buffer_used: float, reason: str) -> None:
        await self._send(f"🔒 [RISK-FREE] {symbol} #{pos_id}\nSL -> {new_sl} (بافر واقعی: {buffer_used:.3f} | {reason})")

    async def notify_drift(self, source: str, detail: str) -> None:
        await self._send(f"⚠️ [DRIFT] {source}: {detail}")

    async def notify_health(self, status: str) -> None:
        await self._send(f"ℹ️ [HEALTH] {status}")
