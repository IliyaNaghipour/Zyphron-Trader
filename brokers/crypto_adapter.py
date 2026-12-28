"""Lightweight async Crypto Exchange adapter for Binance & Bybit (Mainnet & Testnet)."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import math
import time
import zlib
from typing import Any, Callable, Literal, Optional
from urllib.parse import urlencode

import httpx

from brokers.base import BrokerAdapter, BrokerPosition, OrderRequest
from brokers.ctrader_adapter import SymbolSpec
from core.execution_fsm import ExecutionFSM, make_client_order_id
from core.risk_calculator import get_symbol_meta
from storage import brokers_repo
from storage.db import Database

logger = logging.getLogger(__name__)

DEFAULT_CRYPTO_SYMBOLS: tuple[str, ...] = ("PAXGUSDT", "BTCUSDT", "ETHUSDT", "SOLUSDT")

BINANCE_ENDPOINTS: dict[tuple[str, str], str] = {
    ("SPOT", "MAINNET"): "https://api.binance.com",
    ("SPOT", "TESTNET"): "https://testnet.binance.vision",
    ("FUTURES", "MAINNET"): "https://fapi.binance.com",
    ("FUTURES", "TESTNET"): "https://testnet.binancefuture.com",
}

BYBIT_ENDPOINTS: dict[str, str] = {
    "MAINNET": "https://api.bybit.com",
    "TESTNET": "https://api-testnet.bybit.com",
}


def _default_crypto_specs() -> dict[str, SymbolSpec]:
    defaults = {
        "PAXGUSDT": (2, 100, 1),
        "BTCUSDT": (2, 100, 1),
        "ETHUSDT": (2, 100, 1),
        "SOLUSDT": (2, 100, 10),
    }
    specs: dict[str, SymbolSpec] = {}
    for idx, (sym, (digits, min_v, step_v)) in enumerate(defaults.items(), start=1001):
        specs[sym] = SymbolSpec(
            symbol_id=idx,
            name=sym,
            digits=digits,
            pip_position=digits,
            lot_size=10_000,  # 10_000 volume_cents == 1.00 base unit; 100 == 0.01
            min_volume=min_v,
            max_volume=10_000_000,
            step_volume=step_v,
            tick_size=10.0 ** (-digits),
        )
    return specs


class CryptoExchangeAdapter(BrokerAdapter):
    """Unified async REST adapter for Binance (Spot/USDT-M Futures) and Bybit V5."""

    def __init__(
        self,
        *,
        db: Database,
        fsm: ExecutionFSM,
        exchange: Literal["BINANCE", "BYBIT"],
        env: Literal["TESTNET", "MAINNET"],
        market_type: Literal["SPOT", "FUTURES"],
        api_key: str,
        api_secret: str,
        connection_id: str | None = None,
        user_id: int | None = None,
        on_spot: Optional[Callable[[str, float, float, int], Any]] = None,
        on_positions_changed: Optional[Callable[[], Any]] = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.db = db
        self.fsm = fsm
        self.exchange = exchange.upper()
        self.env = env.upper()
        self.market_type = market_type.upper()
        self.api_key = api_key.strip()
        self.api_secret = api_secret.strip()
        self.connection_id = connection_id
        self.user_id = user_id
        self.on_spot = on_spot
        self.on_positions_changed = on_positions_changed
        self._transport = transport

        self.feed_source = f"{self.exchange}_{self.env}"
        self.connected: bool = False
        self.reconciled: bool = False
        self.balance: float = 0.0
        self.equity: float = 0.0
        self.leverage_in_cents: int = 100 if self.market_type == "SPOT" else 1000
        self.symbol_specs: dict[str, SymbolSpec] = _default_crypto_specs()

        self._open_positions: dict[int, BrokerPosition] = {}
        self._bybit_position_idx: dict[int, int] = {}
        self._pending_orders: list[dict[str, Any]] = []
        self._last_prices: dict[str, float] = {}
        self._poll_task: Optional[asyncio.Task[None]] = None
        self._stopped: bool = False
        self._client: Optional[httpx.AsyncClient] = None

    def _base_url(self) -> str:
        if self.exchange == "BINANCE":
            return BINANCE_ENDPOINTS[(self.market_type, self.env)]
        return BYBIT_ENDPOINTS[self.env]

    def _get_http(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self._base_url(),
                timeout=12.0,
                transport=self._transport,
            )
        return self._client

    # ───────────────────────── Signing Helpers ─────────────────────────

    def _binance_signed_params(self, params: dict[str, Any]) -> str:
        p = {**params, "timestamp": int(time.time() * 1000), "recvWindow": 5000}
        qs = urlencode(p)
        sig = hmac.new(self.api_secret.encode("utf-8"), qs.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{qs}&signature={sig}"

    def _bybit_headers(self, payload_str: str) -> dict[str, str]:
        ts = str(int(time.time() * 1000))
        recv_win = "5000"
        pre_sign = f"{ts}{self.api_key}{recv_win}{payload_str}"
        sig = hmac.new(self.api_secret.encode("utf-8"), pre_sign.encode("utf-8"), hashlib.sha256).hexdigest()
        return {
            "X-BAPI-API-KEY": self.api_key,
            "X-BAPI-SIGN": sig,
            "X-BAPI-TIMESTAMP": ts,
            "X-BAPI-RECV-WINDOW": recv_win,
            "Content-Type": "application/json",
        }

    def _digits(self, symbol: str) -> int:
        spec = self.symbol_specs.get(symbol.upper())
        if spec is not None:
            return int(spec.digits)
        return get_symbol_meta(symbol).digits

    def _fmt_price(self, symbol: str, price: float) -> str:
        d = self._digits(symbol)
        return f"{round(float(price), d):.{d}f}"

    def _parse_json_safe(self, resp: httpx.Response) -> tuple[Any, str | None]:
        try:
            return resp.json(), None
        except Exception:
            snippet = (resp.text or "").strip()[:160]
            return None, f"HTTP {resp.status_code} non-JSON response: {snippet or 'empty body'}"

    def _spawn_task(self, coro: Any) -> asyncio.Task[Any]:
        t: asyncio.Task[Any] = asyncio.create_task(coro)

        def _on_done(done_t: asyncio.Task[Any]) -> None:
            if done_t.cancelled():
                return
            exc = done_t.exception()
            if exc is not None:
                logger.error("CryptoAdapter background task failed (%s): %s", self.feed_source, exc, exc_info=exc)

        t.add_done_callback(_on_done)
        return t

    # ───────────────────────── Credential Verification & Sync ─────────────────────────

    async def verify_and_fetch_account(self) -> dict[str, Any]:
        """Verify API Key/Secret against the exchange and return current balance/equity."""
        client = self._get_http()
        if self.exchange == "BINANCE":
            qs = self._binance_signed_params({})
            path = "/fapi/v2/account" if self.market_type == "FUTURES" else "/api/v3/account"
            resp = await client.get(f"{path}?{qs}", headers={"X-MBX-APIKEY": self.api_key})
            data, jerr = self._parse_json_safe(resp)
            if jerr is not None:
                raise ValueError(f"Binance API error: {jerr}")
            if resp.status_code >= 400 or (isinstance(data, dict) and data.get("code", 0) < 0):
                msg = data.get("msg", f"HTTP {resp.status_code}") if isinstance(data, dict) else f"HTTP {resp.status_code}"
                raise ValueError(f"Binance API error: {msg}")
            if self.market_type == "FUTURES":
                bal = float(data.get("totalWalletBalance", 0.0) or 0.0)
                eq = float(data.get("totalMarginBalance", bal) or bal)
            else:
                usdt = next((b for b in data.get("balances", []) if b.get("asset") == "USDT"), None)
                bal = float(usdt.get("free", 0.0)) + float(usdt.get("locked", 0.0)) if usdt else 0.0
                eq = bal
            self.balance = round(bal, 2)
            self.equity = round(eq, 2)
            return {
                "ok": True,
                "exchange": "BINANCE",
                "env": self.env,
                "market_type": self.market_type,
                "balance": self.balance,
                "equity": self.equity,
                "currency": "USDT",
                "account_id": f"binance-{self.market_type.lower()}-{self.env.lower()}",
            }

        # BYBIT V5 Unified wallet balance
        query = "accountType=UNIFIED"
        hdrs = self._bybit_headers(query)
        resp = await client.get(f"/v5/account/wallet-balance?{query}", headers=hdrs)
        data, jerr = self._parse_json_safe(resp)
        if jerr is not None:
            raise ValueError(f"Bybit API error: {jerr}")
        if resp.status_code >= 400 or int(data.get("retCode", -1)) != 0:
            raise ValueError(f"Bybit API error: {data.get('retMsg', f'HTTP {resp.status_code}')}")
        acct_list = (data.get("result") or {}).get("list") or []
        acct = acct_list[0] if acct_list else {}
        eq = float(acct.get("totalEquity") or acct.get("totalWalletBalance") or 0.0)
        bal = float(acct.get("totalWalletBalance") or eq)
        self.balance = round(bal, 2)
        self.equity = round(eq, 2)
        return {
            "ok": True,
            "exchange": "BYBIT",
            "env": self.env,
            "market_type": self.market_type,
            "balance": self.balance,
            "equity": self.equity,
            "currency": "USDT",
            "account_id": f"bybit-{self.market_type.lower()}-{self.env.lower()}",
        }

    async def sync_account_state(self) -> None:
        """Refresh equity, open positions, open orders, and crypto tickers."""
        await self.verify_and_fetch_account()
        client = self._get_http()

        new_positions: dict[int, BrokerPosition] = {}
        new_pos_idx: dict[int, int] = {}
        new_pending: list[dict[str, Any]] = []

        if self.exchange == "BINANCE" and self.market_type == "FUTURES":
            qs = self._binance_signed_params({})
            r_pos = await client.get(f"/fapi/v2/positionRisk?{qs}", headers={"X-MBX-APIKEY": self.api_key})
            if r_pos.status_code == 200:
                pos_data, _ = self._parse_json_safe(r_pos)
                for idx, p in enumerate(pos_data if isinstance(pos_data, list) else [], start=1):
                    amt = float(p.get("positionAmt", 0.0) or 0.0)
                    if abs(amt) <= 1e-9:
                        continue
                    sym = str(p.get("symbol", "")).upper()
                    pid = (zlib.crc32(f"{sym}:{p.get('positionSide', 'BOTH')}".encode("utf-8")) % 1_000_000_000) or idx
                    new_positions[pid] = BrokerPosition(
                        broker_position_id=pid,
                        client_order_id=f"bn-{sym}-{pid}",
                        symbol=sym,
                        direction=1 if amt > 0 else -1,
                        volume_cents=int(round(abs(amt) * 10_000)),
                        entry_price=float(p.get("entryPrice", 0.0) or 0.0),
                        stop_loss=0.0,
                        take_profit=None,
                        open_ts_ms=int(p.get("updateTime", 0) or 0),
                    )
            qs_o = self._binance_signed_params({})
            r_ord = await client.get(f"/fapi/v1/openOrders?{qs_o}", headers={"X-MBX-APIKEY": self.api_key})
            if r_ord.status_code == 200:
                ord_data, _ = self._parse_json_safe(r_ord)
                for o in ord_data if isinstance(ord_data, list) else []:
                    new_pending.append({
                        "order_id": int(o.get("orderId", 0)),
                        "symbol": str(o.get("symbol", "")).upper(),
                        "direction": 1 if o.get("side") == "BUY" else -1,
                        "order_type": str(o.get("type", "LIMIT")),
                        "volume_cents": int(round(float(o.get("origQty", 0.0) or 0.0) * 10_000)),
                        "target_price": float(o.get("price", 0.0) or o.get("stopPrice", 0.0) or 0.0),
                        "stop_loss": None,
                        "take_profit": None,
                        "client_order_id": str(o.get("clientOrderId", "")),
                    })
        elif self.exchange == "BYBIT":
            category = "linear" if self.market_type == "FUTURES" else "spot"
            if category == "linear":
                q_pos = f"category={category}&settleCoin=USDT"
                r_pos = await client.get(f"/v5/position/list?{q_pos}", headers=self._bybit_headers(q_pos))
                if r_pos.status_code == 200:
                    pos_data, _ = self._parse_json_safe(r_pos)
                    for idx, p in enumerate(((pos_data or {}).get("result") or {}).get("list") or [], start=1):
                        sz = float(p.get("size", 0.0) or 0.0)
                        if sz <= 1e-9:
                            continue
                        sym = str(p.get("symbol", "")).upper()
                        pidx = int(p.get("positionIdx", 0) or 0)
                        pid = (zlib.crc32(f"bybit:{sym}:{pidx}".encode("utf-8")) % 1_000_000_000) or idx
                        sl_v = float(p.get("stopLoss", 0.0) or 0.0)
                        tp_v = float(p.get("takeProfit", 0.0) or 0.0)
                        new_pos_idx[pid] = pidx
                        new_positions[pid] = BrokerPosition(
                            broker_position_id=pid,
                            client_order_id=f"bb-{sym}-{pid}",
                            symbol=sym,
                            direction=1 if p.get("side") == "Buy" else -1,
                            volume_cents=int(round(sz * 10_000)),
                            entry_price=float(p.get("avgPrice", 0.0) or 0.0),
                            stop_loss=sl_v,
                            take_profit=tp_v if tp_v > 0 else None,
                            open_ts_ms=int(p.get("createdTime", 0) or p.get("updatedTime", 0) or 0),
                        )
            q_ord = f"category={category}&openOnly=0"
            r_ord = await client.get(f"/v5/order/realtime?{q_ord}", headers=self._bybit_headers(q_ord))
            if r_ord.status_code == 200:
                ord_data, _ = self._parse_json_safe(r_ord)
                for o in ((ord_data or {}).get("result") or {}).get("list") or []:
                    oid_raw = str(o.get("orderId", "0"))
                    oid = int(oid_raw) if oid_raw.isdigit() else (zlib.crc32(oid_raw.encode("utf-8")) % 1_000_000_000)
                    new_pending.append({
                        "order_id": oid,
                        "symbol": str(o.get("symbol", "")).upper(),
                        "direction": 1 if o.get("side") == "Buy" else -1,
                        "order_type": str(o.get("orderType", "LIMIT")).upper(),
                        "volume_cents": int(round(float(o.get("qty", 0.0) or 0.0) * 10_000)),
                        "target_price": float(o.get("price", 0.0) or o.get("triggerPrice", 0.0) or 0.0),
                        "stop_loss": float(o.get("stopLoss", 0.0) or 0.0) or None,
                        "take_profit": float(o.get("takeProfit", 0.0) or 0.0) or None,
                        "client_order_id": str(o.get("orderLinkId", "")),
                    })

        self._open_positions = new_positions
        self._bybit_position_idx = new_pos_idx
        self._pending_orders = new_pending
        self.connected = True
        self.reconciled = True
        self.fsm.mark_reconciled()

        # Fetch latest ticker prices for default crypto watchlist
        await self._refresh_tickers()

    async def _refresh_tickers(self) -> None:
        client = self._get_http()
        now_ms = int(time.time() * 1000)
        with contextlib.suppress(Exception):
            if self.exchange == "BINANCE":
                path = "/fapi/v1/ticker/bookTicker" if self.market_type == "FUTURES" else "/api/v3/ticker/bookTicker"
                r = await client.get(path)
                if r.status_code == 200:
                    for it in r.json():
                        sym = str(it.get("symbol", "")).upper()
                        if sym in DEFAULT_CRYPTO_SYMBOLS:
                            bid = float(it.get("bidPrice", 0.0) or 0.0)
                            ask = float(it.get("askPrice", 0.0) or 0.0)
                            if bid > 0 and ask > 0:
                                self._last_prices[sym] = (bid + ask) / 2.0
                                if self.on_spot is not None:
                                    self.on_spot(sym, bid, ask, now_ms)
            else:
                cat = "linear" if self.market_type == "FUTURES" else "spot"
                r = await client.get(f"/v5/market/tickers?category={cat}")
                if r.status_code == 200:
                    for it in (r.json().get("result") or {}).get("list") or []:
                        sym = str(it.get("symbol", "")).upper()
                        if sym in DEFAULT_CRYPTO_SYMBOLS:
                            bid = float(it.get("bid1Price", 0.0) or 0.0)
                            ask = float(it.get("ask1Price", 0.0) or 0.0)
                            if bid > 0 and ask > 0:
                                self._last_prices[sym] = (bid + ask) / 2.0
                                if self.on_spot is not None:
                                    self.on_spot(sym, bid, ask, now_ms)

    # ───────────────────────── Lifecycle ─────────────────────────

    async def start_async(self, loop: Optional[asyncio.AbstractEventLoop] = None) -> None:
        _ = loop
        self._stopped = False
        await self.sync_account_state()
        if self._poll_task is None or self._poll_task.done():
            self._poll_task = asyncio.create_task(self._poll_loop())

    async def stop_async(self) -> None:
        self._stopped = True
        if self._poll_task is not None and not self._poll_task.done():
            self._poll_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._poll_task
        self.disconnect()
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()

    async def _poll_loop(self) -> None:
        while not self._stopped:
            await asyncio.sleep(15.0)
            try:
                await self.sync_account_state()
                if self.on_positions_changed is not None:
                    self.on_positions_changed()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("CryptoAdapter sync error (%s): %s", self.feed_source, exc)
                self.connected = False

    def connect(self) -> None:
        self.connected = True

    def disconnect(self) -> None:
        self.connected = False
        self.reconciled = False
        self.fsm.halt_trading()

    # ───────────────────────── Order RPC Methods ─────────────────────────

    def _qty_str(self, symbol: str, volume_cents: int) -> str:
        spec = self.symbol_specs.get(symbol.upper())
        lot_sz = spec.lot_size if spec and spec.lot_size > 0 else 10_000
        step_v = spec.step_volume if spec and spec.step_volume > 0 else 1
        stepped_cents = max(step_v, (int(volume_cents) // step_v) * step_v)
        qty = stepped_cents / float(lot_sz)
        step_qty = step_v / float(lot_sz)
        decimals = max(0, min(8, math.ceil(-math.log10(step_qty)))) if step_qty < 1.0 else 0
        s = f"{qty:.{decimals}f}".rstrip("0").rstrip(".")
        return s or "0"

    def _record_crypto_execution(
        self,
        *,
        deal_id: str,
        symbol: str,
        side: str,
        exec_type: str,
        fill_px: float,
        qty: float,
        is_closing: bool = False,
    ) -> None:
        if self.user_id is not None and self.connection_id is not None:
            brokers_repo.insert_user_execution(
                self.db,
                self.user_id,
                self.connection_id,
                {
                    "broker_deal_id": deal_id,
                    "symbol": symbol,
                    "trade_side": side,
                    "exec_type": exec_type,
                    "exec_price": fill_px,
                    "volume": qty,
                    "is_closing": is_closing,
                },
            )

    async def submit_market_order_rpc(
        self,
        req: OrderRequest,
        *,
        reduce_only: bool = False,
    ) -> dict[str, Any]:
        if not reduce_only and not self.fsm.trading_enabled:
            raise RuntimeError("Trading disabled until account sync completes")
        client = self._get_http()
        sym = req.symbol.upper()
        side = "BUY" if req.direction == 1 else "SELL"
        qty_s = self._qty_str(sym, req.volume_cents)

        if self.exchange == "BINANCE":
            path = "/fapi/v1/order" if self.market_type == "FUTURES" else "/api/v3/order"
            params: dict[str, Any] = {
                "symbol": sym,
                "side": side,
                "type": "MARKET",
                "quantity": qty_s,
                "newClientOrderId": req.client_order_id[:36],
            }
            if reduce_only and self.market_type == "FUTURES":
                params["reduceOnly"] = "true"
            qs = self._binance_signed_params(params)
            resp = await client.post(f"{path}?{qs}", headers={"X-MBX-APIKEY": self.api_key})
            data, jerr = self._parse_json_safe(resp)
            if jerr is not None:
                return {"ok": False, "error_code": str(resp.status_code), "description": jerr}
            if resp.status_code >= 400 or (isinstance(data, dict) and data.get("code", 0) < 0):
                return {"ok": False, "error_code": str(data.get("code", resp.status_code)), "description": str(data.get("msg", "Rejected"))}
            fill_px = float(data.get("avgPrice") or data.get("price") or self._last_prices.get(sym, 0.0) or 0.0)
            self._record_crypto_execution(
                deal_id=str(data.get("orderId", req.client_order_id)),
                symbol=sym,
                side=side,
                exec_type="CLOSE" if reduce_only else "ENTRY",
                fill_px=fill_px,
                qty=float(qty_s),
                is_closing=reduce_only,
            )

            sl_placed = False
            tp_placed = False
            warnings: list[str] = []
            if not reduce_only and self.market_type == "FUTURES":
                close_side = "SELL" if req.direction == 1 else "BUY"
                if req.stop_loss and req.stop_loss > 0:
                    sl_params = {
                        "symbol": sym,
                        "side": close_side,
                        "type": "STOP_MARKET",
                        "stopPrice": self._fmt_price(sym, req.stop_loss),
                        "closePosition": "true",
                        "newClientOrderId": f"{req.client_order_id[:32]}-SL",
                    }
                    sl_qs = self._binance_signed_params(sl_params)
                    sl_resp = await client.post(f"{path}?{sl_qs}", headers={"X-MBX-APIKEY": self.api_key})
                    sl_data, sl_jerr = self._parse_json_safe(sl_resp)
                    if sl_jerr is not None or sl_resp.status_code >= 400 or (isinstance(sl_data, dict) and sl_data.get("code", 0) < 0):
                        sl_msg = sl_jerr or (sl_data.get("msg", f"HTTP {sl_resp.status_code}") if isinstance(sl_data, dict) else f"HTTP {sl_resp.status_code}")
                        logger.error("Binance Futures SL placement failed for %s (%s): %s", sym, req.client_order_id, sl_msg)
                        warnings.append(f"SL order placement failed: {sl_msg}")
                    else:
                        sl_placed = True
                if req.take_profit and req.take_profit > 0:
                    tp_params = {
                        "symbol": sym,
                        "side": close_side,
                        "type": "TAKE_PROFIT_MARKET",
                        "stopPrice": self._fmt_price(sym, req.take_profit),
                        "closePosition": "true",
                        "newClientOrderId": f"{req.client_order_id[:32]}-TP",
                    }
                    tp_qs = self._binance_signed_params(tp_params)
                    tp_resp = await client.post(f"{path}?{tp_qs}", headers={"X-MBX-APIKEY": self.api_key})
                    tp_data, tp_jerr = self._parse_json_safe(tp_resp)
                    if tp_jerr is not None or tp_resp.status_code >= 400 or (isinstance(tp_data, dict) and tp_data.get("code", 0) < 0):
                        tp_msg = tp_jerr or (tp_data.get("msg", f"HTTP {tp_resp.status_code}") if isinstance(tp_data, dict) else f"HTTP {tp_resp.status_code}")
                        logger.warning("Binance Futures TP placement failed for %s (%s): %s", sym, req.client_order_id, tp_msg)
                        warnings.append(f"TP order placement failed: {tp_msg}")
                    else:
                        tp_placed = True

            await self.sync_account_state()
            out: dict[str, Any] = {
                "ok": True,
                "status": "FILLED",
                "order_id": data.get("orderId"),
                "sl_placed": sl_placed,
                "tp_placed": tp_placed,
            }
            if warnings:
                out["warning"] = "; ".join(warnings)
            return out

        # BYBIT V5
        cat = "linear" if self.market_type == "FUTURES" else "spot"
        body: dict[str, Any] = {
            "category": cat,
            "symbol": sym,
            "side": "Buy" if req.direction == 1 else "Sell",
            "orderType": "Market",
            "qty": qty_s,
            "orderLinkId": req.client_order_id[:36],
        }
        if reduce_only and cat == "linear":
            body["reduceOnly"] = True
        if req.stop_loss > 0:
            body["stopLoss"] = self._fmt_price(sym, req.stop_loss)
        if req.take_profit and req.take_profit > 0:
            body["takeProfit"] = self._fmt_price(sym, req.take_profit)
        payload_str = json.dumps(body, separators=(",", ":"))
        resp = await client.post("/v5/order/create", content=payload_str, headers=self._bybit_headers(payload_str))
        data, jerr = self._parse_json_safe(resp)
        if jerr is not None:
            return {"ok": False, "error_code": str(resp.status_code), "description": jerr}
        if resp.status_code >= 400 or int(data.get("retCode", -1)) != 0:
            return {"ok": False, "error_code": str(data.get("retCode", resp.status_code)), "description": str(data.get("retMsg", "Rejected"))}
        oid_bybit = str((data.get("result") or {}).get("orderId") or req.client_order_id)
        fill_px_bb = float(self._last_prices.get(sym, 0.0) or 0.0)
        self._record_crypto_execution(
            deal_id=oid_bybit,
            symbol=sym,
            side=side,
            exec_type="CLOSE" if reduce_only else "ENTRY",
            fill_px=fill_px_bb,
            qty=float(qty_s),
            is_closing=reduce_only,
        )
        await self.sync_account_state()
        return {"ok": True, "status": "FILLED", "order_id": (data.get("result") or {}).get("orderId")}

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
    ) -> dict[str, Any]:
        _ = strategy_id
        if not self.fsm.trading_enabled:
            raise RuntimeError("Trading disabled until account sync completes")
        client = self._get_http()
        sym = symbol.upper()
        cid = make_client_order_id(position_group_id, "P1")[:36]
        qty_s = self._qty_str(sym, volume_cents)
        tgt_s = self._fmt_price(sym, target_price)

        if self.exchange == "BINANCE":
            path = "/fapi/v1/order" if self.market_type == "FUTURES" else "/api/v3/order"
            otype = "LIMIT" if order_type.upper() == "LIMIT" else ("STOP_MARKET" if self.market_type == "FUTURES" else "STOP_LOSS_LIMIT")
            params: dict[str, Any] = {
                "symbol": sym,
                "side": "BUY" if direction == 1 else "SELL",
                "type": otype,
                "quantity": qty_s,
                "newClientOrderId": cid,
            }
            if otype == "LIMIT":
                params["price"] = tgt_s
                params["timeInForce"] = "GTC"
            else:
                params["stopPrice"] = tgt_s
                if otype == "STOP_LOSS_LIMIT":
                    params["price"] = tgt_s
                    params["timeInForce"] = "GTC"
            qs = self._binance_signed_params(params)
            resp = await client.post(f"{path}?{qs}", headers={"X-MBX-APIKEY": self.api_key})
            data, jerr = self._parse_json_safe(resp)
            if jerr is not None:
                return {"ok": False, "error_code": str(resp.status_code), "description": jerr}
            if resp.status_code >= 400 or (isinstance(data, dict) and data.get("code", 0) < 0):
                return {"ok": False, "error_code": str(data.get("code", resp.status_code)), "description": str(data.get("msg", "Rejected"))}
            await self.sync_account_state()
            return {"ok": True, "client_order_id": cid}

        cat = "linear" if self.market_type == "FUTURES" else "spot"
        is_stop = order_type.upper() == "STOP"
        body: dict[str, Any] = {
            "category": cat,
            "symbol": sym,
            "side": "Buy" if direction == 1 else "Sell",
            "qty": qty_s,
            "orderLinkId": cid,
        }
        if is_stop:
            body["orderType"] = "Market"
            body["orderFilter"] = "Order"
            body["triggerPrice"] = tgt_s
            body["triggerDirection"] = 1 if direction == 1 else 2
        else:
            body["orderType"] = "Limit"
            body["price"] = tgt_s
        if stop_loss and stop_loss > 0:
            body["stopLoss"] = self._fmt_price(sym, stop_loss)
        if take_profit and take_profit > 0:
            body["takeProfit"] = self._fmt_price(sym, take_profit)
        payload_str = json.dumps(body, separators=(",", ":"))
        resp = await client.post("/v5/order/create", content=payload_str, headers=self._bybit_headers(payload_str))
        data, jerr = self._parse_json_safe(resp)
        if jerr is not None:
            return {"ok": False, "error_code": str(resp.status_code), "description": jerr}
        if resp.status_code >= 400 or int(data.get("retCode", -1)) != 0:
            return {"ok": False, "error_code": str(data.get("retCode", resp.status_code)), "description": str(data.get("retMsg", "Rejected"))}
        await self.sync_account_state()
        return {"ok": True, "client_order_id": cid}

    async def close_position_rpc(self, broker_position_id: int, volume_cents: Optional[int] = None) -> dict[str, Any]:
        pos = self._open_positions.get(broker_position_id)
        if pos is None:
            return {"ok": False, "error_code": "NOT_FOUND", "description": "Position not found"}
        close_dir = -pos.direction
        vol = volume_cents if volume_cents is not None else pos.volume_cents
        cid = make_client_order_id(f"CL{int(time.time() * 1000)}-{broker_position_id % 100000}", "C1")
        return await self.submit_market_order_rpc(
            OrderRequest(cid, cid, "CLOSE", pos.symbol, close_dir, vol, 0.0, None, "CLOSE"),
            reduce_only=(self.market_type == "FUTURES"),
        )

    async def amend_sl_tp_rpc(
        self,
        broker_position_id: int,
        sl: Optional[float],
        tp: Optional[float],
        clear_sl: bool = False,
        clear_tp: bool = False,
    ) -> dict[str, Any]:
        pos = self._open_positions.get(broker_position_id)
        if pos is None:
            return {"ok": False, "error_code": "NOT_FOUND", "description": "Position not found"}
        if self.exchange == "BINANCE" and self.market_type == "FUTURES":
            client = self._get_http()
            close_side = "SELL" if pos.direction == 1 else "BUY"
            existing_stop_types = {"STOP_MARKET", "TAKE_PROFIT_MARKET"}
            want_sl = clear_sl or (sl is not None and float(sl) > 0)
            want_tp = clear_tp or (tp is not None and float(tp) > 0)
            target_cancel_types: set[str] = set()
            if want_sl:
                target_cancel_types.add("STOP_MARKET")
            if want_tp:
                target_cancel_types.add("TAKE_PROFIT_MARKET")
            for po in list(self._pending_orders):
                po_type = str(po.get("order_type", "")).upper()
                if str(po.get("symbol", "")).upper() == pos.symbol.upper() and po_type in existing_stop_types and po_type in target_cancel_types:
                    oid = int(po.get("order_id", 0) or 0)
                    if oid > 0:
                        with contextlib.suppress(Exception):
                            qs_del = self._binance_signed_params({"symbol": pos.symbol, "orderId": oid})
                            await client.delete(f"/fapi/v1/order?{qs_del}", headers={"X-MBX-APIKEY": self.api_key})
            warnings: list[str] = []
            if not clear_sl and sl is not None and float(sl) > 0:
                sl_params = {
                    "symbol": pos.symbol,
                    "side": close_side,
                    "type": "STOP_MARKET",
                    "stopPrice": self._fmt_price(pos.symbol, float(sl)),
                    "closePosition": "true",
                    "newClientOrderId": f"AM-{broker_position_id}-{int(time.time())}-SL"[:36],
                }
                qs_sl = self._binance_signed_params(sl_params)
                r_sl = await client.post(f"/fapi/v1/order?{qs_sl}", headers={"X-MBX-APIKEY": self.api_key})
                d_sl, e_sl = self._parse_json_safe(r_sl)
                if e_sl is not None or r_sl.status_code >= 400 or (isinstance(d_sl, dict) and d_sl.get("code", 0) < 0):
                    msg = e_sl or (d_sl.get("msg", f"HTTP {r_sl.status_code}") if isinstance(d_sl, dict) else f"HTTP {r_sl.status_code}")
                    warnings.append(f"SL failed: {msg}")
            if not clear_tp and tp is not None and float(tp) > 0:
                tp_params = {
                    "symbol": pos.symbol,
                    "side": close_side,
                    "type": "TAKE_PROFIT_MARKET",
                    "stopPrice": self._fmt_price(pos.symbol, float(tp)),
                    "closePosition": "true",
                    "newClientOrderId": f"AM-{broker_position_id}-{int(time.time())}-TP"[:36],
                }
                qs_tp = self._binance_signed_params(tp_params)
                r_tp = await client.post(f"/fapi/v1/order?{qs_tp}", headers={"X-MBX-APIKEY": self.api_key})
                d_tp, e_tp = self._parse_json_safe(r_tp)
                if e_tp is not None or r_tp.status_code >= 400 or (isinstance(d_tp, dict) and d_tp.get("code", 0) < 0):
                    msg = e_tp or (d_tp.get("msg", f"HTTP {r_tp.status_code}") if isinstance(d_tp, dict) else f"HTTP {r_tp.status_code}")
                    warnings.append(f"TP failed: {msg}")
            await self.sync_account_state()
            if warnings:
                return {"ok": False, "error_code": "BINANCE_SLTP_ERROR", "description": "; ".join(warnings)}
            return {"ok": True}
        if self.exchange != "BYBIT" or self.market_type != "FUTURES":
            return {"ok": False, "error_code": "UNSUPPORTED", "description": "In-place SL/TP amend is supported on Futures accounts only."}
        client = self._get_http()
        pos_idx = self._bybit_position_idx.get(broker_position_id, 0)
        body: dict[str, Any] = {"category": "linear", "symbol": pos.symbol, "positionIdx": pos_idx}
        if clear_sl:
            body["stopLoss"] = "0"
        elif sl is not None:
            body["stopLoss"] = self._fmt_price(pos.symbol, sl)
        if clear_tp:
            body["takeProfit"] = "0"
        elif tp is not None:
            body["takeProfit"] = self._fmt_price(pos.symbol, tp)

        async def _post_trading_stop(payload: dict[str, Any]) -> tuple[httpx.Response, Any, str | None]:
            p_str = json.dumps(payload, separators=(",", ":"))
            r = await client.post("/v5/position/trading-stop", content=p_str, headers=self._bybit_headers(p_str))
            d, err = self._parse_json_safe(r)
            return r, d, err

        resp, data, jerr = await _post_trading_stop(body)
        if jerr is None and int((data or {}).get("retCode", -1)) == 10001 and pos_idx == 0:
            # Retry hedge-mode positionIdx (1=Buy, 2=Sell) if account is in hedge mode
            hedge_idx = 1 if pos.direction == 1 else 2
            body_hedge = {**body, "positionIdx": hedge_idx}
            resp, data, jerr = await _post_trading_stop(body_hedge)
            if jerr is None and int((data or {}).get("retCode", -1)) == 0:
                self._bybit_position_idx[broker_position_id] = hedge_idx
        if jerr is not None:
            return {"ok": False, "error_code": str(resp.status_code), "description": jerr}
        if resp.status_code >= 400 or int(data.get("retCode", -1)) != 0:
            return {"ok": False, "error_code": str(data.get("retCode", resp.status_code)), "description": str(data.get("retMsg", "Amend failed"))}
        await self.sync_account_state()
        return {"ok": True}

    async def cancel_pending_order_rpc(self, order_id: int) -> dict[str, Any]:
        client = self._get_http()
        target = next((o for o in self._pending_orders if int(o.get("order_id", 0)) == int(order_id)), None)
        sym = str(target["symbol"]).upper() if target else ""
        if not sym:
            return {"ok": False, "error_code": "NOT_FOUND", "description": "Pending order not found"}
        if self.exchange == "BINANCE":
            path = "/fapi/v1/order" if self.market_type == "FUTURES" else "/api/v3/order"
            qs = self._binance_signed_params({"symbol": sym, "orderId": int(order_id)})
            resp = await client.delete(f"{path}?{qs}", headers={"X-MBX-APIKEY": self.api_key})
            data, jerr = self._parse_json_safe(resp)
            if jerr is not None:
                return {"ok": False, "error_code": str(resp.status_code), "description": jerr}
            if resp.status_code >= 400 or (isinstance(data, dict) and data.get("code", 0) < 0):
                return {"ok": False, "error_code": str(data.get("code", resp.status_code)), "description": str(data.get("msg", "Cancel failed"))}
        else:
            cat = "linear" if self.market_type == "FUTURES" else "spot"
            body: dict[str, Any] = {"category": cat, "symbol": sym, "orderId": str(order_id)}
            payload_str = json.dumps(body, separators=(",", ":"))
            resp = await client.post("/v5/order/cancel", content=payload_str, headers=self._bybit_headers(payload_str))
            data, jerr = self._parse_json_safe(resp)
            if jerr is not None:
                return {"ok": False, "error_code": str(resp.status_code), "description": jerr}
            if resp.status_code >= 400 or int(data.get("retCode", -1)) != 0:
                return {"ok": False, "error_code": str(data.get("retCode", resp.status_code)), "description": str(data.get("retMsg", "Cancel failed"))}
        self._pending_orders = [o for o in self._pending_orders if int(o.get("order_id", 0)) != int(order_id)]
        return {"ok": True, "cancelled_order_id": int(order_id)}

    def get_pending_orders(self) -> list[dict[str, Any]]:
        return list(self._pending_orders)

    def submit_order(self, req: OrderRequest) -> None:
        self._spawn_task(self.submit_market_order_rpc(req))

    def cancel_order(self, client_order_id: str) -> None:
        _ = client_order_id

    def close_position(self, broker_position_id: int, volume_cents: Optional[int] = None) -> None:
        self._spawn_task(self.close_position_rpc(broker_position_id, volume_cents))

    def amend_sl_tp(self, broker_position_id: int, sl: Optional[float], tp: Optional[float]) -> None:
        self._spawn_task(self.amend_sl_tp_rpc(broker_position_id, sl, tp))

    def flatten_all(self) -> int:
        self.fsm.halt_trading()
        pids = list(self._open_positions.keys())
        for pid in pids:
            self.close_position(pid, None)
        return len(pids)

    def reconcile(self) -> list[BrokerPosition]:
        return list(self._open_positions.values())

    def get_balance(self) -> float:
        return round(self.balance or self.equity, 2)

    def get_equity(self) -> float:
        return round(self.equity or self.balance, 2)

    def get_open_positions(self) -> list[BrokerPosition]:
        return list(self._open_positions.values())
