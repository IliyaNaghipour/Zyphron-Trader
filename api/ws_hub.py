"""WebSocket Hub for typed v2 real-time channels with per-user isolation for private broker events."""
from __future__ import annotations

import asyncio
import contextlib
from typing import Any

from fastapi import WebSocket


class WebSocketHub:
    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()
        self.client_users: dict[WebSocket, int] = {}
        self._locks: dict[WebSocket, asyncio.Lock] = {}

    def register(self, ws: WebSocket, user_id: int | None = None) -> None:
        self.clients.add(ws)
        if user_id is not None:
            self.client_users[ws] = int(user_id)
        self._locks.setdefault(ws, asyncio.Lock())

    def unregister(self, ws: WebSocket) -> None:
        self.clients.discard(ws)
        self.client_users.pop(ws, None)
        self._locks.pop(ws, None)

    async def send_to(self, ws: WebSocket, payload: dict[str, Any], timeout: float = 3.0) -> bool:
        lock = self._locks.setdefault(ws, asyncio.Lock())
        try:
            async with lock:
                if ws not in self.clients:
                    return False
                await asyncio.wait_for(ws.send_json(payload), timeout=timeout)
            return True
        except Exception:
            self.unregister(ws)
            with contextlib.suppress(Exception):
                await ws.close(code=1011)
            return False

    async def broadcast(self, payload: dict[str, Any]) -> None:
        targets = list(self.clients)
        if not targets:
            return
        await asyncio.gather(*(self.send_to(ws, payload) for ws in targets), return_exceptions=True)

    async def broadcast_to_user(self, user_id: int, payload: dict[str, Any]) -> None:
        targets = [ws for ws in list(self.clients) if self.client_users.get(ws) == int(user_id)]
        if not targets:
            return
        await asyncio.gather(*(self.send_to(ws, payload) for ws in targets), return_exceptions=True)

    async def broadcast_watchlist_tick(self, symbol: str, bid: float, ask: float, ts_sec: int) -> None:
        await self.broadcast({
            "type": "watchlist_tick",
            "payload": {"symbol": symbol, "bid": bid, "ask": ask, "ts": ts_sec},
        })

    async def broadcast_drawing_upsert(self, drawing: dict[str, Any]) -> None:
        await self.broadcast({
            "type": "drawing_upsert",
            "payload": {"drawing": drawing},
        })

    async def broadcast_drawing_delete(self, drawing_id: str, symbol: str) -> None:
        await self.broadcast({
            "type": "drawing_delete",
            "payload": {"id": drawing_id, "symbol": symbol},
        })

    async def broadcast_drawing_alert(self, drawing_id: str, symbol: str, price: float, label: str) -> None:
        await self.broadcast({
            "type": "drawing_alert",
            "payload": {"drawing_id": drawing_id, "symbol": symbol, "price": price, "label": label},
        })

    async def broadcast_strategy_mode_changed(self, strategy_id: str, mode: str) -> None:
        await self.broadcast({
            "type": "strategy_mode_changed",
            "payload": {"strategy_id": strategy_id, "mode": mode},
        })

    async def broadcast_positions_update(
        self,
        positions: list[dict[str, Any]],
        equity: float | None,
        broker_connected: bool,
        reconciled: bool,
        pending_orders: list[dict[str, Any]] | None = None,
        user_id: int | None = None,
        balance: float | None = None,
        unrealized_pnl: float | None = None,
        free_margin: float | None = None,
        used_margin: float | None = None,
    ) -> None:
        payload_inner: dict[str, Any] = {
            "positions": positions,
            "equity": equity,
            "broker_connected": broker_connected,
            "reconciled": reconciled,
            "pending_orders": pending_orders or [],
        }
        if balance is not None:
            payload_inner["balance"] = balance
        if unrealized_pnl is not None:
            payload_inner["unrealized_pnl"] = unrealized_pnl
        if free_margin is not None:
            payload_inner["free_margin"] = free_margin
        if used_margin is not None:
            payload_inner["used_margin"] = used_margin
        payload = {
            "type": "positions_update",
            "payload": payload_inner,
        }
        if user_id is not None:
            await self.broadcast_to_user(user_id, payload)
        else:
            await self.broadcast(payload)

    async def broadcast_order_error(self, code: str, description: str, user_id: int | None = None) -> None:
        payload = {
            "type": "order_error",
            "payload": {"code": code, "description": description},
        }
        if user_id is not None:
            await self.broadcast_to_user(user_id, payload)
        else:
            await self.broadcast(payload)

    async def broadcast_unified_status(self, evaluation: dict[str, Any]) -> None:
        await self.broadcast({
            "type": "unified_status",
            "payload": evaluation,
        })
