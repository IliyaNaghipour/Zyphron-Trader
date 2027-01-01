"""Unified FastAPI + aiogram v3 Webhook + WebSocket + systemd sd_notify server."""

import asyncio
import contextlib
import html
import json
import logging
import math
import os
import secrets
import socket
import time
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Annotated, Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import jwt
from aiogram import Bot, Dispatcher
from aiogram.types import Update
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from api.auth_tma import (
    create_oauth_state_jwt,
    create_session_jwt,
    generate_opaque_token,
    hash_auth_secret,
    verify_oauth_state_jwt,
    verify_session_jwt,
    verify_telegram_init_data,
)
from api.license_authority import (
    create_license_router,
    run_license_heartbeat_loop,
    verify_client_license_online,
)
from api.market_data import MarketDataService, normalize_tf
from api.news_scheduler import NewsMacroScheduler
from api.routes_brokers import create_brokers_router
from api.routes_predictive import create_predictive_router
from api.routes_v2 import create_v2_router
from api.ws_hub import WebSocketHub
from bot.chart_snapshot import render_chart_snapshot_png
from bot.handlers import build_dispatcher, configure_bot_ui
from bot.notifier import TelegramNotifier
from brokers.base import OrderRequest
from brokers.binance_paper_adapter import BinancePaperAdapter
from brokers.ctrader_adapter import CTraderAdapter
from brokers.ctrader_oauth import OAuthTokenManager, build_authorize_url, exchange_code_for_tokens
from brokers.ctrader_scaling import split_two_legs
from brokers.session_manager import UserSessionManager
from config.settings import Settings
from core.adaptive_capital import compute_adaptive_capital_profile
from core.drawing_alert_engine import DrawingAlertEngine, DrawingAlertSpec
from core.execution_coordinator import ExecutionCoordinator
from core.license_guard import GENESIS_PUBLIC_KEY_B64, derive_public_key_b64
from core.execution_fsm import (
    BrokerExecutionEvent,
    BrokerExecutionEventType,
    ExecutionFSM,
    OrderLifecycleState,
    OrderLifecycleTracker,
    make_client_order_id,
    plan_multileg_compensation,
)
from core.execution_service import make_correlation_id, resolve_exit_reference_price
from core.model_governance import ChampionChallengerGate
from storage import order_lifecycle_repo
from core.house_money import HouseMoneyManager
from core.indicators import tv_atr
from core.microstructure import (
    check_opening_range_blackout,
    check_rollover_blackout,
    check_spread_guard,
    check_triple_swap_guard,
    check_weekend_guard,
)
from core.models import Signal
from core.orchestrator import UnifiedOrchestrator
from core.portfolio_risk import (
    OpenExposure,
    PortfolioRiskManager,
    atr_volatility_scale,
    compute_real_be_buffer,
    find_opposite_pending_ids,
    is_position_risk_free,
)
from core.position_manager import PositionAutoManager
from core.prop_guard import PropFirmCircuitBreaker
from core.quant_brain import (
    MarketAdvisor,
    OnlineAdaptiveLearner,
    StrategyGenome,
    UnifiedConfluenceStrategy,
    extract_quant_features,
)
from core.quant_brain.meta_veto_filter import MetaVetoFilter, extract_meta_features
from core.quant_brain.online_learner import TradeMistakeFingerprint
from core.quant_brain.range_sweep_strategy import RangeSweepStrategy
from core.quant_brain.scalp_strategy import GoldScalpStrategy
from core.quant_brain.structure_entry_engine import DualPathEntryEngine, get_v5_profile
from core.quant_brain.swing_strategy import StructuralSwingStrategy
from core.risk_calculator import compute_fx_quote_to_acct, get_symbol_meta
from core.risk_engine import RiskEngine
from core.reward_engine import RewardSelfCorrectionEngine
from core.sessions import in_rollover_blackout
from core.strategy_engine import ALL_TIMEFRAMES, TF_SECONDS, MarketSnapshot, SingleEngineOrchestrator, normalize_engine_tf, should_time_stop
from fundamental.macro_scorer import evaluate_news_guard
from fundamental.models import EconomicEvent
from predictive_engine.inference_service import PredictiveInferenceService
from predictive_engine.integration_gate import apply_predictive_gate
from storage import auth_sessions_repo, brokers_repo, quant_repo, repositories as repo
from storage.crypto_vault import SecretVault
from storage.db import Database
from storage.drawings_repo import DrawingsRepository

logger = logging.getLogger(__name__)
DEFAULT_LIVE_ELIGIBLE_TFS: frozenset[str] = frozenset({"1H", "15m"})
PERMANENT_SHADOW_TFS: frozenset[str] = frozenset({"1D", "1W", "1M"})
ENABLE_RANGE_SWEEP_LIVE: bool = False


def evaluate_tf_equity_viability(
    tf_key: str,
    account_equity: float,
    graduated: bool,
    min_map: dict[str, float] | None = None,
) -> tuple[bool, str, float]:
    """Guard 0 (Equity Viability Guard): returns (live_allowed, effective_mode, min_required_equity)."""
    norm_tf = normalize_engine_tf(tf_key)
    defaults = {"5m": 500.0, "15m": 500.0, "30m": 750.0, "1H": 1000.0, "4H": 2000.0}
    eff_map = min_map if min_map else defaults
    min_req = float(eff_map.get(norm_tf, defaults.get(norm_tf, 500.0)))
    if not graduated:
        return False, "SHADOW", min_req
    if account_equity > 0.0 and account_equity < min_req:
        return False, "SHADOW_EQUITY_GUARD", min_req
    return True, "LIVE", min_req
WATCHED_SYMBOLS: tuple[str, ...] = ("XAUUSD", "XAGUSD", "EURUSD", "GBPUSD", "USDJPY", "UKBRENT")
OIL_SYMBOL_CANDIDATES: tuple[str, ...] = ("USOIL", "UKBRENT", "USCRUDE", "WTI", "XTIUSD", "UKOIL", "BRENT")


def calc_unrealized_pnl(
    symbol: str,
    entry_price: float,
    current_price: float,
    direction: int,
    lots: float,
    live_quotes: dict[str, tuple[float, float, int]] | None = None,
) -> float:
    """Compute account-USD unrealized PnL accurately across Metals, Crypto, USD-quoted FX, and cross/JPY pairs."""
    sym_u = symbol.upper()
    if entry_price <= 0 or current_price <= 0 or lots <= 0:
        return 0.0
    meta = get_symbol_meta(sym_u)
    fx = compute_fx_quote_to_acct(sym_u, current_price, live_quotes=live_quotes)
    return round((current_price - entry_price) * direction * lots * meta.contract_size * fx, 2)


def _compute_ledger_stats(
    rows: list[Any],
    *,
    starting_equity: float = 0.0,
) -> dict[str, Any]:
    """Compute honest grouped-trade stats (grouping split-legs by position_group_id or client_order_id prefix) and real Max DD."""
    ordered = sorted(
        (dict(r) if not isinstance(r, dict) else r for r in rows),
        key=lambda r: int(r.get("exec_ts_ms") or 0),
    )
    groups: dict[str, float] = {}
    total_comm = 0.0
    total_net = 0.0
    # Equity curve drawdown over chronological closed executions
    peak_pnl = 0.0
    running_pnl = 0.0
    max_abs_dd = 0.0
    max_pct_dd = 0.0
    base_eq = float(starting_equity) if starting_equity > 0 else 0.0
    for r in ordered:
        net_val = float(r.get("net_profit") or 0.0)
        comm_val = float(r.get("commission") or 0.0)
        total_net += net_val
        total_comm += comm_val
        running_pnl += net_val
        if running_pnl > peak_pnl:
            peak_pnl = running_pnl
        dd_abs = peak_pnl - running_pnl
        if dd_abs > max_abs_dd:
            max_abs_dd = dd_abs
            peak_eq = base_eq + peak_pnl
            if peak_eq > 0:
                max_pct_dd = (dd_abs / peak_eq) * 100.0
        gid = str(r.get("position_group_id") or "").strip()
        if not gid:
            cid = str(r.get("client_order_id") or "").strip()
            gid = cid.rsplit("-", 1)[0] if ("-" in cid and cid.rsplit("-", 1)[-1] in ("L1", "L2", "S1", "P1")) else (cid or str(r.get("broker_deal_id") or id(r)))
        groups[gid] = groups.get(gid, 0.0) + net_val

    total = len(groups)
    wins = sum(1 for v in groups.values() if v > 0)
    losses = sum(1 for v in groups.values() if v < 0)
    gross_win = sum(v for v in groups.values() if v > 0)
    gross_loss = abs(sum(v for v in groups.values() if v < 0))
    pf = round(gross_win / gross_loss, 2) if gross_loss > 0 else None
    return {
        "total_trades": total,
        "wins": wins,
        "losses": losses,
        "win_rate_pct": round((wins / total) * 100.0, 2) if total > 0 else 0.0,
        "profit_factor": pf,
        "net_profit": round(total_net, 2),
        "commission": round(total_comm, 2),
        "max_abs_dd": round(max_abs_dd, 2),
        "max_pct_dd": round(max_pct_dd, 2),
    }


def _compute_market_status(now_utc: datetime, last_tick_ts_ms: int | None = None) -> dict[str, Any]:
    """Check if Forex/XAUUSD market is open (live tick override + holidays + NY rollover + weekend)."""
    if last_tick_ts_ms and (now_utc.timestamp() * 1000.0 - float(last_tick_ts_ms)) <= 120_000.0:
        return {"is_open": True, "status": "OPEN", "label": "Market Open"}
    ny = now_utc.astimezone(ZoneInfo("America/New_York"))
    wd = ny.weekday()  # Mon=0 .. Sun=6
    hr = ny.hour
    if (ny.month == 12 and ny.day == 25) or (ny.month == 12 and ny.day == 24 and hr >= 13):
        return {"is_open": False, "status": "HOLIDAY_CLOSED", "label": "Market Closed (Holiday)"}
    if (ny.month == 1 and ny.day == 1 and hr < 18) or (ny.month == 12 and ny.day == 31 and hr >= 15):
        return {"is_open": False, "status": "HOLIDAY_CLOSED", "label": "Market Closed (New Year Holiday)"}
    if (wd == 4 and hr >= 17) or wd == 5 or (wd == 6 and hr < 18):
        return {"is_open": False, "status": "WEEKEND_CLOSED", "label": "Market Closed (Weekend)"}
    if hr == 17:
        return {"is_open": False, "status": "ROLLOVER", "label": "Daily Rollover (17:00–18:00 NY)"}
    if last_tick_ts_ms is not None and last_tick_ts_ms > 0 and (now_utc.timestamp() * 1000.0 - float(last_tick_ts_ms)) > 300_000.0:
        return {"is_open": False, "status": "NO_LIVE_TICKS", "label": "Market Closed / No Live Ticks"}
    return {"is_open": True, "status": "OPEN", "label": "Market Open"}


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


class TgOtpStartRequest(BaseModel):
    device_label: str = ""


class TgOtpVerifyRequest(BaseModel):
    challenge_id: str
    poll_secret: str
    code: str
    device_label: str = ""


class SessionRefreshRequest(BaseModel):
    refresh_token: str


class LogoutRequest(BaseModel):
    refresh_token: str = ""


_OTP_TTL_SEC = 300
_SESSION_REFRESH_TTL_SEC = 2_592_000
_ACCESS_JWT_TTL_SEC = 86_400
_OTP_RATE_WINDOW_SEC = 600
_OTP_RATE_MAX_PER_IP = 20


