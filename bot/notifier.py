"""Separated Telegram notifications with deduplication, per-key cooldown, and flood guard."""
from __future__ import annotations

from collections import deque
import logging
import re
import time
from typing import Any, Optional

logger = logging.getLogger(__name__)

_NUM_RE = re.compile(r"\d+(?:\.\d+)?")


def _derive_health_dedupe_key(status: str) -> tuple[str, float]:
    """Return a stable dedupe key and cooldown window (seconds) for noisy health/error messages."""
    s = (status or "").strip()
    if "CRITICAL PROP GUARD BREACH" in s:
        return "prop_guard_breach", 600.0
    if "cTrader Order Error" in s:
        m = re.search(r"\[([A-Z0-9_]+)\]", s)
        code = m.group(1) if m else "GENERIC"
        return f"ctrader_order_err:{code}", 300.0
    if "cTrader Order Rejected" in s:
        m = re.search(r"\[([A-Z0-9_]+)\]", s)
        code = m.group(1) if m else "GENERIC"
        return f"ctrader_order_rej:{code}", 300.0
    if "cTrader disconnected" in s:
        return "ctrader_disconnected", 600.0
    if "cTrader handshake error" in s:
        return "ctrader_handshake_err", 600.0
    if "cTrader OAuth token invalidated" in s:
        return "ctrader_oauth_invalid", 900.0
    if "cTrader reconciled" in s:
        return "ctrader_reconciled", 180.0
    if "cTrader OAuth token rotated" in s:
        return "ctrader_oauth_rotated", 300.0
    if s.startswith("[PARTIAL_TP1]"):
        return f"partial_tp1:{_NUM_RE.sub('#', s)[:64]}", 300.0
    if "AUTO-TRADE REJECTED" in s:
        m = re.search(r"AUTO-TRADE REJECTED \[([^\]]+)\]", s)
        tag = m.group(1) if m else "GEN"
        return f"auto_trade_rej:{tag}", 300.0
    norm = _NUM_RE.sub("#", s)[:96]
    return f"health:{norm}", 300.0


class TelegramNotifier:
    def __init__(
        self,
        bot: Any = None,
        admin_id: int = 0,
        dedupe_window_sec: float = 300.0,
        max_per_minute: int = 12,
    ) -> None:
        self.bot = bot
        self.admin_id = admin_id
        self.dedupe_window_sec = max(0.0, float(dedupe_window_sec))
        self.max_per_minute = max(1, int(max_per_minute))
        self.sent_log: list[str] = []
        self._last_sent_by_key: dict[str, float] = {}
        self._suppressed_by_key: dict[str, int] = {}
        self._recent_ts: deque[float] = deque()

    def reset_rate_limit(self) -> None:
        self._last_sent_by_key.clear()
        self._suppressed_by_key.clear()
        self._recent_ts.clear()

    async def _send(
        self,
        text: str,
        *,
        dedupe_key: str | None = None,
        cooldown_sec: float | None = None,
        critical: bool = False,
    ) -> bool:
        now = time.monotonic()
        final_text = text

        if dedupe_key is not None:
            cd = self.dedupe_window_sec if cooldown_sec is None else max(0.0, float(cooldown_sec))
            last_ts = self._last_sent_by_key.get(dedupe_key)
            if last_ts is not None and (now - last_ts) < cd:
                self._suppressed_by_key[dedupe_key] = self._suppressed_by_key.get(dedupe_key, 0) + 1
                return False
            suppressed = self._suppressed_by_key.pop(dedupe_key, 0)
            if suppressed > 0:
                final_text = f"{text}\n(ℹ️ {suppressed} پیام تکراری مشابه سرکوب شد)"

        if not critical:
            while self._recent_ts and (now - self._recent_ts[0]) >= 60.0:
                self._recent_ts.popleft()
            if len(self._recent_ts) >= self.max_per_minute:
                if dedupe_key is not None:
                    self._suppressed_by_key[dedupe_key] = self._suppressed_by_key.get(dedupe_key, 0) + 1
                return False

        if dedupe_key is not None:
            self._last_sent_by_key[dedupe_key] = now
            # Prevent unbounded dict growth over long uptimes.
            if len(self._last_sent_by_key) > 512:
                cutoff = now - max(3600.0, self.dedupe_window_sec * 4.0)
                stale = [k for k, ts in self._last_sent_by_key.items() if ts < cutoff]
                for k in stale:
                    self._last_sent_by_key.pop(k, None)
                    self._suppressed_by_key.pop(k, None)

        self._recent_ts.append(now)
        self.sent_log.append(final_text)
        if self.bot is not None and self.admin_id:
            try:
                await self.bot.send_message(chat_id=self.admin_id, text=final_text)
            except Exception as exc:
                logger.warning("Telegram send_message failed: %s", exc)
                return False
        return True

    async def notify_signal(self, strategy_id: str, symbol: str, direction: int, entry: float, sl: float) -> None:
        side = "LONG (خرید)" if direction == 1 else "SHORT (فروش)"
        await self._send(
            f"📡 [SIGNAL] {strategy_id} | {symbol} | {side}\nورود: {entry:.2f} | SL: {sl:.2f}",
            critical=True,
        )

    async def notify_order_submitted(self, group_id: str, client_order_id: str, symbol: str, qty_cents: int) -> None:
        await self._send(
            f"🚀 [SUBMITTED] {group_id} ({client_order_id}) | {symbol} | حجم: {qty_cents}",
            critical=True,
        )

    async def notify_broker_fill(self, group_id: str, exec_type: str, price: float, net_pl: Optional[float] = None) -> None:
        extra = f" | سود/زیان: {net_pl:+.2f}$" if net_pl is not None else ""
        await self._send(
            f"✅ [FILL:{exec_type}] {group_id} @ {price:.2f}{extra}",
            critical=True,
        )

    async def notify_hedge_blocked(self, strategy_id: str, symbol: str, direction: int, reason: str, cancelled_pending: int = 0) -> None:
        side = "BUY" if direction == 1 else "SELL"
        extra = f"\n🧹 سفارش معوق خلاف‌جهت لغو شد: {cancelled_pending}" if cancelled_pending > 0 else ""
        await self._send(
            f"🛡️ [ANTI-HEDGE] {strategy_id} | {symbol} {side} مسدود شد\nعلت: {reason}{extra}",
            dedupe_key=f"hedge:{strategy_id}:{symbol}:{direction}:{reason}",
            cooldown_sec=600.0,
        )

    async def notify_risk_free(self, symbol: str, pos_id: int, new_sl: float, buffer_used: float, reason: str) -> None:
        await self._send(
            f"🔒 [RISK-FREE] {symbol} #{pos_id}\nSL -> {new_sl} (بافر واقعی: {buffer_used:.3f} | {reason})",
            dedupe_key=f"rf:{symbol}:{pos_id}:{reason}",
            cooldown_sec=300.0,
        )

    async def notify_drift(self, source: str, detail: str) -> None:
        await self._send(
            f"⚠️ [DRIFT] {source}: {detail}",
            dedupe_key=f"drift:{source}",
            cooldown_sec=600.0,
        )

    async def notify_health(self, status: str) -> None:
        key, cd = _derive_health_dedupe_key(status)
        await self._send(
            f"ℹ️ [HEALTH] {status}",
            dedupe_key=key,
            cooldown_sec=cd,
        )
