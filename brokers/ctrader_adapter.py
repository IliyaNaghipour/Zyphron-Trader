"""cTrader Open API adapter (Twisted/Protobuf <-> asyncio bridge, dual rate limiter, Hedging/Netting)."""
from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

from bot.notifier import TelegramNotifier
from brokers.base import BrokerAdapter, BrokerPosition, OrderRequest
from brokers.ctrader_oauth import OAuthTokenManager
from brokers.ctrader_scaling import (
    calc_relative_sl_tp,
    chunk_trendbar_range,
    decode_trendbar,
    scale_money,
    scale_spot_price,
    split_two_legs,
)
from brokers.twisted_runtime import SharedTwistedRuntime
from config.settings import Settings
from core.execution_fsm import ExecutionFSM, make_client_order_id
from core.execution_service import (
    resolve_entry_reference_price,
    resolve_exit_reference_price,
    validate_and_normalize_sltp,
)
from core.indicators import Resampler
from core.models import Bar
from core.risk_calculator import compute_fx_quote_to_acct, get_symbol_meta
from storage import brokers_repo, repositories as repo
from storage.crypto_vault import SecretVault
from storage.db import Database

logger = logging.getLogger(__name__)

DEFAULT_SYMBOLS = ("XAUUSD", "XAGUSD", "EURUSD", "GBPUSD", "USDJPY", "UKBRENT")
EXECUTION_TYPE_ORDER_FILLED = 3
TRADE_SIDE_BUY = 1
TRADE_SIDE_SELL = 2
ORDER_TYPE_MARKET = 1
ORDER_TYPE_LIMIT = 2
ORDER_TYPE_STOP = 3
TRENDBAR_PERIOD_M1 = 1
TRENDBAR_PERIOD_M5 = 5
TRENDBAR_PERIOD_M15 = 7
TRENDBAR_PERIOD_M30 = 8
TRENDBAR_PERIOD_H1 = 9
TRENDBAR_PERIOD_H4 = 10
TRENDBAR_PERIOD_D1 = 12
TRENDBAR_PERIOD_W1 = 13
TRENDBAR_PERIOD_MN1 = 14

_TF_TRENDBAR_META: dict[str, tuple[int, int, int]] = {
    # tf: (cTrader period enum, bar period ms, safe RPC chunk ms)
    "1m": (TRENDBAR_PERIOD_M1, 60_000, 2 * 86_400_000),
    "5m": (TRENDBAR_PERIOD_M5, 300_000, 7 * 86_400_000),
    "15m": (TRENDBAR_PERIOD_M15, 900_000, 14 * 86_400_000),
    "30m": (TRENDBAR_PERIOD_M30, 1_800_000, 30 * 86_400_000),
    "1H": (TRENDBAR_PERIOD_H1, 3_600_000, 60 * 86_400_000),
    "4H": (TRENDBAR_PERIOD_H4, 14_400_000, 180 * 86_400_000),
    "1D": (TRENDBAR_PERIOD_D1, 86_400_000, 730 * 86_400_000),
    "1W": (TRENDBAR_PERIOD_W1, 7 * 86_400_000, 1825 * 86_400_000),
    "1M": (TRENDBAR_PERIOD_MN1, 30 * 86_400_000, 3650 * 86_400_000),
}


class _TokenBucket:
    def __init__(self, rate: float, capacity: float) -> None:
        self.rate = rate
        self.capacity = capacity
        self.tokens = capacity
        self.last_ts: float | None = None

    def try_acquire(self, now: float | None = None) -> tuple[bool, float]:
        t = time.monotonic() if now is None else now
        if self.last_ts is None:
            self.last_ts = t
        else:
            elapsed = max(0.0, t - self.last_ts)
            self.tokens = min(self.capacity, self.tokens + elapsed * self.rate)
            self.last_ts = t
        if self.tokens >= 1.0:
            self.tokens -= 1.0
            return (True, 0.0)
        wait_sec = (1.0 - self.tokens) / self.rate
        return (False, wait_sec)


class TokenBucketRateLimiter:
    """Dual token bucket: 40 req/s non-historical (cap 50), 4 req/s historical (cap 5)."""

    def __init__(self, non_hist_rate: float = 40.0, hist_rate: float = 4.0) -> None:
        self.non_historical = _TokenBucket(rate=non_hist_rate, capacity=non_hist_rate)
        self.historical = _TokenBucket(rate=hist_rate, capacity=hist_rate)

    def try_acquire(self, historical: bool = False, now: float | None = None) -> bool:
        bucket = self.historical if historical else self.non_historical
        ok, _ = bucket.try_acquire(now=now)
        return ok

    async def acquire(self, historical: bool = False) -> None:
        bucket = self.historical if historical else self.non_historical
        while True:
            ok, wait_sec = bucket.try_acquire()
            if ok:
                return
            await asyncio.sleep(max(0.005, wait_sec))


@dataclass(slots=True)
class SymbolSpec:
    symbol_id: int
    name: str
    digits: int = 2
    pip_position: int = 1
    lot_size: int = 10_000
    min_volume: int = 100
    max_volume: int = 10_000_000
    step_volume: int = 100
    sl_distance: int = 0
    commission_type: int = 1
    precise_commission_rate: int = 0
    precise_min_commission: int = 0
    swap_long: float = 0.0
    swap_short: float = 0.0
    swap_rollover_3days: int = 3
    tick_size: float = 0.01


