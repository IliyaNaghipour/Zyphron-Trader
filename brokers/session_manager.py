"""Multi-user Broker Session Manager: isolates adapters, FSM, Risk Guard, and control state per Telegram user."""
from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from brokers.crypto_adapter import CryptoExchangeAdapter
from brokers.ctrader_adapter import CTraderAdapter
from config.settings import Settings
from core.execution_fsm import ExecutionFSM
from core.house_money import HouseMoneyManager
from core.prop_guard import PropFirmCircuitBreaker
from storage import brokers_repo
from storage.crypto_vault import SecretVault
from storage.db import Database

logger = logging.getLogger(__name__)


@dataclass
class UserTradingSession:
    user_id: int
    connection_id: str | None
    broker_type: str  # CTRADER | BINANCE | BYBIT | NONE
    env: str
    account_mode: str
    market_type: str
    account_id: str
    label: str
    adapter: Any
    fsm: ExecutionFSM
    prop_breaker: PropFirmCircuitBreaker
    control_state: dict[str, Any] = field(default_factory=dict)
    house_money: Optional[HouseMoneyManager] = None


class UserSessionManager:
    """Manages up to MAX_ACTIVE_BROKER_SESSIONS active user broker connections in a single process."""

    def __init__(
        self,
        *,
        settings: Settings,
        db: Database,
        vault: SecretVault,
        ws_hub: Any = None,
        on_spot: Optional[Callable[[str, float, float, int], Any]] = None,
        on_bar_closed: Optional[Callable[[str, Any], Any]] = None,
        on_bar_live: Optional[Callable[[str, Any], Any]] = None,
        on_bars_batch: Optional[Callable[[str, str, list[Any]], Any]] = None,
        on_positions_for_user: Optional[Callable[[int, Any], Any]] = None,
        on_order_error_for_user: Optional[Callable[[int, str, str], Any]] = None,
        on_deal_closed_for_user: Optional[Callable[[int, dict[str, Any]], Any]] = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.vault = vault
        self.ws_hub = ws_hub
        self.on_spot = on_spot
        self.on_bar_closed = on_bar_closed
        self.on_bar_live = on_bar_live
        self.on_bars_batch = on_bars_batch
        self.on_positions_for_user = on_positions_for_user
        self.on_order_error_for_user = on_order_error_for_user
        self.on_deal_closed_for_user = on_deal_closed_for_user
        self.sessions: dict[int, UserTradingSession] = {}
        self._locks: dict[int, asyncio.Lock] = {}

    def _lock_for(self, user_id: int) -> asyncio.Lock:
        return self._locks.setdefault(user_id, asyncio.Lock())

    def get_session(self, user_id: int) -> Optional[UserTradingSession]:
        return self.sessions.get(user_id)

    def get_control_state(self, user_id: int) -> dict[str, Any]:
        sess = self.sessions.get(user_id)
        if sess is not None:
            return sess.control_state
        saved = brokers_repo.get_user_state(self.db, user_id, "control_state", None)
        if isinstance(saved, dict):
            return saved
        return {
            "paused": False,
            "shadow": False,
            "auto_trade": bool(self.settings.AUTO_TRADE_ENABLED),
            "scalp_trade": bool(getattr(self.settings, "SCALP_TRADE_ENABLED", True)),
            "auto_be": True,
            "trailing_sl": False,
        }

    def set_control_state(self, user_id: int, state: dict[str, Any]) -> dict[str, Any]:
        sess = self.sessions.get(user_id)
        if sess is not None:
            sess.control_state = state
        brokers_repo.set_user_state(self.db, user_id, "control_state", state)
        return dict(state)

    def register_legacy_session(
        self,
        *,
        user_id: int,
        adapter: Any,
        fsm: ExecutionFSM,
        prop_breaker: PropFirmCircuitBreaker,
        control_state: dict[str, Any],
        house_money: Optional[HouseMoneyManager] = None,
    ) -> UserTradingSession:
        sess = UserTradingSession(
            user_id=user_id,
            connection_id=None,
            broker_type="CTRADER" if isinstance(adapter, CTraderAdapter) else "NONE",
            env=self.settings.PIP_ENV,
            account_mode=self.settings.CTRADER_ACCOUNT_MODE,
            market_type="FOREX",
            account_id=self.settings.CTRADER_ACCOUNT_ID,
            label="System Primary (.env)",
            adapter=adapter,
            fsm=fsm,
            prop_breaker=prop_breaker,
            control_state=control_state,
            house_money=house_money,
        )
        self.sessions[user_id] = sess
        return sess

    async def disconnect_user(self, user_id: int, mark_inactive_db: bool = True) -> None:
        async with self._lock_for(user_id):
            sess = self.sessions.pop(user_id, None)
            if sess is not None and sess.adapter is not None:
                with contextlib.suppress(Exception):
                    if hasattr(sess.adapter, "stop_async"):
                        await sess.adapter.stop_async()
                    else:
                        sess.adapter.disconnect()
            if mark_inactive_db:
                brokers_repo.set_active_connection(self.db, user_id, None)

    async def activate_connection(
        self,
        user_id: int,
        conn_id: str,
        *,
        skip_market_bootstrap: bool = True,
    ) -> UserTradingSession:
        async with self._lock_for(user_id):
            if user_id not in self.sessions and len(self.sessions) >= int(self.settings.MAX_ACTIVE_BROKER_SESSIONS):
                raise RuntimeError(
                    f"Server active broker capacity reached ({self.settings.MAX_ACTIVE_BROKER_SESSIONS} sessions)"
                )

            conn = brokers_repo.load_connection_secrets(self.db, self.vault, conn_id, user_id)
            if conn is None:
                raise ValueError("Broker connection not found")

            broker_type = str(conn["broker_type"]).upper()
            creds = conn["creds"]
            if broker_type == "CTRADER":
                if not conn.get("tokens"):
                    raise ValueError("cTrader OAuth authorization not completed yet")
                if not conn.get("account_id"):
                    raise ValueError("Select a cTrader account before activating")

            # Stop existing session for this user cleanly only AFTER prerequisite validation passes
            prev = self.sessions.pop(user_id, None)
            if prev is not None and prev.adapter is not None:
                with contextlib.suppress(Exception):
                    if hasattr(prev.adapter, "stop_async"):
                        await prev.adapter.stop_async()
                    else:
                        prev.adapter.disconnect()
                brokers_repo.set_active_connection(self.db, user_id, None)

            fsm = ExecutionFSM()
            prop_breaker = PropFirmCircuitBreaker(
                max_daily_loss_pct=self.settings.HARD_MAX_DAILY_LOSS_PCT,
                max_dd_pct=self.settings.HARD_MAX_DRAWDOWN_PCT,
                min_daily_loss_usd=self.settings.PROP_MIN_DAILY_LOSS_USD,
                min_max_dd_usd=self.settings.PROP_MIN_MAX_DD_USD,
                small_account_threshold_usd=self.settings.PROP_SMALL_ACCOUNT_THRESHOLD_USD,
            )
            ctrl = self.get_control_state(user_id)
            hm = HouseMoneyManager(
                base_lot=self.settings.AUTO_TRADE_LOT_SIZE,
                step_profit_usd=self.settings.HOUSE_MONEY_STEP_USD,
                max_lot=self.settings.HOUSE_MONEY_MAX_LOT,
                vault_pct=self.settings.HOUSE_MONEY_VAULT_PCT,
                brake_drawdown_pct=self.settings.HOUSE_MONEY_BRAKE_DD_PCT,
            )
            saved_hm = brokers_repo.get_user_state(self.db, user_id, "house_money_state", None)
            if isinstance(saved_hm, dict):
                hm.load_state(saved_hm)

            def _notify_positions() -> None:
                if self.on_positions_for_user is not None:
                    cur = self.sessions.get(user_id)
                    self.on_positions_for_user(user_id, cur.adapter if cur else None)

            def _notify_err(code: str, desc: str) -> None:
                if self.on_order_error_for_user is not None:
                    self.on_order_error_for_user(user_id, code, desc)

            def _notify_deal(rec: dict[str, Any]) -> None:
                if self.on_deal_closed_for_user is not None:
                    self.on_deal_closed_for_user(user_id, rec)

            adapter: Any
            if broker_type == "CTRADER":
                adapter = CTraderAdapter(
                    settings=self.settings,
                    db=self.db,
                    fsm=fsm,
                    on_spot=self.on_spot,
                    on_bar_closed=self.on_bar_closed,
                    on_bar_live=self.on_bar_live,
                    on_bars_batch=self.on_bars_batch,
                    on_deal_closed=_notify_deal,
                    on_positions_changed=_notify_positions,
                    on_order_error=_notify_err,
                    connection_id=conn_id,
                    user_id=user_id,
                    vault=self.vault,
                    client_id=str(creds.get("client_id", "")),
                    client_secret=str(creds.get("client_secret", "")),
                    account_id=str(conn["account_id"]),
                    env_name=str(conn["env"]),
                    account_mode=str(conn["account_mode"]),
                    skip_market_bootstrap=skip_market_bootstrap,
                )
            else:
                adapter = CryptoExchangeAdapter(
                    db=self.db,
                    fsm=fsm,
                    exchange=broker_type,  # type: ignore[arg-type]
                    env=str(conn["env"]),  # type: ignore[arg-type]
                    market_type=str(conn["market_type"]),  # type: ignore[arg-type]
                    api_key=str(creds.get("api_key", "")),
                    api_secret=str(creds.get("api_secret", "")),
                    connection_id=conn_id,
                    user_id=user_id,
                    on_spot=self.on_spot,
                    on_positions_changed=_notify_positions,
                )

            sess = UserTradingSession(
                user_id=user_id,
                connection_id=conn_id,
                broker_type=broker_type,
                env=str(conn["env"]),
                account_mode=str(conn["account_mode"]),
                market_type=str(conn["market_type"]),
                account_id=str(conn.get("account_id") or ""),
                label=str(conn["label"]),
                adapter=adapter,
                fsm=fsm,
                prop_breaker=prop_breaker,
                control_state=ctrl,
                house_money=hm,
            )
            self.sessions[user_id] = sess

            try:
                await adapter.start_async(asyncio.get_running_loop())
                brokers_repo.set_active_connection(self.db, user_id, conn_id)
                brokers_repo.update_connection(
                    self.db,
                    self.vault,
                    conn_id,
                    user_id,
                    status="CONNECTED",
                    last_error=None,
                )
            except Exception as exc:
                self.sessions.pop(user_id, None)
                with contextlib.suppress(Exception):
                    if hasattr(adapter, "stop_async"):
                        await adapter.stop_async()
                    else:
                        adapter.disconnect()
                brokers_repo.update_connection(
                    self.db,
                    self.vault,
                    conn_id,
                    user_id,
                    status="ERROR",
                    last_error=str(exc),
                )
                raise

            return sess

    async def restore_active_sessions(self) -> int:
        """Restore active user broker connections on server startup (bounded by MAX_ACTIVE_BROKER_SESSIONS)."""
        restored = 0
        for row in brokers_repo.list_active_connections(self.db):
            if restored >= int(self.settings.MAX_ACTIVE_BROKER_SESSIONS):
                break
            uid = int(row["user_id"])
            cid = str(row["id"])
            try:
                await self.activate_connection(uid, cid, skip_market_bootstrap=(restored > 0))
                restored += 1
            except Exception as exc:
                logger.warning("Failed to restore active broker %s for user %s: %s", cid, uid, exc)
        return restored

    async def stop_all(self) -> None:
        for uid in list(self.sessions.keys()):
            await self.disconnect_user(uid, mark_inactive_db=False)
