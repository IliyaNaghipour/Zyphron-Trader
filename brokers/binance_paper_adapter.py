"""Binance Vision (PAXGUSDT) live WebSocket fallback feed + Paper Demo BrokerAdapter."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from typing import Any, Callable, Optional

import aiohttp
import httpx

from bot.notifier import TelegramNotifier
from brokers.base import BrokerAdapter, BrokerPosition, OrderRequest
from config.settings import Settings
from core.execution_fsm import ExecutionFSM
from core.models import Bar
from storage import repositories as repo
from storage.db import Database

logger = logging.getLogger(__name__)

BINANCE_VISION_REST = "https://data-api.binance.vision/api/v3/klines"
BINANCE_VISION_WS = "wss://data-stream.binance.vision/stream?streams=paxgusdt@bookTicker/paxgusdt@kline_15m"


class BinancePaperAdapter(BrokerAdapter):
    """Live PAXGUSDT WebSocket feed + Paper Demo execution adapter (until cTrader OAuth is active)."""

    feed_source: str = "BINANCE_VISION_PAXGUSDT"

    def __init__(
        self,
        settings: Settings,
        db: Database,
        fsm: ExecutionFSM,
        notifier: Optional[TelegramNotifier] = None,
        initial_equity: float = 10_000.0,
        on_spot: Optional[Callable[[str, float, float, int], Any]] = None,
        on_bar_closed: Optional[Callable[[str, Bar], Any]] = None,
        on_bar_live: Optional[Callable[[str, Bar], Any]] = None,
        on_positions_changed: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.fsm = fsm
        self.notifier = notifier
        self.balance = float(initial_equity)
        self.equity = float(initial_equity)
        self.on_spot = on_spot
        self.on_bar_closed = on_bar_closed
        self.on_bar_live = on_bar_live
        self.on_positions_changed = on_positions_changed

        self.connected: bool = False
        self.reconciled: bool = False
        self.last_bid: float = 0.0
        self.last_ask: float = 0.0

        self._positions: dict[int, BrokerPosition] = {}
        self._pos_seq: int = 1000
        self._deal_seq: int = int(time.time() * 1000)
        self._ws_task: Optional[asyncio.Task[None]] = None
        self._stopped: bool = False
        self._last_live_bar_emit: float = 0.0
        self._seeded_kline_ts: int = 0

    async def fetch_recent_15m_bars(self, limit: int = 500) -> list[Bar]:
        """Bootstrap recent 15m PAXGUSDT klines from Binance Vision REST API."""
        params: dict[str, str | int] = {"symbol": "PAXGUSDT", "interval": "15m", "limit": limit}
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(BINANCE_VISION_REST, params=params)
            resp.raise_for_status()
            rows: list[list[Any]] = resp.json()
        return [
            Bar(
                ts_ms=int(r[0]),
                open=float(r[1]),
                high=float(r[2]),
                low=float(r[3]),
                close=float(r[4]),
                volume=float(r[5]),
                tf="15m",
            )
            for r in rows
        ]

    async def start_async(self, loop: Optional[asyncio.AbstractEventLoop] = None) -> None:
        _ = loop
        self._stopped = False
        self.reconcile()
        self.reconciled = True
        self.fsm.mark_reconciled()
        if self._ws_task is None or self._ws_task.done():
            self._ws_task = asyncio.create_task(self._ws_loop())

    async def stop_async(self) -> None:
        self._stopped = True
        if self._ws_task is not None and not self._ws_task.done():
            self._ws_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._ws_task
        self.disconnect()

    async def _ws_loop(self) -> None:
        backoff = 2.0
        while not self._stopped:
            try:
                async with (
                    aiohttp.ClientSession() as session,
                    session.ws_connect(BINANCE_VISION_WS, heartbeat=20.0) as ws,
                ):
                        self.connected = True
                        backoff = 2.0
                        async for msg in ws:
                            if self._stopped:
                                break
                            if msg.type == aiohttp.WSMsgType.TEXT:
                                self.handle_ws_payload(json.loads(msg.data))
                            elif msg.type in (aiohttp.WSMsgType.ERROR, aiohttp.WSMsgType.CLOSED):
                                break
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Binance Vision WS error: %s", exc)
            self.connected = False
            if not self._stopped:
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2.0, 30.0)

    def handle_ws_payload(self, payload: dict[str, Any]) -> None:
        """Process combined stream payload (bookTicker or kline_15m)."""
        stream = str(payload.get("stream", ""))
        data = payload.get("data", payload)
        if not isinstance(data, dict):
            return

        if "bookTicker" in stream or ("b" in data and "a" in data and "k" not in data):
            bid = float(data["b"])
            ask = float(data["a"])
            ts_ms = int(time.time() * 1000)
            self.last_bid = bid
            self.last_ask = ask
            self.connected = True
            if self.on_spot is not None:
                self.on_spot("XAUUSD", bid, ask, ts_ms)
            self._check_sl_tp_on_tick(bid, ask)
            return

        if "kline" in stream or "k" in data:
            k = data.get("k", data)
            bar = Bar(
                ts_ms=int(k["t"]),
                open=float(k["o"]),
                high=float(k["h"]),
                low=float(k["l"]),
                close=float(k["c"]),
                volume=float(k["v"]),
                tf="15m",
            )
            is_closed = bool(k.get("x", False))
            if is_closed:
                if self.on_bar_closed is not None:
                    self.on_bar_closed("XAUUSD", bar)
            else:
                # Seed forming candle once per bucket when bookTicker is active (prevents trade vs mid flicker)
                if self.last_bid > 0 and bar.ts_ms == self._seeded_kline_ts:
                    return
                self._seeded_kline_ts = bar.ts_ms
                now = time.monotonic()
                if self.on_bar_live is not None and (now - self._last_live_bar_emit >= 0.25 or self.last_bid > 0):
                    self._last_live_bar_emit = now
                    self.on_bar_live("XAUUSD", bar)

    def _check_sl_tp_on_tick(self, bid: float, ask: float) -> None:
        for pid, pos in list(self._positions.items()):
            if pos.direction == 1:
                if bid <= pos.stop_loss or (pos.take_profit is not None and bid >= pos.take_profit):
                    self.close_position(pid, None)
            else:
                if ask >= pos.stop_loss or (pos.take_profit is not None and ask <= pos.take_profit):
                    self.close_position(pid, None)

    def connect(self) -> None:
        self.connected = True

    def disconnect(self) -> None:
        self.connected = False
        self.reconciled = False
        self.fsm.halt_trading()

    def submit_order(self, req: OrderRequest) -> None:
        if not self.fsm.trading_enabled:
            raise RuntimeError("Trading gate locked until Startup Reconciliation completes")
        if self.last_bid <= 0 or self.last_ask <= 0:
            raise RuntimeError("No live quote available for paper fill")
        fill_price = self.last_ask if req.direction == 1 else self.last_bid
        self._pos_seq += 1
        pid = self._pos_seq
        pos = BrokerPosition(
            broker_position_id=pid,
            client_order_id=req.client_order_id,
            symbol=req.symbol,
            direction=req.direction,
            volume_cents=req.volume_cents,
            entry_price=fill_price,
            stop_loss=req.stop_loss,
            take_profit=req.take_profit,
            open_ts_ms=int(time.time() * 1000),
        )
        self._positions[pid] = pos
        self._deal_seq += 1
        repo.insert_execution(
            self.db,
            {
                "broker_deal_id": self._deal_seq,
                "position_group_id": None,
                "broker_position_id": pid,
                "client_order_id": req.client_order_id,
                "leg_tag": req.leg_tag,
                "trade_side": "BUY" if req.direction == 1 else "SELL",
                "exec_type": "ENTRY",
                "exec_price": fill_price,
                "volume_cents": req.volume_cents,
                "is_closing": 0,
                "gross_profit": 0.0,
                "commission": 0.0,
                "swap": 0.0,
                "pnl_conv_fee": 0.0,
                "net_profit": 0.0,
                "exec_ts_ms": int(time.time() * 1000),
                "is_orphan": 0,
            },
        )
        if self.on_positions_changed is not None:
            with contextlib.suppress(Exception):
                self.on_positions_changed()

    def cancel_order(self, client_order_id: str) -> None:
        _ = client_order_id

    def close_position(self, broker_position_id: int, volume_cents: Optional[int] = None) -> None:
        pos = self._positions.get(broker_position_id)
        if pos is None:
            return
        close_vol = min(pos.volume_cents, volume_cents) if volume_cents is not None else pos.volume_cents
        if close_vol <= 0:
            return
        exit_px = self.last_bid if pos.direction == 1 else self.last_ask
        if exit_px <= 0:
            exit_px = pos.entry_price
        pnl = (exit_px - pos.entry_price) * pos.direction * (close_vol / 100.0)
        self.balance += pnl
        self.equity = self.balance
        self._deal_seq += 1
        repo.insert_execution(
            self.db,
            {
                "broker_deal_id": self._deal_seq,
                "position_group_id": None,
                "broker_position_id": broker_position_id,
                "client_order_id": pos.client_order_id,
                "leg_tag": "PAPER",
                "trade_side": "SELL" if pos.direction == 1 else "BUY",
                "exec_type": "TP1" if pnl >= 0 else "SL",
                "exec_price": exit_px,
                "volume_cents": close_vol,
                "is_closing": 1,
                "gross_profit": pnl,
                "commission": 0.0,
                "swap": 0.0,
                "pnl_conv_fee": 0.0,
                "net_profit": pnl,
                "exec_ts_ms": int(time.time() * 1000),
                "is_orphan": 0,
            },
        )
        rem = pos.volume_cents - close_vol
        if rem <= 0:
            self._positions.pop(broker_position_id, None)
        else:
            pos.volume_cents = rem
        if self.on_positions_changed is not None:
            with contextlib.suppress(Exception):
                self.on_positions_changed()

    def amend_sl_tp(self, broker_position_id: int, sl: Optional[float], tp: Optional[float]) -> None:
        pos = self._positions.get(broker_position_id)
        if pos is None:
            return
        if sl is not None:
            pos.stop_loss = sl
        if tp is not None:
            pos.take_profit = tp
        if self.on_positions_changed is not None:
            with contextlib.suppress(Exception):
                self.on_positions_changed()

    def flatten_all(self) -> int:
        self.fsm.halt_trading()
        pids = list(self._positions.keys())
        for pid in pids:
            self.close_position(pid, None)
        return len(pids)

    def reconcile(self) -> list[BrokerPosition]:
        return list(self._positions.values())

    def get_balance(self) -> float:
        return round(self.balance, 2)

    def get_equity(self) -> float:
        unrealized = 0.0
        for pos in self._positions.values():
            cur_px = self.last_bid if pos.direction == 1 else self.last_ask
            if cur_px > 0 and pos.entry_price > 0:
                unrealized += (cur_px - pos.entry_price) * pos.direction * (pos.volume_cents / 100.0)
        return round(self.balance + unrealized, 2)

    def get_open_positions(self) -> list[BrokerPosition]:
        return list(self._positions.values())