class _OneMinuteTickAggregator:
    """Aggregates live spot ticks into closed 1m bars and feeds 7TF Resampler (closed-bar-only)."""

    def __init__(self) -> None:
        self.resampler = Resampler()
        self._cur_1m: Optional[Bar] = None

    def push_tick(self, ts_ms: int, price: float, volume: float = 1.0) -> list[Bar]:
        bucket_ms = (ts_ms // 60_000) * 60_000
        emitted: list[Bar] = []
        if self._cur_1m is not None and bucket_ms > self._cur_1m.ts_ms:
            closed_1m = self._cur_1m
            emitted.append(closed_1m)
            emitted.extend(self.resampler.push(closed_1m))
            self._cur_1m = None
        if self._cur_1m is None:
            self._cur_1m = Bar(bucket_ms, price, price, price, price, volume, "1m")
        else:
            self._cur_1m.high = max(self._cur_1m.high, price)
            self._cur_1m.low = min(self._cur_1m.low, price)
            self._cur_1m.close = price
            self._cur_1m.volume += volume
        return emitted


def _import_ctrader() -> tuple[Any, Any, Any, Any, Any, Any]:
    from ctrader_open_api import Client, EndPoints, Protobuf, TcpProtocol  # type: ignore[import-untyped]
    from ctrader_open_api.messages import (  # type: ignore[import-untyped]
        OpenApiCommonMessages_pb2 as common_pb2,
    )
    from ctrader_open_api.messages import (  # type: ignore[import-untyped]
        OpenApiMessages_pb2 as oa_pb2,
    )

    return Client, EndPoints, Protobuf, TcpProtocol, common_pb2, oa_pb2


class CTraderAdapter(BrokerAdapter):
    """Twisted/Protobuf cTrader Open API adapter bridging into FastAPI asyncio loop."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        fsm: ExecutionFSM,
        notifier: Optional[TelegramNotifier] = None,
        symbols: Optional[list[str]] = None,
        on_spot: Optional[Callable[[str, float, float, int], Any]] = None,
        on_bar_closed: Optional[Callable[[str, Bar], Any]] = None,
        on_bar_live: Optional[Callable[[str, Bar], Any]] = None,
        on_bars_batch: Optional[Callable[[str, str, list[Bar]], Any]] = None,
        on_deal_closed: Optional[Callable[[dict[str, Any]], Any]] = None,
        on_positions_changed: Optional[Callable[[], Any]] = None,
        on_order_error: Optional[Callable[[str, str], Any]] = None,
        on_execution_event: Optional[Callable[[Any], Any]] = None,
        reconcile_hook: Optional[Callable[[list[dict[str, Any]], list[BrokerPosition], list[Any]], Any]] = None,
        client_factory: Optional[Callable[..., Any]] = None,
        reactor_ref: Any = None,
        connection_id: Optional[str] = None,
        user_id: Optional[int] = None,
        vault: Optional[SecretVault] = None,
        client_id: Optional[str] = None,
        client_secret: Optional[str] = None,
        account_id: Optional[str] = None,
        env_name: Optional[str] = None,
        account_mode: Optional[str] = None,
        skip_market_bootstrap: bool = False,
    ) -> None:
        self.settings = settings
        self.db = db
        self.fsm = fsm
        self.notifier = notifier
        self.target_symbols = list(symbols or DEFAULT_SYMBOLS)
        self.on_spot = on_spot
        self.on_bar_closed = on_bar_closed
        self.on_bar_live = on_bar_live
        self.on_bars_batch = on_bars_batch
        self.on_deal_closed = on_deal_closed
        self.on_positions_changed = on_positions_changed
        self.on_order_error = on_order_error
        self.on_execution_event = on_execution_event
        self.reconcile_hook = reconcile_hook
        self._client_factory = client_factory
        self._reactor_override = reactor_ref

        self.connection_id = connection_id
        self.user_id = user_id
        self.vault = vault
        self.env_name = (env_name or settings.PIP_ENV).upper()
        self.client_id = client_id if client_id is not None else settings.CTRADER_CLIENT_ID
        self.client_secret = client_secret if client_secret is not None else settings.CTRADER_CLIENT_SECRET
        self.configured_account_id = account_id if account_id is not None else settings.CTRADER_ACCOUNT_ID
        self._account_mode_override: Optional[str] = account_mode.upper() if account_mode else None
        self.skip_market_bootstrap = skip_market_bootstrap

        self.oauth_mgr = OAuthTokenManager(
            db,
            self.env_name,
            connection_id=connection_id,
            user_id=user_id,
            vault=vault,
        )
        self.rate_limiter = TokenBucketRateLimiter(non_hist_rate=40.0, hist_rate=4.0)

        self.connected: bool = False
        self.reconciled: bool = False
        self.equity: float = 0.0
        self.balance: float = 0.0
        self.money_digits: int = 2
        self.leverage_in_cents: int = 0

        self.symbol_specs: dict[str, SymbolSpec] = {}
        self.symbol_id_to_name: dict[int, str] = {}
        self.available_symbols: dict[str, dict[str, Any]] = {}
        self._open_positions: dict[int, BrokerPosition] = {}
        self._pending_broker_orders: dict[int, dict[str, Any]] = {}
        self._pending_orders: dict[str, OrderRequest] = {}
        self._last_prices: dict[str, float] = {}
        self._last_bids: dict[str, float] = {}
        self._last_asks: dict[str, float] = {}
        self._seeded_live_bar_ts: dict[tuple[str, str], int] = {}
        self._tick_aggs: dict[str, _OneMinuteTickAggregator] = {}
        self._last_live_bar_emit: dict[str, float] = {}
        self._subscribed_spot_ids: set[int] = set()
        self._subscribed_trendbar_ids: set[int] = set()

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._rx_queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        self._client: Any = None
        self._reactor: Any = None
        self._twisted_thread: Optional[threading.Thread] = None
        self._rx_task: Optional[asyncio.Task[None]] = None
        self._handshake_task: Optional[asyncio.Task[None]] = None
        self._hb_task: Optional[asyncio.Task[None]] = None
        self._oauth_task: Optional[asyncio.Task[None]] = None
        self._reconcile_task: Optional[asyncio.Task[None]] = None
        self._stopped: bool = False
        self._req_seq: int = 0
        self._pending_rpc: dict[str, asyncio.Future[Any]] = {}
        self._order_waiters: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._planned_prices: dict[str, float] = {}
        self.last_slippage_by_cid: dict[str, float] = {}
        self._resolved_account_id: int = 0

    @property
    def account_mode(self) -> str:
        return self._account_mode_override or self.settings.CTRADER_ACCOUNT_MODE

    def _account_id(self) -> int:
        raw = self.configured_account_id if self.configured_account_id else self.settings.CTRADER_ACCOUNT_ID
        return self._resolved_account_id or int(raw or 0)

    def _next_msg_id(self) -> str:
        self._req_seq += 1
        return f"pip53-{self._req_seq}"

    async def start_async(self, loop: Optional[asyncio.AbstractEventLoop] = None) -> None:
        """Start Twisted thread (or mock client) and asyncio rx/heartbeat/oauth tasks."""
        self._stopped = False
        self._loop = loop or asyncio.get_running_loop()
        if self._rx_task is None or self._rx_task.done():
            self._rx_task = asyncio.create_task(self._rx_worker())
        self.connect()
        if self._hb_task is None or self._hb_task.done():
            self._hb_task = asyncio.create_task(self._heartbeat_loop())
        if self._oauth_task is None or self._oauth_task.done():
            self._oauth_task = asyncio.create_task(self._oauth_refresh_loop())
        if self._reconcile_task is None or self._reconcile_task.done():
            self._reconcile_task = asyncio.create_task(self._reconcile_watchdog_loop())

    async def stop_async(self) -> None:
        self._stopped = True
        for fut in list(self._pending_rpc.values()):
            if not fut.done():
                fut.set_exception(ConnectionError("Adapter stopped"))
        self._pending_rpc.clear()
        for fut in list(self._order_waiters.values()):
            if not fut.done():
                fut.set_exception(ConnectionError("Adapter stopped"))
        self._order_waiters.clear()
        self._pending_orders.clear()
        self._planned_prices.clear()
        for task in (self._handshake_task, self._hb_task, self._oauth_task, self._reconcile_task, self._rx_task):
            if task is not None and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        self.disconnect()

    def connect(self) -> None:
        if self._loop is None:
            with contextlib.suppress(RuntimeError):
                self._loop = asyncio.get_running_loop()

        if self._client_factory is not None:
            self._reactor = self._reactor_override
            self._client = self._client_factory(
                on_connected=self._on_twisted_connected,
                on_disconnected=self._on_twisted_disconnected,
                on_message=self._on_twisted_message,
            )
            return

        Client, EndPoints, _Protobuf, TcpProtocol, _common_pb2, _oa_pb2 = _import_ctrader()

        self._reactor = self._reactor_override or SharedTwistedRuntime.get_reactor()
        host = (
            EndPoints.PROTOBUF_LIVE_HOST
            if self.env_name in ("LIVE", "SHADOW")
            else EndPoints.PROTOBUF_DEMO_HOST
        )
        client = Client(
            host,
            EndPoints.PROTOBUF_PORT,
            TcpProtocol,
            numberOfMessagesToSendPerSecond=40,
        )
        client.setConnectedCallback(self._on_twisted_connected)
        client.setDisconnectedCallback(self._on_twisted_disconnected)
        client.setMessageReceivedCallback(self._on_twisted_message)
        self._client = client
        self._reactor.callFromThread(client.startService)

    def disconnect(self) -> None:
        self.connected = False
        self.reconciled = False
        self._subscribed_spot_ids.clear()
        self._subscribed_trendbar_ids.clear()
        self.fsm.halt_trading()
        if self._client is not None and self._reactor is not None:
            with contextlib.suppress(Exception):
                self._reactor.callFromThread(self._client.stopService)

    # ───────────────────────── Twisted Callbacks -> asyncio Queue ─────────────────────────

    def _enqueue_from_twisted(self, kind: str, payload: Any) -> None:
        if self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._rx_queue.put_nowait, (kind, payload))

    def _on_twisted_connected(self, _client: Any) -> None:
        self._enqueue_from_twisted("connected", None)

    def _on_twisted_disconnected(self, _client: Any, reason: Any = None) -> None:
        self._enqueue_from_twisted("disconnected", reason)

    def _on_twisted_message(self, _client: Any, message: Any) -> None:
        self._enqueue_from_twisted("message", message)

    # ───────────────────────── Outbound asyncio -> reactor.callFromThread ─────────────────────────

    def _dispatch_client_send(self, proto_msg: Any, client_msg_id: str | None = None, fire_and_forget: bool = False) -> None:
        if self._client is None:
            return
        if client_msg_id:
            d = self._client.send(proto_msg, clientMsgId=client_msg_id)
        else:
            d = self._client.send(proto_msg)
        if fire_and_forget and hasattr(d, "addErrback"):
            d.addErrback(lambda _f: None)

    async def _send_proto(
        self,
        proto_msg: Any,
        historical: bool = False,
        client_msg_id: str | None = None,
        fire_and_forget: bool = False,
    ) -> None:
        await self.rate_limiter.acquire(historical=historical)
        if self._reactor is None or self._client is None:
            raise RuntimeError("cTrader client/reactor not initialized")
        self._reactor.callFromThread(self._dispatch_client_send, proto_msg, client_msg_id, fire_and_forget)

    async def _rpc(self, proto_msg: Any, historical: bool = False, timeout: float = 15.0) -> Any:
        assert self._loop is not None
        msg_id = self._next_msg_id()
        fut: asyncio.Future[Any] = self._loop.create_future()
        self._pending_rpc[msg_id] = fut
        try:
            await self._send_proto(proto_msg, historical=historical, client_msg_id=msg_id)
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._pending_rpc.pop(msg_id, None)

    def _extract_payload(self, message: Any) -> tuple[Optional[str], Any]:
        msg_id = getattr(message, "clientMsgId", None) or None
        if hasattr(message, "payloadType") and hasattr(message, "payload") and isinstance(message.payload, (bytes, bytearray)):
            _, _, Protobuf, _, _, _ = _import_ctrader()
            inner = Protobuf.extract(message)
            return msg_id, inner
        return msg_id, message

    async def _run_handshake_safe(self) -> None:
        try:
            await self._run_handshake()
        except Exception as exc:
            logger.exception("cTrader handshake failed: %s", exc)
            self.reconciled = False
            self.fsm.halt_trading()
            if self.notifier is not None:
                await self.notifier.notify_health(f"cTrader handshake error: {exc}")

    async def _rx_worker(self) -> None:
        backoff = 2.0
        while not self._stopped:
            try:
                kind, payload = await self._rx_queue.get()
                if kind == "connected":
                    self.connected = True
                    backoff = 2.0
                    if self._handshake_task is not None and not self._handshake_task.done():
                        self._handshake_task.cancel()
                    self._handshake_task = asyncio.create_task(self._run_handshake_safe())
                elif kind == "disconnected":
                    await self._handle_disconnect(payload)
                    if not self._stopped and self._client_factory is None:
                        await asyncio.sleep(backoff)
                        backoff = min(backoff * 2.0, 60.0)
                elif kind == "message":
                    await self._dispatch_message(payload)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("cTrader _rx_worker error (continuing)")

    async def _handle_disconnect(self, reason: Any) -> None:
        self.connected = False
        self.reconciled = False
        self._subscribed_spot_ids.clear()
        self._subscribed_trendbar_ids.clear()
        self.fsm.halt_trading()
        for fut in list(self._pending_rpc.values()):
            if not fut.done():
                fut.set_exception(ConnectionError(f"Disconnected: {reason}"))
        self._pending_rpc.clear()
        for fut in list(self._order_waiters.values()):
            if not fut.done():
                fut.set_exception(ConnectionError(f"Disconnected: {reason}"))
        self._order_waiters.clear()
        if self.on_execution_event is not None:
            with contextlib.suppress(Exception):
                from core.execution_fsm import BrokerExecutionEvent, BrokerExecutionEventType
                self.on_execution_event(
                    BrokerExecutionEvent(
                        event_type=BrokerExecutionEventType.DISCONNECTED,
                        reason=str(reason or "DISCONNECTED"),
                        broker_ts_ms=int(time.time() * 1000),
                    )
                )
        if self.notifier is not None:
            await self.notifier.notify_health(f"cTrader disconnected: {reason}")

    async def _dispatch_message(self, raw_message: Any) -> None:
        msg_id, inner = self._extract_payload(raw_message)
        cls_name = type(inner).__name__

        if cls_name in ("ProtoOAOrderErrorEvent", "ProtoOAErrorRes"):
            err_code = str(getattr(inner, "errorCode", "ORDER_ERROR") or "ORDER_ERROR")
            err_desc = str(getattr(inner, "description", "") or getattr(inner, "errorMessage", "") or err_code)
            ord_id = int(getattr(inner, "orderId", 0) or 0)
            if ord_id > 0:
                self._pending_broker_orders.pop(ord_id, None)
            if err_code in ("ALREADY_SUBSCRIBED", "NOT_SUBSCRIBED"):
                logger.info("cTrader benign subscription response [%s]: %s", err_code, err_desc)
            elif err_code == "MARKET_CLOSED":
                logger.warning("cTrader market closed [%s]: %s", err_code, err_desc)
                if self.on_order_error is not None:
                    with contextlib.suppress(Exception):
                        self.on_order_error(err_code, err_desc)
            else:
                logger.warning("cTrader broker error [%s]: %s", err_code, err_desc)
                if self.on_order_error is not None:
                    with contextlib.suppress(Exception):
                        self.on_order_error(err_code, err_desc)
                if self.notifier is not None:
                    with contextlib.suppress(Exception):
                        await self.notifier.notify_health(f"⚠️ cTrader Order Error [{err_code}]: {err_desc}")
            if msg_id and msg_id in self._pending_rpc:
                fut = self._pending_rpc[msg_id]
                if not fut.done():
                    fut.set_result(inner)
            return

        if cls_name == "ProtoOAExecutionEvent":
            await self._handle_execution_event(inner)
            if msg_id and msg_id in self._pending_rpc:
                fut = self._pending_rpc[msg_id]
                if not fut.done():
                    fut.set_result(inner)
            return

        if msg_id and msg_id in self._pending_rpc:
            fut = self._pending_rpc[msg_id]
            if not fut.done():
                fut.set_result(inner)
            return

        if cls_name == "ProtoOASpotEvent":
            await self._handle_spot_event(inner)
        elif cls_name == "ProtoOAAccountsTokenInvalidatedEvent":
            self.fsm.halt_trading()
            if self.notifier is not None:
                await self.notifier.notify_health("CRITICAL: cTrader OAuth token invalidated! Re-authorize required.")
        elif cls_name == "ProtoOATraderUpdatedEvent":
            trader = getattr(inner, "trader", None)
            if trader is not None:
                self.money_digits = int(getattr(trader, "moneyDigits", self.money_digits) or self.money_digits)
                self.leverage_in_cents = int(getattr(trader, "leverageInCents", self.leverage_in_cents) or self.leverage_in_cents)
                bal = scale_money(int(getattr(trader, "balance", 0)), self.money_digits)
                self.balance = bal
                self.equity = bal
                if self.on_positions_changed is not None:
                    with contextlib.suppress(Exception):
                        self.on_positions_changed()

    async def _reconcile_watchdog_loop(self) -> None:
        """Lightweight 30s broker reconciliation watchdog when open positions or pending orders exist."""
        while not self._stopped:
            await asyncio.sleep(30.0)
            if not (self.connected and self.reconciled):
                continue
            if not self._open_positions and not self._pending_broker_orders:
                continue
            try:
                prev_pos = {
                    pid: (p.volume_cents, p.entry_price, p.stop_loss, p.take_profit)
                    for pid, p in self._open_positions.items()
                }
                prev_bal = self.balance
                _, _, _, _, _, oa_pb2 = _import_ctrader()
                account_id = self._account_id()
                rec_req = oa_pb2.ProtoOAReconcileReq()
                rec_req.ctidTraderAccountId = account_id
                rec_res = await self._rpc(rec_req, timeout=10.0)

                new_pos: dict[int, BrokerPosition] = {}
                new_pend: dict[int, dict[str, Any]] = {}
                for ord_obj in getattr(rec_res, "order", []):
                    oid = int(getattr(ord_obj, "orderId", 0))
                    if oid <= 0:
                        continue
                    td = ord_obj.tradeData
                    sid = int(td.symbolId)
                    sym_name = self.symbol_id_to_name.get(sid, f"SYM_{sid}")
                    new_pend[oid] = {
                        "order_id": oid,
                        "symbol": sym_name,
                        "direction": 1 if int(td.tradeSide) == TRADE_SIDE_BUY else -1,
                        "order_type": "LIMIT" if int(getattr(ord_obj, "orderType", 2)) == ORDER_TYPE_LIMIT else "STOP",
                        "volume_cents": int(td.volume),
                        "target_price": float(getattr(ord_obj, "limitPrice", 0.0) or getattr(ord_obj, "stopPrice", 0.0)),
                        "stop_loss": float(getattr(ord_obj, "stopLoss", 0.0)) or None,
                        "take_profit": float(getattr(ord_obj, "takeProfit", 0.0)) or None,
                        "client_order_id": str(getattr(ord_obj, "clientOrderId", "") or ""),
                    }
                for pos in getattr(rec_res, "position", []):
                    pid = int(pos.positionId)
                    td = pos.tradeData
                    sid = int(td.symbolId)
                    sym_name = self.symbol_id_to_name.get(sid, f"SYM_{sid}")
                    side = 1 if int(td.tradeSide) == TRADE_SIDE_BUY else -1
                    new_pos[pid] = BrokerPosition(
                        broker_position_id=pid,
                        client_order_id=str(getattr(td, "label", "") or f"pos-{pid}"),
                        symbol=sym_name,
                        direction=side,
                        volume_cents=int(td.volume),
                        entry_price=float(getattr(pos, "price", 0.0)),
                        stop_loss=float(getattr(pos, "stopLoss", 0.0)),
                        take_profit=float(getattr(pos, "takeProfit", 0.0)) or None,
                        open_ts_ms=int(getattr(td, "openTimestamp", 0) or 0),
                    )
                prev_pend_ids = set(self._pending_broker_orders.keys())
                self._open_positions = new_pos
                self._pending_broker_orders = new_pend

                trader_req = oa_pb2.ProtoOATraderReq()
                trader_req.ctidTraderAccountId = account_id
                trader_res = await self._rpc(trader_req, timeout=10.0)
                trader = getattr(trader_res, "trader", None)
                if trader is not None:
                    self.money_digits = int(getattr(trader, "moneyDigits", self.money_digits) or self.money_digits)
                    self.balance = scale_money(int(getattr(trader, "balance", 0)), self.money_digits)
                    self.equity = self.balance

                cur_pos = {
                    pid: (p.volume_cents, p.entry_price, p.stop_loss, p.take_profit)
                    for pid, p in self._open_positions.items()
                }
                if cur_pos != prev_pos or set(new_pend.keys()) != prev_pend_ids or abs(self.balance - prev_bal) > 1e-6:
                    if self.on_positions_changed is not None:
                        with contextlib.suppress(Exception):
                            self.on_positions_changed()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("Reconcile watchdog tick skipped: %s", exc)

    async def _verify_and_align_sltp(
        self,
        broker_position_id: int,
        desired_sl: Optional[float],
        desired_tp: Optional[float],
    ) -> None:
        """Verify SL/TP landed on broker after fill; retry once if rejected or missing."""
        for attempt in range(2):
            try:
                res = await self.amend_sl_tp_rpc(
                    broker_position_id,
                    desired_sl if (desired_sl is not None and desired_sl > 0) else None,
                    desired_tp if (desired_tp is not None and desired_tp > 0) else None,
                )
                if res.get("ok"):
                    return
                logger.warning(
                    "Post-fill SL/TP align attempt %d failed for pos #%s: %s %s",
                    attempt + 1, broker_position_id, res.get("error_code"), res.get("description"),
                )
            except Exception as exc:
                logger.warning("Post-fill SL/TP align attempt %d exception for pos #%s: %s", attempt + 1, broker_position_id, exc)
            if attempt == 0:
                await asyncio.sleep(0.8)
        if self.on_order_error is not None:
            with contextlib.suppress(Exception):
                self.on_order_error("SLTP_ALIGN_FAILED", f"Could not align SL/TP on position #{broker_position_id}")
        if self.notifier is not None:
            with contextlib.suppress(Exception):
                await self.notifier.notify_health(f"⚠️ Failed to verify/align SL/TP on position #{broker_position_id}. Check broker immediately.")

    async def _heartbeat_loop(self) -> None:
        while not self._stopped:
            await asyncio.sleep(8.0)
            if self.connected and self._reactor is not None and self._client is not None:
                try:
                    _, _, _, _, common_pb2, _ = _import_ctrader()
                    hb = common_pb2.ProtoHeartbeatEvent()
                    await self._send_proto(hb, historical=False, fire_and_forget=True)
                except Exception as exc:
                    logger.warning("Heartbeat send failed: %s", exc)

    # ───────────────────────── Strict Handshake Sequence (§6.2) ─────────────────────────

    async def _run_handshake(self) -> None:
        """Execute strict cTrader handshake:
        AppAuth -> AccountList -> AccountAuth -> Symbols -> Reconcile+DealList
        -> Trendbars (<=7d) -> SubscribeSpots -> SubscribeLiveTrendbar.
        """
        _, _, _, _, _, oa_pb2 = _import_ctrader()
        tok = self.oauth_mgr.load()
        if not tok:
            raise RuntimeError("No OAuth tokens in DB; complete /ctrader/callback first")
        access_token = str(tok["access_token"])
        raw_acc = self.configured_account_id if self.configured_account_id else self.settings.CTRADER_ACCOUNT_ID
        account_id = int(raw_acc or 0)

        # 1. Application Auth
        app_req = oa_pb2.ProtoOAApplicationAuthReq()
        app_req.clientId = self.client_id
        app_req.clientSecret = self.client_secret
        await self._rpc(app_req)

        # 2. Account List by Access Token & resolve ctidTraderAccountId
        acc_list_req = oa_pb2.ProtoOAGetAccountListByAccessTokenReq()
        acc_list_req.accessToken = access_token
        acc_list_res = await self._rpc(acc_list_req)
        accounts = list(getattr(acc_list_res, "ctidTraderAccount", []))
        if accounts:
            if any(int(getattr(a, "ctidTraderAccountId", 0)) == account_id for a in accounts):
                pass
            else:
                login_match = next((a for a in accounts if int(getattr(a, "traderLogin", 0)) == account_id), None)
                if login_match is not None:
                    resolved = int(login_match.ctidTraderAccountId)
                    logger.info("Resolved cTrader traderLogin %s -> ctidTraderAccountId %s", account_id, resolved)
                    account_id = resolved
                elif self.env_name == "DEMO":
                    demo_acc = next((a for a in accounts if not bool(getattr(a, "isLive", False))), None)
                    if demo_acc is not None:
                        resolved = int(demo_acc.ctidTraderAccountId)
                        logger.warning("CTRADER_ACCOUNT_ID=%s not found; falling back to Demo ctidTraderAccountId=%s", account_id, resolved)
                        account_id = resolved
        self._resolved_account_id = account_id

        # 3. Account Auth
        acc_req = oa_pb2.ProtoOAAccountAuthReq()
        acc_req.ctidTraderAccountId = account_id
        acc_req.accessToken = access_token
        await self._rpc(acc_req)

        # 3b. Trader info (balance & moneyDigits)
        trader_req = oa_pb2.ProtoOATraderReq()
        trader_req.ctidTraderAccountId = account_id
        trader_res = await self._rpc(trader_req)
        trader = getattr(trader_res, "trader", None)
        if trader is not None:
            self.money_digits = int(getattr(trader, "moneyDigits", self.money_digits) or self.money_digits)
            self.leverage_in_cents = int(getattr(trader, "leverageInCents", 0) or 0)
            bal = scale_money(int(getattr(trader, "balance", 0)), self.money_digits)
            self.balance = bal
            self.equity = bal

        # 4. Symbols List + SymbolById
        sym_list_req = oa_pb2.ProtoOASymbolsListReq()
        sym_list_req.ctidTraderAccountId = account_id
        sym_list_req.includeArchivedSymbols = False
        sym_list_res = await self._rpc(sym_list_req)
        target_ids: list[int] = []
        for s in getattr(sym_list_res, "symbol", []):
            name = str(getattr(s, "symbolName", "")).upper()
            sid = int(getattr(s, "symbolId", 0))
            if not name or sid <= 0:
                continue
            desc = str(getattr(s, "description", "") or name)
            enabled = bool(getattr(s, "enabled", True))
            self.available_symbols[name] = {
                "symbol_id": sid,
                "symbol": name,
                "description": desc,
                "enabled": enabled,
            }
            if name in self.target_symbols:
                self.symbol_id_to_name[sid] = name
                target_ids.append(sid)
        if target_ids:
            sym_detail_req = oa_pb2.ProtoOASymbolByIdReq()
            sym_detail_req.ctidTraderAccountId = account_id
            sym_detail_req.symbolId.extend(target_ids)
            sym_detail_res = await self._rpc(sym_detail_req)
            for s in getattr(sym_detail_res, "symbol", []):
                sid = int(s.symbolId)
                name = self.symbol_id_to_name.get(sid, f"SYM_{sid}")
                digits = int(getattr(s, "digits", 2))
                self.symbol_specs[name] = SymbolSpec(
                    symbol_id=sid,
                    name=name,
                    digits=digits,
                    pip_position=int(getattr(s, "pipPosition", 1)),
                    lot_size=int(getattr(s, "lotSize", 10_000)),
                    min_volume=int(getattr(s, "minVolume", 100)),
                    max_volume=int(getattr(s, "maxVolume", 10_000_000)),
                    step_volume=int(getattr(s, "stepVolume", 100)),
                    sl_distance=int(getattr(s, "slDistance", 0)),
                    commission_type=int(getattr(s, "commissionType", 1)),
                    precise_commission_rate=int(getattr(s, "preciseTradingCommissionRate", 0)),
                    precise_min_commission=int(getattr(s, "preciseMinCommission", 0)),
                    swap_long=float(getattr(s, "swapLong", 0.0)),
                    swap_short=float(getattr(s, "swapShort", 0.0)),
                    swap_rollover_3days=int(getattr(s, "swapRollover3Days", 3)),
                    tick_size=10.0 ** (-digits),
                )
                sp = self.symbol_specs[name]
                logger.info(
                    "SymbolSpec %s: id=%d digits=%d lot=%d min=%d step=%d sl_dist=%d",
                    name, sp.symbol_id, sp.digits, sp.lot_size, sp.min_volume, sp.step_volume, sp.sl_distance,
                )

        # 5. Startup Reconciliation: ReconcileReq + DealListReq
        await self.async_reconcile()

        # 6. Historical Trendbars (chunked <= 7 days, historical rate limiter; skipped on secondary user sessions)
        if not self.skip_market_bootstrap:
            now_ms = int(time.time() * 1000)
            from_ms = now_ms - 7 * 86_400_000
            for sid in target_ids:
                name = self.symbol_id_to_name[sid]
                digits = self.symbol_specs[name].digits if name in self.symbol_specs else 2
                hist_15m: list[Bar] = []
                for w_start, w_end in chunk_trendbar_range(from_ms, now_ms):
                    tb_req = oa_pb2.ProtoOAGetTrendbarsReq()
                    tb_req.ctidTraderAccountId = account_id
                    tb_req.symbolId = sid
                    tb_req.period = TRENDBAR_PERIOD_M15
                    tb_req.fromTimestamp = w_start
                    tb_req.toTimestamp = w_end
                    tb_res = await self._rpc(tb_req, historical=True)
                    for tb in getattr(tb_res, "trendbar", []):
                        bar = decode_trendbar(
                            low_raw=int(tb.low),
                            delta_open=int(getattr(tb, "deltaOpen", 0)),
                            delta_high=int(getattr(tb, "deltaHigh", 0)),
                            delta_low=0,
                            delta_close=int(getattr(tb, "deltaClose", 0)),
                            utc_timestamp_in_minutes=int(tb.utcTimestampInMinutes),
                            volume=int(getattr(tb, "volume", 0)),
                            digits=digits,
                            tf="15m",
                        )
                        hist_15m.append(bar)
                if hist_15m:
                    closed_15m = [b for b in hist_15m if b.ts_ms + 900_000 <= now_ms]
                    forming_15m = [b for b in hist_15m if b.ts_ms + 900_000 > now_ms]
                    if closed_15m:
                        if self.on_bars_batch is not None:
                            self.on_bars_batch(name, "15m", closed_15m)
                        elif self.on_bar_closed is not None:
                            for bar in closed_15m:
                                self.on_bar_closed(name, bar)
                    if forming_15m and self.on_bar_live is not None:
                        self.on_bar_live(name, forming_15m[-1])

                # Bootstrap 1m and 5m historical trendbars for all watched symbols (72h/7d for XAUUSD, 24h/72h for others)
                ltf_specs = (
                    (
                        ("1m", TRENDBAR_PERIOD_M1, 72 * 3_600_000, 24 * 3_600_000, 60_000),
                        ("5m", TRENDBAR_PERIOD_M5, 7 * 86_400_000, 72 * 3_600_000, 300_000),
                    )
                    if name == "XAUUSD"
                    else (
                        ("1m", TRENDBAR_PERIOD_M1, 24 * 3_600_000, 24 * 3_600_000, 60_000),
                        ("5m", TRENDBAR_PERIOD_M5, 72 * 3_600_000, 72 * 3_600_000, 300_000),
                    )
                )
                for tf_label, period_code, lookback_ms, chunk_ms, period_ms in ltf_specs:
                    try:
                        ltf_batch: list[Bar] = []
                        cur_start = now_ms - lookback_ms
                        while cur_start < now_ms:
                            cur_end = min(now_ms, cur_start + chunk_ms)
                            ltb_req = oa_pb2.ProtoOAGetTrendbarsReq()
                            ltb_req.ctidTraderAccountId = account_id
                            ltb_req.symbolId = sid
                            ltb_req.period = period_code
                            ltb_req.fromTimestamp = cur_start
                            ltb_req.toTimestamp = cur_end
                            ltb_res = await self._rpc(ltb_req, historical=True)
                            for tb in getattr(ltb_res, "trendbar", []):
                                lbar = decode_trendbar(
                                    low_raw=int(tb.low),
                                    delta_open=int(getattr(tb, "deltaOpen", 0)),
                                    delta_high=int(getattr(tb, "deltaHigh", 0)),
                                    delta_low=0,
                                    delta_close=int(getattr(tb, "deltaClose", 0)),
                                    utc_timestamp_in_minutes=int(tb.utcTimestampInMinutes),
                                    volume=int(getattr(tb, "volume", 0)),
                                    digits=digits,
                                    tf=tf_label,
                                )
                                ltf_batch.append(lbar)
                            cur_start = cur_end
                        if ltf_batch:
                            closed_ltf = [b for b in ltf_batch if b.ts_ms + period_ms <= now_ms]
                            forming_ltf = [b for b in ltf_batch if b.ts_ms + period_ms > now_ms]
                            if closed_ltf:
                                if self.on_bars_batch is not None:
                                    self.on_bars_batch(name, tf_label, closed_ltf)
                                elif self.on_bar_closed is not None:
                                    for lbar in closed_ltf:
                                        self.on_bar_closed(name, lbar)
                            if forming_ltf and self.on_bar_live is not None:
                                self.on_bar_live(name, forming_ltf[-1])
                    except Exception as exc:
                        logger.warning("LTF bootstrap %s %s failed: %s", name, tf_label, exc)

        # 7. SubscribeSpotsReq MUST come BEFORE SubscribeLiveTrendbarReq!
        if target_ids:
            spot_req = oa_pb2.ProtoOASubscribeSpotsReq()
            spot_req.ctidTraderAccountId = account_id
            spot_req.symbolId.extend(target_ids)
            spot_req.subscribeToSpotTimestamp = True
            await self._rpc(spot_req)
            self._subscribed_spot_ids.update(target_ids)

            # 8. SubscribeLiveTrendbarReq strictly AFTER Spots
            if not self.skip_market_bootstrap:
                for sid in target_ids:
                    lt_req = oa_pb2.ProtoOASubscribeLiveTrendbarReq()
                    lt_req.ctidTraderAccountId = account_id
                    lt_req.symbolId = sid
                    lt_req.period = TRENDBAR_PERIOD_M15
                    await self._rpc(lt_req)
                    self._subscribed_trendbar_ids.add(sid)

        if self.reconcile_hook is not None:
            rep = self.reconcile_hook(
                list(self._pending_broker_orders.values()),
                list(self._open_positions.values()),
                [],
            )
            if rep is not None and not getattr(rep, "ok", True):
                self.reconciled = False
                self.fsm.halt_trading()
                logger.warning(
                    "cTrader handshake blocked by ExecutionCoordinator reconciliation: %s",
                    getattr(rep, "status", "DISCREPANCY"),
                )
                if self.notifier is not None:
                    await self.notifier.notify_health(
                        f"⚠️ cTrader reconciliation held entries ({getattr(rep, 'status', 'DISCREPANCY')})"
                    )
                return

        self.reconciled = True
        self.fsm.mark_reconciled()
        if self.notifier is not None:
            await self.notifier.notify_health(
                f"cTrader reconciled ({self.env_name}). Open positions: {len(self._open_positions)}"
            )

    async def subscribe_symbol_live(self, symbol: str) -> dict[str, Any]:
        """Dynamically fetch SymbolSpec, recent 15m bars, and subscribe live spots+trendbars for any broker symbol."""
        sym_u = (symbol or "").strip().upper()
        if not sym_u:
            return {"ok": False, "error": "EMPTY_SYMBOL"}
        info = self.available_symbols.get(sym_u)
        if info is None:
            return {"ok": False, "error": "SYMBOL_NOT_FOUND_ON_BROKER"}
        sid = int(info["symbol_id"])
        if sym_u not in self.target_symbols:
            self.target_symbols.append(sym_u)
        self.symbol_id_to_name[sid] = sym_u
        if not self.connected:
            return {"ok": True, "symbol": sym_u, "deferred": True}

        try:
            _, _, _, _, _, oa_pb2 = _import_ctrader()
            account_id = self._account_id()

            sym_detail_req = oa_pb2.ProtoOASymbolByIdReq()
            sym_detail_req.ctidTraderAccountId = account_id
            sym_detail_req.symbolId.extend([sid])
            sym_detail_res = await self._rpc(sym_detail_req)
            digits = 2
            for s in getattr(sym_detail_res, "symbol", []):
                digits = int(getattr(s, "digits", 2))
                self.symbol_specs[sym_u] = SymbolSpec(
                    symbol_id=sid,
                    name=sym_u,
                    digits=digits,
                    pip_position=int(getattr(s, "pipPosition", 1)),
                    lot_size=int(getattr(s, "lotSize", 10_000)),
                    min_volume=int(getattr(s, "minVolume", 100)),
                    max_volume=int(getattr(s, "maxVolume", 10_000_000)),
                    step_volume=int(getattr(s, "stepVolume", 100)),
                    sl_distance=int(getattr(s, "slDistance", 0)),
                    commission_type=int(getattr(s, "commissionType", 1)),
                    precise_commission_rate=int(getattr(s, "preciseTradingCommissionRate", 0)),
                    precise_min_commission=int(getattr(s, "preciseMinCommission", 0)),
                    swap_long=float(getattr(s, "swapLong", 0.0)),
                    swap_short=float(getattr(s, "swapShort", 0.0)),
                    swap_rollover_3days=int(getattr(s, "swapRollover3Days", 3)),
                    tick_size=10.0 ** (-digits),
                )

            # Fetch last 5 days of 15m bars so charts open immediately with real broker candles
            now_ms = int(time.time() * 1000)
            from_ms = now_ms - 5 * 86_400_000
            hist_15m: list[Bar] = []
            for w_start, w_end in chunk_trendbar_range(from_ms, now_ms):
                tb_req = oa_pb2.ProtoOAGetTrendbarsReq()
                tb_req.ctidTraderAccountId = account_id
                tb_req.symbolId = sid
                tb_req.period = TRENDBAR_PERIOD_M15
                tb_req.fromTimestamp = w_start
                tb_req.toTimestamp = w_end
                tb_res = await self._rpc(tb_req, historical=True)
                for tb in getattr(tb_res, "trendbar", []):
                    hist_15m.append(
                        decode_trendbar(
                            low_raw=int(tb.low),
                            delta_open=int(getattr(tb, "deltaOpen", 0)),
                            delta_high=int(getattr(tb, "deltaHigh", 0)),
                            delta_low=0,
                            delta_close=int(getattr(tb, "deltaClose", 0)),
                            utc_timestamp_in_minutes=int(tb.utcTimestampInMinutes),
                            volume=int(getattr(tb, "volume", 0)),
                            digits=digits,
                            tf="15m",
                        )
                    )
            if hist_15m:
                closed_15m = [b for b in hist_15m if b.ts_ms + 900_000 <= now_ms]
                forming_15m = [b for b in hist_15m if b.ts_ms + 900_000 > now_ms]
                if closed_15m and self.on_bars_batch is not None:
                    self.on_bars_batch(sym_u, "15m", closed_15m)
                if forming_15m and self.on_bar_live is not None:
                    self.on_bar_live(sym_u, forming_15m[-1])

            # Subscribe Spots BEFORE Live Trendbars (strict cTrader Open API order; skip if already subscribed)
            spot_ids = getattr(self, "_subscribed_spot_ids", None)
            if spot_ids is None:
                spot_ids = set()
                self._subscribed_spot_ids = spot_ids
            tb_ids = getattr(self, "_subscribed_trendbar_ids", None)
            if tb_ids is None:
                tb_ids = set()
                self._subscribed_trendbar_ids = tb_ids

            if sid not in spot_ids:
                spot_req = oa_pb2.ProtoOASubscribeSpotsReq()
                spot_req.ctidTraderAccountId = account_id
                spot_req.symbolId.extend([sid])
                spot_req.subscribeToSpotTimestamp = True
                await self._rpc(spot_req)
                spot_ids.add(sid)

            if sid not in tb_ids:
                lt_req = oa_pb2.ProtoOASubscribeLiveTrendbarReq()
                lt_req.ctidTraderAccountId = account_id
                lt_req.symbolId = sid
                lt_req.period = TRENDBAR_PERIOD_M15
                await self._rpc(lt_req)
                tb_ids.add(sid)
            return {"ok": True, "symbol": sym_u, "symbol_id": sid, "digits": digits, "bars_loaded": len(hist_15m)}
        except Exception as exc:
            logger.warning("subscribe_symbol_live failed for %s: %s", sym_u, exc)
            return {"ok": False, "symbol": sym_u, "error": str(exc)}

    async def fetch_historical_trendbars(
        self,
        symbol: str,
        tf: str,
        from_ms: int,
        to_ms: int,
    ) -> list[Bar]:
        """Fetch closed historical trendbars from cTrader for any symbol and timeframe (rate-limited)."""
        sym_u = (symbol or "").strip().upper()
        if not sym_u or not self.connected or to_ms <= from_ms:
            return []
        tf_norm = tf.strip()
        meta = _TF_TRENDBAR_META.get(tf_norm) or _TF_TRENDBAR_META.get(tf_norm.upper()) or _TF_TRENDBAR_META.get(tf_norm.lower())
        if meta is None:
            return []
        period_code, period_ms, chunk_ms = meta
        spec = self.symbol_specs.get(sym_u)
        info = self.available_symbols.get(sym_u)
        sid = spec.symbol_id if spec is not None else (int(info["symbol_id"]) if info is not None else None)
        if sid is None:
            return []

        _, _, _, _, _, oa_pb2 = _import_ctrader()
        account_id = self._account_id()
        digits = spec.digits if spec is not None else (2 if sym_u.startswith("XAU") else 3 if (sym_u.startswith("XAG") or "JPY" in sym_u) else 5)
        canonical_tf = next(k for k, v in _TF_TRENDBAR_META.items() if v[0] == period_code)
        now_ms = int(time.time() * 1000)

        chunks = chunk_trendbar_range(from_ms, min(to_ms, now_ms), max_window_ms=chunk_ms)
        if len(chunks) > 6:
            chunks = chunks[-6:]
        by_ts: dict[int, Bar] = {}
        for w_start, w_end in chunks:
            tb_req = oa_pb2.ProtoOAGetTrendbarsReq()
            tb_req.ctidTraderAccountId = account_id
            tb_req.symbolId = sid
            tb_req.period = period_code
            tb_req.fromTimestamp = w_start
            tb_req.toTimestamp = w_end
            tb_res = await self._rpc(tb_req, historical=True, timeout=18.0)
            for tb in getattr(tb_res, "trendbar", []):
                bar = decode_trendbar(
                    low_raw=int(tb.low),
                    delta_open=int(getattr(tb, "deltaOpen", 0)),
                    delta_high=int(getattr(tb, "deltaHigh", 0)),
                    delta_low=0,
                    delta_close=int(getattr(tb, "deltaClose", 0)),
                    utc_timestamp_in_minutes=int(tb.utcTimestampInMinutes),
                    volume=int(getattr(tb, "volume", 0)),
                    digits=digits,
                    tf=canonical_tf,
                )
                if bar.ts_ms + period_ms <= now_ms:
                    by_ts[bar.ts_ms] = bar
        return [by_ts[k] for k in sorted(by_ts)]

    async def async_reconcile(self) -> list[BrokerPosition]:
        """Run ProtoOAReconcileReq + ProtoOADealListReq and sync SQLite ledger."""
        _, _, _, _, _, oa_pb2 = _import_ctrader()
        account_id = self._account_id()

        rec_req = oa_pb2.ProtoOAReconcileReq()
        rec_req.ctidTraderAccountId = account_id
        rec_res = await self._rpc(rec_req)

        self._open_positions.clear()
        self._pending_broker_orders.clear()
        for ord_obj in getattr(rec_res, "order", []):
            oid = int(getattr(ord_obj, "orderId", 0))
            if oid <= 0:
                continue
            td = ord_obj.tradeData
            sid = int(td.symbolId)
            sym_name = self.symbol_id_to_name.get(sid, f"SYM_{sid}")
            self._pending_broker_orders[oid] = {
                "order_id": oid,
                "symbol": sym_name,
                "direction": 1 if int(td.tradeSide) == TRADE_SIDE_BUY else -1,
                "order_type": "LIMIT" if int(getattr(ord_obj, "orderType", 2)) == ORDER_TYPE_LIMIT else "STOP",
                "volume_cents": int(td.volume),
                "target_price": float(getattr(ord_obj, "limitPrice", 0.0) or getattr(ord_obj, "stopPrice", 0.0)),
                "stop_loss": float(getattr(ord_obj, "stopLoss", 0.0)) or None,
                "take_profit": float(getattr(ord_obj, "takeProfit", 0.0)) or None,
                "client_order_id": str(getattr(ord_obj, "clientOrderId", "") or ""),
            }
        for pos in getattr(rec_res, "position", []):
            pid = int(pos.positionId)
            td = pos.tradeData
            sid = int(td.symbolId)
            sym_name = self.symbol_id_to_name.get(sid, f"SYM_{sid}")
            side = 1 if int(td.tradeSide) == TRADE_SIDE_BUY else -1
            bp = BrokerPosition(
                broker_position_id=pid,
                client_order_id=str(getattr(td, "label", "") or f"pos-{pid}"),
                symbol=sym_name,
                direction=side,
                volume_cents=int(td.volume),
                entry_price=float(getattr(pos, "price", 0.0)),
                stop_loss=float(getattr(pos, "stopLoss", 0.0)),
                take_profit=float(getattr(pos, "takeProfit", 0.0)) or None,
                open_ts_ms=int(getattr(td, "openTimestamp", 0) or 0),
            )
            self._open_positions[pid] = bp

        # DealList for missed fills during downtime
        now_ms = int(time.time() * 1000)
        deal_req = oa_pb2.ProtoOADealListReq()
        deal_req.ctidTraderAccountId = account_id
        deal_req.fromTimestamp = now_ms - 7 * 86_400_000
        deal_req.toTimestamp = now_ms
        deal_req.maxRows = 500
        deal_res = await self._rpc(deal_req, historical=True)
        for deal in getattr(deal_res, "deal", []):
            await self._record_deal(deal)

        return list(self._open_positions.values())

    async def _record_deal(self, deal: Any, client_order_id: str = "", position_group_id: Optional[str] = None) -> bool:
        md = int(getattr(deal, "moneyDigits", self.money_digits) or self.money_digits)
        close_det = getattr(deal, "closePositionDetail", None)
        is_closing = (
            close_det is not None
            and getattr(close_det, "grossProfit", None) is not None
            and (close_det.ByteSize() > 0 if hasattr(close_det, "ByteSize") else bool(close_det))
        )
        gross = scale_money(int(getattr(close_det, "grossProfit", 0)), md) if is_closing else 0.0
        swap = scale_money(int(getattr(close_det, "swap", 0)), md) if is_closing else 0.0
        comm = scale_money(int(getattr(deal, "commission", 0)), md)
        net = gross + swap + comm
        side_str = "BUY" if int(getattr(deal, "tradeSide", TRADE_SIDE_BUY)) == TRADE_SIDE_BUY else "SELL"
        exec_type = "TP1" if (is_closing and net > 0) else ("SL" if (is_closing and net < 0) else "ENTRY")
        ts_ms = int(getattr(deal, "executionTimestamp", int(time.time() * 1000)))
        price = float(getattr(deal, "executionPrice", 0.0))
        vol = int(getattr(deal, "filledVolume", 0) or getattr(deal, "volume", 0))
        rec = {
            "broker_deal_id": int(deal.dealId),
            "position_group_id": position_group_id,
            "broker_position_id": int(getattr(deal, "positionId", 0)),
            "client_order_id": client_order_id or None,
            "leg_tag": "SINGLE",
            "trade_side": side_str,
            "exec_type": exec_type,
            "exec_price": price,
            "volume_cents": vol,
            "is_closing": 1 if is_closing else 0,
            "gross_profit": gross,
            "commission": comm,
            "swap": swap,
            "pnl_conv_fee": 0.0,
            "net_profit": net,
            "exec_ts_ms": ts_ms,
            "is_orphan": 0,
        }
        if self.user_id is not None and self.connection_id is not None:
            inserted = False
            with contextlib.suppress(Exception):
                inserted = brokers_repo.insert_user_execution(
                    self.db,
                    self.user_id,
                    self.connection_id,
                    {
                        "broker_deal_id": rec["broker_deal_id"],
                        "symbol": self.symbol_id_to_name.get(int(getattr(deal, "symbolId", 0) or 0), "XAUUSD"),
                        "trade_side": side_str,
                        "exec_type": exec_type,
                        "exec_price": price,
                        "volume": vol,
                        "is_closing": is_closing,
                        "gross_profit": gross,
                        "commission": comm,
                        "net_profit": net,
                        "exec_ts_ms": ts_ms,
                    },
                )
        else:
            inserted = repo.insert_execution(self.db, rec)
        if inserted and is_closing and self.on_deal_closed is not None:
            with contextlib.suppress(Exception):
                self.on_deal_closed(rec)
        if inserted and self.notifier is not None:
            await self.notifier.notify_broker_fill(
                position_group_id or f"POS-{rec['broker_position_id']}",
                exec_type,
                price,
                net_pl=net if is_closing else None,
            )
        return inserted

    async def _handle_spot_event(self, ev: Any) -> None:
        sid = int(ev.symbolId)
        name = self.symbol_id_to_name.get(sid)
        if not name:
            return
        spec = self.symbol_specs.get(name)
        digits = spec.digits if spec else 2
        raw_bid = getattr(ev, "bid", 0)
        raw_ask = getattr(ev, "ask", 0)
        bid = scale_spot_price(int(raw_bid), digits) if raw_bid else self._last_bids.get(name, self._last_prices.get(name, 0.0))
        ask = scale_spot_price(int(raw_ask), digits) if raw_ask else self._last_asks.get(name, bid)
        if raw_bid and bid > 0:
            self._last_bids[name] = bid
        if raw_ask and ask > 0:
            self._last_asks[name] = ask
        mid = round((bid + ask) / 2.0, digits) if (bid and ask) else (bid or ask)
        ts_ms = int(getattr(ev, "timestamp", 0) or time.time() * 1000)
        if mid:
            self._last_prices[name] = mid
        if self.on_spot is not None and bid and ask:
            self.on_spot(name, bid, ask, ts_ms)

        agg = self._tick_aggs.setdefault(name, _OneMinuteTickAggregator())
        if mid:
            for closed_bar in agg.push_tick(ts_ms, mid):
                if self.on_bar_closed is not None:
                    self.on_bar_closed(name, closed_bar)

        if self.on_bar_live is not None:
            period_map = {TRENDBAR_PERIOD_M1: "1m", TRENDBAR_PERIOD_M5: "5m", TRENDBAR_PERIOD_M15: "15m"}
            for tb in getattr(ev, "trendbar", []):
                utc_min = int(getattr(tb, "utcTimestampInMinutes", 0) or 0)
                if utc_min <= 0:
                    continue
                tf_lbl = period_map.get(int(getattr(tb, "period", TRENDBAR_PERIOD_M15)), "15m")
                bar_ts_ms = utc_min * 60_000
                # Seed forming bar once per bucket; continuous tick MID drives live close (prevents BID vs MID flicker)
                if self._seeded_live_bar_ts.get((name, tf_lbl)) == bar_ts_ms and mid > 0:
                    continue
                self._seeded_live_bar_ts[(name, tf_lbl)] = bar_ts_ms
                live_bar = decode_trendbar(
                    low_raw=int(getattr(tb, "low", 0)),
                    delta_open=int(getattr(tb, "deltaOpen", 0)),
                    delta_high=int(getattr(tb, "deltaHigh", 0)),
                    delta_low=0,
                    delta_close=int(getattr(tb, "deltaClose", 0)),
                    utc_timestamp_in_minutes=utc_min,
                    volume=int(getattr(tb, "volume", 0)),
                    digits=digits,
                    tf=tf_lbl,
                )
                self.on_bar_live(name, live_bar)

    async def _handle_execution_event(self, ev: Any) -> None:
        exec_type = int(getattr(ev, "executionType", 0))
        err_code = str(getattr(ev, "errorCode", "") or "")
        deal = getattr(ev, "deal", None)
        pos = getattr(ev, "position", None)
        order = getattr(ev, "order", None)

        cid = str(getattr(order, "clientOrderId", "") or "") if order is not None else ""
        if exec_type in (EXECUTION_TYPE_ORDER_FILLED, 2, 7, 8) or err_code:
            logger.info(
                "cTrader exec event: type=%s err=%s cid=%s pos_id=%s",
                exec_type,
                err_code,
                cid,
                getattr(pos, "positionId", None) if pos is not None else None,
            )
        pending = self._pending_orders.get(cid)
        group_id = pending.position_group_id if pending else None

        if exec_type in (7, 8) or err_code:
            logger.warning("cTrader execution rejected: exec_type=%s err=%s cid=%s", exec_type, err_code, cid)
            self._pending_orders.pop(cid, None)
            self._planned_prices.pop(cid, None)
            if self.on_order_error is not None:
                with contextlib.suppress(Exception):
                    self.on_order_error(err_code or f"EXEC_TYPE_{exec_type}", f"Order rejected ({err_code or exec_type})")
            if self.notifier is not None:
                with contextlib.suppress(Exception):
                    await self.notifier.notify_health(f"⚠️ cTrader Order Rejected [{err_code or exec_type}] ({cid})")

        if deal is not None and int(getattr(deal, "dealId", 0)) > 0:
            close_det_bal = getattr(deal, "closePositionDetail", None)
            if close_det_bal is not None:
                raw_bal = int(getattr(close_det_bal, "balance", 0) or 0)
                if raw_bal > 0:
                    md_deal = int(getattr(deal, "moneyDigits", self.money_digits) or self.money_digits)
                    self.balance = scale_money(raw_bal, md_deal)
                    self.equity = self.balance
            await self._record_deal(deal, client_order_id=cid, position_group_id=group_id)

        pid_val = 0
        if pos is not None and int(getattr(pos, "positionId", 0)) > 0:
            pid = int(pos.positionId)
            pid_val = pid
            td = pos.tradeData
            sym_name = self.symbol_id_to_name.get(int(td.symbolId), "XAUUSD")
            vol = int(td.volume)
            pos_status = int(getattr(pos, "positionStatus", 1) or 1)
            if pos_status == 2 or vol <= 0:
                self._open_positions.pop(pid, None)
            else:
                prev_pos = self._open_positions.get(pid)
                open_ts = int(getattr(td, "openTimestamp", 0) or 0) or (prev_pos.open_ts_ms if prev_pos else int(time.time() * 1000))
                self._open_positions[pid] = BrokerPosition(
                    broker_position_id=pid,
                    client_order_id=cid or (prev_pos.client_order_id if prev_pos else f"pos-{pid}"),
                    symbol=sym_name,
                    direction=1 if int(td.tradeSide) == TRADE_SIDE_BUY else -1,
                    volume_cents=vol,
                    entry_price=float(getattr(pos, "price", 0.0)),
                    stop_loss=float(getattr(pos, "stopLoss", 0.0)),
                    take_profit=float(getattr(pos, "takeProfit", 0.0)) or None,
                    open_ts_ms=open_ts,
                )

        # Keep pending Limit/Stop orders in sync
        if order is not None and int(getattr(order, "orderId", 0) or 0) > 0:
            oid = int(order.orderId)
            otype = int(getattr(order, "orderType", 1) or 1)
            if otype in (ORDER_TYPE_LIMIT, ORDER_TYPE_STOP):
                if exec_type == 2:  # ORDER_ACCEPTED
                    td_o = getattr(order, "tradeData", None)
                    sid_o = int(getattr(td_o, "symbolId", 0) or 0) if td_o is not None else 0
                    self._pending_broker_orders[oid] = {
                        "order_id": oid,
                        "symbol": self.symbol_id_to_name.get(sid_o, "XAUUSD"),
                        "direction": 1 if (td_o is not None and int(getattr(td_o, "tradeSide", 1)) == TRADE_SIDE_BUY) else -1,
                        "order_type": "LIMIT" if otype == ORDER_TYPE_LIMIT else "STOP",
                        "volume_cents": int(getattr(td_o, "volume", 0) or 0) if td_o is not None else 0,
                        "target_price": float(getattr(order, "limitPrice", 0.0) or getattr(order, "stopPrice", 0.0)),
                        "stop_loss": float(getattr(order, "stopLoss", 0.0)) or None,
                        "take_profit": float(getattr(order, "takeProfit", 0.0)) or None,
                        "client_order_id": cid,
                    }
                elif exec_type in (EXECUTION_TYPE_ORDER_FILLED, 5, 6, 7):
                    self._pending_broker_orders.pop(oid, None)

        # Record slippage & post-fill SL/TP integrity verification (missing SL/TP or > 2*tick slippage)
        if exec_type == EXECUTION_TYPE_ORDER_FILLED and pending is not None and pos is not None:
            spec = self.symbol_specs.get(pending.symbol)
            tick = spec.tick_size if spec else 0.01
            digits = spec.digits if spec else 2
            fill_price = float(getattr(deal, "executionPrice", 0.0)) if deal is not None else float(getattr(pos, "price", 0.0))
            planned = self._planned_prices.pop(cid, self._last_prices.get(pending.symbol, fill_price))
            if fill_price > 0 and planned > 0:
                self.last_slippage_by_cid[cid] = round(abs(fill_price - planned), digits)
            broker_sl = float(getattr(pos, "stopLoss", 0.0) or 0.0)
            broker_tp = float(getattr(pos, "takeProfit", 0.0) or 0.0)
            missing_sl = bool(pending.stop_loss and pending.stop_loss > 0 and broker_sl <= 0)
            missing_tp = bool(pending.take_profit and pending.take_profit > 0 and broker_tp <= 0)
            if missing_sl or missing_tp or (fill_price > 0 and planned > 0 and abs(fill_price - planned) > 2.0 * tick):
                if self._loop is not None and not self._loop.is_closed():
                    asyncio.create_task(
                        self._verify_and_align_sltp(int(pos.positionId), pending.stop_loss, pending.take_profit)
                    )
                else:
                    self.amend_sl_tp(int(pos.positionId), pending.stop_loss, pending.take_profit)

        if cid and cid in self._order_waiters and (exec_type in (EXECUTION_TYPE_ORDER_FILLED, 7, 8) or err_code):
            waiter = self._order_waiters.pop(cid)
            if not waiter.done():
                waiter.set_result({
                    "ok": not (exec_type in (7, 8) or bool(err_code)),
                    "exec_type": exec_type,
                    "error_code": err_code,
                    "description": err_code or f"EXEC_TYPE_{exec_type}",
                    "position_id": pid_val,
                })

        if self.on_execution_event is not None:
            with contextlib.suppress(Exception):
                from core.execution_fsm import BrokerExecutionEvent, BrokerExecutionEventType
                ev_type_norm: BrokerExecutionEventType | None = None
                if exec_type in (7, 8) or err_code:
                    ev_type_norm = BrokerExecutionEventType.REJECTED
                elif exec_type == 2:
                    ev_type_norm = BrokerExecutionEventType.ACCEPTED
                elif exec_type == 4:
                    ev_type_norm = BrokerExecutionEventType.EXPIRED
                elif exec_type in (5, 6):
                    ev_type_norm = BrokerExecutionEventType.CANCELLED
                elif deal is not None and int(getattr(deal, "dealId", 0)) > 0:
                    d_vol_chk = float(getattr(deal, "filledVolume", 0) or getattr(deal, "volume", 0) or 0)
                    req_vol_chk = float(getattr(pending, "volume_cents", 0) or 0) if pending is not None else d_vol_chk
                    ev_type_norm = (
                        BrokerExecutionEventType.PARTIAL_FILL
                        if (req_vol_chk > 0 and d_vol_chk < req_vol_chk)
                        else BrokerExecutionEventType.FULL_FILL
                    )
                if ev_type_norm is not None:
                    md_ev = int(getattr(deal, "moneyDigits", self.money_digits) or self.money_digits) if deal is not None else self.money_digits
                    close_det_ev = getattr(deal, "closePositionDetail", None) if deal is not None else None
                    self.on_execution_event(
                        BrokerExecutionEvent(
                            event_type=ev_type_norm,
                            client_order_id=cid,
                            broker_order_id=str(getattr(order, "orderId", "") or "") or None if order is not None else None,
                            deal_id=str(getattr(deal, "dealId", "") or "") or None if deal is not None else None,
                            position_group_id=str(group_id or ""),
                            symbol=(pending.symbol if pending is not None else ""),
                            side=(pending.direction if pending is not None else 0),
                            requested_volume=float(pending.volume_cents) if pending is not None else 0.0,
                            executed_volume=float(getattr(deal, "filledVolume", 0) or getattr(deal, "volume", 0) or 0) if deal is not None else 0.0,
                            fill_price=float(getattr(deal, "executionPrice", 0.0) or 0.0) if deal is not None else 0.0,
                            commission=scale_money(int(getattr(deal, "commission", 0) or 0), md_ev) if deal is not None else 0.0,
                            swap=scale_money(int(getattr(close_det_ev, "swap", 0) or 0), md_ev) if close_det_ev is not None else 0.0,
                            broker_ts_ms=int(getattr(deal, "executionTimestamp", 0) or time.time() * 1000) if deal is not None else int(time.time() * 1000),
                            reason=err_code or f"EXEC_TYPE_{exec_type}",
                        )
                    )

        if self.on_positions_changed is not None:
            with contextlib.suppress(Exception):
                self.on_positions_changed()

    # ───────────────────────── Order Construction & BrokerAdapter ABC ─────────────────────────

    def _enforce_min_sl_distance(self, symbol: str, ref_price: float, sl: float, direction: int) -> float:
        spec = self.symbol_specs.get(symbol.upper())
        if not spec or spec.sl_distance <= 0 or ref_price <= 0 or sl <= 0:
            return sl
        min_dist = spec.sl_distance * spec.tick_size
        if abs(ref_price - sl) < min_dist:
            return round(ref_price - direction * min_dist, spec.digits)
        return sl

    def get_pending_orders(self) -> list[dict[str, Any]]:
        return list(self._pending_broker_orders.values())

    def cancel_pending_order(self, order_id: int) -> None:
        _, _, _, _, _, oa_pb2 = _import_ctrader()
        req = oa_pb2.ProtoOACancelOrderReq()
        req.ctidTraderAccountId = self._account_id()
        req.orderId = int(order_id)
        self._pending_broker_orders.pop(int(order_id), None)
        if self._reactor is not None and self._client is not None:
            self._reactor.callFromThread(self._dispatch_client_send, req, None, True)

    def build_market_order_proto(self, req: OrderRequest, current_price: float) -> Any:
        """Build MARKET ProtoOANewOrderReq strictly with relativeStopLoss/relativeTakeProfit (never absolute)."""
        _, _, _, _, _, oa_pb2 = _import_ctrader()
        if len(req.client_order_id) > 50:
            raise ValueError(f"clientOrderId exceeds 50 chars: {req.client_order_id}")
        spec = self.symbol_specs.get(req.symbol)
        sid = spec.symbol_id if spec else 1
        digits = spec.digits if spec else 2
        min_sl_dist = (spec.sl_distance * spec.tick_size) if (spec and spec.sl_distance > 0) else 0.0

        ok_sltp, err_sltp, norm_sl, norm_tp = validate_and_normalize_sltp(
            req.direction,
            current_price,
            req.stop_loss if (req.stop_loss and req.stop_loss > 0) else None,
            req.take_profit if (req.take_profit and req.take_profit > 0) else None,
            min_sl_dist=min_sl_dist,
            digits=digits,
        )
        if not ok_sltp and err_sltp in ("BUY_SL_MUST_BE_BELOW_ENTRY", "SELL_SL_MUST_BE_ABOVE_ENTRY", "BUY_TP_MUST_BE_ABOVE_ENTRY", "SELL_TP_MUST_BE_BELOW_ENTRY"):
            raise ValueError(f"Invalid SL/TP side for {req.symbol}: {err_sltp} (ref={current_price}, sl={req.stop_loss}, tp={req.take_profit})")

        eff_sl = norm_sl if norm_sl is not None else self._enforce_min_sl_distance(req.symbol, current_price, req.stop_loss, req.direction)
        eff_tp = norm_tp if norm_tp is not None else req.take_profit
        sl_dist = abs(current_price - eff_sl)
        tp_dist = abs(eff_tp - current_price) if eff_tp is not None else None
        rel_sl, rel_tp = calc_relative_sl_tp(sl_dist, tp_dist)

        msg = oa_pb2.ProtoOANewOrderReq()
        msg.ctidTraderAccountId = self._account_id()
        msg.symbolId = sid
        msg.orderType = ORDER_TYPE_MARKET
        msg.tradeSide = TRADE_SIDE_BUY if req.direction == 1 else TRADE_SIDE_SELL
        msg.volume = int(req.volume_cents)
        msg.clientOrderId = req.client_order_id
        msg.label = req.strategy_id
        msg.relativeStopLoss = rel_sl
        if rel_tp is not None:
            msg.relativeTakeProfit = rel_tp
        return msg

    def submit_two_leg_entry(
        self,
        position_group_id: str,
        strategy_id: str,
        symbol: str,
        direction: int,
        total_volume_cents: int,
        stop_loss: float,
        tp1: float,
        tp2: float,
    ) -> list[str]:
        """Submit Hedging 2-leg or Netting 1-leg entry under one position_group_id."""
        if not self.fsm.trading_enabled:
            raise RuntimeError("Trading disabled until Startup Reconciliation completes")
        spec = self.symbol_specs.get(symbol)
        step = spec.step_volume if spec else 100
        min_v = spec.min_volume if spec else 100

        cids: list[str] = []
        if self.account_mode == "HEDGING":
            v1, v2 = split_two_legs(total_volume_cents, step, min_v)
            if v1 > 0:
                cid1 = make_client_order_id(position_group_id, "L1")
                self.submit_order(
                    OrderRequest(cid1, position_group_id, strategy_id, symbol, direction, v1, stop_loss, tp1, "L1_TP1")
                )
                cids.append(cid1)
            if v2 > 0:
                cid2 = make_client_order_id(position_group_id, "L2")
                self.submit_order(
                    OrderRequest(cid2, position_group_id, strategy_id, symbol, direction, v2, stop_loss, tp2, "L2_TP2")
                )
                cids.append(cid2)
        else:
            cid = make_client_order_id(position_group_id, "S1")
            self.submit_order(
                OrderRequest(cid, position_group_id, strategy_id, symbol, direction, total_volume_cents, stop_loss, tp2, "SINGLE")
            )
            cids.append(cid)
        return cids

    async def submit_two_leg_entry_rpc(
        self,
        position_group_id: str,
        strategy_id: str,
        symbol: str,
        direction: int,
        total_volume_cents: int,
        stop_loss: float,
        tp1: float,
        tp2: float,
        timeout: float = 6.0,
    ) -> dict[str, Any]:
        """Submit Hedging 2-leg entry over RPC with automatic Leg 1 rollback if Leg 2 fails."""
        if not self.fsm.trading_enabled:
            raise RuntimeError("Trading disabled until Startup Reconciliation completes")
        spec = self.symbol_specs.get(symbol)
        step = spec.step_volume if spec else 100
        min_v = spec.min_volume if spec else 100
        v1, v2 = split_two_legs(total_volume_cents, step, min_v)
        if v1 <= 0:
            return {"ok": False, "error_code": "INVALID_VOLUME", "rolled_back": False, "client_order_ids": []}

        cid1 = make_client_order_id(position_group_id, "L1")
        r1 = await self.submit_market_order_rpc(
            OrderRequest(cid1, position_group_id, strategy_id, symbol, direction, v1, stop_loss, tp1, "L1"),
            timeout=timeout,
        )
        if not r1.get("ok"):
            return {"ok": False, "error_code": r1.get("error_code", "LEG1_FAILED"), "rolled_back": False, "leg1": r1, "client_order_ids": []}

        if v2 <= 0:
            return {"ok": True, "rolled_back": False, "leg1": r1, "client_order_ids": [cid1]}

        cid2 = make_client_order_id(position_group_id, "L2")
        r2 = await self.submit_market_order_rpc(
            OrderRequest(cid2, position_group_id, strategy_id, symbol, direction, v2, stop_loss, tp2, "L2"),
            timeout=timeout,
        )
        if not r2.get("ok"):
            rolled_back = False
            pos_id_1 = int(r1.get("position_id") or 0)
            if pos_id_1 > 0:
                rb = await self.close_position_rpc(pos_id_1)
                rolled_back = bool(rb.get("ok", False))
            logger.error(
                "Two-leg entry partial failure for %s: Leg 2 failed (%s); Leg 1 rollback=%s (pos_id=%s)",
                position_group_id, r2.get("error_code"), rolled_back, pos_id_1,
            )
            return {
                "ok": False,
                "error_code": r2.get("error_code", "LEG2_FAILED"),
                "rolled_back": rolled_back,
                "leg1": r1,
                "leg2": r2,
                "client_order_ids": [cid1],
            }
        return {"ok": True, "rolled_back": False, "leg1": r1, "leg2": r2, "client_order_ids": [cid1, cid2]}

    async def submit_pending_order_rpc(
        self,
        position_group_id: str,
        strategy_id: str,
        symbol: str,
        direction: int,
        order_type: str,
        volume_cents: int,
        target_price: float,
        stop_loss: Optional[float] = None,
        take_profit: Optional[float] = None,
        timeout: float = 6.0,
    ) -> dict[str, Any]:
        """Submit LIMIT or STOP pending order over _rpc and return broker result."""
        if not self.fsm.trading_enabled:
            raise RuntimeError("Trading gate locked until Startup Reconciliation completes")
        _, _, _, _, _, oa_pb2 = _import_ctrader()
        cid = make_client_order_id(position_group_id, "P1")
        if len(cid) > 50:
            raise ValueError(f"clientOrderId exceeds 50 chars: {cid}")
        spec = self.symbol_specs.get(symbol.upper())
        sid = spec.symbol_id if spec else 1
        digits = spec.digits if spec else 2

        msg = oa_pb2.ProtoOANewOrderReq()
        msg.ctidTraderAccountId = self._account_id()
        msg.symbolId = sid
        msg.tradeSide = TRADE_SIDE_BUY if direction == 1 else TRADE_SIDE_SELL
        msg.volume = int(volume_cents)
        msg.clientOrderId = cid
        msg.label = strategy_id
        tgt = round(float(target_price), digits)
        if order_type.upper() == "LIMIT":
            msg.orderType = ORDER_TYPE_LIMIT
            msg.limitPrice = tgt
        else:
            msg.orderType = ORDER_TYPE_STOP
            msg.stopPrice = tgt
        if stop_loss is not None and stop_loss > 0:
            msg.stopLoss = round(float(self._enforce_min_sl_distance(symbol, tgt, stop_loss, direction)), digits)
        if take_profit is not None and take_profit > 0:
            msg.takeProfit = round(float(take_profit), digits)

        res = await self._rpc(msg, timeout=timeout)
        cls_name = type(res).__name__
        if cls_name in ("ProtoOAOrderErrorEvent", "ProtoOAErrorRes"):
            code = str(getattr(res, "errorCode", "PENDING_ERROR") or "PENDING_ERROR")
            desc = str(getattr(res, "description", "") or getattr(res, "errorMessage", "") or code)
            return {"ok": False, "error_code": code, "description": desc}
        if cls_name == "ProtoOAExecutionEvent":
            et = int(getattr(res, "executionType", 0))
            ec = str(getattr(res, "errorCode", "") or "")
            if et in (7, 8) or ec:
                return {"ok": False, "error_code": ec or f"EXEC_TYPE_{et}", "description": ec or f"Pending rejected ({et})"}
        if self.on_positions_changed is not None:
            with contextlib.suppress(Exception):
                self.on_positions_changed()
        return {"ok": True, "client_order_id": cid}

    async def cancel_pending_order_rpc(self, order_id: int, timeout: float = 6.0) -> dict[str, Any]:
        _, _, _, _, _, oa_pb2 = _import_ctrader()
        req = oa_pb2.ProtoOACancelOrderReq()
        req.ctidTraderAccountId = self._account_id()
        req.orderId = int(order_id)
        res = await self._rpc(req, timeout=timeout)
        cls_name = type(res).__name__
        if cls_name in ("ProtoOAOrderErrorEvent", "ProtoOAErrorRes"):
            code = str(getattr(res, "errorCode", "CANCEL_ERROR") or "CANCEL_ERROR")
            desc = str(getattr(res, "description", "") or getattr(res, "errorMessage", "") or code)
            return {"ok": False, "error_code": code, "description": desc}
        self._pending_broker_orders.pop(int(order_id), None)
        if self.on_positions_changed is not None:
            with contextlib.suppress(Exception):
                self.on_positions_changed()
        return {"ok": True, "cancelled_order_id": int(order_id)}

    def submit_pending_order(
        self,
        position_group_id: str,
        strategy_id: str,
        symbol: str,
        direction: int,
        order_type: str,
        volume_cents: int,
        target_price: float,
        stop_loss: Optional[float] = None,
        take_profit: Optional[float] = None,
    ) -> str:
        """Submit a LIMIT or STOP pending order to cTrader."""
        if not self.fsm.trading_enabled:
            raise RuntimeError("Trading gate locked until Startup Reconciliation completes")
        _, _, _, _, _, oa_pb2 = _import_ctrader()
        cid = make_client_order_id(position_group_id, "P1")
        if len(cid) > 50:
            raise ValueError(f"clientOrderId exceeds 50 chars: {cid}")
        spec = self.symbol_specs.get(symbol.upper())
        sid = spec.symbol_id if spec else 1

        msg = oa_pb2.ProtoOANewOrderReq()
        msg.ctidTraderAccountId = self._account_id()
        msg.symbolId = sid
        msg.tradeSide = TRADE_SIDE_BUY if direction == 1 else TRADE_SIDE_SELL
        msg.volume = int(volume_cents)
        msg.clientOrderId = cid
        msg.label = strategy_id
        if order_type.upper() == "LIMIT":
            msg.orderType = ORDER_TYPE_LIMIT
            msg.limitPrice = float(target_price)
        else:
            msg.orderType = ORDER_TYPE_STOP
            msg.stopPrice = float(target_price)
        if stop_loss is not None and stop_loss > 0:
            msg.stopLoss = float(self._enforce_min_sl_distance(symbol, target_price, stop_loss, direction))
        if take_profit is not None and take_profit > 0:
            msg.takeProfit = float(take_profit)
        if self._reactor is not None and self._client is not None:
            self._reactor.callFromThread(self._dispatch_client_send, msg, None, True)
        return cid

    async def submit_market_order_rpc(self, req: OrderRequest, timeout: float = 6.0) -> dict[str, Any]:
        """Submit MARKET order over _rpc and await broker confirmation or exact rejection."""
        if not self.fsm.trading_enabled:
            raise RuntimeError("Trading gate locked until Startup Reconciliation completes")
        ref_price = resolve_entry_reference_price(
            req.direction,
            self._last_bids.get(req.symbol),
            self._last_asks.get(req.symbol),
            self._last_prices.get(req.symbol),
        )
        if ref_price is None or ref_price <= 0:
            ref_price = req.stop_loss
        self._planned_prices[req.client_order_id] = ref_price
        proto = self.build_market_order_proto(req, current_price=ref_price)
        self._pending_orders[req.client_order_id] = req
        logger.info(
            "Submitting cTrader order: sym=%s sid=%s side=%s vol=%s relSL=%s relTP=%s cid=%s",
            req.symbol, proto.symbolId, proto.tradeSide, proto.volume,
            getattr(proto, "relativeStopLoss", None), getattr(proto, "relativeTakeProfit", None), req.client_order_id,
        )
        assert self._loop is not None
        waiter: asyncio.Future[dict[str, Any]] = self._loop.create_future()
        self._order_waiters[req.client_order_id] = waiter
        try:
            res = await self._rpc(proto, timeout=timeout)
            cls_name = type(res).__name__
            if cls_name in ("ProtoOAOrderErrorEvent", "ProtoOAErrorRes"):
                code = str(getattr(res, "errorCode", "ORDER_ERROR") or "ORDER_ERROR")
                desc = str(getattr(res, "description", "") or getattr(res, "errorMessage", "") or code)
                return {"ok": False, "error_code": code, "description": desc}
            if cls_name == "ProtoOAExecutionEvent":
                et = int(getattr(res, "executionType", 0))
                ec = str(getattr(res, "errorCode", "") or "")
                if et in (7, 8) or ec:
                    return {"ok": False, "error_code": ec or f"EXEC_TYPE_{et}", "description": ec or f"Order rejected ({et})"}
                if et == EXECUTION_TYPE_ORDER_FILLED:
                    pos = getattr(res, "position", None)
                    return {"ok": True, "status": "FILLED", "position_id": int(getattr(pos, "positionId", 0) or 0)}
            # Order accepted; wait briefly for async ORDER_FILLED event
            try:
                fill_res = await asyncio.wait_for(waiter, timeout=2.5)
                return fill_res
            except asyncio.TimeoutError:
                await self.async_reconcile()
                return {
                    "ok": False,
                    "error_code": "RPC_TIMEOUT_RECONCILING",
                    "status": "RECONCILING",
                    "description": "Order fill confirmation timed out; broker reconciliation executed",
                }
        finally:
            self._order_waiters.pop(req.client_order_id, None)
            self._pending_orders.pop(req.client_order_id, None)
            self._planned_prices.pop(req.client_order_id, None)

    async def amend_sl_tp_rpc(
        self,
        broker_position_id: int,
        sl: Optional[float],
        tp: Optional[float],
        clear_sl: bool = False,
        clear_tp: bool = False,
        timeout: float = 6.0,
    ) -> dict[str, Any]:
        _, _, _, _, _, oa_pb2 = _import_ctrader()
        pos = self._open_positions.get(broker_position_id)
        # Preserve untouched SL/TP so ProtoOAAmendPositionSLTPReq never wipes the other protection level
        if clear_sl:
            adj_sl = None
        elif sl is not None and float(sl) > 0:
            adj_sl = float(sl)
        elif pos is not None and pos.stop_loss and pos.stop_loss > 0:
            adj_sl = float(pos.stop_loss)
        else:
            adj_sl = None

        if clear_tp:
            adj_tp = None
        elif tp is not None and float(tp) > 0:
            adj_tp = float(tp)
        elif pos is not None and pos.take_profit and pos.take_profit > 0:
            adj_tp = float(pos.take_profit)
        else:
            adj_tp = None

        if adj_sl is not None and pos is not None:
            cur_ref = resolve_exit_reference_price(
                pos.direction,
                self._last_bids.get(pos.symbol),
                self._last_asks.get(pos.symbol),
                self._last_prices.get(pos.symbol, pos.entry_price),
            ) or pos.entry_price
            spec_p = self.symbol_specs.get(pos.symbol.upper())
            dig_p = spec_p.digits if spec_p else 2
            if sl is not None and float(sl) > 0:
                adj_sl = round(self._enforce_min_sl_distance(pos.symbol, cur_ref, adj_sl, pos.direction), dig_p)
            else:
                adj_sl = round(adj_sl, dig_p)
        if adj_tp is not None and pos is not None:
            spec_p = self.symbol_specs.get(pos.symbol.upper())
            dig_p = spec_p.digits if spec_p else 2
            adj_tp = round(adj_tp, dig_p)

        req = oa_pb2.ProtoOAAmendPositionSLTPReq()
        req.ctidTraderAccountId = self._account_id()
        req.positionId = int(broker_position_id)
        if not clear_sl and adj_sl is not None and float(adj_sl) > 0:
            req.stopLoss = float(adj_sl)
        if not clear_tp and adj_tp is not None and float(adj_tp) > 0:
            req.takeProfit = float(adj_tp)

        res = await self._rpc(req, timeout=timeout)
        cls_name = type(res).__name__
        if cls_name in ("ProtoOAOrderErrorEvent", "ProtoOAErrorRes"):
            code = str(getattr(res, "errorCode", "AMEND_ERROR") or "AMEND_ERROR")
            desc = str(getattr(res, "description", "") or getattr(res, "errorMessage", "") or code)
            return {"ok": False, "error_code": code, "description": desc}
        if cls_name == "ProtoOAExecutionEvent":
            et = int(getattr(res, "executionType", 0))
            ec = str(getattr(res, "errorCode", "") or "")
            if et in (7, 8) or ec:
                return {"ok": False, "error_code": ec or f"EXEC_TYPE_{et}", "description": ec or f"Amend rejected ({et})"}
        if pos is not None:
            pos.stop_loss = 0.0 if clear_sl else (float(adj_sl) if adj_sl is not None else 0.0)
            pos.take_profit = None if clear_tp else (float(adj_tp) if adj_tp is not None else None)
            if self.on_positions_changed is not None:
                with contextlib.suppress(Exception):
                    self.on_positions_changed()
        return {"ok": True}

    async def close_position_rpc(
        self,
        broker_position_id: int,
        volume_cents: Optional[int] = None,
        timeout: float = 6.0,
    ) -> dict[str, Any]:
        _, _, _, _, _, oa_pb2 = _import_ctrader()
        pos = self._open_positions.get(broker_position_id)
        vol = volume_cents if volume_cents is not None else (pos.volume_cents if pos is not None else 0)
        if vol <= 0:
            return {"ok": False, "error_code": "ZERO_VOLUME", "description": "Position volume is 0"}
        req = oa_pb2.ProtoOAClosePositionReq()
        req.ctidTraderAccountId = self._account_id()
        req.positionId = int(broker_position_id)
        req.volume = int(vol)
        res = await self._rpc(req, timeout=timeout)
        cls_name = type(res).__name__
        if cls_name in ("ProtoOAOrderErrorEvent", "ProtoOAErrorRes"):
            code = str(getattr(res, "errorCode", "CLOSE_ERROR") or "CLOSE_ERROR")
            desc = str(getattr(res, "description", "") or getattr(res, "errorMessage", "") or code)
            return {"ok": False, "error_code": code, "description": desc}
        return {"ok": True}

    def submit_order(self, req: OrderRequest) -> None:
        if not self.fsm.trading_enabled:
            raise RuntimeError("Trading gate locked until Startup Reconciliation completes")
        ref_price = resolve_entry_reference_price(
            req.direction,
            self._last_bids.get(req.symbol),
            self._last_asks.get(req.symbol),
            self._last_prices.get(req.symbol),
        )
        if ref_price is None or ref_price <= 0:
            ref_price = req.stop_loss
        self._planned_prices[req.client_order_id] = ref_price
        proto = self.build_market_order_proto(req, current_price=ref_price)
        self._pending_orders[req.client_order_id] = req
        if self._reactor is not None and self._client is not None:
            self._reactor.callFromThread(self._dispatch_client_send, proto, None, True)

    def cancel_order(self, client_order_id: str) -> None:
        self._pending_orders.pop(client_order_id, None)

    def close_position(self, broker_position_id: int, volume_cents: Optional[int] = None) -> None:
        _, _, _, _, _, oa_pb2 = _import_ctrader()
        pos = self._open_positions.get(broker_position_id)
        vol = volume_cents if volume_cents is not None else (pos.volume_cents if pos is not None else 0)
        if vol <= 0:
            return
        req = oa_pb2.ProtoOAClosePositionReq()
        req.ctidTraderAccountId = self._account_id()
        req.positionId = int(broker_position_id)
        req.volume = int(vol)
        if self._reactor is not None and self._client is not None:
            self._reactor.callFromThread(self._dispatch_client_send, req, None, True)

    def amend_sl_tp(
        self,
        broker_position_id: int,
        sl: Optional[float],
        tp: Optional[float],
        clear_sl: bool = False,
        clear_tp: bool = False,
    ) -> None:
        """Fire-and-forget SL/TP amend. Preserves untouched leg and NEVER mutates local state before broker ACK."""
        _, _, _, _, _, oa_pb2 = _import_ctrader()
        pos = self._open_positions.get(broker_position_id)
        if clear_sl:
            adj_sl = None
        elif sl is not None and float(sl) > 0:
            adj_sl = float(sl)
        elif pos is not None and pos.stop_loss and pos.stop_loss > 0:
            adj_sl = float(pos.stop_loss)
        else:
            adj_sl = None

        if clear_tp:
            adj_tp = None
        elif tp is not None and float(tp) > 0:
            adj_tp = float(tp)
        elif pos is not None and pos.take_profit and pos.take_profit > 0:
            adj_tp = float(pos.take_profit)
        else:
            adj_tp = None

        if adj_sl is not None and pos is not None and sl is not None and float(sl) > 0:
            cur_ref = resolve_exit_reference_price(
                pos.direction,
                self._last_bids.get(pos.symbol),
                self._last_asks.get(pos.symbol),
                self._last_prices.get(pos.symbol, pos.entry_price),
            ) or pos.entry_price
            adj_sl = self._enforce_min_sl_distance(pos.symbol, cur_ref, adj_sl, pos.direction)

        req = oa_pb2.ProtoOAAmendPositionSLTPReq()
        req.ctidTraderAccountId = self._account_id()
        req.positionId = int(broker_position_id)
        if not clear_sl and adj_sl is not None and float(adj_sl) > 0:
            req.stopLoss = float(adj_sl)
        if not clear_tp and adj_tp is not None and float(adj_tp) > 0:
            req.takeProfit = float(adj_tp)
        if self._reactor is not None and self._client is not None:
            self._reactor.callFromThread(self._dispatch_client_send, req, None, True)

    def flatten_all(self) -> int:
        """Close all tracked open broker positions immediately (Kill Switch)."""
        self.fsm.halt_trading()
        pids = list(self._open_positions.keys())
        for pid in pids:
            self.close_position(pid, None)
        return len(pids)

    def reconcile(self) -> list[BrokerPosition]:
        return list(self._open_positions.values())

    def get_balance(self) -> float:
        base = self.balance if self.balance > 0 else self.equity
        return round(float(base), 2)

    def get_equity(self) -> float:
        base = self.balance if self.balance > 0 else self.equity
        if not self._open_positions or base <= 0:
            return round(base, 2)
        unrealized = 0.0
        for pos in self._open_positions.values():
            cur_px = resolve_exit_reference_price(
                pos.direction,
                self._last_bids.get(pos.symbol),
                self._last_asks.get(pos.symbol),
                self._last_prices.get(pos.symbol),
            )
            if not cur_px or pos.entry_price <= 0 or pos.volume_cents <= 0:
                continue
            sym_u = pos.symbol.upper()
            meta = get_symbol_meta(sym_u)
            spec = self.symbol_specs.get(pos.symbol)
            lot_size = spec.lot_size if spec else meta.lot_size_cents
            lots = pos.volume_cents / lot_size if lot_size else 0.0
            fx = compute_fx_quote_to_acct(sym_u, float(cur_px))
            unrealized += (float(cur_px) - pos.entry_price) * pos.direction * lots * meta.contract_size * fx
        return round(base + unrealized, 2)

    def get_open_positions(self) -> list[BrokerPosition]:
        return list(self._open_positions.values())

    def _effective_leverage(self) -> float:
        if getattr(self, "leverage_in_cents", 0) and self.leverage_in_cents > 0:
            return max(10.0, float(self.leverage_in_cents) / 100.0)
        return 100.0

    def estimate_order_margin(self, symbol: str, volume_cents: int, price: float | None = None) -> float:
        sym_u = symbol.upper()
        spec = self.symbol_specs.get(sym_u)
        lot_size = spec.lot_size if spec else 10_000
        lots = float(volume_cents) / float(lot_size) if lot_size else 0.0
        px = float(price or self._last_prices.get(sym_u) or 0.0)
        if px <= 0:
            px = 3700.0 if sym_u.startswith("XAU") else (40.0 if sym_u.startswith("XAG") else 1.0)
        if sym_u.startswith("XAU"):
            notional = px * lots * 100.0
        elif sym_u.startswith("XAG"):
            notional = px * lots * 5000.0
        elif sym_u.startswith("USD"):
            notional = lots * 100_000.0
        else:
            notional = px * lots * 100_000.0
        return round(notional / self._effective_leverage(), 2)

    def get_margin_status(self) -> dict[str, float]:
        eq = self.get_equity()
        used = 0.0
        for p in self._open_positions.values():
            px = self._last_prices.get(p.symbol) or p.entry_price
            used += self.estimate_order_margin(p.symbol, p.volume_cents, px)
        free = round(max(0.0, eq - used), 2)
        return {
            "equity": eq,
            "used_margin": round(used, 2),
            "free_margin": free,
            "leverage": round(self._effective_leverage(), 1),
        }

    # ───────────────────────── 20-Day OAuth Refresh ─────────────────────────

    async def _oauth_refresh_loop(self) -> None:
        while not self._stopped:
            await asyncio.sleep(3_600)
            if self.connected and self.oauth_mgr.needs_refresh():
                with contextlib.suppress(Exception):
                    await self.refresh_oauth_token()

    async def refresh_oauth_token(self) -> int:
        _, _, _, _, _, oa_pb2 = _import_ctrader()
        tok = self.oauth_mgr.load()
        if not tok:
            raise RuntimeError("No stored OAuth token to refresh")
        req = oa_pb2.ProtoOARefreshTokenReq()
        req.refreshToken = str(tok["refresh_token"])
        res = await self._rpc(req)
        expires_at = self.oauth_mgr.save_atomic(
            access_token=str(res.accessToken),
            refresh_token=str(res.refreshToken),
            expires_in=int(getattr(res, "expiresIn", 2_628_000)),
        )
        if self.notifier is not None:
            await self.notifier.notify_health("cTrader OAuth token rotated atomically.")
        return expires_at


async def fetch_ctrader_accounts(
    client_id: str,
    client_secret: str,
    access_token: str,
    env: str = "DEMO",
    timeout: float = 12.0,
    client_factory: Optional[Callable[..., Any]] = None,
    reactor_ref: Any = None,
) -> list[dict[str, Any]]:
    """Connect briefly to cTrader Open API to list all accounts accessible by an OAuth token."""
    Client, EndPoints, Protobuf, TcpProtocol, _common_pb2, oa_pb2 = _import_ctrader()
    loop = asyncio.get_running_loop()
    connected_fut: asyncio.Future[None] = loop.create_future()
    pending_rpc: dict[str, asyncio.Future[Any]] = {}
    seq = 0

    def _on_connected(_c: Any) -> None:
        if not connected_fut.done():
            loop.call_soon_threadsafe(connected_fut.set_result, None)

    def _on_disconnected(_c: Any, reason: Any = None) -> None:
        err = ConnectionError(f"Disconnected: {reason}")
        if not connected_fut.done():
            loop.call_soon_threadsafe(connected_fut.set_exception, err)
        for fut in list(pending_rpc.values()):
            if not fut.done():
                loop.call_soon_threadsafe(fut.set_exception, err)

    def _on_message(_c: Any, msg: Any) -> None:
        msg_id = getattr(msg, "clientMsgId", None)
        inner = msg
        if hasattr(msg, "payloadType") and hasattr(msg, "payload") and isinstance(msg.payload, (bytes, bytearray)):
            inner = Protobuf.extract(msg)
        if msg_id and msg_id in pending_rpc:
            fut = pending_rpc[msg_id]
            if not fut.done():
                loop.call_soon_threadsafe(fut.set_result, inner)

    if client_factory is not None:
        reactor = reactor_ref
        client = client_factory(on_connected=_on_connected, on_disconnected=_on_disconnected, on_message=_on_message)
    else:
        reactor = reactor_ref or SharedTwistedRuntime.get_reactor()
        host = EndPoints.PROTOBUF_LIVE_HOST if env.upper() in ("LIVE", "SHADOW") else EndPoints.PROTOBUF_DEMO_HOST
        client = Client(host, EndPoints.PROTOBUF_PORT, TcpProtocol, numberOfMessagesToSendPerSecond=20)
        client.setConnectedCallback(_on_connected)
        client.setDisconnectedCallback(_on_disconnected)
        client.setMessageReceivedCallback(_on_message)
        reactor.callFromThread(client.startService)

    async def _rpc(proto_msg: Any) -> Any:
        nonlocal seq
        seq += 1
        mid = f"acct-list-{seq}"
        fut: asyncio.Future[Any] = loop.create_future()
        pending_rpc[mid] = fut
        try:
            reactor.callFromThread(client.send, proto_msg, clientMsgId=mid)
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            pending_rpc.pop(mid, None)

    try:
        await asyncio.wait_for(connected_fut, timeout=timeout)

        app_req = oa_pb2.ProtoOAApplicationAuthReq()
        app_req.clientId = client_id
        app_req.clientSecret = client_secret
        app_res = await _rpc(app_req)
        if type(app_res).__name__ in ("ProtoOAOrderErrorEvent", "ProtoOAErrorRes"):
            code = getattr(app_res, "errorCode", "APP_AUTH_ERR")
            desc = getattr(app_res, "description", "") or getattr(app_res, "errorMessage", "") or code
            raise ValueError(f"cTrader App Auth failed [{code}]: {desc}")

        acc_req = oa_pb2.ProtoOAGetAccountListByAccessTokenReq()
        acc_req.accessToken = access_token
        acc_res = await _rpc(acc_req)
        if type(acc_res).__name__ in ("ProtoOAOrderErrorEvent", "ProtoOAErrorRes"):
            code = getattr(acc_res, "errorCode", "ACC_LIST_ERR")
            desc = getattr(acc_res, "description", "") or getattr(acc_res, "errorMessage", "") or code
            raise ValueError(f"cTrader Account List failed [{code}]: {desc}")

        results: list[dict[str, Any]] = []
        for a in getattr(acc_res, "ctidTraderAccount", []):
            results.append({
                "ctid_trader_account_id": str(getattr(a, "ctidTraderAccountId", "")),
                "trader_login": str(getattr(a, "traderLogin", "")),
                "is_live": bool(getattr(a, "isLive", False)),
                "broker_title": str(getattr(a, "brokerTitle", "") or ""),
                "deposit_currency": str(getattr(a, "depositCurrency", "USD") or "USD"),
            })
        return results
    finally:
        if reactor is not None and client is not None:
            with contextlib.suppress(Exception):
                reactor.callFromThread(client.stopService)