def create_app(
    settings: Settings | None = None,
    csv_path: str = "data/xauusd_15m_dukascopy.csv",
    enable_live_feed: bool = True,
) -> FastAPI:
    cfg = settings or Settings()
    log_lvl = getattr(logging, str(cfg.LOG_LEVEL).upper(), logging.INFO)
    logging.basicConfig(
        level=log_lvl,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    for _lname in ("api", "brokers", "core", "fundamental"):
        logging.getLogger(_lname).setLevel(log_lvl)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    admin_id = int(cfg.TELEGRAM_ADMIN_ID) if cfg.TELEGRAM_ADMIN_ID.isdigit() else 0
    jwt_secret = (
        cfg.JWT_SECRET.strip()
        or cfg.TELEGRAM_WEBHOOK_SECRET
        or cfg.TELEGRAM_BOT_TOKEN
        or "dev-secret-change-in-env-32bytes!"
    )
    oauth_state_secret = cfg.OAUTH_STATE_SECRET.strip() or jwt_secret
    auth_pepper = cfg.AUTH_PEPPER.strip() or jwt_secret

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        is_pytest = os.environ.get("PYTEST_CURRENT_TEST") is not None
        if not is_pytest and cfg.PIP_ENV in ("DEMO", "LIVE"):
            cfg.validate_production_secrets()
        app.state.ready = False
        app.state.settings = cfg
        app.state.license_authorized = True
        app.state.license_error = None
        app.state.license_role = cfg.LICENSE_AUTHORITY_MODE
        app.state.genesis_public_key_b64 = GENESIS_PUBLIC_KEY_B64
        license_hb_task: asyncio.Task[None] | None = None
        if cfg.LICENSE_AUTHORITY_MODE == "AUTHORITY":
            priv_b64 = (cfg.ZYPHRON_GENESIS_PRIVATE_KEY_B64 or "").strip()
            if priv_b64 and derive_public_key_b64(priv_b64) != GENESIS_PUBLIC_KEY_B64:
                raise RuntimeError("ZYPHRON_GENESIS_PRIVATE_KEY_B64 does not match GENESIS_PUBLIC_KEY_B64")
        elif cfg.LICENSE_ENFORCE and not is_pytest and cfg.PIP_ENV != "BACKTEST":
            lic_ok, lic_reason, _ = await verify_client_license_online(
                license_key=cfg.ZYPHRON_LICENSE_KEY,
                authority_url=cfg.LICENSE_AUTHORITY_URL,
                app_domain=cfg.APP_DOMAIN,
                pip_env=cfg.PIP_ENV,
                public_key_b64=GENESIS_PUBLIC_KEY_B64,
            )
            if not lic_ok:
                raise RuntimeError(f"ZYPHRON_LICENSE_DENIED: {lic_reason}")
        app.state.admin_id = admin_id
        app.state.jwt_secret = jwt_secret
        app.state.oauth_state_secret = oauth_state_secret
        app.state.auth_pepper = auth_pepper
        app.state.vault = SecretVault(cfg.BROKER_MASTER_KEY, strict=(not is_pytest))
        app.state.db = Database(cfg.DB_PATH)
        app.state.db.init_schema()
        if admin_id > 0:
            brokers_repo.upsert_user(app.state.db, admin_id, role="admin", is_approved=True)
        # Auto-seed tamper-verified 2027_FORWARD_SHADOW_ONLY protocol first, else fallback to V5.1 / V4
        if repo.get_state(app.state.db, "iterative_training_report_2020", None) is None:
            from pathlib import Path as _Path

            seeded_2027 = False
            s27_path = _Path("config/shadow_2027_protocol.json")
            if s27_path.exists():
                try:
                    from scripts.shadow_2027_monitor import (
                        build_policy_payload_from_protocol,
                        load_and_verify_protocol,
                    )

                    s27_proto, s27_ok, s27_err = load_and_verify_protocol(s27_path)
                    if s27_ok:
                        pol_payload = build_policy_payload_from_protocol(s27_proto)
                        repo.set_state(app.state.db, "iterative_training_report_2020", pol_payload)
                        logger.info("Auto-seeded tamper-verified 2027_FORWARD_SHADOW_ONLY protocol from %s", s27_path)
                        seeded_2027 = True
                    else:
                        logger.warning("Skipped shadow_2027_protocol.json (%s); falling back to V5.1/V4", s27_err)
                except Exception as exc:
                    logger.exception("Failed to auto-seed %s: %s", s27_path, exc)

            if not seeded_2027:
                v51_pol_path = _Path("config/calibrated_v5_1_policy.json")
                pol_path = v51_pol_path if v51_pol_path.exists() else _Path("config/calibrated_v4_policy.json")
                if pol_path.exists():
                    try:
                        pol_payload = json.loads(pol_path.read_text(encoding="utf-8"))
                        if isinstance(pol_payload, dict) and isinstance(pol_payload.get("timeframes"), dict):
                            repo.set_state(app.state.db, "iterative_training_report_2020", pol_payload)
                            logger.info("Auto-seeded calibrated policies from %s", pol_path)
                    except Exception as exc:
                        logger.exception("Failed to auto-seed calibrated policies from %s: %s", pol_path, exc)

        saved_ctrl = repo.get_state(
            app.state.db,
            "control_state",
            {
                "paused": False,
                "shadow": True,
                "auto_trade": False,
                "scalp_trade": False,
                "auto_be": True,
                "trailing_sl": True,
            },
        )
        ctrl_dict = saved_ctrl if isinstance(saved_ctrl, dict) else {}
        ctrl_dict.setdefault("paused", False)
        ctrl_dict.setdefault("shadow", True)
        if not ctrl_dict.get("auto_trade_explicit", False):
            ctrl_dict["auto_trade"] = False
            repo.set_state(app.state.db, "control_state", ctrl_dict)
        else:
            ctrl_dict.setdefault("auto_trade", False)
        ctrl_dict.setdefault("auto_be", True)
        ctrl_dict.setdefault("trailing_sl", True)
        ctrl_dict.setdefault("scalp_trade", bool(cfg.SCALP_TRADE_ENABLED))
        ctrl_dict.setdefault("subminute_trade", bool(getattr(cfg, "SUBMINUTE_TRADE_ENABLED", False)))
        app.state.control_state = ctrl_dict
        app.state.order_trackers = {} if bool(getattr(cfg, "ENABLE_ORDER_LIFECYCLE_TRACKER", True)) else None
        app.state.last_multileg_compensation = None
        app.state.model_governance_gate = (
            ChampionChallengerGate() if bool(getattr(cfg, "ENABLE_MODEL_GOVERNANCE_GATE", True)) else None
        )
        app.state.experiment_registry_enabled = bool(getattr(cfg, "ENABLE_EXPERIMENT_REGISTRY", True))
        app.state.unified_orchestrator = UnifiedOrchestrator()

        house_money = HouseMoneyManager(
            base_lot=cfg.AUTO_TRADE_LOT_SIZE,
            step_profit_usd=cfg.HOUSE_MONEY_STEP_USD,
            max_lot=cfg.HOUSE_MONEY_MAX_LOT,
            vault_pct=cfg.HOUSE_MONEY_VAULT_PCT,
            brake_drawdown_pct=cfg.HOUSE_MONEY_BRAKE_DD_PCT,
        )
        saved_hm = repo.get_state(app.state.db, "house_money_state", None)
        if isinstance(saved_hm, dict):
            house_money.load_state(saved_hm)
        app.state.house_money = house_money
        app.state.scalp_eval = None
        app.state.last_scalp_skip_reason = None
        app.state.real_backtest_running = False

        pos_auto_mgr = PositionAutoManager()
        prop_breaker = PropFirmCircuitBreaker(
            max_daily_loss_pct=cfg.HARD_MAX_DAILY_LOSS_PCT,
            max_dd_pct=cfg.HARD_MAX_DRAWDOWN_PCT,
            min_daily_loss_usd=cfg.PROP_MIN_DAILY_LOSS_USD,
            min_max_dd_usd=cfg.PROP_MIN_MAX_DD_USD,
            small_account_threshold_usd=cfg.PROP_SMALL_ACCOUNT_THRESHOLD_USD,
            daily_profit_target_usd=cfg.DAILY_PROFIT_TARGET_USD,
            daily_profit_target_mode=cfg.DAILY_PROFIT_TARGET_MODE,
            daily_profit_trail_lock_pct=cfg.DAILY_PROFIT_TRAIL_LOCK_PCT,
            adaptive_micro_floor=True,
        )
        saved_rc = repo.get_state(app.state.db, "risk_controls", None)
        if isinstance(saved_rc, dict):
            prop_breaker.configure_daily_target(
                float(saved_rc.get("daily_profit_target_usd", cfg.DAILY_PROFIT_TARGET_USD) or 0.0),
                str(saved_rc.get("daily_profit_target_mode", cfg.DAILY_PROFIT_TARGET_MODE) or "HARD_STOP"),
                float(saved_rc.get("daily_profit_trail_lock_pct", cfg.DAILY_PROFIT_TRAIL_LOCK_PCT) or 0.75),
            )
        today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        saved_risk = quant_repo.get_daily_risk_state(app.state.db, today_utc)
        saved_target_st = repo.get_state(app.state.db, "prop_guard_target_state", None)
        if saved_risk is not None:
            prop_breaker.load_state(
                day_utc=str(saved_risk["day_utc"]),
                start_equity=float(saved_risk["start_equity"]),
                peak_equity=float(saved_risk["peak_equity"]),
                locked=bool(saved_risk["locked"]),
                lock_reason=saved_risk.get("lock_reason"),
                daily_profit_peak_usd=float(saved_target_st.get("daily_profit_peak_usd", 0.0)) if isinstance(saved_target_st, dict) and saved_target_st.get("day_utc") == str(saved_risk["day_utc"]) else 0.0,
                daily_target_reached=bool(saved_target_st.get("daily_target_reached", False)) if isinstance(saved_target_st, dict) and saved_target_st.get("day_utc") == str(saved_risk["day_utc"]) else False,
            )
        app.state.pos_auto_mgr = pos_auto_mgr
        app.state.prop_breaker = prop_breaker
        app.state.swing_eval = None
        app.state.oil_macro_snapshot = {"available": False, "source": "UNAVAILABLE"}
        online_learner = OnlineAdaptiveLearner()
        saved_ol = repo.get_state(app.state.db, "online_learner_state", None)
        if saved_ol:
            online_learner.load_state(saved_ol)
        app.state.online_learner = online_learner
        reward_engine = RewardSelfCorrectionEngine()
        saved_rw = repo.get_state(app.state.db, "reward_engine_state", None)
        if isinstance(saved_rw, dict):
            reward_engine.load_state(saved_rw)
        app.state.reward_engine = reward_engine

        mds = MarketDataService(csv_path=csv_path, mode=cfg.STRATEGY_MODE)
        mds.reload()
        saved_submin = repo.get_state(app.state.db, "subminute_bars_cache", None)
        if isinstance(saved_submin, dict):
            mds.import_subminute_cache(saved_submin)
        app.state.market_data = mds
        ws_hub = WebSocketHub()
        app.state.ws_hub = ws_hub
        app.state.ws_clients = ws_hub.clients
        app.state.bg_tasks = set()
        app.state.drawings_repo = DrawingsRepository(app.state.db)
        app.state.drawing_alert_engine = DrawingAlertEngine()
        app.state.strategy_orchestrator = SingleEngineOrchestrator()
        app.state.last_strategy_intents = []
        app.state.last_strategy_intents_by_key = {}
        app.state.learning_status = {
            "running": False,
            "stage": "IDLE",
            "progress_pct": 0,
            "elapsed_sec": 0,
            "message": "",
            "last_error": None,
            "started_at": None,
        }
        app.state.predictive_service = PredictiveInferenceService(model_dir=cfg.PREDICTIVE_MODEL_DIR)
        app.state.predictive_train_running = False
        app.state.predictive_train_status = {
            "running": False,
            "stage": "IDLE",
            "progress_pct": 0,
            "episode": 0,
            "episodes": 100,
            "elapsed_sec": 0,
            "message": "",
            "last_error": None,
            "started_at": None,
        }
        last_spot_mid: dict[str, float] = {}
        app.state.last_spot_mid = last_spot_mid
        app.state.unified_eval = None
        app.state.unified_eval_by_symbol = {}
        app.state.last_auto_trade_skip_reason = None
        app.state.v5_entry_engines = {}
        app.state.v5_consumed_setup_ids = set()
        app.state.v5_status_by_symbol = {}
        position_modules: dict[str, list[str]] = {}
        app.state.position_modules = position_modules
        saved_pm = repo.get_state(app.state.db, "position_meta", {})
        position_meta: dict[str, dict[str, Any]] = dict(saved_pm) if isinstance(saved_pm, dict) else {}
        app.state.position_meta = position_meta

        def _spawn_bg(coro: Any) -> None:
            t: asyncio.Task[Any] = asyncio.create_task(coro)
            app.state.bg_tasks.add(t)
            t.add_done_callback(app.state.bg_tasks.discard)

        app.state.broadcast_ws = ws_hub.broadcast

        def _build_positions_payload(cur_adapter: Any) -> dict[str, Any]:
            if cur_adapter is not None:
                specs = getattr(cur_adapter, "symbol_specs", {})
                pos = []
                total_unrealized = 0.0
                for p in cur_adapter.get_open_positions():
                    sym_u = p.symbol.upper()
                    meta = get_symbol_meta(sym_u)
                    spec = specs.get(p.symbol)
                    lot_size = getattr(spec, "lot_size", meta.lot_size_cents) if spec else meta.lot_size_cents
                    lots = round(p.volume_cents / lot_size, 4) if lot_size else 0.0
                    q_live = mds.live_quotes.get(sym_u)
                    bid_q = float(q_live[0]) if (q_live is not None and len(q_live) >= 2) else None
                    ask_q = float(q_live[1]) if (q_live is not None and len(q_live) >= 2) else None
                    cur_px = resolve_exit_reference_price(p.direction, bid_q, ask_q, mds.last_price_for(p.symbol))
                    unrealized = (
                        calc_unrealized_pnl(p.symbol, p.entry_price, float(cur_px), p.direction, lots, live_quotes=mds.live_quotes)
                        if cur_px is not None
                        else None
                    )
                    if unrealized is not None:
                        total_unrealized += unrealized
                    pos.append({
                        "broker_position_id": p.broker_position_id,
                        "client_order_id": p.client_order_id,
                        "symbol": p.symbol,
                        "direction": p.direction,
                        "volume_cents": p.volume_cents,
                        "lots": lots,
                        "entry_price": p.entry_price,
                        "current_price": cur_px,
                        "unrealized_pnl": unrealized,
                        "stop_loss": p.stop_loss if p.stop_loss and p.stop_loss > 0 else None,
                        "take_profit": p.take_profit if p.take_profit and p.take_profit > 0 else None,
                        "open_ts_ms": int(getattr(p, "open_ts_ms", 0) or 0),
                    })
                pend = cur_adapter.get_pending_orders() if hasattr(cur_adapter, "get_pending_orders") else []
                bal_v = (
                    float(cur_adapter.get_balance())
                    if hasattr(cur_adapter, "get_balance")
                    else float(getattr(cur_adapter, "balance", 0.0) or cur_adapter.get_equity() or 0.0)
                )
                eq_v = float(cur_adapter.get_equity())
                if bal_v > 0 and pos:
                    eq_v = round(bal_v + total_unrealized, 2)
                used_margin: float | None = None
                free_margin: float | None = None
                if hasattr(cur_adapter, "get_margin_status"):
                    with contextlib.suppress(Exception):
                        mst = cur_adapter.get_margin_status()
                        used_margin = round(float(mst.get("used_margin", 0.0)), 2)
                        free_margin = round(max(0.0, eq_v - used_margin), 2)
                return {
                    "balance": round(bal_v, 2),
                    "equity": round(eq_v, 2),
                    "unrealized_pnl": round(total_unrealized, 2),
                    "used_margin": used_margin,
                    "free_margin": free_margin,
                    "broker_connected": bool(getattr(cur_adapter, "connected", False)),
                    "reconciled": bool(getattr(cur_adapter, "reconciled", False)),
                    "positions": pos,
                    "pending_orders": pend,
                }
            return {
                "balance": None,
                "equity": None,
                "unrealized_pnl": 0.0,
                "used_margin": None,
                "free_margin": None,
                "broker_connected": False,
                "reconciled": False,
                "positions": repo.get_open_positions_db(app.state.db),
                "pending_orders": [],
            }

        async def _broadcast_positions() -> None:
            cur_adapter = getattr(app.state, "adapter", None)
            payload = _build_positions_payload(cur_adapter)
            await ws_hub.broadcast_positions_update(
                positions=payload["positions"],
                equity=payload["equity"],
                broker_connected=payload["broker_connected"],
                reconciled=payload["reconciled"],
                pending_orders=payload["pending_orders"],
                user_id=admin_id if admin_id > 0 else None,
                balance=payload.get("balance"),
                unrealized_pnl=payload.get("unrealized_pnl"),
                free_margin=payload.get("free_margin"),
                used_margin=payload.get("used_margin"),
            )

        async def _broadcast_positions_for_user(uid: int, cur_adapter: Any) -> None:
            payload = _build_positions_payload(cur_adapter)
            await ws_hub.broadcast_positions_update(
                positions=payload["positions"],
                equity=payload["equity"],
                broker_connected=payload["broker_connected"],
                reconciled=payload["reconciled"],
                pending_orders=payload["pending_orders"],
                user_id=uid,
                balance=payload.get("balance"),
                unrealized_pnl=payload.get("unrealized_pnl"),
                free_margin=payload.get("free_margin"),
                used_margin=payload.get("used_margin"),
            )

        app.state.build_positions_payload = _build_positions_payload
        app.state.broadcast_positions = _broadcast_positions
        app.state.broadcast_positions_for_user = _broadcast_positions_for_user

        bot: Bot | None = Bot(token=cfg.TELEGRAM_BOT_TOKEN) if cfg.TELEGRAM_BOT_TOKEN else None
        notifier = TelegramNotifier(bot=bot, admin_id=admin_id)
        fsm = ExecutionFSM()
        coordinator: ExecutionCoordinator | None = None
        if bool(getattr(cfg, "ENABLE_ORDER_LIFECYCLE_TRACKER", True)):
            coordinator = ExecutionCoordinator(fsm=fsm, db=app.state.db, repo=order_lifecycle_repo)
            restored_n = coordinator.restore_from_storage()
            if restored_n > 0:
                logger.info("ExecutionCoordinator restored %d persisted order lifecycle trackers", restored_n)
            app.state.order_trackers = coordinator.trackers
        else:
            app.state.order_trackers = None
        app.state.execution_coordinator = coordinator
        app.state.bot = bot
        app.state.notifier = notifier
        app.state.fsm = fsm

        async def _process_drawing_alerts(sym: str, prev_px: float, cur_px: float, cur_ts_sec: int) -> None:
            active = app.state.drawings_repo.list_active_alerts(sym)
            if not active:
                return
            specs = [
                DrawingAlertSpec(
                    id=d.id,
                    symbol=d.symbol,
                    tool_type=d.tool_type,
                    label=d.label,
                    points=tuple((p.time, p.price) for p in d.points),
                    visible=d.visible,
                    alert_enabled=d.alert_enabled,
                    alert_condition=d.alert_condition,
                    alert_triggered=d.alert_triggered,
                )
                for d in active
            ]
            triggers = app.state.drawing_alert_engine.evaluate_price_move(sym, prev_px, cur_px, cur_ts_sec, specs)
            for trig in triggers:
                app.state.drawings_repo.mark_alert_triggered(trig.drawing_id)
                tg_ok = False
                if notifier is not None:
                    with contextlib.suppress(Exception):
                        await notifier.notify_health(
                            f"Drawing Alert [{trig.symbol}] {trig.tool_type} '{trig.label}' "
                            f"crossed {trig.line_price} @ {trig.trigger_price}"
                        )
                        tg_ok = True
                app.state.drawings_repo.log_alert(
                    trig.drawing_id, trig.symbol, trig.tool_type, trig.condition, trig.trigger_price, trig.line_price, tg_ok
                )
                await ws_hub.broadcast_drawing_alert(trig.drawing_id, trig.symbol, trig.trigger_price, trig.label)

        app.state.process_drawing_alerts = _process_drawing_alerts

        adapter: CTraderAdapter | BinancePaperAdapter | None = None
        feed_source = "OFFLINE_CSV"
        last_tick_by_sym: dict[str, float] = {}

        last_prop_check_by_uid: dict[int, float] = {}
        last_prop_breach_notified_by_uid: dict[int, tuple[str, str]] = {}
        last_pos_check_by_uid_sym: dict[tuple[int, str], float] = {}
        pos_amend_cooldown: dict[int, float] = {}
        pos_amend_failures: dict[int, int] = {}
        closed_group_pnl: dict[str, list[float]] = {}
        closed_group_seen: set[str] = set()

        def _iter_spot_targets() -> list[tuple[int, Any, Any, Any, dict[str, Any], PositionAutoManager, bool]]:
            out_t: list[tuple[int, Any, Any, Any, dict[str, Any], PositionAutoManager, bool]] = []
            seen_ads: set[int] = set()
            sm_s = getattr(app.state, "session_manager", None)
            if sm_s is not None:
                for sess in list(sm_s.sessions.values()):
                    if sess.adapter is not None:
                        seen_ads.add(id(sess.adapter))
                        is_leg = sess.connection_id is None
                        pam = pos_auto_mgr if is_leg else (getattr(sess, "pos_auto_mgr", None) or pos_auto_mgr)
                        out_t.append((sess.user_id, sess.adapter, sess.fsm, sess.prop_breaker, sess.control_state, pam, is_leg))
            leg_ad = getattr(app.state, "adapter", None)
            if leg_ad is not None and id(leg_ad) not in seen_ads:
                out_t.append(
                    (
                        admin_id,
                        leg_ad,
                        getattr(app.state, "fsm", None) or fsm,
                        getattr(app.state, "prop_breaker", None) or prop_breaker,
                        app.state.control_state,
                        pos_auto_mgr,
                        True,
                    )
                )
            return out_t

        async def _apply_auto_amend(
            ad: Any,
            pos_id: int,
            sym_a: str,
            sl_r: float,
            tp_v: float | None,
            be_buf_v: float,
            reason_v: str,
        ) -> None:
            ok = False
            err_detail = ""
            try:
                if hasattr(ad, "amend_sl_tp_rpc"):
                    res = await ad.amend_sl_tp_rpc(pos_id, sl_r, tp_v)
                    ok = bool(res.get("ok"))
                    err_detail = f"{res.get('error_code')}: {res.get('description')}"
                else:
                    ad.amend_sl_tp(pos_id, sl_r, tp_v)
                    ok = True
            except Exception as exc:
                err_detail = str(exc)
            now_m = time.monotonic()
            if ok:
                pos_amend_failures.pop(pos_id, None)
                pos_amend_cooldown[pos_id] = now_m + 30.0
                if notifier is not None:
                    if hasattr(notifier, "notify_risk_free") and "RISK_FREE" in reason_v:
                        await notifier.notify_risk_free(sym_a, pos_id, sl_r, be_buf_v, reason_v)
                    else:
                        await notifier.notify_health(f"[{reason_v}] {sym_a} #{pos_id} SL -> {sl_r}")
            else:
                fails = pos_amend_failures.get(pos_id, 0) + 1
                pos_amend_failures[pos_id] = fails
                backoff = min(600.0, 60.0 * (3 ** min(fails - 1, 2)))
                pos_amend_cooldown[pos_id] = now_m + backoff
                logger.warning(
                    "Auto-amend failed for %s #%s (attempt=%d, backoff=%.0fs): %s",
                    sym_a, pos_id, fails, backoff, err_detail,
                )

        def _on_spot(sym: str, bid: float, ask: float, ts_ms: int) -> None:
            mds.on_live_spot(sym, bid, ask, ts_ms)
            mid = (bid + ask) / 2.0
            prev = app.state.last_spot_mid.get(sym)
            app.state.last_spot_mid[sym] = mid
            if prev is not None:
                _spawn_bg(_process_drawing_alerts(sym, prev, mid, int(ts_ms // 1000)))
            now = time.monotonic()
            sym_u = sym.upper()
            is_crypto_sym = sym_u.endswith("USDT") or sym_u.endswith("BUSD") or sym_u.endswith("USDC")
            mkt_open = True
            if not is_crypto_sym:
                now_utc_mkt = datetime.now(timezone.utc)
                mkt_st = _compute_market_status(now_utc_mkt, last_tick_ts_ms=ts_ms)
                mkt_open = bool(mkt_st.get("is_open")) and not in_rollover_blackout(now_utc_mkt)
            d_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")

            for uid_s, cur_adapter, cur_fsm, cur_pb, s_ctrl, s_pam, is_leg_s in _iter_spot_targets():
                # Prop-Firm Circuit Breaker (every 2s per active session)
                if cur_pb is not None and (now - last_prop_check_by_uid.get(uid_s, 0.0) >= 2.0):
                    last_prop_check_by_uid[uid_s] = now
                    cur_eq = float(cur_adapter.get_equity() or 0.0)
                    if cur_eq > 0:
                        pg = cur_pb.evaluate(d_utc, cur_eq)
                        if not pg.locked:
                            last_prop_breach_notified_by_uid.pop(uid_s, None)
                        if pg.breached:
                            cur_fsm.halt_trading()
                            flattened_cnt = 0
                            if pg.breach_kind == "MAX_DD":
                                if hasattr(cur_adapter, "flatten_all"):
                                    flattened_cnt = int(cur_adapter.flatten_all())
                            elif getattr(cur_adapter, "reconciled", False) and hasattr(cur_adapter, "amend_sl_tp"):
                                specs_pg = getattr(cur_adapter, "symbol_specs", {})
                                for op_pg in cur_adapter.get_open_positions():
                                    if op_pg.stop_loss and op_pg.stop_loss > 0:
                                        r_dist = abs(op_pg.entry_price - op_pg.stop_loss)
                                        q_pg = mds.live_quotes.get(op_pg.symbol.upper())
                                        px_pg = resolve_exit_reference_price(
                                            op_pg.direction,
                                            q_pg[0] if q_pg else None,
                                            q_pg[1] if q_pg else None,
                                            mds.last_price(op_pg.symbol),
                                        )
                                        if r_dist > 0 and px_pg is not None:
                                            open_r = ((float(px_pg) - op_pg.entry_price) * op_pg.direction) / r_dist
                                            if open_r >= 0.8:
                                                s_pg = op_pg.symbol.upper()
                                                dig_pg = specs_pg[op_pg.symbol].digits if op_pg.symbol in specs_pg else (2 if s_pg.startswith("XAU") else 5)
                                                buf_pg = max(compute_real_be_buffer(s_pg), round(r_dist * 0.12, dig_pg))
                                                be_pg = round(op_pg.entry_price + op_pg.direction * buf_pg, dig_pg)
                                                if (op_pg.direction == 1 and op_pg.stop_loss < be_pg) or (op_pg.direction == -1 and op_pg.stop_loss > be_pg):
                                                    with contextlib.suppress(Exception):
                                                        cur_adapter.amend_sl_tp(op_pg.broker_position_id, be_pg, op_pg.take_profit)
                            if is_leg_s:
                                quant_repo.upsert_daily_risk_state(
                                    app.state.db,
                                    {
                                        "day_utc": pg.day_utc,
                                        "start_equity": pg.start_equity,
                                        "peak_equity": pg.peak_equity,
                                        "locked": True,
                                        "lock_reason": pg.lock_reason,
                                    },
                                )
                                with contextlib.suppress(Exception):
                                    repo.set_state(app.state.db, "prop_guard_target_state", cur_pb.export_state())
                            else:
                                with contextlib.suppress(Exception):
                                    brokers_repo.set_user_state(app.state.db, uid_s, "prop_guard_state", cur_pb.export_state())
                            breach_key = (str(pg.day_utc), str(pg.lock_reason or ""))
                            if is_leg_s and notifier is not None and breach_key != last_prop_breach_notified_by_uid.get(uid_s):
                                last_prop_breach_notified_by_uid[uid_s] = breach_key
                                action_msg = (
                                    f"Emergency flattened {flattened_cnt} positions."
                                    if pg.breach_kind == "MAX_DD"
                                    else "New entries halted (profitable positions protected to Risk-Free; existing SL kept)."
                                )
                                _spawn_bg(notifier.notify_health(f"CRITICAL PROP GUARD BREACH: {pg.lock_reason}. {action_msg}"))
                        elif not is_leg_s:
                            # Persist peak_equity / daily baseline updates for non-legacy users
                            with contextlib.suppress(Exception):
                                brokers_repo.set_user_state(app.state.db, uid_s, "prop_guard_state", cur_pb.export_state())

                # Per-symbol TP1->Risk-Free->StepLock->TP2->TP3 & Trailing Stop (every 2s per user/symbol)
                us_key = (uid_s, sym_u)
                if now - last_pos_check_by_uid_sym.get(us_key, 0.0) >= 2.0:
                    last_pos_check_by_uid_sym[us_key] = now
                    auto_be_on = bool(s_ctrl.get("auto_be", True))
                    trail_on = bool(s_ctrl.get("trailing_sl", True))
                    if mkt_open and (auto_be_on or trail_on) and getattr(cur_adapter, "reconciled", False):
                        open_ps = cur_adapter.get_open_positions()
                        alive_ids = {p.broker_position_id for p in open_ps}
                        s_pam.clear_closed(alive_ids)
                        if is_leg_s:
                            for dead_id in [pid for pid in pos_amend_cooldown if pid not in alive_ids]:
                                pos_amend_cooldown.pop(dead_id, None)
                                pos_amend_failures.pop(dead_id, None)
                        specs = getattr(cur_adapter, "symbol_specs", {})
                        rc_be = repo.get_state(app.state.db, "risk_controls", None)
                        user_min_be_r = (
                            float(rc_be.get("auto_be_min_r", getattr(cfg, "AUTO_BE_MIN_R", 1.0)))
                            if isinstance(rc_be, dict)
                            else float(getattr(cfg, "AUTO_BE_MIN_R", 1.0))
                        )
                        for op in open_ps:
                            if op.symbol.upper() != sym_u:
                                continue
                            if now < pos_amend_cooldown.get(op.broker_position_id, 0.0):
                                continue
                            sp = specs.get(op.symbol)
                            min_v = sp.min_volume if sp else 100
                            step_v = sp.step_volume if sp else 100
                            digits_s = sp.digits if sp else 2
                            meta_op = position_meta.get(op.client_order_id) or {}
                            tf_op = normalize_engine_tf(str(meta_op.get("tf") or "15m"))
                            bars_s = mds.bars_by_symbol_tf.get(op.symbol.upper(), {}).get(tf_op, [])[-30:]
                            if len(bars_s) < 15:
                                bars_s = mds.bars_by_symbol_tf.get(op.symbol.upper(), {}).get("15m", [])[-30:]
                            atr_v = 0.0
                            swing_lvl: float | None = None
                            if len(bars_s) >= 15:
                                atr_list = tv_atr([b.high for b in bars_s], [b.low for b in bars_s], [b.close for b in bars_s], 14)
                                atr_v = float(atr_list[-1] or 0.0)
                                swing_lvl = (
                                    min(b.low for b in bars_s[-6:-1]) if op.direction == 1 else max(b.high for b in bars_s[-6:-1])
                                )
                            live_spd = max(0.0, float(ask) - float(bid))
                            be_buf = compute_real_be_buffer(sym_u, live_spread=live_spd, commission_usd_per_lot_rt=7.0)
                            if op.stop_loss and op.stop_loss > 0:
                                be_buf = max(be_buf, round(abs(op.entry_price - op.stop_loss) * 0.12, digits_s))
                            if meta_op.get("be_lock_price"):
                                be_buf = max(be_buf, abs(float(meta_op["be_lock_price"]) - op.entry_price))
                            is_split_leg = str(meta_op.get("leg_tag") or "").startswith(("L1", "L2")) or op.client_order_id.endswith(("-L1", "-L2"))
                            eff_partial_ratio = float(meta_op.get("partial_tp1_pct", 0.35))
                            eff_min_be_r = max(0.75, float(meta_op.get("min_be_r", user_min_be_r)))
                            exit_px = resolve_exit_reference_price(op.direction, bid, ask, mid) or mid
                            act = s_pam.evaluate_position_v2(
                                op.broker_position_id,
                                op.entry_price,
                                op.stop_loss,
                                op.take_profit,
                                op.direction,
                                exit_px,
                                volume_cents=op.volume_cents,
                                min_volume=min_v,
                                atr=atr_v,
                                swing_level=swing_lvl,
                                be_buffer=be_buf,
                                auto_be=auto_be_on,
                                trailing=trail_on,
                                partial_tp1=(not is_split_leg),
                                tp1_price=meta_op.get("tp1_price"),
                                tp2_price=meta_op.get("tp2_price"),
                                tp3_price=meta_op.get("tp3_price"),
                                min_be_r=eff_min_be_r,
                                partial_close_ratio=eff_partial_ratio,
                                is_split_leg=is_split_leg,
                                step_lock_trigger_r=float(meta_op.get("step_lock_trigger_r", 0.0)),
                                step_lock_sl_r=float(meta_op.get("step_lock_sl_r", 0.50)),
                            )
                            if act.close_ratio > 0.0 and hasattr(cur_adapter, "close_position"):
                                close_v = max(min_v, math.floor((op.volume_cents * act.close_ratio) / step_v) * step_v)
                                if close_v > 0 and op.volume_cents - close_v >= min_v:
                                    pos_amend_cooldown[op.broker_position_id] = now + 30.0
                                    cur_adapter.close_position(op.broker_position_id, close_v)
                                    if is_leg_s and notifier is not None:
                                        _spawn_bg(notifier.notify_health(f"[PARTIAL_TP1] {op.symbol} #{op.broker_position_id} closed {round(act.close_ratio*100)}%"))
                            if act.new_sl is not None:
                                sl_r = round(act.new_sl, digits_s)
                                pos_amend_cooldown[op.broker_position_id] = now + 30.0
                                _spawn_bg(
                                    _apply_auto_amend(
                                        cur_adapter,
                                        op.broker_position_id,
                                        op.symbol,
                                        sl_r,
                                        op.take_profit,
                                        be_buf,
                                        str(act.reason or "AUTO_SL"),
                                    )
                                )
            last_sym_ts = last_tick_by_sym.get(sym, 0.0)
            if ws_hub.clients and (now - last_sym_ts >= 0.25):
                last_tick_by_sym[sym] = now
                _spawn_bg(ws_hub.broadcast_watchlist_tick(sym, bid, ask, int(ts_ms // 1000)))
                _spawn_bg(ws_hub.broadcast({"type": "tick", "symbol": sym, "bid": bid, "ask": ask, "ts_ms": ts_ms}))

        def _on_bar_live(sym: str, bar: Any, closed: bool = False) -> None:
            if not closed:
                mds.on_live_forming_bar(sym, bar)
            if ws_hub.clients:
                _spawn_bg(
                    ws_hub.broadcast(
                        {
                            "type": "bar",
                            "symbol": sym,
                            "tf": normalize_tf(bar.tf),
                            "closed": closed,
                            "bar": {
                                "time": int(bar.ts_ms // 1000),
                                "open": bar.open,
                                "high": bar.high,
                                "low": bar.low,
                                "close": bar.close,
                            },
                        }
                    )
                )

        last_proposal_bar_ts: dict[tuple[str, str], int] = {}
        last_auto_exec_ts_by_sym: dict[tuple[int, str], int] = {}
        last_scalp_exec_ts_by_sym: dict[tuple[int, str], int] = {}
        last_any_exec_ts_by_sym: dict[tuple[int, str], int] = {}
        pending_scalp_orders: dict[str, tuple[int, Any, str]] = {}
        _auto_trade_lock = asyncio.Lock()

        def _is_empirically_shadowed(engine_id: str, session_name: str, regime_name: str) -> str | None:
            prof = repo.get_state(app.state.db, "empirical_gating_profile", None)
            if not isinstance(prof, dict):
                return None
            blocked = prof.get("auto_shadow_keys") or {}
            key_full = f"{engine_id}|{session_name}|{regime_name}"
            key_sess = f"{engine_id}|{session_name}|*"
            if key_full in blocked:
                return f"EMPIRICAL_SHADOW:{key_full}"
            if key_sess in blocked:
                return f"EMPIRICAL_SHADOW:{key_sess}"
            return None

        async def _cancel_opposite_pending(cur_adapter: Any, sym_u: str, direction: int, pend_list: list[dict[str, Any]]) -> int:
            pend_exps = [
                OpenExposure(
                    str(po.get("symbol") or sym_u).upper(),
                    "PENDING",
                    int(po.get("direction") or 1),
                    0.0,
                    order_id=int(po["order_id"]) if po.get("order_id") is not None else None,
                )
                for po in pend_list
            ]
            opp_ids = find_opposite_pending_ids(sym_u, direction, pend_exps)
            cancelled = 0
            for oid in opp_ids:
                with contextlib.suppress(Exception):
                    if hasattr(cur_adapter, "cancel_pending_order_rpc"):
                        await cur_adapter.cancel_pending_order_rpc(int(oid))
                        cancelled += 1
                    elif hasattr(cur_adapter, "cancel_pending_order"):
                        cur_adapter.cancel_pending_order(int(oid))
                        cancelled += 1
            return cancelled

        def _build_symbol_exposures(
            open_pos_list: list[Any],
            equity: float = 0.0,
            cur_adapter: Any = None,
        ) -> list[OpenExposure]:
            out_e: list[OpenExposure] = []
            specs_e = getattr(cur_adapter, "symbol_specs", {}) if cur_adapter is not None else {}
            for op in open_pos_list:
                s_op = op.symbol.upper()
                q_op = mds.live_quotes.get(s_op)
                spd_op = max(0.0, float(q_op[1]) - float(q_op[0])) if (q_op is not None and len(q_op) >= 2) else 0.0
                be_b = compute_real_be_buffer(s_op, live_spread=spd_op, commission_usd_per_lot_rt=7.0)
                is_rf = is_position_risk_free(op.direction, op.entry_price, op.stop_loss, be_b)
                if is_rf:
                    real_risk_pct = 0.0
                elif op.stop_loss and op.stop_loss > 0 and equity > 0:
                    meta_e = get_symbol_meta(s_op)
                    sp_e = specs_e.get(op.symbol) or specs_e.get(s_op)
                    lot_sz_e = float(sp_e.lot_size) if (sp_e and sp_e.lot_size > 0) else float(meta_e.lot_size_cents)
                    lots_e = float(op.volume_cents) / max(1.0, lot_sz_e)
                    fx_e = compute_fx_quote_to_acct(s_op, op.entry_price, mds.live_quotes)
                    risk_usd_e = abs(op.entry_price - op.stop_loss) * lots_e * meta_e.contract_size * fx_e
                    real_risk_pct = round((risk_usd_e / float(equity)) * 100.0, 4)
                else:
                    real_risk_pct = 0.5
                out_e.append(OpenExposure(s_op, "LIVE", op.direction, real_risk_pct, is_risk_free=is_rf))
            return out_e

        def _iter_exec_targets() -> list[tuple[int, Any, Any, Any, dict[str, Any], HouseMoneyManager, bool]]:
            targets: list[tuple[int, Any, Any, Any, dict[str, Any], HouseMoneyManager, bool]] = []
            seen_adapters: set[int] = set()
            sm = getattr(app.state, "session_manager", None)
            if sm is not None:
                for sess in list(sm.sessions.values()):
                    if sess.adapter is not None:
                        seen_adapters.add(id(sess.adapter))
                        targets.append(
                            (
                                sess.user_id,
                                sess.adapter,
                                sess.fsm,
                                sess.prop_breaker,
                                sess.control_state,
                                sess.house_money or house_money,
                                sess.connection_id is None,
                            )
                        )
            legacy_ad = getattr(app.state, "adapter", None)
            if legacy_ad is None or id(legacy_ad) not in seen_adapters:
                targets.append(
                    (
                        admin_id,
                        legacy_ad,
                        getattr(app.state, "fsm", None) or fsm,
                        getattr(app.state, "prop_breaker", None) or prop_breaker,
                        app.state.control_state,
                        house_money,
                        True,
                    )
                )
            return targets

        def _load_calibrated_policy(tf_key: str, strat_id: str) -> dict[str, Any]:
            rep = repo.get_state(app.state.db, "iterative_training_report_2020", None)
            if isinstance(rep, dict):
                tfs_map = rep.get("timeframes") or {}
                lookup_key = f"{tf_key}_RANGE" if strat_id == "PIP_RANGE_SWEEP" else tf_key
                entry = tfs_map.get(lookup_key) or {}
                pol = entry.get("best_policy")
                if isinstance(pol, dict):
                    return pol
            return {}

        def _get_unified_min_confirmations() -> int:
            raw_val: Any = getattr(cfg, "UNIFIED_MIN_CONFIRMATIONS", 3)
            saved_uni = repo.get_state(app.state.db, "unified_settings", None)
            if isinstance(saved_uni, dict) and saved_uni.get("min_confirmations") is not None:
                raw_val = saved_uni["min_confirmations"]
            try:
                return max(1, min(5, int(raw_val)))
            except (TypeError, ValueError):
                return 3

        def _build_unified_strategy(timeframe: str = "15m") -> UnifiedConfluenceStrategy:
            tf_norm = normalize_engine_tf(timeframe)
            cal = repo.get_state(app.state.db, "unified_calibrated_params", None)
            pol = _load_calibrated_policy(tf_norm, "PIP_UNIFIED")
            base_w = dict(UnifiedConfluenceStrategy.DEFAULT_WEIGHTS)
            # Validated Zyphron 3.0 Train+Val fallback profiles (overridden whenever DB policy specifies values)
            if tf_norm == "1H":
                base_w["MACRO_BIAS"] = 0.0
                base_w["FLAG_CHANNEL"] = 0.0
                tf_defaults: dict[str, Any] = {
                    "min_confluence": 70.0,
                    "sl_atr_mult": 1.25,
                    "max_sl_atr_cap": 1.40,
                    "tp1_r": 1.7,
                    "tp2_r": 2.6,
                    "tp3_r": 3.6,
                    "min_be_r": 1.45,
                    "blocked_hours": (12, 17),
                    "blocked_sessions": (),
                    "blocked_regimes": ("TRENDING",),
                }
            elif tf_norm == "15m":
                base_w["MACRO_BIAS"] = 0.0
                base_w["SMC_STRUCTURE"] = 0.0
                base_w["FLAG_CHANNEL"] = 0.0
                tf_defaults = {
                    "min_confluence": 72.0,
                    "sl_atr_mult": 1.80,
                    "max_sl_atr_cap": 2.80,
                    "tp1_r": 1.5,
                    "tp2_r": 2.4,
                    "tp3_r": 3.2,
                    "min_be_r": 1.10,
                    "blocked_hours": (7, 9, 10, 11, 15, 17, 19, 20),
                    "blocked_sessions": ("ASIA",),
                }
            else:
                tf_defaults = {
                    "min_confluence": 70.0,
                    "sl_atr_mult": 1.35,
                    "max_sl_atr_cap": 1.40,
                    "tp1_r": 1.5,
                    "tp2_r": 2.2,
                    "tp3_r": 3.0,
                    "min_be_r": 1.15,
                    "blocked_hours": (),
                    "blocked_sessions": (),
                }
            thresh = float(tf_defaults["min_confluence"])
            if isinstance(cal, dict):
                if isinstance(cal.get("module_weights"), dict):
                    for k, v in cal["module_weights"].items():
                        if k in base_w and float(v) >= 0.0:
                            base_w[k] = float(v)
                if cal.get("min_confluence_score"):
                    thresh = float(cal["min_confluence_score"])
            if isinstance(pol.get("module_weights"), dict):
                for k, v in pol["module_weights"].items():
                    if k in base_w and float(v) >= 0.0:
                        base_w[k] = float(v)
            if pol.get("min_confluence"):
                thresh = float(pol["min_confluence"])
            mults = online_learner.get_module_multipliers()
            eff_w = {k: round(v * mults.get(k, 1.0), 2) for k, v in base_w.items()}
            return UnifiedConfluenceStrategy(
                module_weights=eff_w,
                min_confluence_score=thresh,
                sl_atr_mult=float(pol.get("sl_atr_mult", tf_defaults["sl_atr_mult"])),
                tp1_r=float(pol.get("tp1_r", tf_defaults["tp1_r"])),
                tp2_r=float(pol.get("tp2_r", tf_defaults["tp2_r"])),
                tp3_r=float(pol.get("tp3_r", tf_defaults["tp3_r"])),
                blocked_hours=pol.get("blocked_hours") if "blocked_hours" in pol else tf_defaults["blocked_hours"],
                blocked_sessions=tuple(pol.get("blocked_sessions")) if "blocked_sessions" in pol else tf_defaults["blocked_sessions"],
                allowed_regimes=pol.get("allowed_regimes") or (),
                blocked_regimes=tuple(pol.get("blocked_regimes")) if "blocked_regimes" in pol else tf_defaults.get("blocked_regimes", ()),
                max_sl_atr_cap=float(pol.get("max_sl_atr_cap", tf_defaults["max_sl_atr_cap"])),
                partial_tp1_pct=float(pol.get("partial_tp1_pct", 0.25)),
                min_be_r=float(pol.get("min_be_r", tf_defaults["min_be_r"])),
                min_confirmations=_get_unified_min_confirmations(),
            )

        def _is_tf_graduated(tf_key: str, strat_id: str = "PIP_UNIFIED") -> bool:
            if tf_key in PERMANENT_SHADOW_TFS:
                return False
            rep = repo.get_state(app.state.db, "iterative_training_report_2020", None)
            if isinstance(rep, dict):
                tfs_map = rep.get("timeframes") or {}
                lookup_key = f"{tf_key}_RANGE" if strat_id == "PIP_RANGE_SWEEP" else tf_key
                entry = tfs_map.get(lookup_key)
                if isinstance(entry, dict) and "graduation_passed" in entry:
                    passed = bool(entry.get("graduation_passed", False))
                    entry_sid = str(entry.get("strategy_id") or strat_id).upper()
                    if entry_sid != strat_id.upper():
                        return False
                    return passed
            # If no report exists yet, only allow V2 graduated baseline tf ("1H") unless user explicitly approves
            return tf_key in ("1H",)

        def _build_scalp_strategy(timeframe: str = "5m") -> GoldScalpStrategy:
            tf_norm = normalize_engine_tf(timeframe)
            pol = _load_calibrated_policy(tf_norm, "PIP_SCALP")
            return GoldScalpStrategy(
                blocked_sessions=tuple(pol.get("blocked_sessions") or ()),
                sl_atr_mult=float(pol.get("sl_atr_mult", 1.30)),
                tp1_r=float(pol.get("tp1_r", 1.65)),
                tp2_r=float(pol.get("tp2_r", 2.50)),
                tp3_r=float(pol.get("tp3_r", 3.50)),
                min_be_r=float(pol.get("min_be_r", 1.25)),
                partial_tp1_pct=float(pol.get("partial_tp1_pct", 0.25)),
                enforce_anti_mid_range=bool(pol.get("enforce_anti_mid_range", True)),
                min_adx_trend=max(16.0, float(pol.get("min_adx", 16.0))),
                min_mtf_consensus=float(pol.get("min_mtf_consensus", 35.0)),
                blocked_hours=tuple(pol.get("blocked_hours") or ()),
                allowed_regimes=tuple(pol.get("allowed_regimes") or ("TRENDING", "VOLATILE")),
                blocked_regimes=tuple(pol.get("blocked_regimes") or ()),
            )

        def _build_swing_strategy(timeframe: str = "4H") -> StructuralSwingStrategy:
            tf_norm = normalize_engine_tf(timeframe)
            pol = _load_calibrated_policy(tf_norm, "PIP_SWING")
            return StructuralSwingStrategy(
                sl_atr_mult=float(pol.get("sl_atr_mult", 1.55)),
                tp1_r=float(pol.get("tp1_r", 2.00)),
                tp2_r=float(pol.get("tp2_r", 3.00)),
                tp3_r=float(pol.get("tp3_r", 4.20)),
                min_adx=float(pol.get("min_adx", 0.0)),
            )

        def _build_range_sweep_strategy(timeframe: str = "15m") -> RangeSweepStrategy:
            tf_norm = normalize_engine_tf(timeframe)
            pol = _load_calibrated_policy(tf_norm, "PIP_RANGE_SWEEP")
            return RangeSweepStrategy(
                sl_atr_mult=float(pol.get("sl_atr_mult", 1.25)),
                tp1_r=float(pol.get("tp1_r", 0.90)),
                tp2_r=float(pol.get("tp2_r", 1.50)),
                tp3_r=float(pol.get("tp3_r", 1.60)),
                partial_tp1_pct=float(pol.get("partial_tp1_pct", 0.70)),
                min_be_r=float(pol.get("min_be_r", 0.85)),
            )

        def _get_v5_engine(sym_u: str, tf_key: str) -> DualPathEntryEngine:
            key = (sym_u.upper(), tf_key)
            eng = app.state.v5_entry_engines.get(key)
            if eng is None:
                eng = DualPathEntryEngine(
                    ttl_bars=8,
                    enable_entry3_rejection=bool(getattr(cfg, "ENABLE_V5_ENTRY3_REJECTION", False)),
                    profile=get_v5_profile(tf_key),
                )
                app.state.v5_entry_engines[key] = eng
            return eng

        def _update_v5_status(sym_u: str, tf_key: str, *, structure_state: str = "", entry_path: str = "", cur_bar_idx: int | None = None) -> None:
            active_list = []
            for k_tf in ("15m", "30m", "1H", "5m"):
                e_k = app.state.v5_entry_engines.get((sym_u, k_tf))
                if e_k is not None:
                    for st in e_k.list_active_setups(sym_u):
                        active_list.append(st.to_dict(cur_bar_idx=cur_bar_idx))
            prev_st = app.state.v5_status_by_symbol.get(sym_u) or {}
            app.state.v5_status_by_symbol[sym_u] = {
                "structure_state": structure_state or prev_st.get("structure_state", "RANGING"),
                "timeframe": tf_key,
                "last_entry_path": entry_path or prev_st.get("last_entry_path", "NONE"),
                "active_armed_setups": active_list,
                "consumed_count": len(app.state.v5_consumed_setup_ids),
            }

        async def _evaluate_v5_fast_5m_trigger(sym: str, bar_ts_ms: int, allow_execute: bool = True) -> None:
            if not getattr(cfg, "ENABLE_V5_FAST_5M_TRIGGER", True):
                return
            sym_u = sym.upper()
            active_pairs: list[tuple[str, DualPathEntryEngine, Any]] = []
            for parent_tf in ("15m", "30m"):
                eng = app.state.v5_entry_engines.get((sym_u, parent_tf))
                if eng is None:
                    continue
                st = eng.get_active_setup(sym_u, parent_tf)
                if st is not None and st.setup_id not in app.state.v5_consumed_setup_ids:
                    active_pairs.append((parent_tf, eng, st))
            if not active_pairs:
                return
            bars_5m = mds.bars_by_symbol_tf.get(sym_u, {}).get("5m", [])[-260:]
            if len(bars_5m) < 220:
                return
            feats_5m = extract_quant_features(bars_5m)
            if len(feats_5m) < 2:
                return
            f5, p5 = feats_5m[-1], feats_5m[-2]
            digits = 2 if sym_u.startswith("XAU") else (3 if sym_u.startswith("XAG") or "JPY" in sym_u else 5)
            min_sl_v = 2.4 if sym_u.startswith("XAU") else (0.15 if sym_u.startswith("XAG") or "JPY" in sym_u else 0.0015)

            for parent_tf, eng, st in active_pairs:
                pol_p = _load_calibrated_policy(parent_tf, "PIP_UNIFIED")
                dec = eng.evaluate_armed_on_bar(
                    st,
                    f5,
                    p5,
                    sl_atr_mult=float(pol_p.get("sl_atr_mult", 1.35)),
                    tp1_r=float(pol_p.get("tp1_r", 1.7)),
                    tp2_r=float(pol_p.get("tp2_r", 2.6)),
                    tp3_r=float(pol_p.get("tp3_r", 3.6)),
                    max_sl_atr_cap=float(pol_p.get("max_sl_atr_cap", 1.40)),
                    min_sl=min_sl_v,
                    digits=digits,
                    current_bar_idx=st.created_bar_idx + max(1, int((bar_ts_ms - st.created_ts_ms) // (900_000 if parent_tf == "15m" else 1_800_000))),
                    consume=False,
                )
                if dec.action != "TRIGGER":
                    continue
                logger.info(
                    "V5_FAST_5M_TRIGGER [%s %s<-5m] setup=%s path=%s dir=%+d entry=%.2f sl=%.2f tp1=%.2f reason=%s",
                    sym_u, parent_tf, st.setup_id, dec.entry_path, dec.direction,
                    dec.entry_price, dec.sl_price, dec.tp1_price, dec.reason,
                )
                _update_v5_status(sym_u, parent_tf, structure_state=f5.structure_state, entry_path=dec.entry_path)
                if not allow_execute:
                    continue
                # Guard 3: MetaVetoFilter (SQLite) before atomic claim
                mv_p = MetaVetoFilter.from_dict(pol_p.get("meta_veto_state"))
                if mv_p.enabled:
                    mv_x = extract_meta_features(f5, dec.direction, abs(dec.entry_price - dec.sl_price))
                    mv_veto, mv_prob = mv_p.should_veto(mv_x)
                    if mv_veto:
                        logger.info("V5_FAST_5M [%s %s] META_VETO_BLOCKED(p=%.3f)", sym_u, parent_tf, mv_prob)
                        continue
                async with _auto_trade_lock:
                    # Guard 1: Idempotency Lock (setup_id)
                    if st.setup_id in app.state.v5_consumed_setup_ids or eng.is_consumed(st.setup_id):
                        continue
                    # Guard 2: Live Spread & Slippage Guard
                    q_live = mds.live_quotes.get(sym_u)
                    if q_live is not None:
                        spread_5m = max(0.0, float(q_live[1]) - float(q_live[0]))
                        sl_dist_5m = abs(dec.entry_price - dec.sl_price)
                        if (f5.atr14 > 0 and spread_5m > 0.18 * f5.atr14) or (sl_dist_5m > 0 and spread_5m > 0.10 * sl_dist_5m):
                            logger.info("V5_FAST_5M [%s %s] SPREAD_GUARD_BLOCKED(spread=%.3f)", sym_u, parent_tf, spread_5m)
                            continue
                    # Mark consumed atomically so subsequent 15m/30m bar close cannot duplicate
                    eng.consume_setup(st.setup_id)
                    app.state.v5_consumed_setup_ids.add(st.setup_id)
                    _update_v5_status(sym_u, parent_tf, structure_state=f5.structure_state, entry_path=dec.entry_path)
                    # Route into existing unified pipeline (Guards 4 & 5: VolScale + Portfolio Heat & Anti-Hedge)
                    await _evaluate_unified_strategy(
                        sym_u, parent_tf, bar_ts_ms, allow_execute=True, v5_forced_decision=dec
                    )

        async def _evaluate_unified_strategy(
            sym: str,
            tf: str,
            bar_ts_ms: int,
            allow_execute: bool = True,
            v5_forced_decision: Any = None,
        ) -> None:
            sym_u = sym.upper()
            tf_key = normalize_engine_tf(tf)
            if allow_execute and last_proposal_bar_ts.get((sym_u, tf_key)) == bar_ts_ms:
                return
            if allow_execute:
                last_proposal_bar_ts[(sym_u, tf_key)] = bar_ts_ms
            sym_map_all = mds.bars_by_symbol_tf.get(sym_u, {})
            bars = sym_map_all.get(tf_key, [])[-400:]
            if len(bars) < 220 and tf_key != "15m":
                bars = sym_map_all.get("15m", [])[-400:]
            if len(bars) < 220:
                return
            oil_sym_u = next((s for s in OIL_SYMBOL_CANDIDATES if s in mds.bars_by_symbol_tf), None)
            oil_bars_u = (mds.bars_by_symbol_tf[oil_sym_u].get("1H", []) if oil_sym_u else None) or None
            feats = extract_quant_features(
                bars,
                h1_bars=sym_map_all.get("1H"),
                h4_bars=sym_map_all.get("4H"),
                d1_bars=sym_map_all.get("1D"),
                oil_bars=oil_bars_u,
            )
            if len(feats) < 2:
                return
            macro = getattr(app.state, "macro_snapshot", None) or {}
            raw_macro = float(macro.get("macro_score", 0.0))
            feats[-1].macro_bias = -raw_macro if sym_u.startswith("USD") else raw_macro

            now_s = int(time.time())
            sym_news_blocked = bool(macro.get("news_blocked", False))
            sym_news_reason = macro.get("reason")
            ev_objs: list[EconomicEvent] = []
            with app.state.db.read() as c:
                ev_rows = c.execute(
                    "SELECT * FROM economic_events WHERE available_at_utc <= ? AND release_at_utc BETWEEN ? AND ?",
                    (now_s, now_s - 10_800, now_s + 3_600),
                ).fetchall()
            if ev_rows:
                ev_objs = [
                    EconomicEvent(
                        event_uid=r["event_uid"],
                        source=r["source"],
                        name=r["name"],
                        country=r["country"],
                        currency=r["currency"],
                        impact=r["impact"],
                        tier=int(r["tier"]),
                        release_at_utc=int(r["release_at_utc"]),
                        available_at_utc=int(r["available_at_utc"]),
                        surprise_z=r["surprise_z"],
                    )
                    for r in ev_rows
                ]
                ng_sym = evaluate_news_guard(sym_u, now_s, ev_objs)
                sym_news_blocked = ng_sym.entry_blocked
                sym_news_reason = ng_sym.reason

            strat_inst = _build_unified_strategy(tf_key)
            ev = strat_inst.evaluate(
                feats[-1],
                feats[-2],
                news_blocked=sym_news_blocked,
                news_reason=sym_news_reason,
                timeframe=tf,
                symbol=sym_u,
            )
            bar_s = int(bar_ts_ms // 1000) if bar_ts_ms > 0 else now_s
            prop_id = f"UNI-{sym_u}-{tf_key}-{bar_s}"
            pred_svc: PredictiveInferenceService | None = getattr(app.state, "predictive_service", None)
            sym_map_pred = mds.bars_by_symbol_tf.get(sym_u, {})
            htf_pred = {k: sym_map_pred[k] for k in ("1H", "4H", "1D") if sym_map_pred.get(k)}
            heatmap_payload = (
                pred_svc.predict_heatmap(
                    bars=bars,
                    symbol=sym_u,
                    timeframe=tf,
                    events=ev_objs,
                    macro_snapshot=macro,
                    news_blocked_override=sym_news_blocked,
                    htf_bars=htf_pred,
                )
                if pred_svc is not None
                else None
            )
            gate_res = apply_predictive_gate(
                ev,
                heatmap_payload,
                enable_autotrade=bool(getattr(cfg, "ENABLE_HEATMAP_AUTOTRADE", False)),
                enable_dynamic_tp1=bool(getattr(cfg, "ENABLE_HEATMAP_DYNAMIC_TP1", False)),
                proposal_id=prop_id,
            )
            ev = gate_res.evaluation
            pol_uni = _load_calibrated_policy(tf_key, "PIP_UNIFIED")
            v5_on = bool(pol_uni.get("enable_v5_entry_engine", False) or getattr(cfg, "ENABLE_V5_ENTRY_ENGINE", False))
            v5_entry_path = "V4_DIRECT"
            v5_setup_id = ""
            if v5_forced_decision is not None:
                ev.direction = int(v5_forced_decision.direction)
                ev.entry_price = float(v5_forced_decision.entry_price)
                ev.sl_price = float(v5_forced_decision.sl_price)
                ev.tp1_price = float(v5_forced_decision.tp1_price)
                ev.tp2_price = float(v5_forced_decision.tp2_price)
                ev.tp3_price = float(v5_forced_decision.tp3_price)
                ev.filter_reason = None
                v5_entry_path = str(v5_forced_decision.entry_path)
                v5_setup_id = str(v5_forced_decision.setup_id or "")
                ev.reasons = list(ev.reasons) + [f"V5={v5_entry_path} ({v5_setup_id})"]
            elif v5_on and allow_execute:
                v5_eng = _get_v5_engine(sym_u, tf_key)
                digits_u = 2 if sym_u.startswith("XAU") else (3 if sym_u.startswith("XAG") or "JPY" in sym_u else 5)
                min_sl_u = 2.4 if sym_u.startswith("XAU") else (0.15 if sym_u.startswith("XAG") or "JPY" in sym_u else 0.0015)
                active_st = v5_eng.get_active_setup(sym_u, tf_key)
                if active_st is not None and active_st.setup_id not in app.state.v5_consumed_setup_ids:
                    v5_dec = v5_eng.evaluate_armed_on_bar(
                        active_st,
                        feats[-1],
                        feats[-2],
                        sl_atr_mult=float(pol_uni.get("sl_atr_mult", 1.35)),
                        tp1_r=float(pol_uni.get("tp1_r", 1.7)),
                        tp2_r=float(pol_uni.get("tp2_r", 2.6)),
                        tp3_r=float(pol_uni.get("tp3_r", 3.6)),
                        max_sl_atr_cap=float(pol_uni.get("max_sl_atr_cap", 1.40)),
                        min_sl=min_sl_u,
                        digits=digits_u,
                        current_bar_idx=int(feats[-1].idx),
                    )
                    if v5_dec.action == "TRIGGER":
                        ev.direction = int(v5_dec.direction)
                        ev.entry_price = float(v5_dec.entry_price)
                        ev.sl_price = float(v5_dec.sl_price)
                        ev.tp1_price = float(v5_dec.tp1_price)
                        ev.tp2_price = float(v5_dec.tp2_price)
                        ev.tp3_price = float(v5_dec.tp3_price)
                        ev.filter_reason = None
                        v5_entry_path = str(v5_dec.entry_path)
                        v5_setup_id = str(v5_dec.setup_id or "")
                        app.state.v5_consumed_setup_ids.add(v5_setup_id)
                        ev.reasons = list(ev.reasons) + [f"V5={v5_entry_path} ({v5_setup_id})"]
                elif ev.direction != 0:
                    v5_g = v5_eng.check_clearance_and_arm(
                        feats[-1],
                        feats[-2],
                        ev.direction,
                        ev.confluence_score,
                        symbol=sym_u,
                        timeframe=tf_key,
                        sl_dist=abs(ev.entry_price - ev.sl_price),
                        tp1_r=float(pol_uni.get("tp1_r", 1.7)),
                        tp2_r=float(pol_uni.get("tp2_r", 2.6)),
                        tp3_r=float(pol_uni.get("tp3_r", 3.6)),
                        max_sl_atr_cap=float(pol_uni.get("max_sl_atr_cap", 1.40)),
                        digits=digits_u,
                    )
                    if v5_g.action == "ARMED":
                        ev.direction = 0
                        ev.filter_reason = v5_g.reason
                        ev.reasons = list(ev.reasons) + [f"V5_ARMED={v5_g.setup_id}"]
                    elif v5_g.action == "TRIGGER":
                        ev.tp1_price = v5_g.tp1_price
                        ev.tp2_price = v5_g.tp2_price
                        ev.tp3_price = v5_g.tp3_price
                        v5_entry_path = "V4_DIRECT"

            _update_v5_status(
                sym_u,
                tf_key,
                structure_state=getattr(feats[-1], "structure_state", "RANGING"),
                entry_path=v5_entry_path if ev.direction != 0 else "",
                cur_bar_idx=int(feats[-1].idx),
            )
            if allow_execute and getattr(cfg, "PREDICTIVE_SHADOW_LOG", True):
                s_rec = gate_res.shadow_record
                if s_rec["unified_direction"] != 0 or (s_rec["path_a_dir"] != 0 and s_rec["path_a_prob"] >= 0.60):
                    with contextlib.suppress(Exception):
                        quant_repo.insert_predictive_shadow_log(app.state.db, s_rec)

            ev_dict = ev.to_dict()
            ev_dict["structure_state"] = getattr(feats[-1], "structure_state", "RANGING")
            ev_dict["entry_path"] = v5_entry_path if ev.direction != 0 else "NONE"
            should_publish_eval = allow_execute or tf_key == "15m" or sym_u not in app.state.unified_eval_by_symbol
            if should_publish_eval:
                app.state.unified_eval_by_symbol[sym_u] = ev_dict
                if sym_u == "XAUUSD":
                    app.state.unified_eval = ev_dict
                if ws_hub.clients and sym_u == "XAUUSD":
                    await ws_hub.broadcast_unified_status(ev_dict)

            logger.info(
                "PIP_UNIFIED [%s %s] dir=%+d path=%s struct=%s score=%.1f modules=%d/%d regime=%s session=%s mtf=(1H:%+d,4H:%+d,D1:%+d,F1:%+d,F4:%+d) gate=%s",
                sym_u,
                tf,
                ev.direction,
                v5_entry_path if ev.direction != 0 else "NONE",
                getattr(feats[-1], "structure_state", "RANGING"),
                ev.confluence_score,
                ev.agreeing_modules,
                ev.min_confirmations,
                ev.regime,
                ev.session,
                ev.htf_1h_trend,
                ev.htf_4h_trend,
                ev.htf_d1_trend,
                ev.htf_1h_fractal,
                ev.htf_4h_fractal,
                ev.filter_reason or "PASS",
            )
            if ev.direction == 0:
                return
            if not allow_execute:
                logger.info(
                    "PIP_UNIFIED [%s %s] SIGNAL_SHADOW_ONLY (allow_execute=False) dir=%+d score=%.1f modules=%d/%d",
                    sym_u,
                    tf_key,
                    ev.direction,
                    ev.confluence_score,
                    ev.agreeing_modules,
                    ev.min_confirmations,
                )
                return
            mv_uni = MetaVetoFilter.from_dict(pol_uni.get("meta_veto_state"))
            if mv_uni.enabled:
                mv_x = extract_meta_features(feats[-1], ev.direction, abs(ev.entry_price - ev.sl_price))
                mv_veto, mv_p = mv_uni.should_veto(mv_x)
                if mv_veto:
                    app.state.last_auto_trade_skip_reason = f"META_VETO_BLOCKED:{mv_p:.2f}"
                    logger.info("PIP_UNIFIED [%s %s] META_VETO_BLOCKED(p=%.3f)", sym_u, tf_key, mv_p)
                    return
            corr_id = make_correlation_id(ev.symbol, ev.timeframe, int(bar_ts_ms or now_s * 1000), ev.strategy_id)
            rec = {
                "proposal_id": prop_id,
                "correlation_id": corr_id,
                "symbol": ev.symbol,
                "timeframe": ev.timeframe,
                "strategy_id": ev.strategy_id,
                "direction": ev.direction,
                "entry_price": ev.entry_price,
                "sl_price": ev.sl_price,
                "tp1_price": ev.tp1_price,
                "tp2_price": ev.tp2_price,
                "tp3_price": ev.tp3_price,
                "rr_ratio": ev.rr_ratio,
                "confidence": ev.confluence_score,
                "macro_bias": ev.macro_bias,
                "news_guard_ok": ev.news_guard_ok,
                "reasons": ev.reasons,
                "status": "PENDING",
                "created_at_utc": now_s,
                "expires_at_utc": now_s + 1800,
            }
            quant_repo.insert_trade_proposal(app.state.db, rec)

            skip_reason: str | None = None
            async with _auto_trade_lock:
                for uid_t, cur_adapter, cur_fsm, cur_pb, t_ctrl, t_hm, is_legacy in _iter_exec_targets():
                    t_skip: str | None = None
                    auto_on = bool(t_ctrl.get("auto_trade", False))
                    is_paused = bool(t_ctrl.get("paused", False))
                    is_shadow = bool(t_ctrl.get("shadow", True))
                    mode_map = repo.get_state(app.state.db, "strategy_modes", {})
                    uni_mode = mode_map.get("PIP_UNIFIED", "SHADOW") if isinstance(mode_map, dict) else "SHADOW"
                    open_pos_list = cur_adapter.get_open_positions() if cur_adapter is not None else []
                    prev_exec_ts = last_auto_exec_ts_by_sym.get((uid_t, sym_u), 0)
                    already_exec_bar = (prev_exec_ts == bar_ts_ms and bar_ts_ms > 0) or (
                        bar_ts_ms > 0
                        and prev_exec_ts > 0
                        and (bar_ts_ms - prev_exec_ts) < 300_000
                        and any(op.symbol.upper() == sym_u and op.direction == ev.direction for op in open_pos_list)
                    )

                    distinct_groups = {
                        (op.client_order_id.rsplit("-", 1)[0] if "-" in op.client_order_id else f"pos-{op.broker_position_id}")
                        for op in open_pos_list
                    }
                    max_pos = int(getattr(cfg, "AUTO_TRADE_MAX_POSITIONS", 3))
                    allowed_auto_syms = {s.upper() for s in getattr(cfg, "AUTO_TRADE_SYMBOLS", ("XAUUSD",))}

                    now_dt = datetime.now(timezone.utc)
                    wg = check_weekend_guard(now_dt, "PIP_UNIFIED", is_new_entry=True)
                    orb_u = check_opening_range_blackout(now_dt)
                    roll_u = check_rollover_blackout(now_dt)
                    htf_warm_ok = not (tf_key in ("15m", "30m", "1H") and (not feats[-1].htf_4h_warm or not feats[-1].htf_d1_warm))
                    q_live = mds.live_quotes.get(sym_u)
                    quote_stale = False
                    wide_spread = False
                    spread_reason: str | None = None
                    live_spread_u = 0.0
                    quote_ts_u: float | None = None
                    if q_live is not None:
                        quote_ts_u = float(q_live[2])
                        q_age_s = (time.time() * 1000.0 - quote_ts_u) / 1000.0
                        live_spread_u = max(0.0, float(q_live[1]) - float(q_live[0]))
                        if q_age_s > 10.0:
                            quote_stale = True
                        else:
                            sg = check_spread_guard(sym_u, live_spread_u, 0.0, abs(ev.entry_price - ev.sl_price))
                            if not sg.allowed:
                                wide_spread = True
                                spread_reason = sg.reason
                            elif feats[-1].atr14 > 0 and live_spread_u > 0.35 * feats[-1].atr14:
                                wide_spread = True
                                spread_reason = "WIDE_SPREAD"
                            elif v5_on and abs(ev.entry_price - ev.sl_price) > 0 and live_spread_u > 0.10 * abs(ev.entry_price - ev.sl_price):
                                wide_spread = True
                                spread_reason = "V5_SPREAD_SL_GUARD"

                    cur_eq_pre = float(cur_adapter.get_equity() or 0.0) if cur_adapter is not None else 0.0
                    if cur_eq_pre > 0 and t_hm.principal_baseline_usd <= 0:
                        t_hm.ensure_baseline(cur_eq_pre)
                        with contextlib.suppress(Exception):
                            if is_legacy:
                                repo.set_state(app.state.db, "house_money_state", t_hm.export_state())
                            else:
                                brokers_repo.set_user_state(app.state.db, uid_t, "house_money_state", t_hm.export_state())
                    fx_u = compute_fx_quote_to_acct(sym_u, ev.entry_price, mds.live_quotes)
                    mult_usd_pre = get_symbol_meta(sym_u).contract_size * fx_u
                    base_lot_hm = float(getattr(cfg, "AUTO_TRADE_LOT_SIZE", 0.01))
                    if getattr(cfg, "HOUSE_MONEY_ENABLED", True) and cur_eq_pre > 0:
                        hm_dec = t_hm.evaluate_lot(cur_eq_pre, abs(ev.entry_price - ev.sl_price), mult_usd_pre)
                        base_lot_hm = hm_dec.lots
                    sm_gate_early = getattr(app.state, "session_manager", None)
                    t_sess_early = sm_gate_early.get_session(uid_t) if (sm_gate_early is not None and not is_legacy) else None
                    t_rw_u = (getattr(t_sess_early, "reward_engine", None) if (t_sess_early is not None and not is_legacy) else None) or reward_engine
                    rw_adj_u = t_rw_u.get_adjustments()
                    rw_hour_blocked_u = feats[-1].utc_hour in rw_adj_u.quarantined_hours
                    day_utc_uni = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                    pb_st_uni = cur_pb.evaluate(day_utc_uni, cur_eq_pre) if (cur_pb is not None and cur_eq_pre > 0) else None
                    if pb_st_uni is not None:
                        with contextlib.suppress(Exception):
                            if is_legacy:
                                repo.set_state(app.state.db, "prop_guard_target_state", cur_pb.export_state())
                            else:
                                brokers_repo.set_user_state(app.state.db, uid_t, "prop_guard_state", cur_pb.export_state())
                    target_pacing_mult_u = 1.0
                    target_be_offset_u = 0.0
                    if pb_st_uni is not None:
                        target_pacing_mult_u *= float(getattr(pb_st_uni, "risk_scale_multiplier", 1.0) or 1.0)
                        if (
                            pb_st_uni.daily_profit_target_usd > 0.0
                            and not pb_st_uni.daily_target_reached
                            and pb_st_uni.daily_profit_usd >= 0.80 * pb_st_uni.daily_profit_target_usd
                        ):
                            target_pacing_mult_u *= 0.75
                            target_be_offset_u = -0.10

                    rc_uni = repo.get_state(app.state.db, "risk_controls", None)
                    rc_u_dict = rc_uni if isinstance(rc_uni, dict) else {}
                    max_consec_losses = int(rc_u_dict.get("max_consecutive_losses_session", getattr(cfg, "MAX_CONSECUTIVE_LOSSES_SESSION", 3)))
                    loss_throttle_at = int(getattr(cfg, "LOSS_STREAK_THROTTLE_AT", 2))
                    risk_mult_u = float(gate_res.lot_multiplier) * rw_adj_u.risk_multiplier * target_pacing_mult_u
                    if t_hm.consecutive_losses >= loss_throttle_at:
                        risk_mult_u *= 0.5
                    vol_scale_uni = min(1.0, atr_volatility_scale(feats[-1].atr14, getattr(feats[-1], "atr_avg_60", feats[-1].atr14)))
                    risk_mult_u *= vol_scale_uni
                    mm_ok_uni, mm_mult_uni, mm_reason_uni = online_learner.check_entry_veto(
                        "PIP_UNIFIED", ev.session, ev.regime, getattr(ev, "range_zone", "UNKNOWN"), "HIGH" if wide_spread else "NORMAL"
                    )
                    if mm_ok_uni and mm_mult_uni < 1.0:
                        risk_mult_u *= mm_mult_uni
                    spec_m = getattr(cur_adapter, "symbol_specs", {}).get(sym_u) if cur_adapter is not None else None
                    lot_sz_m = spec_m.lot_size if spec_m else 10_000
                    step_v_m = spec_m.step_volume if spec_m else 100
                    min_v_m = spec_m.min_volume if spec_m else 100
                    min_lot_u = max(0.01, round(min_v_m / max(1, lot_sz_m), 4))
                    acp_u = compute_adaptive_capital_profile(
                        equity=cur_eq_pre,
                        symbol=sym_u,
                        sl_dist=abs(ev.entry_price - ev.sl_price),
                        base_risk_pct=float(getattr(cfg, "AUTO_TRADE_MAX_RISK_PCT", 1.0)),
                        risk_multiplier=risk_mult_u,
                        house_money_lot=base_lot_hm,
                        min_lot=min_lot_u,
                        max_lot=float(getattr(cfg, "HOUSE_MONEY_MAX_LOT", 0.05)),
                        fx_quote_to_acct=fx_u,
                    )
                    eff_conf_req_u = max(
                        55.0,
                        min(
                            90.0,
                            (acp_u.min_confluence_override if acp_u.tier == "MICRO" else float(getattr(strat_inst, "min_confluence_score", 65.0)))
                            + rw_adj_u.confluence_offset,
                        ),
                    )
                    eff_min_be_u = round(max(0.75, acp_u.min_be_r + rw_adj_u.be_r_offset + target_be_offset_u), 2)
                    eff_max_cost_r_u = max(0.08, acp_u.max_cost_r + rw_adj_u.max_cost_r_offset)
                    lot_cfg_pre = acp_u.lot_size
                    if cfg.PIP_ENV == "LIVE" and t_hm.total_trades < cfg.MICRO_LIVE_TRADES_GATE:
                        lot_cfg_pre = min(lot_cfg_pre, cfg.MICRO_LIVE_MAX_LOTS)
                    loss_streak_blocked = max_consec_losses > 0 and t_hm.consecutive_losses >= max_consec_losses
                    est_risk_usd = abs(ev.entry_price - ev.sl_price) * (lot_cfg_pre * mult_usd_pre)
                    actual_risk_pct_uni = ((est_risk_usd / cur_eq_pre) * 100.0) if cur_eq_pre > 0 else 0.5
                    tswap_u = check_triple_swap_guard(
                        now_dt,
                        ev.direction,
                        float(getattr(spec_m, "swap_long", 0.0) or 0.0) if spec_m else 0.0,
                        float(getattr(spec_m, "swap_short", 0.0) or 0.0) if spec_m else 0.0,
                        int(getattr(spec_m, "swap_rollover_3days", 2) or 2) if spec_m else 2,
                        est_risk_usd,
                        is_open_swing=False,
                    )
                    rk_u = RiskEngine(
                        max_auto_risk_pct=acp_u.max_single_trade_risk_pct,
                        max_cost_r=eff_max_cost_r_u,
                        max_quote_age_sec=10.0,
                    ).evaluate(
                        symbol=sym_u,
                        direction=ev.direction,
                        entry_price=ev.entry_price,
                        sl_price=ev.sl_price,
                        equity=max(1.0, cur_eq_pre),
                        requested_risk_pct=max(0.01, actual_risk_pct_uni),
                        spread_usd=live_spread_u,
                        quote_ts_ms=quote_ts_u,
                        enforce_quote_age=(quote_ts_u is not None),
                        fx_quote_to_acct=fx_u,
                    ) if cur_eq_pre > 0 else None

                    # Live free-margin & same-direction concentration cap
                    margin_low = False
                    margin_msg = ""
                    vol_c_m = max(min_v_m, int(round(lot_cfg_pre * lot_sz_m / step_v_m)) * step_v_m)
                    if cur_adapter is not None and hasattr(cur_adapter, "get_margin_status") and hasattr(cur_adapter, "estimate_order_margin"):
                        m_st = cur_adapter.get_margin_status()
                        est_m = cur_adapter.estimate_order_margin(sym_u, vol_c_m, ev.entry_price)
                        if m_st["equity"] > 0 and m_st["free_margin"] < est_m * 1.25:
                            margin_low = True
                            margin_msg = f"INSUFFICIENT_FREE_MARGIN:${m_st['free_margin']:.2f}<${est_m*1.25:.2f}"
                    same_dir_cnt = sum(1 for op in open_pos_list if op.symbol.upper() == sym_u and op.direction == ev.direction)
                    max_same_dir = min(acp_u.max_concurrent_positions, 2 if (cur_eq_pre > 0 and cur_eq_pre < 250.0) else 4)
                    eff_max_pos = min(max_pos, acp_u.max_concurrent_positions)

                    pend_list_uni = cur_adapter.get_pending_orders() if (cur_adapter is not None and hasattr(cur_adapter, "get_pending_orders")) else []
                    pending_exps_uni = [
                        OpenExposure(
                            str(po.get("symbol") or sym_u).upper(),
                            "PENDING",
                            int(po.get("direction") or 1),
                            0.0,
                            order_id=int(po["order_id"]) if po.get("order_id") is not None else None,
                        )
                        for po in pend_list_uni
                    ]
                    exposures = _build_symbol_exposures(open_pos_list, cur_eq_pre, cur_adapter)
                    prm = PortfolioRiskManager(
                        max_portfolio_heat_pct=cfg.HARD_MAX_PORTFOLIO_HEAT_PCT,
                        max_symbol_heat_pct=cfg.HARD_MAX_SYMBOL_HEAT_PCT,
                        max_usd_exposure_pct=cfg.HARD_MAX_USD_EXPOSURE_PCT,
                    )
                    prm_ok = prm.evaluate(
                        Signal("PIP_UNIFIED", sym_u, ev.direction, "UNIFIED", ev.entry_price, ev.sl_price, ev.tp1_price, ev.tp2_price, bar_ts_ms),
                        max(0.01, actual_risk_pct_uni),
                        exposures,
                        pending_orders=pending_exps_uni,
                        require_risk_free_for_pyramid=True,
                        allow_cancel_opposite_pending=True,
                    )
                    emp_skip = _is_empirically_shadowed("NORMAL_15M", ev.session, ev.regime)
                    shared_cd = bar_ts_ms > 0 and last_any_exec_ts_by_sym.get((uid_t, sym_u), 0) > 0 and (bar_ts_ms - last_any_exec_ts_by_sym[(uid_t, sym_u)]) < 300_000

                    live_gate_skip: str | None = None
                    sm_gate = getattr(app.state, "session_manager", None)
                    t_sess = sm_gate.get_session(uid_t) if (sm_gate is not None and not is_legacy) else None
                    eff_env = t_sess.env if (t_sess is not None and getattr(t_sess, "env", None)) else cfg.PIP_ENV
                    if eff_env == "LIVE" and not is_shadow:
                        from scripts.live_readiness_check import evaluate_readiness

                        rep_g = evaluate_readiness(
                            cfg=cfg,
                            db=app.state.db,
                            adapter=cur_adapter,
                            macro_snapshot=getattr(app.state, "macro_snapshot", None) or {},
                            env_override="LIVE",
                        )
                        if not rep_g.get("ready_for_micro_live"):
                            live_gate_skip = f"GRADUATION_GATE_LOCKED:{','.join(rep_g.get('failed_gate_ids') or [])}"

                    if sym_u not in allowed_auto_syms:
                        t_skip = f"SYMBOL_EXCLUDED:{sym_u}"
                    elif live_gate_skip is not None:
                        t_skip = live_gate_skip
                    elif not auto_on:
                        t_skip = "AUTO_TRADE_OFF"
                    elif is_paused:
                        t_skip = "PAUSED"
                    elif is_shadow:
                        t_skip = "SHADOW_MODE"
                    elif not htf_warm_ok:
                        t_skip = "HTF_NOT_WARMED_UP"
                    elif emp_skip is not None:
                        t_skip = emp_skip
                    elif already_exec_bar or shared_cd:
                        t_skip = "DUPLICATE_BAR"
                    elif not orb_u.allowed:
                        t_skip = orb_u.reason
                    elif not roll_u.allowed:
                        t_skip = roll_u.reason
                    elif not tswap_u.allowed:
                        t_skip = tswap_u.reason
                    elif not wg.allowed:
                        t_skip = wg.reason
                    elif not ev.news_guard_ok:
                        t_skip = "NEWS_BLOCKED"
                    elif uni_mode != "LIVE":
                        t_skip = f"STRATEGY_{uni_mode}"
                    elif cur_adapter is None:
                        t_skip = "NO_BROKER_ADAPTER"
                    elif not cur_fsm.trading_enabled:
                        t_skip = "NOT_RECONCILED"
                    elif is_legacy and coordinator is not None and not coordinator.can_submit_new_entry()[0]:
                        t_skip = coordinator.can_submit_new_entry()[1]
                    elif cur_pb.locked:
                        t_skip = f"PROP_GUARD_LOCKED:{cur_pb.lock_reason or ''}"
                    elif loss_streak_blocked:
                        t_skip = f"LOSS_STREAK_PAUSED:{t_hm.consecutive_losses}/{max_consec_losses}"
                    elif rw_hour_blocked_u:
                        t_skip = f"REWARD_QUARANTINED_HOUR:{feats[-1].utc_hour:02d}"
                    elif not mm_ok_uni:
                        t_skip = mm_reason_uni or "MISTAKE_MEMORY_BLOCK"
                    elif not acp_u.allowed:
                        t_skip = acp_u.reject_reason or f"ADAPTIVE_CAPITAL_REJECT:{acp_u.tier}"
                    elif ev.confluence_score < eff_conf_req_u:
                        t_skip = f"REWARD_CONFLUENCE_LOW:{ev.confluence_score:.1f}<{eff_conf_req_u:.0f}"
                    elif rk_u is not None and not rk_u.approved:
                        t_skip = f"RISK_ENGINE:{rk_u.reason}"
                    elif margin_low:
                        t_skip = margin_msg
                    elif same_dir_cnt >= max_same_dir:
                        t_skip = f"SAME_DIR_CAP:{same_dir_cnt}/{max_same_dir}"
                    elif quote_stale:
                        t_skip = "STALE_QUOTE"
                    elif wide_spread:
                        t_skip = spread_reason or "WIDE_SPREAD"
                    elif len(distinct_groups) >= eff_max_pos:
                        t_skip = f"MAX_CONCURRENT_POSITIONS:{len(distinct_groups)}/{eff_max_pos}"
                    elif not prm_ok.approved:
                        t_skip = f"RISK_REJECTED:{prm_ok.reason}"
                        if is_legacy and notifier is not None and prm_ok.reason in ("NO_HEDGE_OPPOSITE_OPEN", "NO_HEDGE_OPPOSITE_PENDING", "PYRAMID_WAIT_RISK_FREE"):
                            if hasattr(notifier, "notify_hedge_blocked"):
                                _spawn_bg(notifier.notify_hedge_blocked("PIP_UNIFIED", sym_u, ev.direction, prm_ok.reason))

                    if is_legacy:
                        skip_reason = t_skip

                    if t_skip is None:
                        try:
                            if prm_ok.cancel_pending_ids and cur_adapter is not None:
                                await _cancel_opposite_pending(cur_adapter, sym_u, ev.direction, pend_list_uni)
                            if bar_ts_ms > 0:
                                last_auto_exec_ts_by_sym[(uid_t, sym_u)] = bar_ts_ms
                                last_any_exec_ts_by_sym[(uid_t, sym_u)] = bar_ts_ms
                            gid = f"AT{now_s}"
                            spec = getattr(cur_adapter, "symbol_specs", {}).get(sym_u)
                            lot_sz = spec.lot_size if spec else 10_000
                            step_v = spec.step_volume if spec else 100
                            min_v = spec.min_volume if spec else 100
                            lot_cfg = lot_cfg_pre
                            vol_c = max(min_v, int(round(lot_cfg * lot_sz / step_v)) * step_v)
                            tp_runner = ev.tp3_price if (ev.tp3_price and ev.tp3_price > 0) else ev.tp2_price
                            tp_single = ev.tp2_price if (acp_u.single_leg_tp_mode == "TP2" and ev.tp2_price > 0) else tp_runner
                            cids: list[str] = []
                            leg_vols: dict[str, int] = {}
                            rpc_failed: str | None = None

                            if hasattr(cur_adapter, "submit_market_order_rpc"):
                                if cfg.CTRADER_ACCOUNT_MODE == "HEDGING":
                                    v1, v2 = split_two_legs(vol_c, step_v, min_v)
                                    legs: list[tuple[str, int, float, str]] = []
                                    if v1 > 0 and v2 > 0:
                                        legs.append(("L1", v1, ev.tp1_price, "L1_TP1"))
                                        legs.append(("L2", v2, tp_runner, "L2_TP3"))
                                    elif vol_c >= min_v:
                                        legs.append(("S1", vol_c, tp_single, "SINGLE"))
                                else:
                                    legs = [("S1", vol_c, tp_single, "SINGLE")]
                                leg_trackers: list[OrderLifecycleTracker] = []
                                for leg_suffix, leg_vol, leg_tp, leg_tag in legs:
                                    cid = make_client_order_id(gid, leg_suffix)
                                    tracker: OrderLifecycleTracker | None = None
                                    if coordinator is not None:
                                        tracker = coordinator.register_order(
                                            client_order_id=cid,
                                            correlation_id=corr_id,
                                            requested_volume=float(leg_vol),
                                            position_group_id=gid,
                                            symbol=sym_u,
                                            side=ev.direction,
                                        )
                                        coordinator.handle_event(
                                            BrokerExecutionEvent(
                                                event_type=BrokerExecutionEventType.SUBMITTED,
                                                client_order_id=cid,
                                                position_group_id=gid,
                                                correlation_id=corr_id,
                                                symbol=sym_u,
                                                side=ev.direction,
                                                requested_volume=float(leg_vol),
                                                reason="rpc_submit",
                                            )
                                        )
                                        leg_trackers.append(tracker)
                                    rpc_res = await cur_adapter.submit_market_order_rpc(
                                        OrderRequest(cid, gid, "PIP_UNIFIED", sym_u, ev.direction, leg_vol, ev.sl_price, leg_tp, leg_tag)
                                    )
                                    if not rpc_res.get("ok"):
                                        err_code = str(rpc_res.get("error_code", "ERR"))
                                        if coordinator is not None:
                                            ev_fail = (
                                                BrokerExecutionEventType.TIMEOUT
                                                if "TIMEOUT" in err_code.upper()
                                                else BrokerExecutionEventType.REJECTED
                                            )
                                            coordinator.handle_event(
                                                BrokerExecutionEvent(
                                                    event_type=ev_fail,
                                                    client_order_id=cid,
                                                    position_group_id=gid,
                                                    correlation_id=corr_id,
                                                    symbol=sym_u,
                                                    side=ev.direction,
                                                    reason=f"RPC_{ev_fail.value}:{err_code}",
                                                )
                                            )
                                        rpc_failed = f"{err_code}: {rpc_res.get('description', 'Rejected')}"
                                        break
                                    if coordinator is not None:
                                        coordinator.handle_event(
                                            BrokerExecutionEvent(
                                                event_type=BrokerExecutionEventType.ACCEPTED,
                                                client_order_id=cid,
                                                position_group_id=gid,
                                                correlation_id=corr_id,
                                                symbol=sym_u,
                                                side=ev.direction,
                                                reason="rpc_ok",
                                            )
                                        )
                                    cids.append(cid)
                                    leg_vols[cid] = leg_vol
                            else:
                                cids = cur_adapter.submit_two_leg_entry(
                                    gid, "PIP_UNIFIED", sym_u, ev.direction, vol_c, ev.sl_price, ev.tp1_price, tp_single
                                )
                                for ck in cids:
                                    leg_vols[ck] = max(1, vol_c // max(1, len(cids)))

                            if rpc_failed is not None:
                                if cids and coordinator is not None:
                                    comp_res = await coordinator.execute_multileg_compensation(
                                        gid,
                                        cur_adapter,
                                        alert_cb=(notifier.notify_health if notifier is not None else None),
                                    )
                                    app.state.last_multileg_compensation = comp_res
                                    logger.error("MULTI-LEG PARTIAL FAILURE [%s]: %s", gid, comp_res)
                                elif cids and leg_trackers:
                                    comp = plan_multileg_compensation(gid, leg_trackers)
                                    app.state.last_multileg_compensation = comp
                                    logger.error("MULTI-LEG PARTIAL FAILURE [%s]: %s", gid, comp)
                                if is_legacy:
                                    app.state.last_auto_trade_skip_reason = f"BROKER_REJECTED:{rpc_failed}"
                                    quant_repo.update_proposal_status(app.state.db, prop_id, "FAILED")
                                logger.warning("AUTO-TRADE rejected by broker for %s (u=%s): %s", prop_id, uid_t, rpc_failed)
                                if notifier is not None and is_legacy:
                                    await notifier.notify_health(
                                        f"❌ AUTO-TRADE REJECTED [{sym_u} {'BUY' if ev.direction == 1 else 'SELL'}]: {rpc_failed}"
                                    )
                                continue

                            if is_legacy:
                                app.state.last_auto_trade_skip_reason = None
                            agreeing_mods = [m.module for m in ev.modules if m.direction == ev.direction]
                            for cid_k in cids:
                                leg_lbl = "L1" if cid_k.endswith("-L1") else ("L2" if cid_k.endswith("-L2") else "S1")
                                leg_share = float(leg_vols.get(cid_k, vol_c)) / max(1.0, float(vol_c))
                                leg_risk_usd = round(est_risk_usd * leg_share, 2)
                                position_modules[cid_k] = agreeing_mods
                                position_meta[cid_k] = {
                                    "strategy_id": "PIP_UNIFIED",
                                    "position_group_id": gid,
                                    "risk_usd": max(0.10, leg_risk_usd),
                                    "modules": agreeing_mods,
                                    "tf": tf_key,
                                    "leg_tag": leg_lbl,
                                    "entry_session": ev.session,
                                    "entry_regime": ev.regime,
                                    "entry_utc_hour": int(feats[-1].utc_hour),
                                    "entry_spread_bucket": "HIGH" if wide_spread else "NORMAL",
                                    "entry_bar_ts_ms": int(bar_ts_ms) if bar_ts_ms > 0 else int(now_s * 1000),
                                    "max_hold_bars": 96,
                                    "partial_tp1_pct": float(getattr(strat_inst, "partial_tp1_pct", 0.35)),
                                    "min_be_r": float(eff_min_be_u),
                                    "step_lock_trigger_r": float(acp_u.step_lock_trigger_r),
                                    "step_lock_sl_r": float(acp_u.step_lock_sl_r),
                                    "capital_tier": acp_u.tier,
                                    "range_zone": getattr(ev, "range_zone", "UNKNOWN"),
                                    "struct_leg_num": int(getattr(ev, "struct_leg_num", 0)),
                                    "tp1_price": ev.tp1_price,
                                    "tp2_price": ev.tp2_price,
                                    "tp3_price": tp_runner,
                                }
                            with contextlib.suppress(Exception):
                                repo.set_state(app.state.db, "position_meta", position_meta)
                            if is_legacy:
                                quant_repo.update_proposal_status(app.state.db, prop_id, "EXECUTED")
                                await _broadcast_positions()
                                if notifier is not None:
                                    await notifier.notify_health(
                                        f"🤖 AUTO-EXECUTED [PIP_UNIFIED {tf} · {acp_u.tier}] {lot_cfg:.2f} {sym_u} {'BUY' if ev.direction == 1 else 'SELL'} "
                                        f"@ {ev.entry_price} | SL {ev.sl_price} | TP1 {ev.tp1_price} | TP2 {ev.tp2_price} | TP3 {tp_runner} "
                                        f"(Score {ev.confluence_score:.0f}%, Risk ${est_risk_usd:.2f})"
                                    )
                            else:
                                await _broadcast_positions_for_user(uid_t, cur_adapter)
                        except Exception as exc:
                            t_skip = f"EXEC_ERROR:{exc}"
                            if is_legacy:
                                skip_reason = t_skip
                                quant_repo.update_proposal_status(app.state.db, prop_id, "FAILED")
                            logger.exception("AUTO-TRADE execution failed for %s (u=%s): %s", prop_id, uid_t, exc)

                if skip_reason is None and any(t[6] for t in _iter_exec_targets()):
                    return
                app.state.last_auto_trade_skip_reason = skip_reason
                if skip_reason is not None:
                    logger.info("AUTO-TRADE skipped for %s: %s", prop_id, skip_reason)

            if ws_hub.clients:
                await ws_hub.broadcast({"type": "proposal_new", "payload": rec})
            if bot is not None and admin_id:
                with contextlib.suppress(Exception):
                    from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup

                    side_lbl = "BUY" if ev.direction == 1 else "SELL"
                    skip_line = f"\n⚠️ Auto-Trade Skipped: {skip_reason}" if (skip_reason and skip_reason != "AUTO_TRADE_OFF") else ""
                    tp_disp = ev.tp3_price if (ev.tp3_price and ev.tp3_price > 0) else ev.tp2_price
                    created_hm = datetime.fromtimestamp(int(rec["created_at_utc"]), tz=timezone.utc).strftime("%H:%M UTC")
                    expires_hm = datetime.fromtimestamp(int(rec["expires_at_utc"]), tz=timezone.utc).strftime("%H:%M UTC")
                    caption = (
                        f"📊 {sym_u} {tf} Proposal (PIP_UNIFIED)\n"
                        f"{side_lbl} @ {ev.entry_price}\n"
                        f"SL: {ev.sl_price} | TP1: {ev.tp1_price} | TP2: {ev.tp2_price} | TP3: {tp_disp}\n"
                        f"R:R 1:{ev.rr_ratio:.2f} | Confluence: {ev.confluence_score:.0f}%\n"
                        f"🕒 Created: {created_hm} | Expires: {expires_hm}\n"
                        + "\n".join(f"• {r}" for r in ev.reasons[:4])
                        + skip_line
                    )
                    kb = InlineKeyboardMarkup(
                        inline_keyboard=[
                            [
                                InlineKeyboardButton(text="✅ Execute 0.01", callback_data=f"prop_exec:{prop_id}"),
                                InlineKeyboardButton(text="❌ Dismiss", callback_data=f"prop_dismiss:{prop_id}"),
                            ]
                        ]
                    )
                    snap_bars, snap_zones = mds.get_snapshot_bars_and_zones(80, symbol=sym_u)
                    png = await asyncio.to_thread(
                        render_chart_snapshot_png,
                        snap_bars,
                        sym_u,
                        tf,
                        zones=snap_zones,
                        sl_price=ev.sl_price,
                        tp_price=tp_disp,
                    )
                    await bot.send_photo(
                        admin_id,
                        BufferedInputFile(png, filename="proposal.png"),
                        caption=caption,
                        reply_markup=kb,
                    )

        async def _evaluate_scalp_strategy(sym: str, tf: str, bar_ts_ms: int, allow_execute: bool = True) -> None:
            sym_u = sym.upper()
            tf_key = normalize_engine_tf(tf)
            if tf_key not in ("1m", "5m"):
                return
            sym_map_sc = mds.bars_by_symbol_tf.get(sym_u, {})
            bars = sym_map_sc.get(tf_key, [])[-400:]
            if len(bars) < 220:
                return
            feats = extract_quant_features(
                bars,
                h1_bars=sym_map_sc.get("1H"),
                h4_bars=sym_map_sc.get("4H"),
                d1_bars=sym_map_sc.get("1D"),
            )
            if len(feats) < 2:
                return
            macro = getattr(app.state, "macro_snapshot", None) or {}
            raw_macro = float(macro.get("macro_score", 0.0))
            feats[-1].macro_bias = -raw_macro if sym_u.startswith("USD") else raw_macro

            now_s = int(time.time())
            sym_news_blocked = bool(macro.get("news_blocked", False))
            sym_news_reason = macro.get("reason")
            with app.state.db.read() as c:
                ev_rows = c.execute(
                    "SELECT * FROM economic_events WHERE available_at_utc <= ? AND release_at_utc BETWEEN ? AND ?",
                    (now_s, now_s - 10_800, now_s + 3_600),
                ).fetchall()
            if ev_rows:
                ev_objs = [
                    EconomicEvent(
                        event_uid=r["event_uid"],
                        source=r["source"],
                        name=r["name"],
                        country=r["country"],
                        currency=r["currency"],
                        impact=r["impact"],
                        tier=int(r["tier"]),
                        release_at_utc=int(r["release_at_utc"]),
                        available_at_utc=int(r["available_at_utc"]),
                        surprise_z=r["surprise_z"],
                    )
                    for r in ev_rows
                ]
                ng_sym = evaluate_news_guard(sym_u, now_s, ev_objs)
                sym_news_blocked = ng_sym.entry_blocked
                sym_news_reason = ng_sym.reason

            live_q = app.state.market_data.live_quotes.get(sym_u)
            live_spread_pts = float(live_q[1] - live_q[0]) if (live_q is not None and len(live_q) >= 2 and live_q[1] > live_q[0] > 0) else None
            sc = _build_scalp_strategy(tf_key).evaluate(
                feats[-1],
                feats[-2],
                news_blocked=sym_news_blocked,
                news_reason=sym_news_reason,
                timeframe=tf_key,
                symbol=sym_u,
                spread_pts=live_spread_pts,
            )
            app.state.scalp_eval = sc.to_dict()
            logger.info(
                "PIP_SCALP [%s %s] dir=%+d setup=%s conf=%.1f mtf=(15m:%+d,1H:%+d,4H:%+d,D1:%+d,C=%.0f) gate=%s",
                sym_u, tf_key, sc.direction, sc.setup_name, sc.confidence, sc.htf_15m_trend, sc.htf_1h_trend, sc.htf_4h_trend, sc.htf_d1_trend, sc.mtf_consensus_score, sc.filter_reason or "PASS",
            )
            if not allow_execute or sc.direction == 0:
                return
            pol_sc = _load_calibrated_policy(tf_key, "PIP_SCALP")
            mv_sc = MetaVetoFilter.from_dict(pol_sc.get("meta_veto_state"))
            if mv_sc.enabled:
                mv_x_sc = extract_meta_features(feats[-1], sc.direction, abs(sc.entry_price - sc.sl_price))
                mv_veto_sc, mv_p_sc = mv_sc.should_veto(mv_x_sc)
                if mv_veto_sc:
                    logger.info("PIP_SCALP [%s %s] META_VETO_BLOCKED(p=%.3f)", sym_u, tf_key, mv_p_sc)
                    return

            async with _auto_trade_lock:
                for uid_t, cur_adapter, cur_fsm, cur_pb, t_ctrl, t_hm, is_legacy in _iter_exec_targets():
                    t_skip: str | None = None
                    scalp_on = bool(t_ctrl.get("scalp_trade", cfg.SCALP_TRADE_ENABLED))
                    is_paused = bool(t_ctrl.get("paused", False))
                    is_shadow = bool(t_ctrl.get("shadow", False))
                    open_pos_list = cur_adapter.get_open_positions() if cur_adapter is not None else []
                    # Count ALL distinct groups across UNIFIED + SCALP + manual so engines share risk budget
                    all_groups = {
                        (op.client_order_id.rsplit("-", 1)[0] if "-" in op.client_order_id else f"pos-{op.broker_position_id}")
                        for op in open_pos_list
                    }
                    scalp_groups = {
                        (op.client_order_id.rsplit("-", 1)[0] if "-" in op.client_order_id else f"pos-{op.broker_position_id}")
                        for op in open_pos_list
                        if op.client_order_id.startswith("SC")
                    }
                    prev_sc_ts = max(last_scalp_exec_ts_by_sym.get((uid_t, sym_u), 0), last_any_exec_ts_by_sym.get((uid_t, sym_u), 0))
                    dup_bar = bar_ts_ms > 0 and prev_sc_ts > 0 and (bar_ts_ms - prev_sc_ts) < 600_000
                    max_scalp = int(getattr(cfg, "SCALP_MAX_CONCURRENT_POSITIONS", 2))
                    max_total_pos = int(getattr(cfg, "AUTO_TRADE_MAX_POSITIONS", 3))
                    now_dt = datetime.now(timezone.utc)
                    wg = check_weekend_guard(now_dt, "PIP_SCALP", is_new_entry=True)
                    orb = check_opening_range_blackout(now_dt)
                    roll_sc = check_rollover_blackout(now_dt)

                    q_live = mds.live_quotes.get(sym_u)
                    wide_spread = False
                    quote_stale = False
                    live_spread_sc = 0.0
                    quote_ts_sc: float | None = None
                    if q_live is not None:
                        quote_ts_sc = float(q_live[2])
                        q_age_s = (time.time() * 1000.0 - quote_ts_sc) / 1000.0
                        live_spread_sc = max(0.0, float(q_live[1]) - float(q_live[0]))
                        if q_age_s > 10.0:
                            quote_stale = True
                        elif feats[-1].atr14 > 0 and live_spread_sc > 0.35 * feats[-1].atr14:
                            wide_spread = True

                    cur_eq = float(cur_adapter.get_equity() or 0.0) if cur_adapter is not None else 0.0
                    if cur_eq > 0 and t_hm.principal_baseline_usd <= 0:
                        t_hm.ensure_baseline(cur_eq)
                        with contextlib.suppress(Exception):
                            if is_legacy:
                                repo.set_state(app.state.db, "house_money_state", t_hm.export_state())
                            else:
                                brokers_repo.set_user_state(app.state.db, uid_t, "house_money_state", t_hm.export_state())
                    sl_d = abs(sc.entry_price - sc.sl_price)
                    fx_sc = compute_fx_quote_to_acct(sym_u, sc.entry_price, mds.live_quotes)
                    mult_usd = get_symbol_meta(sym_u).contract_size * fx_sc
                    hm_dec = (
                        t_hm.evaluate_lot(cur_eq, sl_d, mult_usd)
                        if (getattr(cfg, "HOUSE_MONEY_ENABLED", True) and cur_eq > 0)
                        else None
                    )
                    sm_sc_early = getattr(app.state, "session_manager", None)
                    t_sess_sc = sm_sc_early.get_session(uid_t) if (sm_sc_early is not None and not is_legacy) else None
                    t_rw_sc = (getattr(t_sess_sc, "reward_engine", None) if (t_sess_sc is not None and not is_legacy) else None) or reward_engine
                    rw_adj_sc = t_rw_sc.get_adjustments()
                    rw_hour_blocked_sc = feats[-1].utc_hour in rw_adj_sc.quarantined_hours
                    day_utc_sc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                    pb_st_sc = cur_pb.evaluate(day_utc_sc, cur_eq) if (cur_pb is not None and cur_eq > 0) else None
                    if pb_st_sc is not None:
                        with contextlib.suppress(Exception):
                            if is_legacy:
                                repo.set_state(app.state.db, "prop_guard_target_state", cur_pb.export_state())
                            else:
                                brokers_repo.set_user_state(app.state.db, uid_t, "prop_guard_state", cur_pb.export_state())
                    target_pacing_mult_sc = 1.0
                    target_be_offset_sc = 0.0
                    if pb_st_sc is not None:
                        target_pacing_mult_sc *= float(getattr(pb_st_sc, "risk_scale_multiplier", 1.0) or 1.0)
                        if (
                            pb_st_sc.daily_profit_target_usd > 0.0
                            and not pb_st_sc.daily_target_reached
                            and pb_st_sc.daily_profit_usd >= 0.80 * pb_st_sc.daily_profit_target_usd
                        ):
                            target_pacing_mult_sc *= 0.75
                            target_be_offset_sc = -0.10

                    rc_sc = repo.get_state(app.state.db, "risk_controls", None)
                    rc_s_dict = rc_sc if isinstance(rc_sc, dict) else {}
                    max_consec_sc = int(rc_s_dict.get("max_consecutive_losses_session", getattr(cfg, "MAX_CONSECUTIVE_LOSSES_SESSION", 3)))
                    risk_mult_sc = (0.5 if t_hm.consecutive_losses >= int(getattr(cfg, "LOSS_STREAK_THROTTLE_AT", 2)) else 1.0) * rw_adj_sc.risk_multiplier * target_pacing_mult_sc
                    vol_scale_sc = min(1.0, atr_volatility_scale(feats[-1].atr14, getattr(feats[-1], "atr_avg_60", feats[-1].atr14)))
                    risk_mult_sc *= vol_scale_sc
                    mm_ok_sc, mm_mult_sc, mm_reason_sc = online_learner.check_entry_veto(
                        "PIP_SCALP", sc.session, sc.regime, getattr(sc, "range_zone", "UNKNOWN"), "HIGH" if wide_spread else "NORMAL"
                    )
                    if mm_ok_sc and mm_mult_sc < 1.0:
                        risk_mult_sc *= mm_mult_sc
                    spec_m = getattr(cur_adapter, "symbol_specs", {}).get(sym_u) if cur_adapter is not None else None
                    lot_sz_m = spec_m.lot_size if spec_m else 10_000
                    step_v_m = spec_m.step_volume if spec_m else 100
                    min_v_m = spec_m.min_volume if spec_m else 100
                    min_lot_sc = max(0.01, round(min_v_m / max(1, lot_sz_m), 4))
                    acp_sc = compute_adaptive_capital_profile(
                        equity=cur_eq,
                        symbol=sym_u,
                        sl_dist=sl_d,
                        base_risk_pct=float(getattr(cfg, "AUTO_TRADE_MAX_RISK_PCT", 1.0)),
                        risk_multiplier=risk_mult_sc,
                        house_money_lot=(hm_dec.lots if hm_dec is not None else None),
                        min_lot=min_lot_sc,
                        max_lot=float(getattr(cfg, "HOUSE_MONEY_MAX_LOT", 0.05)),
                        fx_quote_to_acct=fx_sc,
                    )
                    eff_min_be_sc = round(max(0.75, acp_sc.min_be_r + rw_adj_sc.be_r_offset + target_be_offset_sc), 2)
                    eff_max_cost_r_sc = max(0.08, acp_sc.max_cost_r + rw_adj_sc.max_cost_r_offset)
                    lot_cfg = acp_sc.lot_size
                    if cfg.PIP_ENV == "LIVE" and t_hm.total_trades < cfg.MICRO_LIVE_TRADES_GATE:
                        lot_cfg = min(lot_cfg, cfg.MICRO_LIVE_MAX_LOTS)
                    loss_streak_sc_blocked = max_consec_sc > 0 and t_hm.consecutive_losses >= max_consec_sc
                    est_risk_usd = sl_d * (lot_cfg * mult_usd)
                    actual_risk_pct_sc = ((est_risk_usd / cur_eq) * 100.0) if cur_eq > 0 else 0.5
                    rk_sc = RiskEngine(
                        max_auto_risk_pct=acp_sc.max_single_trade_risk_pct,
                        max_cost_r=eff_max_cost_r_sc,
                        max_quote_age_sec=10.0,
                    ).evaluate(
                        symbol=sym_u,
                        direction=sc.direction,
                        entry_price=sc.entry_price,
                        sl_price=sc.sl_price,
                        equity=max(1.0, cur_eq),
                        requested_risk_pct=max(0.01, actual_risk_pct_sc),
                        spread_usd=live_spread_sc,
                        quote_ts_ms=quote_ts_sc,
                        enforce_quote_age=(quote_ts_sc is not None),
                        fx_quote_to_acct=fx_sc,
                    ) if cur_eq > 0 else None

                    margin_low = False
                    margin_msg = ""
                    vol_c_m = max(min_v_m, int(round(lot_cfg * lot_sz_m / step_v_m)) * step_v_m)
                    if cur_adapter is not None and hasattr(cur_adapter, "get_margin_status") and hasattr(cur_adapter, "estimate_order_margin"):
                        m_st = cur_adapter.get_margin_status()
                        est_m = cur_adapter.estimate_order_margin(sym_u, vol_c_m, sc.entry_price)
                        if m_st["equity"] > 0 and m_st["free_margin"] < est_m * 1.25:
                            margin_low = True
                            margin_msg = f"INSUFFICIENT_FREE_MARGIN:${m_st['free_margin']:.2f}<${est_m*1.25:.2f}"
                    same_dir_cnt = sum(1 for op in open_pos_list if op.symbol.upper() == sym_u and op.direction == sc.direction)
                    max_same_dir = min(acp_sc.max_concurrent_positions, 2 if (cur_eq > 0 and cur_eq < 250.0) else 4)
                    eff_max_total = min(max_total_pos, acp_sc.max_concurrent_positions)

                    pend_list_sc = cur_adapter.get_pending_orders() if (cur_adapter is not None and hasattr(cur_adapter, "get_pending_orders")) else []
                    pending_exps_sc = [
                        OpenExposure(
                            str(po.get("symbol") or sym_u).upper(),
                            "PENDING",
                            int(po.get("direction") or 1),
                            0.0,
                            order_id=int(po["order_id"]) if po.get("order_id") is not None else None,
                        )
                        for po in pend_list_sc
                    ]
                    sc_exposures = _build_symbol_exposures(open_pos_list, cur_eq, cur_adapter)
                    sc_prm = PortfolioRiskManager(
                        max_portfolio_heat_pct=cfg.HARD_MAX_PORTFOLIO_HEAT_PCT,
                        max_symbol_heat_pct=cfg.HARD_MAX_SYMBOL_HEAT_PCT,
                        max_usd_exposure_pct=cfg.HARD_MAX_USD_EXPOSURE_PCT,
                    )
                    sc_prm_ok = sc_prm.evaluate(
                        Signal("PIP_SCALP", sym_u, sc.direction, "SCALP", sc.entry_price, sc.sl_price, sc.tp1_price, sc.tp2_price, bar_ts_ms),
                        max(0.01, actual_risk_pct_sc),
                        sc_exposures,
                        pending_orders=pending_exps_sc,
                        require_risk_free_for_pyramid=True,
                        allow_cancel_opposite_pending=True,
                    )
                    sc_emp_skip = _is_empirically_shadowed("SCALP_5M", sc.session, sc.regime)

                    if not scalp_on:
                        t_skip = "SCALP_TRADE_OFF"
                    elif is_paused:
                        t_skip = "PAUSED"
                    elif is_shadow:
                        t_skip = "SHADOW_MODE"
                    elif sc_emp_skip is not None:
                        t_skip = sc_emp_skip
                    elif dup_bar:
                        t_skip = "SCALP_COOLDOWN"
                    elif not orb.allowed:
                        t_skip = orb.reason
                    elif not roll_sc.allowed:
                        t_skip = roll_sc.reason
                    elif not wg.allowed:
                        t_skip = wg.reason
                    elif not sc.news_guard_ok:
                        t_skip = "NEWS_BLOCKED"
                    elif cur_adapter is None:
                        t_skip = "NO_BROKER_ADAPTER"
                    elif not cur_fsm.trading_enabled:
                        t_skip = "NOT_RECONCILED"
                    elif is_legacy and coordinator is not None and not coordinator.can_submit_new_entry()[0]:
                        t_skip = coordinator.can_submit_new_entry()[1]
                    elif cur_pb.locked:
                        t_skip = f"PROP_GUARD_LOCKED:{cur_pb.lock_reason or ''}"
                    elif loss_streak_sc_blocked:
                        t_skip = f"LOSS_STREAK_PAUSED:{t_hm.consecutive_losses}/{max_consec_sc}"
                    elif rw_hour_blocked_sc:
                        t_skip = f"REWARD_QUARANTINED_HOUR:{feats[-1].utc_hour:02d}"
                    elif not mm_ok_sc:
                        t_skip = mm_reason_sc or "MISTAKE_MEMORY_BLOCK"
                    elif not acp_sc.allowed:
                        t_skip = acp_sc.reject_reason or f"ADAPTIVE_CAPITAL_REJECT:{acp_sc.tier}"
                    elif rk_sc is not None and not rk_sc.approved:
                        t_skip = f"RISK_ENGINE:{rk_sc.reason}"
                    elif margin_low:
                        t_skip = margin_msg
                    elif same_dir_cnt >= max_same_dir:
                        t_skip = f"SAME_DIR_CAP:{same_dir_cnt}/{max_same_dir}"
                    elif quote_stale:
                        t_skip = "STALE_QUOTE"
                    elif wide_spread:
                        t_skip = "WIDE_SPREAD"
                    elif len(all_groups) >= eff_max_total:
                        t_skip = f"MAX_CONCURRENT_POSITIONS:{len(all_groups)}/{eff_max_total}"
                    elif len(scalp_groups) >= max_scalp:
                        t_skip = f"MAX_SCALP_POSITIONS:{len(scalp_groups)}/{max_scalp}"
                    elif not sc_prm_ok.approved:
                        t_skip = f"RISK_REJECTED:{sc_prm_ok.reason}"
                        if is_legacy and notifier is not None and sc_prm_ok.reason in ("NO_HEDGE_OPPOSITE_OPEN", "NO_HEDGE_OPPOSITE_PENDING", "PYRAMID_WAIT_RISK_FREE"):
                            if hasattr(notifier, "notify_hedge_blocked"):
                                _spawn_bg(notifier.notify_hedge_blocked("PIP_SCALP", sym_u, sc.direction, sc_prm_ok.reason))

                    if t_skip is not None:
                        if is_legacy:
                            app.state.last_scalp_skip_reason = t_skip
                        continue

                    try:
                        if sc_prm_ok.cancel_pending_ids and cur_adapter is not None:
                            await _cancel_opposite_pending(cur_adapter, sym_u, sc.direction, pend_list_sc)
                        if bar_ts_ms > 0:
                            last_scalp_exec_ts_by_sym[(uid_t, sym_u)] = bar_ts_ms
                            last_any_exec_ts_by_sym[(uid_t, sym_u)] = bar_ts_ms
                        gid = f"SCL{now_s}" if (getattr(cfg, "SCALP_USE_LIMIT_PULLBACK", True) and sc.order_type == "LIMIT" and sc.limit_price > 0 and hasattr(cur_adapter, "submit_pending_order_rpc")) else f"SC{now_s}"
                        vol_c = vol_c_m
                        sc_tp_single = sc.tp2_price if (acp_sc.single_leg_tp_mode == "TP2" and sc.tp2_price > 0) else sc.tp3_price
                        cids: list[str] = []
                        leg_vols_sc: dict[str, int] = {}
                        rpc_failed: str | None = None
                        used_limit = False

                        if gid.startswith("SCL") and hasattr(cur_adapter, "submit_pending_order_rpc"):
                            rpc_res = await cur_adapter.submit_pending_order_rpc(
                                gid, "PIP_SCALP", sym_u, sc.direction, "LIMIT", vol_c, sc.limit_price, sc.sl_price, sc_tp_single
                            )
                            if not rpc_res.get("ok"):
                                rpc_failed = f"{rpc_res.get('error_code', 'ERR')}: {rpc_res.get('description', 'Rejected')}"
                            else:
                                cid_l = str(rpc_res.get("client_order_id") or f"{gid}-P1")
                                cids.append(cid_l)
                                leg_vols_sc[cid_l] = vol_c
                                pending_scalp_orders[cid_l] = (now_s, cur_adapter, sym_u)
                                used_limit = True
                        elif hasattr(cur_adapter, "submit_market_order_rpc"):
                            if cfg.CTRADER_ACCOUNT_MODE == "HEDGING":
                                v1, v2 = split_two_legs(vol_c, step_v_m, min_v_m)
                                legs: list[tuple[str, int, float, str]] = []
                                if v1 > 0 and v2 > 0:
                                    legs.append(("L1", v1, sc.tp1_price, "L1_TP1"))
                                    legs.append(("L2", v2, sc.tp3_price, "L2_TP3"))
                                else:
                                    legs.append(("S1", vol_c, sc_tp_single, "SINGLE"))
                            else:
                                legs = [("S1", vol_c, sc_tp_single, "SINGLE")]
                            for leg_suffix, leg_vol, leg_tp, leg_tag in legs:
                                cid = make_client_order_id(gid, leg_suffix)
                                rpc_res = await cur_adapter.submit_market_order_rpc(
                                    OrderRequest(cid, gid, "PIP_SCALP", sym_u, sc.direction, leg_vol, sc.sl_price, leg_tp, leg_tag)
                                )
                                if not rpc_res.get("ok"):
                                    rpc_failed = f"{rpc_res.get('error_code', 'ERR')}: {rpc_res.get('description', 'Rejected')}"
                                    break
                                cids.append(cid)
                                leg_vols_sc[cid] = leg_vol
                        else:
                            cids = cur_adapter.submit_two_leg_entry(
                                gid, "PIP_SCALP", sym_u, sc.direction, vol_c, sc.sl_price, sc.tp1_price, sc_tp_single
                            )
                            for ck in cids:
                                leg_vols_sc[ck] = max(1, vol_c // max(1, len(cids)))

                        if rpc_failed is not None:
                            if is_legacy:
                                app.state.last_scalp_skip_reason = f"BROKER_REJECTED:{rpc_failed}"
                            continue

                        if is_legacy:
                            app.state.last_scalp_skip_reason = None
                        eff_sc_partial = float(pol_sc.get("partial_tp1_pct", 0.15))
                        for cid_k in cids:
                            leg_lbl = "L1" if cid_k.endswith("-L1") else ("L2" if cid_k.endswith("-L2") else "S1")
                            leg_share = float(leg_vols_sc.get(cid_k, vol_c)) / max(1.0, float(vol_c))
                            leg_risk_usd = round(est_risk_usd * leg_share, 2)
                            position_meta[cid_k] = {
                                "strategy_id": "PIP_SCALP",
                                "position_group_id": gid,
                                "risk_usd": max(0.10, leg_risk_usd),
                                "modules": [sc.setup_name],
                                "tf": tf_key,
                                "leg_tag": leg_lbl,
                                "entry_session": sc.session,
                                "entry_regime": sc.regime,
                                "entry_utc_hour": int(feats[-1].utc_hour),
                                "entry_spread_bucket": "HIGH" if wide_spread else "NORMAL",
                                "entry_bar_ts_ms": int(bar_ts_ms) if bar_ts_ms > 0 else int(now_s * 1000),
                                "max_hold_bars": 48,
                                "partial_tp1_pct": eff_sc_partial,
                                "min_be_r": float(eff_min_be_sc),
                                "step_lock_trigger_r": float(acp_sc.step_lock_trigger_r),
                                "step_lock_sl_r": float(acp_sc.step_lock_sl_r),
                                "capital_tier": acp_sc.tier,
                                "range_zone": getattr(sc, "range_zone", "UNKNOWN"),
                                "struct_leg_num": int(getattr(sc, "struct_leg_num", 0)),
                                "tp1_price": sc.tp1_price,
                                "tp2_price": sc.tp2_price,
                                "tp3_price": sc.tp3_price,
                                "be_lock_price": sc.be_lock_price,
                            }
                        with contextlib.suppress(Exception):
                            repo.set_state(app.state.db, "position_meta", position_meta)
                        if is_legacy:
                            await _broadcast_positions()
                            if notifier is not None:
                                hm_tag = hm_dec.mode if hm_dec is not None else "BASE"
                                ord_lbl = f"LIMIT @ {sc.limit_price}" if used_limit else f"@ {sc.entry_price}"
                                await notifier.notify_health(
                                    f"⚡ SCALP [PIP_SCALP 5m] {lot_cfg:.2f} {sym_u} {'BUY' if sc.direction == 1 else 'SELL'} "
                                    f"{ord_lbl} | SL {sc.sl_price} | TP1 {sc.tp1_price} (EarlyRF) | TP2 {sc.tp2_price} | TP3 {sc.tp3_price} "
                                    f"[{sc.setup_name} · {hm_tag}]"
                                )
                        else:
                            await _broadcast_positions_for_user(uid_t, cur_adapter)
                    except Exception as exc:
                        if is_legacy:
                            app.state.last_scalp_skip_reason = f"EXEC_ERROR:{exc}"
                        logger.exception("PIP_SCALP execution failed (u=%s): %s", uid_t, exc)

        def _on_bar_closed(sym: str, bar: Any) -> None:
            mds.on_live_closed_bar(sym, bar)
            _on_bar_live(sym, bar, closed=True)
            sym_u = sym.upper()
            norm_tf = normalize_engine_tf(bar.tf)
            if norm_tf == "30s":
                with contextlib.suppress(Exception):
                    repo.set_state(app.state.db, "subminute_bars_cache", mds.export_subminute_cache())
            if ws_hub.clients:
                _spawn_bg(
                    ws_hub.broadcast(
                        {
                            "type": "heatmap_refresh",
                            "symbol": sym_u,
                            "tf": norm_tf,
                            "bar_ts_ms": int(bar.ts_ms),
                        }
                    )
                )
                _spawn_bg(
                    ws_hub.broadcast(
                        {
                            "type": "auto_analysis_refresh",
                            "symbol": sym_u,
                            "tf": norm_tf,
                            "bar_ts_ms": int(bar.ts_ms),
                        }
                    )
                )
            auto_syms = {s.upper() for s in getattr(cfg, "AUTO_TRADE_SYMBOLS", ("XAUUSD",))}
            auto_tfs = {normalize_engine_tf(t) for t in getattr(cfg, "AUTO_TRADE_TIMEFRAMES", ("1m", "5m", "15m", "30m", "1H", "4H"))}
            if norm_tf in ALL_TIMEFRAMES:
                bars_tf = mds.bars_by_symbol_tf.get(sym_u, {}).get(norm_tf, [])
                if len(bars_tf) >= 60:
                    intents = app.state.strategy_orchestrator.evaluate(
                        MarketSnapshot(symbol=sym_u, timeframe=norm_tf, bars=bars_tf[-300:])
                    )
                    ser = [
                        {
                            "strategy_id": it.strategy_id,
                            "symbol": it.symbol,
                            "timeframe": it.timeframe,
                            "direction": it.direction,
                            "entry_type": it.entry_type,
                            "entry_price": it.entry_price,
                            "sl_price": it.sl_price,
                            "tp_price": it.tp_price,
                            "time_stop_bars": it.time_stop_bars,
                            "bar_ts_ms": it.bar_ts_ms,
                            "reasons": list(it.reasons),
                        }
                        for it in intents
                    ]
                    app.state.last_strategy_intents_by_key[(sym_u, norm_tf)] = ser
                    app.state.last_strategy_intents = ser
            # Real Time-Stop: close stagnant positions after max_hold_bars when not in strong profit (r_now < 0.8)
            tf_secs = TF_SECONDS.get(norm_tf, 0)
            if tf_secs > 0 and os.environ.get("PYTEST_CURRENT_TEST") is None:
                cur_ts_ms = int(bar.ts_ms)
                for _uid_ts, cur_ad_ts, _fsm_ts, _pb_ts, _ctrl_ts, _pam_ts, is_leg_ts in _iter_spot_targets():
                    if not getattr(cur_ad_ts, "reconciled", False) or not hasattr(cur_ad_ts, "close_position"):
                        continue
                    for op_ts in cur_ad_ts.get_open_positions():
                        if op_ts.symbol.upper() != sym_u:
                            continue
                        meta_ts = position_meta.get(op_ts.client_order_id) or {}
                        if normalize_engine_tf(str(meta_ts.get("tf") or "")) != norm_tf:
                            continue
                        entry_bar_ms = int(meta_ts.get("entry_bar_ts_ms") or 0)
                        max_hold = int(meta_ts.get("max_hold_bars") or (36 if norm_tf in ("10s", "30s") else (48 if norm_tf in ("1m", "5m") else 96)))
                        if entry_bar_ms <= 0 or not should_time_stop(entry_bar_ms, cur_ts_ms, tf_seconds=tf_secs, max_hold_bars=max_hold):
                            continue
                        sl_d_ts = abs(op_ts.entry_price - op_ts.stop_loss) if op_ts.stop_loss else 0.0
                        q_ts = mds.live_quotes.get(sym_u)
                        exit_ts = resolve_exit_reference_price(
                            op_ts.direction,
                            q_ts[0] if q_ts else None,
                            q_ts[1] if q_ts else None,
                            bar.close,
                        ) or bar.close
                        r_now_ts = (((exit_ts - op_ts.entry_price) * op_ts.direction) / sl_d_ts) if sl_d_ts > 0 else 0.0
                        if r_now_ts < 0.8:
                            with contextlib.suppress(Exception):
                                cur_ad_ts.close_position(op_ts.broker_position_id, op_ts.volume_cents)
                                logger.info(
                                    "[TIME_STOP] %s %s #%s held>=%d bars (r_now=%.2fR) -> closed",
                                    sym_u, norm_tf, op_ts.broker_position_id, max_hold, r_now_ts,
                                )
                                if is_leg_ts and notifier is not None:
                                    _spawn_bg(notifier.notify_health(f"⏱ [TIME_STOP] {sym_u} {norm_tf} #{op_ts.broker_position_id} closed after {max_hold} bars ({r_now_ts:+.2f}R)"))
            if os.environ.get("PYTEST_CURRENT_TEST") is not None:
                return
            approved_tfs = set(repo.get_state(app.state.db, "user_approved_live_tfs", None) or ())
            if sym_u in auto_syms and norm_tf == "5m":
                any_scalp_on = any(
                    bool(_ctrl_sc.get("scalp_trade", cfg.SCALP_TRADE_ENABLED))
                    for _uid_sc, _ad_sc, _fsm_sc, _pb_sc, _ctrl_sc, _pam_sc, _is_leg_sc in _iter_spot_targets()
                )
                if any_scalp_on:
                    allow_scalp_exec = (
                        _is_tf_graduated("5m", "PIP_SCALP") or ("5m" in approved_tfs)
                    )
                    _spawn_bg(_evaluate_scalp_strategy(sym_u, norm_tf, int(bar.ts_ms), allow_execute=allow_scalp_exec))
                    if getattr(cfg, "ENABLE_V5_FAST_5M_TRIGGER", True):
                        _spawn_bg(_evaluate_v5_fast_5m_trigger(sym_u, int(bar.ts_ms), allow_execute=True))
            if sym_u in auto_syms and norm_tf in auto_tfs:
                allow_exec_tf = (
                    (norm_tf in DEFAULT_LIVE_ELIGIBLE_TFS and _is_tf_graduated(norm_tf, "PIP_UNIFIED"))
                    or (norm_tf in approved_tfs)
                )
                _spawn_bg(_evaluate_unified_strategy(sym_u, norm_tf, int(bar.ts_ms), allow_execute=allow_exec_tf))
                if ENABLE_RANGE_SWEEP_LIVE and norm_tf in ("15m", "30m"):
                    rs_bars = mds.bars_by_symbol_tf.get(sym_u, {}).get(norm_tf, [])
                    if len(rs_bars) >= 220:
                        rs_feats = extract_quant_features(rs_bars[-260:])
                        if len(rs_feats) >= 2 and rs_feats[-1].regime in ("RANGING", "QUIET"):
                            rs_ev = _build_range_sweep_strategy(norm_tf).evaluate(
                                rs_feats[-1], rs_feats[-2], timeframe=norm_tf, symbol=sym_u
                            )
                            app.state.range_sweep_eval = rs_ev.to_dict()
                if norm_tf == "4H":
                    bars_4h = mds.bars_by_symbol_tf.get(sym_u, {}).get("4H", [])
                    if len(bars_4h) >= 210:
                        oil_sym = next((s for s in OIL_SYMBOL_CANDIDATES if s in mds.bars_by_symbol_tf), None)
                        oil_b = (mds.bars_by_symbol_tf[oil_sym].get("1H", []) if oil_sym else None) or None
                        sw_feats = extract_quant_features(bars_4h[-260:], oil_bars=oil_b)
                        if len(sw_feats) >= 2:
                            sw_ev = _build_swing_strategy("4H").evaluate(sw_feats[-1], sw_feats[-2], timeframe="4H", symbol=sym_u)
                            sw_dict = sw_ev.to_dict()
                            sw_pol = _load_calibrated_policy("4H", "PIP_SWING")
                            sw_dict["v5_enabled"] = bool(sw_pol.get("enable_v5_entry_engine", False) or getattr(cfg, "ENABLE_V5_ENTRY_ENGINE", False))
                            sw_eq = float(getattr(app.state, "adapter", None).get_equity() or 0.0) if getattr(app.state, "adapter", None) is not None else 0.0
                            sw_ok, sw_mode, sw_req = evaluate_tf_equity_viability("4H", sw_eq, _is_tf_graduated("4H", "PIP_SWING"), getattr(cfg, "TF_MIN_LIVE_EQUITY_USD", None))
                            sw_dict["tf_equity_viability"] = {"allowed": sw_ok, "effective_mode": sw_mode, "min_live_equity_usd": sw_req}
                            app.state.swing_eval = sw_dict
            elif sym_u in WATCHED_SYMBOLS and norm_tf == "15m" and sym_u not in OIL_SYMBOL_CANDIDATES:
                _spawn_bg(_evaluate_unified_strategy(sym_u, norm_tf, int(bar.ts_ms), allow_execute=False))

        app.state.evaluate_scalp_strategy = _evaluate_scalp_strategy

        app.state.on_bar_closed = _on_bar_closed
        mds.on_subminute_bar_closed = _on_bar_closed

        def _on_deal_closed(rec: dict[str, Any]) -> None:
            cid = str(rec.get("client_order_id") or "")
            meta = position_meta.pop(cid, None)
            if meta is not None:
                with contextlib.suppress(Exception):
                    repo.set_state(app.state.db, "position_meta", position_meta)
            if meta is not None:
                sid = str(meta["strategy_id"])
            elif cid.startswith("SC"):
                sid = "PIP_SCALP"
            elif cid.startswith(("AT", "PR", "TG")):
                sid = "PIP_UNIFIED"
            else:
                sid = cid.split("-")[0] if cid else "BROKER"
            net = float(rec.get("net_profit", 0.0))
            pos_grp = str((meta.get("position_group_id") if meta else None) or (cid.rsplit("-", 1)[0] if ("-" in cid and cid.endswith(("-L1", "-L2"))) else cid))
            is_split_leg_deal = bool(meta and str(meta.get("leg_tag") or "").startswith(("L1", "L2"))) or cid.endswith(("-L1", "-L2"))
            if cfg.PIP_ENV != "BACKTEST":
                if is_split_leg_deal and pos_grp:
                    grp_legs = closed_group_pnl.setdefault(pos_grp, [])
                    grp_legs.append(net)
                    if len(grp_legs) >= 2 and pos_grp not in closed_group_seen:
                        closed_group_seen.add(pos_grp)
                        house_money.record_closed_trade(sum(grp_legs))
                        closed_group_pnl.pop(pos_grp, None)
                        with contextlib.suppress(Exception):
                            repo.set_state(app.state.db, "house_money_state", house_money.export_state())
                else:
                    house_money.record_closed_trade(net)
                    with contextlib.suppress(Exception):
                        repo.set_state(app.state.db, "house_money_state", house_money.export_state())
            pos_id = int(rec.get("broker_position_id", 0))
            mae_r, mfe_r = pos_auto_mgr.pop_excursion(pos_id)
            dt_d = datetime.fromtimestamp(int(rec.get("exec_ts_ms", int(time.time() * 1000))) / 1000.0, tz=timezone.utc)
            from core.sessions import classify as classify_session

            s_info = classify_session(dt_d)
            close_sess_lbl = "NEWYORK" if s_info.in_ny else ("LONDON" if s_info.in_london else ("ASIA" if s_info.in_asia else "OFF"))
            sess_lbl = str(meta.get("entry_session") or close_sess_lbl) if meta else close_sess_lbl
            reg_lbl = str(meta.get("entry_regime") or mds.regime_name) if meta else mds.regime_name
            cur_ad = getattr(app.state, "adapter", None)
            slip = getattr(cur_ad, "last_slippage_by_cid", {}).pop(cid, None) if cur_ad is not None else None
            quant_repo.insert_execution_telemetry(
                app.state.db,
                {
                    "broker_deal_id": rec.get("broker_deal_id"),
                    "symbol": str(rec.get("symbol") or "XAUUSD"),
                    "strategy_id": sid,
                    "fill_price": rec.get("exec_price"),
                    "slippage_pts": slip,
                    "mae_r": mae_r,
                    "mfe_r": mfe_r,
                    "session": sess_lbl,
                    "day_of_week": dt_d.weekday(),
                    "ts_utc": int(dt_d.timestamp()),
                },
            )
            risk_usd = float(meta["risk_usd"]) if (meta and meta.get("risk_usd", 0) > 0) else 0.0
            if risk_usd > 0:
                r_est = max(-2.0, min(4.0, round(net / risk_usd, 3)))
            elif abs(net) < 0.15:
                r_est = 0.0
            else:
                r_est = 1.0 if net > 0 else -1.0
            rep = online_learner.record_outcome(sid, dt_d.hour, sess_lbl, reg_lbl, 0.0, r_est)
            online_learner.record_trade_fingerprint(
                TradeMistakeFingerprint(
                    strategy_id=sid,
                    session=sess_lbl,
                    regime=reg_lbl,
                    range_zone=str(meta.get("range_zone") or "UNKNOWN") if meta else "UNKNOWN",
                    spread_bucket="NORMAL",
                    struct_leg_num=int(meta.get("struct_leg_num") or 0) if meta else 0,
                    oil_align=0,
                    mae_r=mae_r,
                    mfe_r=mfe_r,
                    r_multiple=r_est,
                    exit_reason="DEAL_CLOSE",
                )
            )
            mods = list(meta["modules"]) if (meta and meta.get("modules")) else position_modules.pop(cid, [])
            if mods:
                online_learner.record_module_outcomes(mods, r_est)
            if sid == "PIP_UNIFIED":
                with contextlib.suppress(Exception):
                    quant_repo.update_latest_predictive_shadow_outcome(app.state.db, str(rec.get("symbol") or "XAUUSD"), r_est)
            repo.set_state(app.state.db, "online_learner_state", online_learner.export_state())
            entry_h_d = int(meta.get("entry_utc_hour", dt_d.hour)) if meta else dt_d.hour
            entry_spd_d = str(meta.get("entry_spread_bucket", "NORMAL")) if meta else "NORMAL"
            rw_ev = reward_engine.record_trade(
                strategy_id=sid,
                r_multiple=r_est,
                mae_r=mae_r,
                mfe_r=mfe_r,
                entry_utc_hour=entry_h_d,
                spread_bucket=entry_spd_d,
                ts_utc=int(dt_d.timestamp()),
            )
            with contextlib.suppress(Exception):
                repo.set_state(app.state.db, "reward_engine_state", reward_engine.export_state())
            if notifier is not None and rw_ev.diagnosis in ("MFE_GIVEBACK", "IMMEDIATE_STOPOUT", "WIDE_SPREAD_LOSS", "REPEAT_HOUR_LOSS"):
                _spawn_bg(
                    notifier.notify_health(
                        f"🧠 RewardEngine [{rw_ev.mode_after} | Score {rw_ev.score_after:+.1f}] {rw_ev.diagnosis}: {rw_ev.correction}"
                    )
                )
            if rep.drift_status == "DEMOTE_TO_SHADOW":
                quant_repo.update_synthesized_mode(app.state.db, sid, "SHADOW")
                if notifier is not None:
                    _spawn_bg(notifier.notify_health(f"⚠️ OnlineLearner demoted {sid} -> SHADOW (Edge Decay)"))

        if cfg.CTRADER_CLIENT_ID and cfg.CTRADER_CLIENT_SECRET and cfg.CTRADER_ACCOUNT_ID and cfg.PIP_ENV != "BACKTEST":
            loop = asyncio.get_running_loop()
            ct_adapter = CTraderAdapter(
                settings=cfg,
                db=app.state.db,
                fsm=fsm,
                notifier=notifier,
                on_spot=_on_spot,
                on_bar_closed=_on_bar_closed,
                on_bar_live=_on_bar_live,
                on_bars_batch=mds.load_bars_batch,
                on_deal_closed=_on_deal_closed,
                on_positions_changed=lambda: _spawn_bg(_broadcast_positions()),
                on_order_error=lambda code, desc: _spawn_bg(ws_hub.broadcast_order_error(code, desc)),
                on_execution_event=(coordinator.handle_event if coordinator is not None else None),
                reconcile_hook=(
                    (lambda ords, pos, deals: coordinator.reconcile_with_broker(
                        broker_open_orders=ords,
                        broker_open_positions=pos,
                        broker_deals=deals,
                    ))
                    if coordinator is not None
                    else None
                ),
            )
            saved_custom_syms = repo.get_state(app.state.db, "custom_watchlist_symbols", [])
            if isinstance(saved_custom_syms, list):
                for cs in saved_custom_syms:
                    cs_u = str(cs).strip().upper()
                    if cs_u and cs_u not in ct_adapter.target_symbols:
                        ct_adapter.target_symbols.append(cs_u)
            adapter = ct_adapter
            if ct_adapter.oauth_mgr.load() is not None:
                feed_source = "CTRADER"
                await ct_adapter.start_async(loop)
        elif enable_live_feed and cfg.PIP_ENV in ("DEMO", "SHADOW") and os.environ.get("PYTEST_CURRENT_TEST") is None:
            loop = asyncio.get_running_loop()
            bn_adapter = BinancePaperAdapter(
                settings=cfg,
                db=app.state.db,
                fsm=fsm,
                notifier=notifier,
                on_spot=_on_spot,
                on_bar_closed=_on_bar_closed,
                on_bar_live=_on_bar_live,
                on_positions_changed=lambda: _spawn_bg(_broadcast_positions()),
            )
            try:
                live_bars = await bn_adapter.fetch_recent_15m_bars(limit=500)
                if live_bars:
                    mds.load_bars_15m(live_bars)
            except Exception as exc:
                logger.warning("Binance Vision REST bootstrap failed, keeping CSV bars: %s", exc)
            await bn_adapter.start_async(loop)
            adapter = bn_adapter
            feed_source = bn_adapter.feed_source

        app.state.adapter = adapter
        app.state.feed_source = feed_source

        def _on_deal_closed_user(uid_d: int, rec: dict[str, Any]) -> None:
            sess_d = session_manager.get_session(uid_d) if "session_manager" in locals() else None
            cid_u = str(rec.get("client_order_id") or "")
            meta_u = position_meta.pop(cid_u, None)
            if meta_u is not None:
                with contextlib.suppress(Exception):
                    repo.set_state(app.state.db, "position_meta", position_meta)
            net_u = float(rec.get("net_profit", 0.0))
            grp_u = str((meta_u.get("position_group_id") if meta_u else None) or (cid_u.rsplit("-", 1)[0] if ("-" in cid_u and cid_u.endswith(("-L1", "-L2"))) else cid_u))
            is_split_u = bool(meta_u and str(meta_u.get("leg_tag") or "").startswith(("L1", "L2"))) or cid_u.endswith(("-L1", "-L2"))
            if sess_d is not None and sess_d.house_money is not None and cfg.PIP_ENV != "BACKTEST":
                gkey_u = f"u{uid_d}:{grp_u}"
                if is_split_u and grp_u:
                    legs_u = closed_group_pnl.setdefault(gkey_u, [])
                    legs_u.append(net_u)
                    if len(legs_u) >= 2 and gkey_u not in closed_group_seen:
                        closed_group_seen.add(gkey_u)
                        sess_d.house_money.record_closed_trade(sum(legs_u))
                        closed_group_pnl.pop(gkey_u, None)
                        with contextlib.suppress(Exception):
                            brokers_repo.set_user_state(app.state.db, uid_d, "house_money_state", sess_d.house_money.export_state())
                else:
                    sess_d.house_money.record_closed_trade(net_u)
                    with contextlib.suppress(Exception):
                        brokers_repo.set_user_state(app.state.db, uid_d, "house_money_state", sess_d.house_money.export_state())
            if sess_d is not None and sess_d.prop_breaker is not None:
                with contextlib.suppress(Exception):
                    brokers_repo.set_user_state(app.state.db, uid_d, "prop_guard_state", sess_d.prop_breaker.export_state())
            if sess_d is not None and getattr(sess_d, "reward_engine", None) is not None:
                risk_u = float(meta_u["risk_usd"]) if (meta_u and meta_u.get("risk_usd", 0) > 0) else 0.0
                r_est_u = max(-2.0, min(4.0, round(net_u / risk_u, 3))) if risk_u > 0 else (0.0 if abs(net_u) < 0.15 else (1.0 if net_u > 0 else -1.0))
                pos_id_u = int(rec.get("broker_position_id", 0))
                pam_u = getattr(sess_d, "pos_auto_mgr", None)
                mae_u, mfe_u = pam_u.pop_excursion(pos_id_u) if pam_u is not None else (0.0, 0.0)
                dt_u = datetime.fromtimestamp(int(rec.get("exec_ts_ms", int(time.time() * 1000))) / 1000.0, tz=timezone.utc)
                sess_d.reward_engine.record_trade(
                    strategy_id=str(meta_u.get("strategy_id") or "PIP_UNIFIED") if meta_u else "PIP_UNIFIED",
                    r_multiple=r_est_u,
                    mae_r=mae_u,
                    mfe_r=mfe_u,
                    entry_utc_hour=int(meta_u.get("entry_utc_hour", dt_u.hour)) if meta_u else dt_u.hour,
                    spread_bucket=str(meta_u.get("entry_spread_bucket", "NORMAL")) if meta_u else "NORMAL",
                    ts_utc=int(dt_u.timestamp()),
                )
                with contextlib.suppress(Exception):
                    brokers_repo.set_user_state(app.state.db, uid_d, "reward_engine_state", sess_d.reward_engine.export_state())

        session_manager = UserSessionManager(
            settings=cfg,
            db=app.state.db,
            vault=app.state.vault,
            ws_hub=ws_hub,
            on_spot=_on_spot,
            on_bar_closed=_on_bar_closed,
            on_bar_live=_on_bar_live,
            on_bars_batch=mds.load_bars_batch,
            on_positions_for_user=lambda uid, ad: _spawn_bg(_broadcast_positions_for_user(uid, ad)),
            on_order_error_for_user=lambda uid, code, desc: _spawn_bg(ws_hub.broadcast_order_error(code, desc, user_id=uid)),
            on_deal_closed_for_user=_on_deal_closed_user,
        )
        if admin_id > 0 and adapter is not None:
            session_manager.register_legacy_session(
                user_id=admin_id,
                adapter=adapter,
                fsm=fsm,
                prop_breaker=prop_breaker,
                control_state=app.state.control_state,
                house_money=house_money,
                pos_auto_mgr=pos_auto_mgr,
                reward_engine=reward_engine,
            )
        if cfg.PIP_ENV != "BACKTEST":
            await session_manager.restore_active_sessions()
            if admin_id > 0:
                admin_sess = session_manager.get_session(admin_id)
                if admin_sess is not None and admin_sess.connection_id is not None:
                    if adapter is not None and adapter is not admin_sess.adapter:
                        with contextlib.suppress(Exception):
                            await adapter.stop_async()
                    adapter = admin_sess.adapter
                    app.state.adapter = admin_sess.adapter
                    app.state.fsm = admin_sess.fsm
                    app.state.prop_breaker = admin_sess.prop_breaker
                    app.state.feed_source = admin_sess.broker_type
        app.state.session_manager = session_manager

        def _resolve_user_context(user: dict[str, Any]) -> tuple[Any, Any, Any, dict[str, Any], Any]:
            uid = int(user.get("user_id") or user.get("sub") or 0)
            sess = session_manager.get_session(uid)
            if sess is not None and sess.connection_id is not None:
                return sess.adapter, sess.fsm, sess.prop_breaker, sess.control_state, sess
            if uid == admin_id or user.get("role") == "admin":
                return (
                    getattr(app.state, "adapter", None),
                    getattr(app.state, "fsm", None),
                    getattr(app.state, "prop_breaker", None),
                    getattr(app.state, "control_state", {}),
                    sess,
                )
            return None, None, None, session_manager.get_control_state(uid), None

        app.state.resolve_user_context = _resolve_user_context
        webapp_url = cfg.WEBAPP_URL or f"https://{cfg.APP_DOMAIN}"
        dp: Dispatcher | None = (
            build_dispatcher(
                admin_id=admin_id,
                webapp_url=webapp_url,
                state_ref=app.state.control_state,
                market_data=mds,
                db=app.state.db,
                env_name=cfg.PIP_ENV,
                adapter=getattr(app.state, "adapter", None),
                fsm=getattr(app.state, "fsm", None) or fsm,
                session_manager=session_manager,
                allow_public_users=bool(cfg.ALLOW_PUBLIC_USERS),
                vault=app.state.vault,
                auth_secret=jwt_secret,
                app_domain=cfg.APP_DOMAIN,
            )
            if bot is not None
            else None
        )
        app.state.dp = dp
        app.state.bot_username = "ZyphronTraderBot"
        app.state.otp_rate_buckets = {}

        if (
            bot is not None
            and cfg.APP_DOMAIN
            and cfg.TELEGRAM_WEBHOOK_SECRET
            and os.environ.get("PYTEST_CURRENT_TEST") is None
        ):
            with contextlib.suppress(Exception):
                me = await bot.get_me()
                if getattr(me, "username", None):
                    app.state.bot_username = str(me.username)
            await bot.set_webhook(
                url=f"https://{cfg.APP_DOMAIN}/tg/webhook",
                secret_token=cfg.TELEGRAM_WEBHOOK_SECRET,
                drop_pending_updates=False,
            )
            try:
                await configure_bot_ui(bot, webapp_url)
            except Exception as exc:
                logger.warning("Failed to configure Telegram bot menu/commands: %s", exc)

        app.state.ready = True
        sd_notify("READY=1")

        news_scheduler: NewsMacroScheduler | None = None
        if os.environ.get("PYTEST_CURRENT_TEST") is None and cfg.PIP_ENV != "BACKTEST":
            news_scheduler = NewsMacroScheduler(settings=cfg, db=app.state.db, app_state=app.state, ws_hub=ws_hub, market_data=mds)
            news_scheduler.start()
            _spawn_bg(_evaluate_unified_strategy("XAUUSD", "15m", int(time.time() * 1000), allow_execute=False))
        app.state.news_scheduler = news_scheduler

        async def _watchdog() -> None:
            snap_tick = 0
            last_alert_ts: dict[str, float] = {}
            while True:
                sd_notify("WATCHDOG=1")
                snap_tick += 1
                if snap_tick % 20 == 0:
                    cur_adapter = getattr(app.state, "adapter", None)
                    if cur_adapter is not None and getattr(cur_adapter, "connected", False):
                        with contextlib.suppress(Exception):
                            eq_v = float(cur_adapter.get_equity() or 0.0)
                            bal_v = float(getattr(cur_adapter, "balance", eq_v) or eq_v)
                            if eq_v > 0:
                                quant_repo.insert_equity_snapshot(
                                    app.state.db, cfg.PIP_ENV, bal_v, eq_v, round(eq_v - bal_v, 2), len(cur_adapter.get_open_positions())
                                )
                    for sess in list(session_manager.sessions.values()):
                        if sess.connection_id is not None and getattr(sess.adapter, "connected", False):
                            with contextlib.suppress(Exception):
                                eq_u = float(sess.adapter.get_equity() or 0.0)
                                bal_u = float(getattr(sess.adapter, "balance", eq_u) or eq_u)
                                if eq_u > 0:
                                    brokers_repo.insert_user_equity_snapshot(
                                        app.state.db,
                                        sess.user_id,
                                        sess.connection_id,
                                        bal_u,
                                        eq_u,
                                        round(eq_u - bal_u, 2),
                                        len(sess.adapter.get_open_positions()),
                                    )
                # Checkpoint SQLite WAL every ~30 minutes if WAL exceeds 2 MB
                if snap_tick % 120 == 0:
                    with contextlib.suppress(Exception):
                        from pathlib import Path

                        wal_path = Path(f"{cfg.DB_PATH}-wal")
                        if wal_path.exists() and wal_path.stat().st_size > 2 * 1024 * 1024:
                            app.state.db.checkpoint_truncate()
                # Proactive health alerts every 15 min (rate-limited to 6h per alert type)
                if snap_tick % 60 == 0 and notifier is not None:
                    now_m = time.monotonic()
                    with contextlib.suppress(Exception):
                        import psutil

                        rss_mb = psutil.Process().memory_info().rss / (1024.0 * 1024.0)
                        if rss_mb > 650.0 and now_m - last_alert_ts.get("rss", 0.0) > 21_600:
                            last_alert_ts["rss"] = now_m
                            await notifier.notify_health(f"⚠️ High VPS Memory: {rss_mb:.1f} MB RSS (>650 MB)")
                    with contextlib.suppress(Exception):
                        od = OAuthTokenManager(app.state.db, cfg.PIP_ENV).days_remaining()
                        if od is not None and od < 5.0 and now_m - last_alert_ts.get("oauth", 0.0) > 21_600:
                            last_alert_ts["oauth"] = now_m
                            await notifier.notify_health(f"⚠️ cTrader OAuth expires in {od:.1f} days! Re-authorize soon.")
                # Cancel expired Scalp LIMIT pullback orders after SCALP_LIMIT_TTL_SEC
                if pending_scalp_orders:
                    now_sc = int(time.time())
                    ttl_sc = int(getattr(cfg, "SCALP_LIMIT_TTL_SEC", 600))
                    for cid_p, (ts_p, ad_p, _sym_p) in list(pending_scalp_orders.items()):
                        if now_sc - ts_p >= ttl_sc:
                            pending_scalp_orders.pop(cid_p, None)
                            if ad_p is not None and hasattr(ad_p, "get_pending_orders") and hasattr(ad_p, "cancel_pending_order_rpc"):
                                with contextlib.suppress(Exception):
                                    p_ords = ad_p.get_pending_orders()
                                    match_o = next((o for o in p_ords if str(o.get("client_order_id") or "") == cid_p), None)
                                    if match_o and match_o.get("order_id"):
                                        await ad_p.cancel_pending_order_rpc(int(match_o["order_id"]))
                # Daily Telegram Evening Digest once per UTC day after 21:05 UTC
                if notifier is not None and snap_tick % 20 == 0:
                    now_utc_d = datetime.now(timezone.utc)
                    day_str = now_utc_d.strftime("%Y-%m-%d")
                    if now_utc_d.hour == 21 and now_utc_d.minute >= 5 and repo.get_state(app.state.db, "last_daily_digest_day", "") != day_str:
                        with contextlib.suppress(Exception):
                            day_start_ms = int(now_utc_d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)
                            with app.state.db.read() as c_dig:
                                ex_rows = c_dig.execute(
                                    "SELECT client_order_id, net_profit FROM executions WHERE is_closing = 1 AND exec_ts_ms >= ?",
                                    (day_start_ms,),
                                ).fetchall()
                            n_tot = len(ex_rows)
                            n_wins = sum(1 for r in ex_rows if float(r["net_profit"] or 0.0) > 0)
                            n_pnl = round(sum(float(r["net_profit"] or 0.0) for r in ex_rows), 2)
                            n_sc = sum(1 for r in ex_rows if str(r["client_order_id"] or "").startswith("SC"))
                            wr_d = round((n_wins / n_tot) * 100.0, 1) if n_tot > 0 else 0.0
                            cur_eq_d = float(getattr(app.state, "adapter", None).get_equity() or 0.0) if getattr(app.state, "adapter", None) is not None else 0.0
                            hm_st = house_money.status_dict(cur_eq_d)
                            await notifier.notify_health(
                                f"📊 Daily Trading Digest ({day_str} UTC)\n"
                                f"Closed: {n_tot} ({n_sc} Scalp / {n_tot - n_sc} Normal) | WR: {wr_d}%\n"
                                f"Day Net PnL: {'+' if n_pnl >= 0 else ''}${n_pnl:.2f} | Equity: ${cur_eq_d:.2f}\n"
                                f"House-Money: Floor ${hm_st['principal_floor_usd']:.2f} | Free Cushion ${hm_st['free_cushion_usd']:.2f} | Next Lot {hm_st['lots']:.2f}"
                            )
                            repo.set_state(app.state.db, "last_daily_digest_day", day_str)
                await asyncio.sleep(15)

        wd_task = asyncio.create_task(_watchdog())
        if cfg.LICENSE_AUTHORITY_MODE != "AUTHORITY" and cfg.LICENSE_ENFORCE and not is_pytest and cfg.PIP_ENV != "BACKTEST":
            license_hb_task = asyncio.create_task(run_license_heartbeat_loop(app))
        try:
            yield
        finally:
            if license_hb_task is not None:
                license_hb_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await license_hb_task
            wd_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await wd_task
            if news_scheduler is not None:
                await news_scheduler.stop()
            session_adapter_ids = {id(s.adapter) for s in session_manager.sessions.values() if s.adapter is not None}
            await session_manager.stop_all()
            cur_adapter = getattr(app.state, "adapter", None)
            if cur_adapter is not None and id(cur_adapter) not in session_adapter_ids:
                with contextlib.suppress(Exception):
                    await cur_adapter.stop_async()
            if bot is not None:
                await bot.session.close()
            with contextlib.suppress(Exception):
                repo.set_state(app.state.db, "subminute_bars_cache", mds.export_subminute_cache())
            app.state.db.close()

    app = FastAPI(title="PIP Core 5.3", version="5.3.0", lifespan=lifespan)

    @app.middleware("http")
    async def _genesis_license_middleware(request: Request, call_next: Any) -> Any:
        if request.url.path in ("/health", "/api/health"):
            return await call_next(request)
        if not getattr(request.app.state, "license_authorized", True):
            return JSONResponse(
                status_code=403,
                content={
                    "detail": "ZYPHRON_LICENSE_LOCKED",
                    "reason": getattr(request.app.state, "license_error", "REVOKED"),
                },
            )
        return await call_next(request)

    def _require_jwt(authorization: str | None = Header(default=None)) -> dict:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Missing bearer token")
        token = authorization.split(" ", 1)[1].strip()
        try:
            claims = verify_session_jwt(token, jwt_secret, admin_id=None)
        except (jwt.InvalidTokenError, PermissionError, ValueError) as exc:
            raise HTTPException(status_code=401, detail=f"Invalid token: {exc}") from exc
        uid = int(claims["user_id"])
        if admin_id > 0 and uid == admin_id:
            claims["role"] = "admin"
            return claims
        db_user = brokers_repo.get_user(app.state.db, uid)
        if not cfg.ALLOW_PUBLIC_USERS and (db_user is None or not db_user.get("is_approved")):
            raise HTTPException(status_code=403, detail="User not approved")
        if db_user is not None and not db_user.get("is_approved"):
            raise HTTPException(status_code=403, detail="Account disabled by administrator")
        return claims

    @app.get("/health")
    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "env": cfg.PIP_ENV}

    @app.get("/ready")
    async def ready(request: Request) -> dict[str, Any]:
        adapter: Any = getattr(request.app.state, "adapter", None)
        reconciling = (
            isinstance(adapter, CTraderAdapter)
            and adapter.oauth_mgr.load() is not None
            and not adapter.reconciled
        )
        if not getattr(request.app.state, "ready", False) or reconciling:
            raise HTTPException(status_code=503, detail="Reconciliation in progress")
        return {"ready": True, "env": cfg.PIP_ENV}

    @app.get("/ctrader/callback", response_model=None)
    async def ctrader_callback(
        code: str | None = Query(default=None),
        error: str | None = Query(default=None),
        state: str | None = Query(default=None),
    ) -> Any:
        if error or not code:
            raise HTTPException(status_code=400, detail=error or "Missing OAuth authorization code")
        redirect_uri = cfg.CTRADER_REDIRECT_URI or f"https://{cfg.APP_DOMAIN}/ctrader/callback"

        # Multi-user personal cTrader OAuth flow (signed state JWT)
        if state:
            try:
                uid, conn_id = verify_oauth_state_jwt(state, jwt_secret)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"Invalid or expired OAuth state: {exc}") from exc
            conn = brokers_repo.load_connection_secrets(app.state.db, app.state.vault, conn_id, uid)
            if conn is None or conn["broker_type"] != "CTRADER":
                raise HTTPException(status_code=404, detail="Broker connection not found")
            creds = conn["creds"]
            try:
                pair = await exchange_code_for_tokens(
                    client_id=str(creds["client_id"]),
                    client_secret=str(creds["client_secret"]),
                    redirect_uri=redirect_uri,
                    code=code,
                )
            except Exception as exc:
                brokers_repo.update_connection(
                    app.state.db, app.state.vault, conn_id, uid, status="ERROR", last_error=f"OAuth exchange failed: {exc}"
                )
                raise HTTPException(status_code=502, detail=f"Token exchange failed: {exc}") from exc

            brokers_repo.save_ctrader_tokens(
                app.state.db,
                app.state.vault,
                conn_id,
                uid,
                pair.access_token,
                pair.refresh_token,
                pair.expires_at_utc,
            )
            safe_label = html.escape(str(conn["label"]))
            app_deep_link = f"zyphron://ctrader/callback?status=ok&conn_id={quote(str(conn_id))}"
            bot_username = str(getattr(app.state, "bot_username", "ZyphronTraderBot") or "ZyphronTraderBot")
            html_body = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>cTrader Authorized</title>
<style>body{{margin:0;background:#0b0e11;color:#edf1f7;font-family:Inter,system-ui,sans-serif;display:flex;align-items:center;justify-content:center;min-height:100vh;padding:24px}}
.card{{max-width:360px;background:#131722;border:1px solid #242936;border-radius:14px;padding:24px;text-align:center}}
.ok{{color:#089981;font-size:20px;font-weight:700;margin-bottom:8px}}
p{{color:#8a94a6;font-size:13px;line-height:1.5;margin:0 0 18px}}
.btns{{display:flex;flex-direction:column;gap:10px}}
.btn{{display:inline-block;background:#2962ff;color:#fff;text-decoration:none;padding:10px 18px;border-radius:8px;font-weight:600;font-size:13px}}
.btn-sec{{background:#1f2634;border:1px solid #39445a;color:#edf1f7}}</style>
</head><body><div class="card">
<div class="ok">✓ cTrader Authorized</div>
<p>Your OAuth tokens were encrypted and saved for <strong>{safe_label}</strong>. Return to Zyphron Trader or the Telegram Mini App to select your trading account.</p>
<div class="btns">
<a class="btn" href="{app_deep_link}">Open Zyphron Trader App</a>
<a class="btn btn-sec" href="https://t.me/{quote(bot_username)}">Return to @{html.escape(bot_username)}</a>
</div>
</div></body></html>"""
            return HTMLResponse(content=html_body, status_code=200)

        # Legacy single-admin .env OAuth flow REMOVED (token injection risk without signed state).
        raise HTTPException(status_code=400, detail="Missing OAuth state parameter")

    @app.get("/api/ctrader/auth-url")
    async def ctrader_auth_url(user: Annotated[dict, Depends(_require_jwt)]) -> dict[str, Any]:
        raise HTTPException(
            status_code=410,
            detail="Legacy OAuth endpoint removed; use /api/v2/brokers/ctrader/{conn_id}/auth-url",
        )

    @app.post("/tg/webhook")
    async def tg_webhook(
        request: Request,
        x_telegram_bot_api_secret_token: str | None = Header(default=None),
    ) -> dict[str, bool]:
        expected = cfg.TELEGRAM_WEBHOOK_SECRET
        if (
            not expected
            or not x_telegram_bot_api_secret_token
            or not secrets.compare_digest(x_telegram_bot_api_secret_token, expected)
        ):
            raise HTTPException(status_code=403, detail="Invalid webhook secret")

        bot: Bot | None = request.app.state.bot
        dp: Dispatcher | None = request.app.state.dp
        if bot is None or dp is None:
            raise HTTPException(status_code=503, detail="Bot not configured")

        payload = await request.json()
        update = Update.model_validate(payload, context={"bot": bot})
        await dp.feed_update(bot, update)
        return {"ok": True}

    @app.post("/api/auth/tma")
    async def auth_tma(body: TmaAuthRequest) -> dict[str, Any]:
        try:
            user = verify_telegram_init_data(
                body.init_data,
                cfg.TELEGRAM_BOT_TOKEN,
                admin_id,
                allow_public=bool(cfg.ALLOW_PUBLIC_USERS),
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        uid = int(user["id"])
        role = "admin" if user.get("is_admin") else "user"
        db_user = brokers_repo.upsert_user(
            app.state.db,
            uid,
            username=str(user.get("username") or ""),
            first_name=str(user.get("first_name") or ""),
            role=role,
            is_approved=True,
        )
        if not db_user.get("is_approved"):
            raise HTTPException(status_code=403, detail="Account pending admin approval")
        token = create_session_jwt(uid, jwt_secret, ttl_sec=86400, role=str(db_user["role"]))
        return {
            "access_token": token,
            "token_type": "bearer",
            "expires_in": 86400,
            "user": {
                "id": uid,
                "role": db_user["role"],
                "first_name": db_user.get("first_name") or "",
                "username": db_user.get("username") or "",
            },
        }

    @app.post("/api/auth/refresh")
    async def auth_refresh(user: Annotated[dict, Depends(_require_jwt)]) -> dict[str, Any]:
        uid = int(user["user_id"])
        role = str(user.get("role", "user"))
        token = create_session_jwt(uid, jwt_secret, ttl_sec=_ACCESS_JWT_TTL_SEC, role=role)
        return {"access_token": token, "token_type": "bearer", "expires_in": _ACCESS_JWT_TTL_SEC}

    @app.get("/api/auth/me")
    async def auth_me(user: Annotated[dict, Depends(_require_jwt)]) -> dict[str, Any]:
        uid = int(user["user_id"])
        db_user = brokers_repo.get_user(app.state.db, uid)
        if db_user is not None and not db_user.get("is_approved"):
            raise HTTPException(status_code=403, detail="Account disabled or pending approval")
        return {
            "user": {
                "id": uid,
                "role": str((db_user or {}).get("role") or user.get("role") or "user"),
                "first_name": str((db_user or {}).get("first_name") or ""),
                "username": str((db_user or {}).get("username") or ""),
            }
        }

    @app.post("/api/auth/tg-otp/start")
    async def auth_tg_otp_start(body: TgOtpStartRequest, request: Request) -> dict[str, Any]:
        client_ip = (
            request.headers.get("x-forwarded-for", "").split(",")[0].strip()
            or (request.client.host if request.client else "unknown")
        )
        now_mono = time.monotonic()
        buckets: dict[str, deque[float]] = getattr(app.state, "otp_rate_buckets", {})
        if len(buckets) > 2000:
            stale_ips = [ip for ip, dq in buckets.items() if not dq or (now_mono - dq[-1]) > _OTP_RATE_WINDOW_SEC]
            for ip in stale_ips:
                buckets.pop(ip, None)
        dq = buckets.setdefault(client_ip, deque())
        while dq and (now_mono - dq[0]) > _OTP_RATE_WINDOW_SEC:
            dq.popleft()
        if len(dq) >= _OTP_RATE_MAX_PER_IP:
            raise HTTPException(status_code=429, detail="Too many login requests. Please wait a few minutes.")
        dq.append(now_mono)
        app.state.otp_rate_buckets = buckets

        challenge_id = secrets.token_hex(16)
        poll_secret = generate_opaque_token(32)
        poll_hash = hash_auth_secret(poll_secret, jwt_secret)
        auth_sessions_repo.create_otp_challenge(
            app.state.db,
            challenge_id=challenge_id,
            poll_secret_hash=poll_hash,
            ttl_sec=_OTP_TTL_SEC,
            device_label=body.device_label,
        )
        bot_username = str(getattr(app.state, "bot_username", "ZyphronTraderBot") or "ZyphronTraderBot")
        return {
            "challenge_id": challenge_id,
            "poll_secret": poll_secret,
            "bot_url": f"https://t.me/{bot_username}?start=login_{challenge_id}",
            "bot_username": bot_username,
            "expires_in": _OTP_TTL_SEC,
        }

    @app.post("/api/auth/tg-otp/verify")
    async def auth_tg_otp_verify(body: TgOtpVerifyRequest) -> dict[str, Any]:
        cid = body.challenge_id.strip()
        psec = body.poll_secret.strip()
        code = body.code.strip()
        if not cid or not psec or len(code) != 6 or not code.isdigit():
            raise HTTPException(status_code=400, detail="Invalid verification payload")
        poll_hash = hash_auth_secret(psec, jwt_secret)
        code_hash = hash_auth_secret(code, jwt_secret)
        tg_uid, reason = auth_sessions_repo.verify_and_consume_otp(
            app.state.db,
            challenge_id=cid,
            poll_secret_hash=poll_hash,
            code_hash=code_hash,
        )
        if tg_uid is None:
            status_map = {
                "PENDING_BOT": 409,
                "TOO_MANY_ATTEMPTS": 429,
                "EXPIRED": 410,
                "CONSUMED": 410,
            }
            raise HTTPException(status_code=status_map.get(reason, 401), detail=f"OTP_{reason}")

        existing = brokers_repo.get_user(app.state.db, tg_uid)
        is_admin = bool(admin_id and tg_uid == admin_id)
        if existing is not None:
            role = "admin" if is_admin else str(existing.get("role") or "user")
            approved = bool(existing.get("is_approved")) or is_admin
        else:
            role = "admin" if is_admin else "user"
            approved = True if (is_admin or bool(cfg.ALLOW_PUBLIC_USERS)) else False
        db_user = brokers_repo.upsert_user(
            app.state.db,
            tg_uid,
            role=role,
            is_approved=approved,
        )
        if not db_user.get("is_approved"):
            raise HTTPException(status_code=403, detail="Account pending admin approval")

        refresh_raw = generate_opaque_token(32)
        refresh_hash = hash_auth_secret(refresh_raw, jwt_secret)
        auth_sessions_repo.create_session(
            app.state.db,
            user_id=tg_uid,
            refresh_hash=refresh_hash,
            ttl_sec=_SESSION_REFRESH_TTL_SEC,
            device_label=body.device_label,
            client_type="android",
        )
        access_token = create_session_jwt(tg_uid, jwt_secret, ttl_sec=_ACCESS_JWT_TTL_SEC, role=str(db_user["role"]))
        return {
            "access_token": access_token,
            "refresh_token": refresh_raw,
            "token_type": "bearer",
            "expires_in": _ACCESS_JWT_TTL_SEC,
            "refresh_expires_in": _SESSION_REFRESH_TTL_SEC,
            "user": {
                "id": tg_uid,
                "role": db_user["role"],
                "first_name": db_user.get("first_name") or "",
                "username": db_user.get("username") or "",
            },
        }

    @app.post("/api/auth/session/refresh")
    async def auth_session_refresh(body: SessionRefreshRequest) -> dict[str, Any]:
        raw_tok = body.refresh_token.strip()
        if len(raw_tok) < 20:
            raise HTTPException(status_code=401, detail="Invalid refresh token")
        old_hash = hash_auth_secret(raw_tok, jwt_secret)
        new_raw = generate_opaque_token(32)
        new_hash = hash_auth_secret(new_raw, jwt_secret)
        rotated, reason = auth_sessions_repo.rotate_session(
            app.state.db,
            old_refresh_hash=old_hash,
            new_refresh_hash=new_hash,
            ttl_sec=_SESSION_REFRESH_TTL_SEC,
        )
        if rotated is None:
            raise HTTPException(status_code=401, detail=f"SESSION_{reason}")
        uid = int(rotated["user_id"])
        db_user = brokers_repo.get_user(app.state.db, uid)
        if db_user is None or not db_user.get("is_approved"):
            auth_sessions_repo.revoke_all_user_sessions(app.state.db, uid)
            raise HTTPException(status_code=403, detail="Account disabled or pending approval")
        role = str(db_user.get("role") or "user")
        access_token = create_session_jwt(uid, jwt_secret, ttl_sec=_ACCESS_JWT_TTL_SEC, role=role)
        return {
            "access_token": access_token,
            "refresh_token": new_raw,
            "token_type": "bearer",
            "expires_in": _ACCESS_JWT_TTL_SEC,
            "refresh_expires_in": _SESSION_REFRESH_TTL_SEC,
            "user": {
                "id": uid,
                "role": role,
                "first_name": db_user.get("first_name") or "",
                "username": db_user.get("username") or "",
            },
        }

    @app.post("/api/auth/logout")
    async def auth_logout(body: LogoutRequest) -> dict[str, Any]:
        raw_tok = body.refresh_token.strip()
        revoked = False
        if raw_tok:
            revoked = auth_sessions_repo.revoke_session_by_hash(
                app.state.db,
                hash_auth_secret(raw_tok, jwt_secret),
            )
        return {"ok": True, "revoked": revoked}

    @app.get("/api/auth/sessions")
    async def list_auth_sessions(user: Annotated[dict, Depends(_require_jwt)]) -> dict[str, Any]:
        uid = int(user["user_id"])
        sessions = auth_sessions_repo.list_active_user_sessions(app.state.db, uid)
        return {"sessions": sessions}

    @app.delete("/api/auth/sessions/{session_id}")
    async def revoke_auth_session(session_id: str, user: Annotated[dict, Depends(_require_jwt)]) -> dict[str, Any]:
        uid = int(user["user_id"])
        ok = auth_sessions_repo.revoke_user_session_by_id(app.state.db, uid, session_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Session not found")
        return {"ok": True, "revoked_id": session_id}

    @app.post("/api/auth/sessions/revoke-all")
    async def revoke_all_auth_sessions(user: Annotated[dict, Depends(_require_jwt)]) -> dict[str, Any]:
        uid = int(user["user_id"])
        cnt = auth_sessions_repo.revoke_all_user_sessions(app.state.db, uid)
        return {"ok": True, "revoked_count": cnt}

    @app.get("/api/status")
    async def api_status(user: Annotated[dict, Depends(_require_jwt)]) -> dict[str, Any]:
        mds: MarketDataService = app.state.market_data
        u_adapter, u_fsm, _u_pb, u_ctrl, u_sess = app.state.resolve_user_context(user)
        oauth_days = (
            u_adapter.oauth_mgr.days_remaining()
            if isinstance(u_adapter, CTraderAdapter)
            else (OAuthTokenManager(app.state.db, cfg.PIP_ENV).days_remaining() if user.get("role") == "admin" else None)
        )
        acct_payload = (
            app.state.build_positions_payload(u_adapter)
            if callable(getattr(app.state, "build_positions_payload", None))
            else None
        )
        return {
            "env": u_sess.env if u_sess is not None else cfg.PIP_ENV,
            "mode": cfg.STRATEGY_MODE,
            "feed_source": getattr(u_adapter, "feed_source", getattr(app.state, "feed_source", "OFFLINE_CSV")),
            "ready": getattr(app.state, "ready", False),
            "regime": mds.regime_name,
            "last_price": mds.last_price(),
            "control": u_ctrl,
            "broker_connected": bool(getattr(u_adapter, "connected", False)) if u_adapter is not None else False,
            "reconciled": bool(getattr(u_adapter, "reconciled", False)) if u_adapter is not None else False,
            "trading_enabled": bool(u_fsm.trading_enabled) if u_fsm is not None else False,
            "open_positions_count": len(u_adapter.get_open_positions()) if u_adapter is not None else 0,
            "balance": acct_payload.get("balance") if (acct_payload and acct_payload.get("balance") is not None) else (u_adapter.get_balance() if (u_adapter is not None and hasattr(u_adapter, "get_balance")) else 0.0),
            "equity": acct_payload.get("equity") if (acct_payload and acct_payload.get("equity") is not None) else (u_adapter.get_equity() if u_adapter is not None else 0.0),
            "unrealized_pnl": acct_payload.get("unrealized_pnl", 0.0) if acct_payload else 0.0,
            "free_margin": acct_payload.get("free_margin") if acct_payload else None,
            "used_margin": acct_payload.get("used_margin") if acct_payload else None,
            "oauth_days_remaining": oauth_days,
            "user_id": int(user["user_id"]),
            "role": str(user.get("role", "user")),
            "active_broker": (
                {
                    "connection_id": u_sess.connection_id,
                    "broker_type": u_sess.broker_type,
                    "label": u_sess.label,
                    "account_id": u_sess.account_id,
                    "env": u_sess.env,
                    "market_type": u_sess.market_type,
                }
                if u_sess is not None
                else None
            ),
            "market_status": _compute_market_status(
                datetime.now(timezone.utc),
                last_tick_ts_ms=(mds.live_quotes.get("XAUUSD", (0.0, 0.0, 0))[2] or None),
            ),
            "v5_structure": app.state.v5_status_by_symbol.get("XAUUSD"),
            "tf_equity_guards": {
                tf_g: {
                    "min_live_equity_usd": evaluate_tf_equity_viability(
                        tf_g,
                        float(acct_payload.get("equity") if (acct_payload and acct_payload.get("equity") is not None) else (u_adapter.get_equity() if u_adapter is not None else 0.0)),
                        graduated=(tf_g in DEFAULT_LIVE_ELIGIBLE_TFS),
                        min_map=getattr(cfg, "TF_MIN_LIVE_EQUITY_USD", None),
                    )[2],
                    "effective_mode": evaluate_tf_equity_viability(
                        tf_g,
                        float(acct_payload.get("equity") if (acct_payload and acct_payload.get("equity") is not None) else (u_adapter.get_equity() if u_adapter is not None else 0.0)),
                        graduated=(tf_g in DEFAULT_LIVE_ELIGIBLE_TFS),
                        min_map=getattr(cfg, "TF_MIN_LIVE_EQUITY_USD", None),
                    )[1],
                }
                for tf_g in ("5m", "15m", "30m", "1H", "4H")
            },
        }

    _hist_backfill_locks: dict[tuple[str, str], asyncio.Lock] = {}
    _hist_lookback_ms: dict[str, int] = {
        "1m": 3 * 86_400_000,
        "5m": 7 * 86_400_000,
        "15m": 21 * 86_400_000,
        "30m": 45 * 86_400_000,
        "1H": 90 * 86_400_000,
        "4H": 240 * 86_400_000,
        "1D": 730 * 86_400_000,
        "1W": 1825 * 86_400_000,
        "1M": 3650 * 86_400_000,
    }

    @app.get("/api/candles")
    async def api_candles(
        _user: Annotated[dict, Depends(_require_jwt)],
        tf: str = Query(default="15m"),
        limit: int = Query(default=500, ge=10, le=2000),
        symbol: str = Query(default="XAUUSD"),
        before: int | None = Query(default=None),
    ) -> dict[str, Any]:
        from api.market_data import normalize_tf as _norm_tf

        mds: MarketDataService = app.state.market_data
        sym_u = (symbol or mds.symbol).upper()
        req_tf = _norm_tf(tf)
        u_adapter, _, _, _, _ = app.state.resolve_user_context(_user)
        adapter = u_adapter if isinstance(u_adapter, CTraderAdapter) else getattr(app.state, "adapter", None)
        can_bf = bool(
            isinstance(adapter, CTraderAdapter)
            and adapter.connected
            and (sym_u in adapter.symbol_specs or sym_u in adapter.available_symbols)
        )
        if can_bf and req_tf not in ("10s", "30s") and not mds.is_history_exhausted(sym_u, req_tf):
            existing = mds.bars_by_symbol_tf.get(sym_u, {}).get(req_tf, [])
            if before is None:
                need_bf = len(existing) < min(limit, 260)
            else:
                older_count = sum(1 for b in existing if int(b.ts_ms // 1000) < before)
                need_bf = older_count < limit
            if need_bf and len(existing) < 12_000:
                lock = _hist_backfill_locks.setdefault((sym_u, req_tf), asyncio.Lock())
                async with lock:
                    existing = mds.bars_by_symbol_tf.get(sym_u, {}).get(req_tf, [])
                    still_need = (
                        len(existing) < min(limit, 260)
                        if before is None
                        else sum(1 for b in existing if int(b.ts_ms // 1000) < before) < limit
                    )
                    if still_need and not mds.is_history_exhausted(sym_u, req_tf):
                        win_ms = _hist_lookback_ms.get(req_tf, 30 * 86_400_000)
                        now_ms = int(time.time() * 1000)
                        if existing:
                            oldest_ms = existing[0].ts_ms
                            to_ms = min(oldest_ms, before * 1000) if before is not None else oldest_ms
                        else:
                            to_ms = before * 1000 if before is not None else now_ms
                        from_ms = max(0, to_ms - win_ms)
                        try:
                            fetched = await adapter.fetch_historical_trendbars(sym_u, req_tf, from_ms, to_ms)
                            added = mds.merge_historical_bars(sym_u, req_tf, fetched, max_keep=12_000)
                            if added == 0:
                                # One deeper jump retry if immediate window hit a weekend/empty gap
                                retry_from = max(0, from_ms - win_ms)
                                fetched2 = await adapter.fetch_historical_trendbars(sym_u, req_tf, retry_from, from_ms)
                                added2 = mds.merge_historical_bars(sym_u, req_tf, fetched2, max_keep=12_000)
                                if added2 == 0:
                                    mds.mark_history_exhausted(sym_u, req_tf)
                        except Exception as exc:
                            logger.warning("On-demand backfill %s %s failed: %s", sym_u, req_tf, exc)
        return mds.get_candles_payload(tf=tf, limit=limit, symbol=symbol, before=before, can_backfill=can_bf)

    @app.get("/api/mtf")
    async def api_mtf(_user: Annotated[dict, Depends(_require_jwt)]) -> dict[str, Any]:
        mds: MarketDataService = app.state.market_data
        return mds.get_mtf_payload()

    @app.get("/api/stats")
    async def api_stats(user: Annotated[dict, Depends(_require_jwt)]) -> dict[str, Any]:
        u_adapter, _fsm, _pb, _ctrl, u_sess = app.state.resolve_user_context(user)
        cur_eq = float(u_adapter.get_equity() or 0.0) if (u_adapter is not None and hasattr(u_adapter, "get_equity")) else 0.0
        if u_sess is not None and u_sess.connection_id is not None:
            uid = int(user["user_id"])
            rows = [r for r in brokers_repo.list_user_executions(app.state.db, uid, limit=500) if int(r.get("is_closing", 0)) == 1]
            net_sum = sum(float(r.get("net_profit") or 0.0) for r in rows)
            start_eq = max(0.0, cur_eq - net_sum) if cur_eq > 0 else 0.0
            st = _compute_ledger_stats(rows, starting_equity=start_eq)
            return {"source": "USER_BROKER_LEDGER", **st, "ob_trades": 0, "x123_trades": 0}
        if cfg.PIP_ENV in ("DEMO", "LIVE") and isinstance(u_adapter, CTraderAdapter):
            with app.state.db.read() as c:
                rows = c.execute(
                    "SELECT broker_deal_id, position_group_id, client_order_id, net_profit, commission, exec_ts_ms FROM executions WHERE is_closing = 1"
                ).fetchall()
            net_sum = sum(float(r["net_profit"] or 0.0) for r in rows)
            start_eq = max(0.0, cur_eq - net_sum) if cur_eq > 0 else 0.0
            st = _compute_ledger_stats(rows, starting_equity=start_eq)
            return {"source": "BROKER_LEDGER", **st, "ob_trades": 0, "x123_trades": 0}
        return {
            "source": "BROKER_LEDGER_EMPTY",
            "total_trades": 0,
            "wins": 0,
            "losses": 0,
            "win_rate_pct": 0.0,
            "profit_factor": None,
            "net_profit": 0.0,
            "commission": 0.0,
            "max_abs_dd": 0.0,
            "max_pct_dd": 0.0,
            "ob_trades": 0,
            "x123_trades": 0,
        }

    @app.get("/api/journal")
    async def api_journal(
        user: Annotated[dict, Depends(_require_jwt)],
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        closing_only: bool = Query(default=True),
    ) -> dict[str, Any]:
        u_adapter, _fsm, _pb, _ctrl, u_sess = app.state.resolve_user_context(user)
        if u_sess is not None and u_sess.connection_id is not None:
            uid_j = int(user["user_id"])
            total = brokers_repo.count_user_executions(app.state.db, uid_j, closing_only=closing_only)
            rows = brokers_repo.list_user_executions(app.state.db, uid_j, limit=limit, offset=offset, closing_only=closing_only)
            trades = [
                {
                    "direction": "LONG" if str(r.get("trade_side", "")).upper() == "BUY" else "SHORT",
                    "setup": str(r.get("exec_type") or "BROKER"),
                    "symbol": str(r.get("symbol") or ""),
                    "client_order_id": str(r.get("client_order_id") or ""),
                    "volume_cents": int(r.get("volume_cents") or 0),
                    "is_closing": bool(r.get("is_closing", 0)),
                    "gross_pl": round(float(r.get("gross_profit", 0.0)), 2),
                    "commission": round(float(r.get("commission", 0.0)), 2),
                    "net_profit": round(float(r.get("net_profit", 0.0)), 2),
                    "net_pl": round(float(r.get("net_profit", 0.0)), 2),
                    "r": None,
                    "exec_price": float(r.get("exec_price", 0.0)),
                    "exec_ts_ms": int(r.get("exec_ts_ms", 0)),
                }
                for r in rows
            ]
            return {
                "source": "USER_BROKER_LEDGER",
                "total": total,
                "limit": limit,
                "offset": offset,
                "has_more": (offset + len(trades)) < total,
                "trades": trades,
            }
        if cfg.PIP_ENV in ("DEMO", "LIVE") and (isinstance(u_adapter, CTraderAdapter) or repo.count_executions(app.state.db, closing_only=closing_only) > 0):
            total = repo.count_executions(app.state.db, closing_only=closing_only)
            rows = repo.get_recent_executions(app.state.db, limit=limit, offset=offset, closing_only=closing_only)
            trades = [
                {
                    "direction": "LONG" if str(r.get("trade_side", "")).upper() == "BUY" else "SHORT",
                    "setup": str(r.get("exec_type") or "BROKER"),
                    "symbol": str(r.get("symbol") or "XAUUSD"),
                    "client_order_id": str(r.get("client_order_id") or ""),
                    "volume_cents": int(r.get("volume_cents") or 0),
                    "is_closing": bool(r.get("is_closing", 0)),
                    "gross_pl": round(float(r.get("gross_profit", 0.0)), 2),
                    "commission": round(float(r.get("commission", 0.0)), 2),
                    "net_profit": round(float(r.get("net_profit", 0.0)), 2),
                    "net_pl": round(float(r.get("net_profit", 0.0)), 2),
                    "r": None,
                    "exec_price": float(r.get("exec_price", 0.0)),
                    "exec_ts_ms": int(r.get("exec_ts_ms", 0)),
                }
                for r in rows
            ]
            return {
                "source": "BROKER_LEDGER",
                "total": total,
                "limit": limit,
                "offset": offset,
                "has_more": (offset + len(trades)) < total,
                "trades": trades,
            }
        return {
            "source": "BROKER_LEDGER_EMPTY",
            "total": 0,
            "limit": limit,
            "offset": offset,
            "has_more": False,
            "trades": [],
        }

    @app.get("/api/calendar")
    async def api_calendar(_user: Annotated[dict, Depends(_require_jwt)], limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
        now_sec = int(datetime.now(timezone.utc).timestamp())
        with app.state.db.read() as c:
            rows = c.execute(
                "SELECT event_uid, name, currency, impact, tier, release_at_utc, forecast, actual "
                "FROM economic_events WHERE release_at_utc >= ? ORDER BY release_at_utc ASC LIMIT ?",
                (now_sec - 3600, limit),
            ).fetchall()
            if not rows:
                rows = c.execute(
                    "SELECT event_uid, name, currency, impact, tier, release_at_utc, forecast, actual "
                    "FROM economic_events ORDER BY release_at_utc DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return {"events": [dict(r) for r in rows]}

    @app.post("/api/control/pause")
    async def api_toggle_pause(user: Annotated[dict, Depends(_require_jwt)]) -> dict[str, Any]:
        uid = int(user["user_id"])
        _, _, _, u_ctrl, u_sess = app.state.resolve_user_context(user)
        u_ctrl["paused"] = not bool(u_ctrl.get("paused", False))
        if u_sess is not None and u_sess.connection_id is not None:
            app.state.session_manager.set_control_state(uid, u_ctrl)
        elif user.get("role") == "admin":
            repo.set_state(app.state.db, "control_state", app.state.control_state)
        else:
            app.state.session_manager.set_control_state(uid, u_ctrl)
        return dict(u_ctrl)

    @app.post("/api/control/shadow")
    async def api_toggle_shadow(user: Annotated[dict, Depends(_require_jwt)]) -> dict[str, Any]:
        uid = int(user["user_id"])
        _, _, _, u_ctrl, u_sess = app.state.resolve_user_context(user)
        u_ctrl["shadow"] = not bool(u_ctrl.get("shadow", False))
        if u_sess is not None and u_sess.connection_id is not None:
            app.state.session_manager.set_control_state(uid, u_ctrl)
        elif user.get("role") == "admin":
            repo.set_state(app.state.db, "control_state", app.state.control_state)
        else:
            app.state.session_manager.set_control_state(uid, u_ctrl)
        return dict(u_ctrl)

    @app.post("/api/control/auto-trade")
    async def api_toggle_auto_trade(user: Annotated[dict, Depends(_require_jwt)]) -> dict[str, Any]:
        uid = int(user["user_id"])
        _, _, _, u_ctrl, u_sess = app.state.resolve_user_context(user)
        u_ctrl["auto_trade"] = not bool(u_ctrl.get("auto_trade", False))
        u_ctrl["auto_trade_explicit"] = True
        if u_sess is not None and u_sess.connection_id is not None:
            app.state.session_manager.set_control_state(uid, u_ctrl)
        elif user.get("role") == "admin":
            repo.set_state(app.state.db, "control_state", app.state.control_state)
        else:
            app.state.session_manager.set_control_state(uid, u_ctrl)
        return dict(u_ctrl)

    @app.post("/api/control/scalp-trade")
    async def api_toggle_scalp_trade(user: Annotated[dict, Depends(_require_jwt)]) -> dict[str, Any]:
        uid = int(user["user_id"])
        _, _, _, u_ctrl, u_sess = app.state.resolve_user_context(user)
        u_ctrl["scalp_trade"] = not bool(u_ctrl.get("scalp_trade", cfg.SCALP_TRADE_ENABLED))
        if u_sess is not None and u_sess.connection_id is not None:
            app.state.session_manager.set_control_state(uid, u_ctrl)
        elif user.get("role") == "admin":
            repo.set_state(app.state.db, "control_state", app.state.control_state)
        else:
            app.state.session_manager.set_control_state(uid, u_ctrl)
        return dict(u_ctrl)

    @app.post("/api/control/auto-be")
    async def api_toggle_auto_be(user: Annotated[dict, Depends(_require_jwt)]) -> dict[str, Any]:
        uid = int(user["user_id"])
        _, _, _, u_ctrl, u_sess = app.state.resolve_user_context(user)
        u_ctrl["auto_be"] = not bool(u_ctrl.get("auto_be", True))
        if u_sess is not None and u_sess.connection_id is not None:
            app.state.session_manager.set_control_state(uid, u_ctrl)
        elif user.get("role") == "admin":
            repo.set_state(app.state.db, "control_state", app.state.control_state)
        else:
            app.state.session_manager.set_control_state(uid, u_ctrl)
        return dict(u_ctrl)

    @app.post("/api/control/trailing")
    async def api_toggle_trailing(user: Annotated[dict, Depends(_require_jwt)]) -> dict[str, Any]:
        uid = int(user["user_id"])
        _, _, _, u_ctrl, u_sess = app.state.resolve_user_context(user)
        u_ctrl["trailing_sl"] = not bool(u_ctrl.get("trailing_sl", False))
        if u_sess is not None and u_sess.connection_id is not None:
            app.state.session_manager.set_control_state(uid, u_ctrl)
        elif user.get("role") == "admin":
            repo.set_state(app.state.db, "control_state", app.state.control_state)
        else:
            app.state.session_manager.set_control_state(uid, u_ctrl)
        return dict(u_ctrl)

    @app.websocket("/ws/live")
    async def ws_live(websocket: WebSocket, token: str = "") -> None:
        try:
            claims = verify_session_jwt(token, jwt_secret, admin_id=None)
        except (jwt.InvalidTokenError, PermissionError, ValueError):
            await websocket.close(code=4401)
            return
        uid = int(claims["user_id"])
        await websocket.accept()
        ws_hub: WebSocketHub = app.state.ws_hub
        ws_hub.register(websocket, user_id=uid)
        try:
            ok = await ws_hub.send_to(websocket, {"type": "hello", "env": cfg.PIP_ENV, "user_id": uid})
            while ok and websocket in ws_hub.clients:
                await asyncio.sleep(10)
                if websocket not in ws_hub.clients:
                    break
                ok = await ws_hub.send_to(websocket, {"type": "ping"})
        except WebSocketDisconnect:
            return
        except Exception:
            return
        finally:
            ws_hub.unregister(websocket)

    app.include_router(create_v2_router(_require_jwt))
    app.include_router(create_predictive_router(_require_jwt))
    app.include_router(create_brokers_router(_require_jwt))
    app.include_router(create_license_router(_require_jwt))

    return app


app = create_app()
