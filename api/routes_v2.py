"""FastAPI v2 routes for Dashboard v2: Watchlist, Drawings, Preferences, Strategies, Quick-Order, Positions."""

import contextlib
import dataclasses
import secrets
from collections import defaultdict, deque
from datetime import datetime, timezone
import time
from typing import Annotated, Any, Callable, Literal, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from api.ws_hub import WebSocketHub
from brokers.base import OrderRequest
from brokers.ctrader_scaling import calc_protocol_volume_cents
from config.settings import load_strategies_yaml
from core.execution_fsm import make_client_order_id
from core.execution_service import (
    check_proposal_price_drift,
    resolve_entry_reference_price,
    resolve_exit_reference_price,
)
from core.microstructure import check_rollover_blackout, check_spread_guard
from core.models import Signal
from core.portfolio_promoter import WalkForwardReport, evaluate_promotion
from core.portfolio_risk import OpenExposure, PortfolioRiskManager, compute_real_be_buffer, is_position_risk_free
from core.risk_calculator import (
    classify_symbol_category,
    compute_fx_quote_to_acct,
    compute_trade_preview,
    get_symbol_meta,
    is_crypto_symbol,
    validate_sl_tp,
)
from core.risk_engine import RiskEngine
from core.risk_service import UnifiedRiskRequest, evaluate_unified_order_risk
from core.sessions import classify as classify_session, weekend_guard_stage
from fundamental.macro_scorer import evaluate_news_guard
from fundamental.models import EconomicEvent
from storage import brokers_repo, experiment_repo, quant_repo, repositories as repo
from storage.drawings_repo import (
    DrawingCreate,
    DrawingPatch,
    DrawingsRepository,
    ShadowSignalCreate,
    UiPreferencesModel,
)

WATCHLIST_GROUPS: list[dict[str, Any]] = [
    {
        "name": "Metals",
        "items": [
            {"symbol": "XAUUSD", "description": "Gold vs US Dollar", "digits": 2},
            {"symbol": "XAGUSD", "description": "Silver vs US Dollar", "digits": 3},
        ],
    },
    {
        "name": "Forex",
        "items": [
            {"symbol": "EURUSD", "description": "Euro / US Dollar", "digits": 5},
            {"symbol": "GBPUSD", "description": "British Pound / US Dollar", "digits": 5},
            {"symbol": "USDJPY", "description": "US Dollar / Japanese Yen", "digits": 3},
        ],
    },
]

CRYPTO_WATCHLIST_GROUP: dict[str, Any] = {
    "name": "Crypto",
    "items": [
        {"symbol": "PAXGUSDT", "description": "PAX Gold / USDT", "digits": 2},
        {"symbol": "BTCUSDT", "description": "Bitcoin / USDT", "digits": 2},
        {"symbol": "ETHUSDT", "description": "Ethereum / USDT", "digits": 2},
        {"symbol": "SOLUSDT", "description": "Solana / USDT", "digits": 2},
    ],
}

_DEFAULT_CATALOG: dict[str, dict[str, Any]] = {
    "PIP_UNIFIED": {"name": "PIP Core Unified Master Ensemble", "family": "UNIFIED", "mode": "SHADOW", "wfe": 0.0, "oos_trades": 0, "mc95_dd_pct": 0.0, "timeframes": ["15m"], "regimes": ["TRENDING", "RANGING", "HIGH_VOL_BREAKOUT"]},
    "TREND_PULLBACK_LIMIT": {"name": "Trend Pullback Limit (XAUUSD 15m)", "family": "SINGLE_ENGINE", "mode": "SHADOW", "wfe": 0.0, "oos_trades": 0, "mc95_dd_pct": 0.0, "timeframes": ["15m"], "regimes": ["TRENDING"]},
    "SESSION_BREAKOUT_RETEST": {"name": "Session Range Breakout-Retest (XAUUSD 15m)", "family": "SINGLE_ENGINE", "mode": "SHADOW", "wfe": 0.0, "oos_trades": 0, "mc95_dd_pct": 0.0, "timeframes": ["15m"], "regimes": ["TRENDING", "HIGH_VOL_BREAKOUT"]},
    "S1": {"name": "PIP 5.3 SMC OB/123", "family": "CORE", "mode": "OFF", "wfe": 0.0, "oos_trades": 0, "mc95_dd_pct": 0.0},
    "S2": {"name": "Asian Range Breakout", "family": "CORE", "mode": "OFF", "wfe": 0.0, "oos_trades": 0, "mc95_dd_pct": 0.0},
    "S3": {"name": "Bollinger/Sweep Mean Reversion", "family": "CORE", "mode": "OFF", "wfe": 0.0, "oos_trades": 0, "mc95_dd_pct": 0.0},
    "S4": {"name": "Trend Pullback Momentum", "family": "CORE", "mode": "OFF", "wfe": 0.0, "oos_trades": 0, "mc95_dd_pct": 0.0},
}


def _enforce_live_graduation_gate(
    request: Request,
    *,
    effective_env: str,
    adapter: Any,
    is_shadow: bool = False,
) -> None:
    """Enforce server-side Graduation Gate on ALL LIVE orders (auto, manual, pending, proposal)."""
    if effective_env != "LIVE" or is_shadow:
        return
    from scripts.live_readiness_check import evaluate_readiness

    cfg = request.app.state.settings
    db = request.app.state.db
    macro = getattr(request.app.state, "macro_snapshot", None) or {}
    rep = evaluate_readiness(cfg=cfg, db=db, adapter=adapter, macro_snapshot=macro, env_override="LIVE")
    if not rep.get("ready_for_micro_live"):
        failed = ", ".join(rep.get("failed_gate_ids") or [g["id"] for g in rep["gates"] if not g["passed"]])
        raise HTTPException(
            status_code=403,
            detail=f"GRADUATION_GATE_LOCKED: {failed}",
        )


class StrategyModePatch(BaseModel):
    mode: Literal["OFF", "SHADOW", "LIVE"]
    force_override: bool = False
    reason: str = ""


class QuickOrderRequest(BaseModel):
    symbol: str = Field(min_length=3, max_length=20)
    direction: Literal["BUY", "SELL"]
    sizing_mode: Literal["RISK_PCT", "LOTS"] = "RISK_PCT"
    risk_pct: float = Field(default=0.25, gt=0.0, le=5.0)
    lots: Optional[float] = Field(default=None, gt=0.0, le=100.0)
    sl_price: float = Field(gt=0.0)
    tp1_price: Optional[float] = Field(default=None, gt=0.0)
    tp2_price: Optional[float] = Field(default=None, gt=0.0)
    confirm_token: str = Field(default="", min_length=1)


class ConfirmTokenStore:
    """Single-use, 60-second server-side order confirmation tokens bound to (user_id, symbol, direction, sl_price)."""

    def __init__(self, ttl_sec: float = 60.0) -> None:
        self.ttl_sec = float(ttl_sec)
        self._tokens: dict[str, tuple[int, str, str, float, float]] = {}

    def issue(self, user_id: int, symbol: str, direction: str, sl_price: float, now: float | None = None) -> str:
        t = time.monotonic() if now is None else float(now)
        self._prune(t)
        tok = secrets.token_urlsafe(18)
        self._tokens[tok] = (int(user_id), symbol.upper(), direction.upper(), round(float(sl_price), 6), t + self.ttl_sec)
        return tok

    def consume(self, token: str, user_id: int, symbol: str, direction: str, sl_price: float, now: float | None = None) -> bool:
        if not token:
            return False
        t = time.monotonic() if now is None else float(now)
        rec = self._tokens.get(token)
        if rec is None:
            return False
        u_id, sym, d, sl, exp = rec
        if t > exp:
            self._tokens.pop(token, None)
            return False
        if u_id != int(user_id) or sym != symbol.upper() or d != direction.upper() or abs(sl - round(float(sl_price), 6)) > 1e-4:
            return False
        self._tokens.pop(token, None)
        return True

    def _prune(self, now: float) -> None:
        expired = [k for k, v in self._tokens.items() if now > v[4]]
        for k in expired:
            self._tokens.pop(k, None)


class OrderRateLimiter:
    """Per-user sliding-window rate limiter for order endpoints (max 10 req / 60s)."""

    def __init__(self, max_requests: int = 10, window_sec: float = 60.0) -> None:
        self.max_requests = int(max_requests)
        self.window_sec = float(window_sec)
        self._hits: dict[int, deque[float]] = defaultdict(deque)

    def check(self, user_id: int, now: float | None = None) -> bool:
        t = time.monotonic() if now is None else float(now)
        q = self._hits[int(user_id)]
        cutoff = t - self.window_sec
        while q and q[0] < cutoff:
            q.popleft()
        if len(q) >= self.max_requests:
            return False
        q.append(t)
        return True


class PropGuardUnlockRequest(BaseModel):
    reason: str = Field(default="", max_length=240)
    force_peak_reset: bool = False


class FlattenRequest(BaseModel):
    confirm_token: str = Field(min_length=1)


class ProposalExecuteRequest(BaseModel):
    lots: float = Field(default=0.01, gt=0.0, le=100.0)


class PositionSltpPatch(BaseModel):
    stop_loss: Optional[float] = Field(default=None, gt=0.0)
    take_profit: Optional[float] = Field(default=None, gt=0.0)
    clear_sl: bool = False
    clear_tp: bool = False


class PendingOrderRequest(BaseModel):
    symbol: str = Field(min_length=3, max_length=20)
    direction: Literal["BUY", "SELL"]
    order_type: Literal["LIMIT", "STOP"]
    lots: float = Field(default=0.01, gt=0.0, le=100.0)
    target_price: float = Field(gt=0.0)
    sl_price: Optional[float] = Field(default=None, gt=0.0)
    tp_price: Optional[float] = Field(default=None, gt=0.0)


class TradePreviewRequest(BaseModel):
    symbol: str = Field(min_length=3, max_length=20)
    direction: Literal["BUY", "SELL"]
    sizing_mode: Literal["RISK_PCT", "LOTS"] = "RISK_PCT"
    risk_pct: float = Field(default=0.5, gt=0.0, le=5.0)
    lots: Optional[float] = Field(default=None, gt=0.0, le=100.0)
    entry_price: Optional[float] = Field(default=None, gt=0.0)
    sl_price: float = Field(gt=0.0)
    tp_price: Optional[float] = Field(default=None, gt=0.0)


def _count_closed_trades(db: Any, uid: int, sess: Any) -> int:
    if sess is not None and sess.connection_id is not None:
        execs = brokers_repo.list_user_executions(db, uid, limit=10_000)
        return sum(1 for r in execs if int(r.get("is_closing", 0)) == 1)
    with db.read() as c:
        return int(c.execute("SELECT COUNT(*) FROM executions WHERE is_closing = 1").fetchone()[0])


async def _broadcast_user_positions(request: Request, uid: int, adapter: Any, is_admin: bool) -> None:
    broadcast_user = getattr(request.app.state, "broadcast_positions_for_user", None)
    if callable(broadcast_user):
        await broadcast_user(uid, adapter)
    elif is_admin:
        broadcast_pos = getattr(request.app.state, "broadcast_positions", None)
        if callable(broadcast_pos):
            await broadcast_pos()


def _load_strategy_catalog(request: Request) -> list[dict[str, Any]]:
    """Combine StrategyRegistry (if loaded), strategies.yaml, and persisted runtime_state overrides."""
    items_by_id: dict[str, dict[str, Any]] = {
        sid: {"id": sid, **meta, "max_corr_live": 0.0, "drift_status": "OK", "evaluated": False}
        for sid, meta in _DEFAULT_CATALOG.items()
    }

    with contextlib.suppress(Exception):
        y = load_strategies_yaml("config/strategies.yaml")
        for sid, meta in (y.get("catalog_v2") or {}).items():
            cur = items_by_id.get(sid, {"id": sid, "wfe": 0.0, "oos_trades": 0, "mc95_dd_pct": 0.0, "max_corr_live": 0.0, "drift_status": "OK"})
            cur.update({
                "id": sid,
                "name": meta.get("name", cur.get("name", sid)),
                "family": meta.get("family", cur.get("family", "CORE")),
                "mode": meta.get("mode", cur.get("mode", "SHADOW")),
                "timeframes": meta.get("timeframes", []),
                "regimes": meta.get("regimes", []),
            })
            items_by_id[sid] = cur

    # Override from StrategyRegistry if WO-02 is present
    with contextlib.suppress(ImportError):
        import core.strategies.catalog  # noqa: F401
        from core.strategies.registry import StrategyRegistry

        for meta in StrategyRegistry.all_meta():
            cur = items_by_id.get(meta.strategy_id, {"id": meta.strategy_id, "wfe": 0.0, "oos_trades": 0, "mc95_dd_pct": 0.0, "max_corr_live": 0.0, "drift_status": "OK"})
            cur.update({
                "id": meta.strategy_id,
                "name": meta.name,
                "family": meta.family,
                "mode": cur.get("mode", meta.default_mode),
                "timeframes": list(meta.timeframes),
                "regimes": list(meta.allowed_regimes),
            })
            items_by_id[meta.strategy_id] = cur

    # Persisted mode & WF metrics overrides in SQLite runtime_state
    db = request.app.state.db
    mode_overrides = repo.get_state(db, "strategy_modes", {})
    wf_metrics = repo.get_state(db, "strategy_wf_metrics", {})
    if isinstance(mode_overrides, dict):
        for sid, m in mode_overrides.items():
            if sid in items_by_id and m in ("OFF", "SHADOW", "LIVE"):
                items_by_id[sid]["mode"] = m
    if isinstance(wf_metrics, dict):
        for sid, wm in wf_metrics.items():
            if sid in items_by_id and isinstance(wm, dict):
                items_by_id[sid].update(wm)
                items_by_id[sid]["evaluated"] = True

    # Include Autonomous Synthesized Strategies from SQLite
    with contextlib.suppress(Exception):
        for syn in quant_repo.list_synthesized_strategies(db):
            sid = str(syn["strategy_id"])
            genome = syn.get("genome") or {}
            items_by_id[sid] = {
                "id": sid,
                "name": str(syn["name"]),
                "family": "SYNTHESIZED",
                "mode": str(syn.get("mode", "SHADOW")),
                "wfe": float(syn.get("wfe", 0.0)),
                "oos_trades": int(syn.get("oos_trades", 0)),
                "mc95_dd_pct": float(syn.get("mc95_dd_pct", 0.0)),
                "oos_net_profit": float(syn.get("oos_return_pct", 0.0)),
                "profit_factor": float(syn.get("profit_factor", 0.0)),
                "survival_rate_pct": float(syn.get("survival_rate_pct", 0.0)),
                "max_corr_live": 0.0,
                "drift_status": "OK",
                "evaluated": True,
                "synthesized": True,
                "rules": genome.get("rules", []),
                "timeframes": [str(syn.get("timeframe", "15m"))],
                "regimes": list(genome.get("allowed_regimes", [])),
            }

    # Compute eligible_for_live
    out: list[dict[str, Any]] = []
    def _sort_key(s: str) -> tuple[int, int, str]:
        if s == "PIP_UNIFIED":
            return (-1, 0, s)
        if s.startswith("S") and s[1:].isdigit():
            return (0, int(s[1:]), s)
        return (1, 999, s)

    for sid in sorted(items_by_id.keys(), key=_sort_key):
        it = items_by_id[sid]
        if sid == "PIP_UNIFIED":
            it["eligible_for_live"] = True
            it["evaluated"] = True
            it["promotion_override"] = False
            out.append(it)
            continue
        wf = WalkForwardReport(
            wfe=float(it.get("wfe", 0.0)),
            oos_net_profit=float(it.get("oos_net_profit", 100.0 if it.get("wfe", 0.0) >= 0.5 else 0.0)),
            mc_95_max_dd_pct=float(it.get("mc95_dd_pct", 0.0)),
            oos_trades=int(it.get("oos_trades", 0)),
        )
        dec = evaluate_promotion(
            sid,
            wf,
            live_returns_matrix={},
            active_live_count=0,
            max_live_allowed=8,
        )
        it["eligible_for_live"] = dec.approved and float(it.get("max_corr_live", 0.0)) < 0.35
        it["promotion_override"] = bool(it.get("mode") == "LIVE" and not it["eligible_for_live"])
        out.append(it)
    return out


def _resolve_ctx(request: Request, user: dict[str, Any]) -> tuple[Any, Any, Any, dict[str, Any], Any]:
    resolver = getattr(request.app.state, "resolve_user_context", None)
    if callable(resolver):
        return resolver(user)
    return (
        getattr(request.app.state, "adapter", None),
        getattr(request.app.state, "fsm", None),
        getattr(request.app.state, "prop_breaker", None),
        getattr(request.app.state, "control_state", {}),
        None,
    )


def create_v2_router(require_jwt: Callable[..., dict]) -> APIRouter:
    router = APIRouter(prefix="/api/v2")

    @router.get("/legal")
    async def get_legal_and_faq() -> dict[str, Any]:
        """Public Risk Disclosure, Terms, Privacy & FAQ for Zyphron Trader."""
        return {
            "brand": "Zyphron Trader",
            "version": "2.0.1",
            "risk_disclosure": {
                "fa": "معاملات فارکس، طلا و رمزارز با اهرم دارای ریسک بالای از دست رفتن تمام یا بخشی از سرمایه است. عملکرد گذشته و بکتست تضمین‌کننده سود آینده نیست. این سامانه مشاوره سرمایه‌گذاری ارائه نمی‌دهد.",
                "en": "Leveraged trading in FX, Gold, and Crypto carries a high risk of loss. Past performance and backtests do not guarantee future results. This software does not constitute financial advice.",
            },
            "terms": {
                "fa": "استفاده از Zyphron Trader به معنای پذیرش کامل مسئولیت تصمیم‌های معاملاتی، بررسی صحت اتصال بروکر و رعایت سقف ریسک شخصی است.",
                "en": "Using Zyphron Trader implies full user responsibility for all trading decisions, broker connectivity verification, and personal risk limits.",
            },
            "privacy": {
                "fa": "کلیدهای API و توکن‌های OAuth با رمزنگاری سمت سرور ذخیره می‌شوند و فقط برای اتصال حساب شخصی کاربر استفاده می‌گردند.",
                "en": "API keys and OAuth tokens are encrypted at rest and used strictly to connect the authenticated user's own broker account.",
            },
            "faq": [
                {
                    "q_fa": "چرا معامله خودکار در حالت پیش‌فرض خاموش است؟",
                    "a_fa": "برای ایمنی سرمایه، پیش‌فرض سامانه auto_trade=False و shadow=True است تا فقط با تأیید آگاهانه کاربر فعال شود.",
                    "q_en": "Why is auto-trading disabled by default?",
                    "a_en": "For capital safety, auto_trade defaults to False and shadow to True until explicitly enabled by the user.",
                },
                {
                    "q_fa": "گیت Graduation چه زمانی باز می‌شود؟",
                    "a_fa": "برای اجرای سفارش لایو، تمام ۸ گیت شامل حداقل ۸ هفته Shadow/Demo، نبود orphan/duplicate و سلامت اتصال باید پاس شوند.",
                    "q_en": "When does the Live Graduation Gate unlock?",
                    "a_en": "Live execution requires all 8 gates to pass, including >= 8 weeks of shadow/demo soak, clean reconciliation, and healthy OAuth.",
                },
                {
                    "q_fa": "آیا برای تغییر نسخه بات نیاز به نصب مجدد APK هست؟",
                    "a_fa": "خیر. تغییرات وب‌اپ و سرور بلافاصله در اپ نمایش داده می‌شوند و آپدیت‌های جدید APK نیز از داخل بخش مرکز کنترل قابل نصب هستند.",
                    "q_en": "Do server/webapp updates require reinstalling the APK?",
                    "a_en": "No. Webapp and server updates reflect immediately; new native APK releases can be installed from the Hub.",
                },
            ],
        }

    @router.get("/watchlist")
    async def get_watchlist(
        request: Request,
        user: Annotated[dict, Depends(require_jwt)],
        include_crypto: bool = Query(default=False),
    ) -> dict[str, Any]:
        mds = request.app.state.market_data
        db = request.app.state.db
        _ad, _fsm, _pb, _ctrl, sess = _resolve_ctx(request, user)
        active_groups = [
            {"name": g["name"], "items": [dict(it, is_custom=False) for it in g["items"]]}
            for g in WATCHLIST_GROUPS
        ]
        if include_crypto or (sess is not None and sess.broker_type in ("BINANCE", "BYBIT")):
            active_groups.append(
                {"name": CRYPTO_WATCHLIST_GROUP["name"], "items": [dict(it, is_custom=False) for it in CRYPTO_WATCHLIST_GROUP["items"]]}
            )

        base_syms = {it["symbol"].upper() for g in active_groups for it in g["items"]}
        owner_uid = "admin" if user.get("role") == "admin" else str(user["user_id"])
        drepo: DrawingsRepository = request.app.state.drawings_repo
        saved_custom = drepo.list_user_watchlist(owner_uid)
        if not saved_custom and owner_uid == "admin":
            legacy_custom = repo.get_state(db, "custom_watchlist_symbols", [])
            if isinstance(legacy_custom, list) and legacy_custom:
                for raw_l in legacy_custom:
                    s_l = str(raw_l).strip().upper()
                    if s_l:
                        drepo.add_user_watchlist_symbol("admin", s_l)
                saved_custom = drepo.list_user_watchlist("admin")
        avail = getattr(_ad, "available_symbols", {}) or {}
        if isinstance(saved_custom, list) and saved_custom:
            by_cat: dict[str, list[dict[str, Any]]] = {}
            for raw_s in saved_custom:
                sym_c = str(raw_s).strip().upper()
                if not sym_c or sym_c in base_syms:
                    continue
                base_syms.add(sym_c)
                meta_c = get_symbol_meta(sym_c)
                spec_c = getattr(_ad, "symbol_specs", {}).get(sym_c)
                digits_c = int(getattr(spec_c, "digits", meta_c.digits)) if spec_c else meta_c.digits
                desc_c = str((avail.get(sym_c) or {}).get("description") or sym_c)
                cat_c = classify_symbol_category(sym_c)
                by_cat.setdefault(cat_c, []).append(
                    {"symbol": sym_c, "description": desc_c, "digits": digits_c, "is_custom": True}
                )
            for cat_name, cat_items in by_cat.items():
                existing_grp = next((g for g in active_groups if g["name"].lower() == cat_name.lower()), None)
                if existing_grp is not None:
                    existing_grp["items"].extend(cat_items)
                else:
                    active_groups.append({"name": cat_name, "items": cat_items})

        groups_out: list[dict[str, Any]] = []
        for grp in active_groups:
            items: list[dict[str, Any]] = []
            for spec in grp["items"]:
                sym = spec["symbol"]
                digits = int(spec.get("digits", 2))
                quote = mds.live_quotes.get(sym)
                has_live_quote = quote is not None
                bid: float | None = None
                ask: float | None = None
                spread: float | None = None
                last_close: float | None = None
                if quote is not None:
                    bid, ask, _ts = quote
                    spread = round(max(0.0, ask - bid), digits)
                else:
                    px_hist = mds.last_price_for(sym)
                    if px_hist is not None:
                        last_close = round(float(px_hist), digits)

                ref_px = bid if bid is not None else last_close
                change_pct: float | None = None
                bars_15m = mds.bars_by_symbol_tf.get(sym, {}).get("15m", [])
                if ref_px is not None and len(bars_15m) >= 2:
                    ref_bar = bars_15m[-96] if len(bars_15m) >= 96 else bars_15m[0]
                    if ref_bar.close > 0:
                        change_pct = round(((ref_px - ref_bar.close) / ref_bar.close) * 100.0, 2)

                items.append({
                    "symbol": sym,
                    "description": spec["description"],
                    "digits": digits,
                    "bid": bid,
                    "ask": ask,
                    "spread": spread,
                    "last_close": last_close,
                    "has_live_quote": has_live_quote,
                    "change_pct_24h": change_pct,
                    "is_custom": bool(spec.get("is_custom", False)),
                    "regime": mds.regime_by_symbol.get(sym, mds.regime_name if sym == mds.symbol else "UNKNOWN"),
                })
            groups_out.append({"name": grp["name"], "items": items})
        return {"groups": groups_out}

    @router.get("/symbols/search")
    async def search_broker_symbols(
        request: Request,
        user: Annotated[dict, Depends(require_jwt)],
        q: str = Query(default=""),
        limit: int = Query(default=40, ge=1, le=100),
    ) -> dict[str, Any]:
        db = request.app.state.db
        ad, _fsm, _pb, _ctrl, _sess = _resolve_ctx(request, user)
        avail: dict[str, dict[str, Any]] = getattr(ad, "available_symbols", {}) or {}
        owner_uid = "admin" if user.get("role") == "admin" else str(user["user_id"])
        drepo: DrawingsRepository = request.app.state.drawings_repo
        saved_custom = {str(s).upper() for s in drepo.list_user_watchlist(owner_uid)}
        if not saved_custom and owner_uid == "admin":
            saved_custom = {str(s).upper() for s in (repo.get_state(db, "custom_watchlist_symbols", []) or [])}
        base_syms = {it["symbol"].upper() for g in WATCHLIST_GROUPS for it in g["items"]}
        q_u = q.strip().upper()
        _ALIASES: dict[str, list[str]] = {
            "OIL": ["USCRUDE", "UKBRENT", "CRUDE", "BRENT", "WTI", "XTI", "XBR", "USOIL", "UKOIL"],
            "USOIL": ["USCRUDE", "WTI", "XTI"],
            "UKOIL": ["UKBRENT", "BRENT", "XBR"],
            "US30": ["YM", "DJIA", "DOW", "DJ30", "WS30"],
            "DOW": ["YM", "DJIA", "US30", "DJ30"],
            "NAS100": ["NQ", "NASDAQ", "USTEC", "NDX"],
            "NASDAQ": ["NQ", "NAS100", "USTEC", "NDX"],
            "SPX500": ["SPX", "S&P500", "US500", "SP500"],
            "US500": ["SPX", "S&P500", "SPX500"],
            "GER40": ["FDAX", "DAX40", "GER40", "DE40"],
            "DAX": ["FDAX", "DAX40", "GER40"],
            "GAS": ["XNGUSD", "NGAS", "NATURAL GAS"],
        }
        exact_alias_syms = set(_ALIASES.get(q_u, []))
        alias_terms: list[str] = [q_u] if q_u else []
        if q_u in _ALIASES:
            alias_terms.extend(_ALIASES[q_u])
        scored: list[tuple[int, dict[str, Any]]] = []
        for sym_u, info in sorted(avail.items()):
            desc = str(info.get("description") or sym_u)
            desc_u = desc.upper()
            if not info.get("enabled", True):
                continue
            rank = 9
            if not q_u:
                rank = 3
            elif sym_u == q_u:
                rank = 0
            elif sym_u in exact_alias_syms:
                rank = 1
            elif sym_u.startswith(q_u) and not sym_u.startswith("#"):
                rank = 2
            elif q_u in sym_u and not sym_u.startswith("#"):
                rank = 3
            elif q_u not in _ALIASES and q_u in desc_u and not sym_u.startswith("#"):
                rank = 4
            elif any(t == sym_u or (len(t) >= 4 and t in desc_u and not sym_u.startswith("#")) for t in alias_terms):
                rank = 5
            else:
                continue
            scored.append((rank, {
                "symbol": sym_u,
                "description": desc,
                "category": classify_symbol_category(sym_u, desc),
                "added": sym_u in saved_custom or sym_u in base_syms,
                "is_base": sym_u in base_syms,
            }))
        scored.sort(key=lambda pair: (pair[0], pair[1]["symbol"]))
        matches = [item for _r, item in scored[:limit]]
        return {"broker_connected": ad is not None and bool(avail), "catalog_size": len(avail), "symbols": matches}

    class _WatchlistSymbolReq(BaseModel):
        symbol: str

    @router.post("/watchlist/symbols")
    async def add_watchlist_symbol(
        request: Request,
        body: _WatchlistSymbolReq,
        user: Annotated[dict, Depends(require_jwt)],
    ) -> dict[str, Any]:
        db = request.app.state.db
        ad, _fsm, _pb, _ctrl, _sess = _resolve_ctx(request, user)
        sym_u = body.symbol.strip().upper()
        if not sym_u or len(sym_u) > 20:
            raise HTTPException(status_code=400, detail="Invalid symbol name")
        owner_uid = "admin" if user.get("role") == "admin" else str(user["user_id"])
        drepo: DrawingsRepository = request.app.state.drawings_repo
        saved_u = drepo.list_user_watchlist(owner_uid)
        if not saved_u and owner_uid == "admin":
            saved_u = [str(s).upper() for s in (repo.get_state(db, "custom_watchlist_symbols", []) or [])]
            for s_l in saved_u:
                drepo.add_user_watchlist_symbol("admin", s_l)
        sub_res: dict[str, Any] = {"ok": True, "deferred": True}
        if ad is not None and hasattr(ad, "subscribe_symbol_live"):
            avail = getattr(ad, "available_symbols", {}) or {}
            if avail and sym_u not in avail:
                raise HTTPException(status_code=404, detail=f"Symbol {sym_u} not found on connected broker")
            sub_res = await ad.subscribe_symbol_live(sym_u)
            if not sub_res.get("ok"):
                raise HTTPException(status_code=502, detail=f"Broker subscription failed for {sym_u}: {sub_res.get('error', 'unknown')}")
        if sym_u not in saved_u:
            saved_u = drepo.add_user_watchlist_symbol(owner_uid, sym_u)
            if owner_uid == "admin":
                repo.set_state(db, "custom_watchlist_symbols", saved_u)
        return {"ok": True, "symbol": sym_u, "category": classify_symbol_category(sym_u), "subscription": sub_res, "custom_symbols": saved_u}

    @router.delete("/watchlist/symbols/{symbol}")
    async def remove_watchlist_symbol(
        request: Request,
        symbol: str,
        user: Annotated[dict, Depends(require_jwt)],
    ) -> dict[str, Any]:
        db = request.app.state.db
        owner_uid = "admin" if user.get("role") == "admin" else str(user["user_id"])
        drepo: DrawingsRepository = request.app.state.drawings_repo
        sym_u = symbol.strip().upper()
        next_saved = drepo.remove_user_watchlist_symbol(owner_uid, sym_u)
        if owner_uid == "admin":
            repo.set_state(db, "custom_watchlist_symbols", next_saved)
        return {"ok": True, "removed": sym_u, "custom_symbols": next_saved}

    @router.get("/drawings")
    async def list_drawings(
        request: Request,
        user: Annotated[dict, Depends(require_jwt)],
        symbol: Optional[str] = Query(default=None),
        include_hidden: bool = Query(default=True),
    ) -> dict[str, Any]:
        drepo: DrawingsRepository = request.app.state.drawings_repo
        owner_uid = "admin" if user.get("role") == "admin" else str(user["user_id"])
        items = drepo.list_by_symbol(symbol=symbol, include_hidden=include_hidden, owner_user_id=owner_uid)
        return {"drawings": [it.model_dump() for it in items]}

    @router.post("/drawings", status_code=201)
    async def create_or_upsert_drawing(request: Request, body: DrawingCreate, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        drepo: DrawingsRepository = request.app.state.drawings_repo
        hub: WebSocketHub = request.app.state.ws_hub
        owner_uid = "admin" if user.get("role") == "admin" else str(user["user_id"])
        try:
            rec = drepo.upsert(body, owner_user_id=owner_uid)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        payload = rec.model_dump()
        await hub.broadcast_drawing_upsert(payload)
        return {"drawing": payload}

    @router.patch("/drawings/{drawing_id}")
    async def patch_drawing(request: Request, drawing_id: str, body: DrawingPatch, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        drepo: DrawingsRepository = request.app.state.drawings_repo
        hub: WebSocketHub = request.app.state.ws_hub
        owner_uid = "admin" if user.get("role") == "admin" else str(user["user_id"])
        existing = drepo.get_by_id(drawing_id)
        if existing is None or (owner_uid != "admin" and existing.owner_user_id != owner_uid):
            raise HTTPException(status_code=404, detail="Drawing not found")
        try:
            rec = drepo.patch(drawing_id, body)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if rec is None:
            raise HTTPException(status_code=404, detail="Drawing not found")
        payload = rec.model_dump()
        await hub.broadcast_drawing_upsert(payload)
        return {"drawing": payload}

    @router.delete("/drawings/{drawing_id}")
    async def delete_drawing(request: Request, drawing_id: str, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        drepo: DrawingsRepository = request.app.state.drawings_repo
        hub: WebSocketHub = request.app.state.ws_hub
        owner_uid = "admin" if user.get("role") == "admin" else str(user["user_id"])
        existing = drepo.get_by_id(drawing_id)
        if existing is None or (owner_uid != "admin" and existing.owner_user_id != owner_uid):
            raise HTTPException(status_code=404, detail="Drawing not found")
        drepo.delete(drawing_id)
        await hub.broadcast_drawing_delete(drawing_id, existing.symbol)
        return {"deleted": True, "id": drawing_id}

    @router.delete("/drawings")
    async def delete_drawings_by_symbol(request: Request, user: Annotated[dict, Depends(require_jwt)], symbol: str = Query(min_length=3)) -> dict[str, Any]:
        drepo: DrawingsRepository = request.app.state.drawings_repo
        owner_uid = "admin" if user.get("role") == "admin" else str(user["user_id"])
        count = drepo.delete_by_symbol(symbol, owner_user_id=owner_uid)
        return {"deleted_count": count, "symbol": symbol.upper()}

    @router.get("/preferences")
    async def get_preferences(request: Request, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        drepo: DrawingsRepository = request.app.state.drawings_repo
        pref_uid = "admin" if user.get("role") == "admin" else str(user["user_id"])
        return drepo.get_preferences(pref_uid).model_dump()

    @router.put("/preferences")
    async def put_preferences(request: Request, body: UiPreferencesModel, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        drepo: DrawingsRepository = request.app.state.drawings_repo
        pref_uid = "admin" if user.get("role") == "admin" else str(user["user_id"])
        body_scoped = body.model_copy(update={"user_id": pref_uid})
        saved = drepo.save_preferences(body_scoped)
        return saved.model_dump()

    @router.get("/strategies")
    async def list_strategies(request: Request, _user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        items = _load_strategy_catalog(request)
        active_live = sum(1 for it in items if it.get("mode") == "LIVE")
        return {"active_live_count": active_live, "max_live_allowed": 8, "strategies": items}

    @router.patch("/strategies/{strategy_id}")
    async def update_strategy_mode(request: Request, strategy_id: str, body: StrategyModePatch, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        if user.get("role") != "admin":
            raise HTTPException(status_code=403, detail="Admin privileges required")
        db = request.app.state.db
        hub: WebSocketHub = request.app.state.ws_hub
        items = _load_strategy_catalog(request)
        target = next((it for it in items if it["id"] == strategy_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail=f"Strategy {strategy_id} not found")

        active_live = sum(1 for it in items if it.get("mode") == "LIVE" and it["id"] != strategy_id)
        if body.mode == "LIVE" and not body.force_override:
            wf = WalkForwardReport(
                wfe=float(target.get("wfe", 0.0)),
                oos_net_profit=float(target.get("oos_net_profit", 100.0 if target.get("wfe", 0.0) >= 0.5 else 0.0)),
                mc_95_max_dd_pct=float(target.get("mc95_dd_pct", 0.0)),
                oos_trades=int(target.get("oos_trades", 0)),
            )
            decision = evaluate_promotion(
                strategy_id,
                wf,
                live_returns_matrix={},
                active_live_count=active_live,
                max_live_allowed=8,
            )
            if not decision.approved:
                raise HTTPException(
                    status_code=409,
                    detail={"message": "Blocked by Portfolio Promotion Guard", "reasons": decision.reasons},
                )
            if float(target.get("max_corr_live", 0.0)) >= 0.35:
                raise HTTPException(
                    status_code=409,
                    detail={"message": "Blocked by Portfolio Promotion Guard", "reasons": ["Correlation >= 0.35"]},
                )

        if strategy_id.startswith("SYN_"):
            quant_repo.update_synthesized_mode(db, strategy_id, body.mode)

        overrides = repo.get_state(db, "strategy_modes", {})
        if not isinstance(overrides, dict):
            overrides = {}
        overrides[strategy_id] = body.mode
        repo.set_state(db, "strategy_modes", overrides)

        if body.force_override:
            audit = repo.get_state(db, "promotion_override_audit", [])
            if not isinstance(audit, list):
                audit = []
            audit.append({"strategy_id": strategy_id, "mode": body.mode, "reason": body.reason, "ts_utc": datetime.now(timezone.utc).isoformat()})
            repo.set_state(db, "promotion_override_audit", audit[-100:])

        await hub.broadcast_strategy_mode_changed(strategy_id, body.mode)
        return {
            "id": strategy_id,
            "mode": body.mode,
            "force_override": body.force_override,
            "promotion_override": bool(body.force_override and body.mode == "LIVE"),
        }

    @router.get("/unified/status")
    async def get_unified_status(request: Request, user: Annotated[dict, Depends(require_jwt)], symbol: str = Query(default="XAUUSD")) -> dict[str, Any]:
        adapter, _fsm, _pb, ctrl, _sess = _resolve_ctx(request, user)
        db = request.app.state.db
        mode_map = repo.get_state(db, "strategy_modes", {})
        uni_mode = mode_map.get("PIP_UNIFIED", "LIVE") if isinstance(mode_map, dict) else "LIVE"
        open_cnt = len(adapter.get_open_positions()) if adapter is not None else 0
        by_sym = getattr(request.app.state, "unified_eval_by_symbol", {})
        sym_u = symbol.upper()
        cur_eval = by_sym.get(sym_u) or getattr(request.app.state, "unified_eval", None)
        ol = getattr(request.app.state, "online_learner", None)
        mod_stats = ol.get_module_stats() if ol is not None and hasattr(ol, "get_module_stats") else []
        cal_rep = repo.get_state(db, "unified_calibration_report", None)
        symbols_summary = {
            k: {
                "direction": v.get("direction", 0),
                "confluence_score": v.get("confluence_score", 0.0),
                "regime": v.get("regime"),
                "filter_reason": v.get("filter_reason"),
            }
            for k, v in by_sym.items()
            if isinstance(v, dict)
        }
        cfg = request.app.state.settings
        hm = getattr(request.app.state, "house_money", None)
        adapter_s, _fsm_s, _pb_s, _ctrl_s, _sess_s = _resolve_ctx(request, user)
        eq_s = float(adapter_s.get_equity() or 0.0) if adapter_s is not None else 0.0
        mds_u = request.app.state.market_data
        sym_map_u = mds_u.bars_by_symbol_tf.get(sym_u, {})
        base_u = sym_map_u.get("15m", [])
        mtf_snap = None
        if base_u:
            from core.mtf_context import compute_mtf_snapshot

            mtf_snap = compute_mtf_snapshot(
                base_u,
                h1_bars=sym_map_u.get("1H"),
                h4_bars=sym_map_u.get("4H"),
                d1_bars=sym_map_u.get("1D"),
            ).to_dict()
        saved_uni = repo.get_state(db, "unified_settings", None)
        uni_min_conf_raw = saved_uni.get("min_confirmations") if isinstance(saved_uni, dict) else None
        if uni_min_conf_raw is None:
            uni_min_conf_raw = getattr(cfg, "UNIFIED_MIN_CONFIRMATIONS", 3)
        try:
            uni_min_confirmations = max(1, min(5, int(uni_min_conf_raw)))
        except (TypeError, ValueError):
            uni_min_confirmations = 3
        return {
            "strategy_id": "PIP_UNIFIED",
            "symbol": sym_u,
            "mode": uni_mode,
            "auto_trade": bool(ctrl.get("auto_trade", False)),
            "anti_hedge_locked": True,
            "mtf_mode": "STRICT",
            "min_confirmations": uni_min_confirmations,
            "mtf_snapshot": mtf_snap,
            "empirical_gating": repo.get_state(db, "empirical_gating_profile", None),
            "scalp_trade": bool(ctrl.get("scalp_trade", getattr(cfg, "SCALP_TRADE_ENABLED", False))),
            "auto_be": bool(ctrl.get("auto_be", True)),
            "paused": bool(ctrl.get("paused", False)),
            "shadow": bool(ctrl.get("shadow", False)),
            "fixed_lot": float(getattr(cfg, "AUTO_TRADE_LOT_SIZE", 0.01)),
            "max_concurrent_positions": int(getattr(cfg, "AUTO_TRADE_MAX_POSITIONS", 2)),
            "open_positions_count": open_cnt,
            "last_auto_trade_skip_reason": getattr(request.app.state, "last_auto_trade_skip_reason", None),
            "last_scalp_skip_reason": getattr(request.app.state, "last_scalp_skip_reason", None),
            "evaluation": cur_eval,
            "scalp_evaluation": getattr(request.app.state, "scalp_eval", None),
            "house_money": hm.status_dict(eq_s) if hm is not None else None,
            "symbols_summary": symbols_summary,
            "module_stats": mod_stats,
            "calibration": cal_rep,
        }

    @router.post("/unified/settings")
    async def update_unified_settings(
        request: Request,
        _user: Annotated[dict, Depends(require_jwt)],
    ) -> dict[str, Any]:
        payload = await request.json()
        if not isinstance(payload, dict) or "min_confirmations" not in payload:
            raise HTTPException(status_code=400, detail="min_confirmations is required")
        try:
            raw = payload["min_confirmations"]
            if isinstance(raw, bool):
                raise ValueError("bool not allowed")
            val = int(raw)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="min_confirmations must be an integer between 1 and 5") from exc
        if not (1 <= val <= 5):
            raise HTTPException(status_code=400, detail="min_confirmations must be between 1 and 5")
        db = request.app.state.db
        prev = repo.get_state(db, "unified_settings", None)
        next_settings = dict(prev) if isinstance(prev, dict) else {}
        next_settings["min_confirmations"] = val
        repo.set_state(db, "unified_settings", next_settings)
        return {"ok": True, "min_confirmations": val}

    @router.get("/house-money")
    async def get_house_money(request: Request, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        adapter, _fsm, _pb, _ctrl, sess = _resolve_ctx(request, user)
        hm = getattr(sess, "house_money", None) if (sess is not None and getattr(sess, "house_money", None) is not None) else getattr(request.app.state, "house_money", None)
        eq = float(adapter.get_equity() or 0.0) if adapter is not None else 0.0
        if hm is None:
            return {"enabled": False, "lots": 0.01, "mode": "DISABLED"}
        if eq > 0 and hm.principal_baseline_usd <= 0:
            hm.ensure_baseline(eq)
        st = hm.status_dict(eq)
        if adapter is not None and hasattr(adapter, "get_margin_status"):
            st["margin"] = adapter.get_margin_status()
        st["enabled"] = bool(getattr(request.app.state.settings, "HOUSE_MONEY_ENABLED", True))
        return st

    @router.get("/backtest/real-report")
    async def get_real_backtest_report(request: Request, _user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        db = request.app.state.db
        rep = repo.get_state(db, "real_spot_backtest_report", None)
        return {
            "running": bool(getattr(request.app.state, "real_backtest_running", False)),
            "report": rep,
        }

    @router.post("/backtest/real-run")
    async def run_real_backtest_endpoint(request: Request, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        if user.get("role") != "admin":
            raise HTTPException(status_code=403, detail="Admin privileges required")
        import asyncio
        from backtest.real_spot_backtest import run_real_spot_backtest

        if getattr(request.app.state, "real_backtest_running", False):
            return {"status": "ALREADY_RUNNING"}
        request.app.state.real_backtest_running = True
        db = request.app.state.db
        adapter, _fsm, _pb, _ctrl, _sess = _resolve_ctx(request, user)
        eq_now = float(adapter.get_equity() or 200.0) if adapter is not None else 200.0
        start_cap = eq_now if eq_now >= 20.0 else 200.0

        async def _bg_bt() -> None:
            try:
                await asyncio.to_thread(run_real_spot_backtest, start_equity=start_cap, db=db)
            finally:
                request.app.state.real_backtest_running = False

        t = asyncio.create_task(_bg_bt())
        bg = getattr(request.app.state, "bg_tasks", None)
        if isinstance(bg, set):
            bg.add(t)
            t.add_done_callback(bg.discard)
        return {"status": "STARTED"}

    @router.get("/unified/calibration")
    async def get_unified_calibration(request: Request, _user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        db = request.app.state.db
        rep = repo.get_state(db, "unified_calibration_report", None)
        return {
            "running": bool(getattr(request.app.state, "calibration_running", False)),
            "report": rep,
        }

    @router.post("/unified/calibrate")
    async def trigger_unified_calibration(request: Request, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        if user.get("role") != "admin":
            raise HTTPException(status_code=403, detail="Admin privileges required")
        import asyncio
        from backtest.unified_calibrator import run_unified_calibration_from_csv

        if getattr(request.app.state, "calibration_running", False):
            return {"status": "ALREADY_RUNNING"}
        request.app.state.calibration_running = True
        db = request.app.state.db

        async def _bg_cal() -> None:
            try:
                await asyncio.to_thread(run_unified_calibration_from_csv, db)
            finally:
                request.app.state.calibration_running = False

        t = asyncio.create_task(_bg_cal())
        bg = getattr(request.app.state, "bg_tasks", None)
        if isinstance(bg, set):
            bg.add(t)
            t.add_done_callback(bg.discard)
        return {"status": "STARTED"}

    @router.get("/macro")
    async def get_macro_intelligence(request: Request, _user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        db = request.app.state.db
        snap = getattr(request.app.state, "macro_snapshot", None)
        if not isinstance(snap, dict):
            snap = quant_repo.get_latest_macro_snapshot(db, "XAUUSD") or {
                "symbol": "XAUUSD",
                "macro_score": 0.0,
                "shock_tone": None,
                "mins_to_tier1": None,
                "news_blocked": False,
                "reason": None,
                "fed_headlines": [],
                "ts_utc": int(datetime.now(timezone.utc).timestamp()),
            }
        now_sec = int(datetime.now(timezone.utc).timestamp())
        with db.read() as c:
            ev_rows = c.execute(
                "SELECT event_uid, name, currency, impact, tier, release_at_utc, forecast, actual "
                "FROM economic_events WHERE release_at_utc >= ? ORDER BY release_at_utc ASC LIMIT 12",
                (now_sec - 3600,),
            ).fetchall()
        return {
            "snapshot": snap,
            "upcoming_events": [dict(r) for r in ev_rows],
        }

    @router.get("/quant/synthesized")
    async def list_synthesized_quant_strategies(request: Request, _user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        db = request.app.state.db
        items = quant_repo.list_synthesized_strategies(db)
        return {"count": len(items), "strategies": items}

    @router.get("/learning/summary")
    async def get_learning_summary(request: Request, _user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        db = request.app.state.db
        report = repo.get_state(db, "self_learning_report", None)
        if not isinstance(report, dict):
            return {
                "status": "NOT_RUN",
                "dataset": "N/A",
                "learning_rounds": 0,
                "validation_runs": 0,
                "capital_range": [10.0, 100.0],
                "rr_range": [2.0, 3.0],
                "promoted_strategies": [],
                "top_lessons": [],
                "strategies": [],
            }
        return report

    @router.get("/learning/status")
    async def get_learning_status(request: Request, _user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        st = dict(getattr(request.app.state, "learning_status", None) or {"running": False, "stage": "IDLE", "progress_pct": 0, "elapsed_sec": 0, "message": "", "last_error": None})
        if st.get("running") and st.get("started_at"):
            st["elapsed_sec"] = int(time.monotonic() - float(st["started_at"]))
        st.pop("started_at", None)
        return st

    @router.post("/learning/run")
    async def trigger_learning_run(request: Request, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        if user.get("role") != "admin":
            raise HTTPException(status_code=403, detail="Admin privileges required")
        db = request.app.state.db
        if getattr(request.app.state, "learning_running", False):
            return {"status": "ALREADY_RUNNING"}
        request.app.state.learning_running = True
        started = time.monotonic()
        request.app.state.learning_status = {
            "running": True,
            "stage": "STARTING",
            "progress_pct": 2,
            "elapsed_sec": 0,
            "message": "Starting 2022–Now XAUUSD learning pipeline...",
            "last_error": None,
            "started_at": started,
        }

        def _progress_cb(stage: str, pct: int, msg: str) -> None:
            request.app.state.learning_status = {
                "running": True,
                "stage": stage,
                "progress_pct": pct,
                "elapsed_sec": int(time.monotonic() - started),
                "message": msg,
                "last_error": None,
                "started_at": started,
            }

        async def _bg_learn() -> None:
            import asyncio

            from backtest.learning_runner import run_full_learning_pipeline

            try:
                rep = await asyncio.to_thread(run_full_learning_pipeline, db, progress_cb=_progress_cb)
                request.app.state.learning_status = {
                    "running": False,
                    "stage": "COMPLETED",
                    "progress_pct": 100,
                    "elapsed_sec": int(time.monotonic() - started),
                    "message": f"Completed on {rep.get('total_bars', 0):,} bars ({rep.get('synthesized_count', 0)} synthesized)",
                    "last_error": None,
                    "started_at": None,
                }
            except Exception as exc:
                request.app.state.learning_status = {
                    "running": False,
                    "stage": "FAILED",
                    "progress_pct": 0,
                    "elapsed_sec": int(time.monotonic() - started),
                    "message": f"Failed: {exc}",
                    "last_error": str(exc),
                    "started_at": None,
                }
            finally:
                request.app.state.learning_running = False

        spawn_bg = getattr(request.app.state, "bg_tasks", None)
        import asyncio

        t = asyncio.create_task(_bg_learn())
        if isinstance(spawn_bg, set):
            spawn_bg.add(t)
            t.add_done_callback(spawn_bg.discard)
        return {"status": "STARTED"}

    @router.post("/trade-preview")
    async def preview_trade(request: Request, body: TradePreviewRequest, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        cfg = request.app.state.settings
        db = request.app.state.db
        mds = request.app.state.market_data
        adapter, _fsm, _pb, _ctrl, _sess = _resolve_ctx(request, user)

        sym = body.symbol.upper()
        direction = 1 if body.direction == "BUY" else -1
        is_crypto = is_crypto_symbol(sym)
        now_utc = datetime.now(timezone.utc)
        now_sec = int(now_utc.timestamp())

        q = mds.live_quotes.get(sym)
        bid = float(q[0]) if q else None
        ask = float(q[1]) if q else None
        entry_px = (
            body.entry_price
            or (ask if direction == 1 and ask else (bid if direction == -1 and bid else None))
            or mds.last_price_for(sym)
            or getattr(adapter, "_last_prices", {}).get(sym)
            or (mds.last_price() if sym == "XAUUSD" else None)
        )
        if entry_px is None or entry_px <= 0:
            raise HTTPException(status_code=400, detail=f"No live price available for {sym}; provide entry_price")

        raw_eq = float(adapter.get_equity() or 0.0) if adapter is not None else 0.0
        equity = raw_eq if raw_eq > 0 else 10_000.0
        spec = getattr(adapter, "symbol_specs", {}).get(sym) if adapter is not None else None
        open_exposures = (
            [(op.symbol, op.direction, 0.25) for op in adapter.get_open_positions()]
            if adapter is not None
            else []
        )

        preview = compute_trade_preview(
            symbol=sym,
            direction=direction,
            entry_price=float(entry_px),
            sl_price=float(body.sl_price),
            tp_price=float(body.tp_price) if body.tp_price is not None else None,
            equity=equity,
            sizing_mode=body.sizing_mode,
            risk_pct=float(body.risk_pct),
            lots=float(body.lots) if body.lots is not None else None,
            bid=bid,
            ask=ask,
            live_quotes=mds.live_quotes,
            step_volume=getattr(spec, "step_volume", None) if spec else None,
            min_volume=getattr(spec, "min_volume", None) if spec else None,
            max_volume=getattr(spec, "max_volume", None) if spec else None,
            lot_size_cents=getattr(spec, "lot_size", None) if spec else None,
            open_exposures=open_exposures,
            max_portfolio_heat_pct=float(cfg.HARD_MAX_PORTFOLIO_HEAT_PCT),
            max_usd_exposure_pct=float(cfg.HARD_MAX_USD_EXPOSURE_PCT),
        )

        with db.read() as c:
            ev_rows = c.execute(
                "SELECT * FROM economic_events WHERE available_at_utc <= ? AND release_at_utc BETWEEN ? AND ?",
                (now_sec, now_sec - 10_800, now_sec + 3_600),
            ).fetchall()
        events = [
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
        ng = evaluate_news_guard(sym, now_sec, events)
        rollover_blocked = False if is_crypto else (not check_rollover_blackout(now_utc).allowed)
        out = dataclasses.asdict(preview)
        out["news_blocked"] = bool(ng.entry_blocked)
        out["news_reason"] = ng.reason
        out["rollover_blocked"] = rollover_blocked
        confirm_store: ConfirmTokenStore = getattr(request.app.state, "confirm_token_store", None) or ConfirmTokenStore()
        request.app.state.confirm_token_store = confirm_store
        if preview.valid:
            out["confirm_token"] = confirm_store.issue(int(user["user_id"]), sym, body.direction, float(body.sl_price))
        return out

    @router.get("/market/guardrails")
    async def get_market_guardrails(
        request: Request,
        _user: Annotated[dict, Depends(require_jwt)],
        symbol: str = Query(default="XAUUSD"),
    ) -> dict[str, Any]:
        db = request.app.state.db
        mds = request.app.state.market_data
        sym = symbol.upper()
        is_crypto = is_crypto_symbol(sym)
        now_utc = datetime.now(timezone.utc)
        now_sec = int(now_utc.timestamp())

        s_info = classify_session(now_utc)
        is_killzone = bool(s_info.in_ldn_kz or s_info.in_ny_kz)
        rollover_blocked = False if is_crypto else (not check_rollover_blackout(now_utc).allowed)
        weekend_stage = 0 if is_crypto else weekend_guard_stage(now_utc)

        q = mds.live_quotes.get(sym)
        bid = float(q[0]) if q else None
        ask = float(q[1]) if q else None
        spread = round(max(0.0, ask - bid), 6) if (bid is not None and ask is not None) else None

        q_ts_ms_g = int(q[2]) if (q and len(q) >= 3 and q[2]) else None
        if is_crypto:
            market_open = True
            mkt_status_code = "OPEN"
            mkt_status_label = "Market Open (24/7)"
        else:
            from api.server import _compute_market_status

            mkt_st_g = _compute_market_status(now_utc, last_tick_ts_ms=q_ts_ms_g)
            market_open = bool(mkt_st_g["is_open"]) and (not rollover_blocked) and (weekend_stage == 0)
            mkt_status_code = str(mkt_st_g["status"]) if not mkt_st_g["is_open"] else ("ROLLOVER" if rollover_blocked else ("WEEKEND_CLOSED" if weekend_stage > 0 else "OPEN"))
            mkt_status_label = str(mkt_st_g["label"])

        spread_ok = True
        spread_reason: str | None = None
        if spread is not None:
            sg = check_spread_guard(sym, spread, 0.0, 0.0)
            spread_ok = sg.allowed
            spread_reason = sg.reason or None

        with db.read() as c:
            ev_rows = c.execute(
                "SELECT * FROM economic_events WHERE available_at_utc <= ? AND release_at_utc BETWEEN ? AND ?",
                (now_sec, now_sec - 10_800, now_sec + 7 * 86_400),
            ).fetchall()
        events = [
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
        ng = evaluate_news_guard(sym, now_sec, events)
        return {
            "symbol": sym,
            "is_crypto": is_crypto,
            "session": s_info.name,
            "is_killzone": is_killzone,
            "market_open": market_open,
            "market_status": mkt_status_code,
            "market_label": mkt_status_label,
            "last_tick_ts_ms": q_ts_ms_g,
            "rollover_blocked": rollover_blocked,
            "weekend_stage": weekend_stage,
            "news_blocked": bool(ng.entry_blocked),
            "mins_to_tier1": ng.mins_to_tier1,
            "news_reason": ng.reason,
            "bid": bid,
            "ask": ask,
            "spread": spread,
            "spread_ok": spread_ok,
            "spread_reason": spread_reason,
        }

    @router.post("/quick-order")
    async def quick_order(request: Request, body: QuickOrderRequest, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        cfg = request.app.state.settings
        db = request.app.state.db
        mds = request.app.state.market_data
        drepo: DrawingsRepository = request.app.state.drawings_repo
        uid = int(user["user_id"])
        order_limiter: OrderRateLimiter = getattr(request.app.state, "order_rate_limiter", None) or OrderRateLimiter()
        request.app.state.order_rate_limiter = order_limiter
        if not order_limiter.check(uid):
            raise HTTPException(status_code=429, detail="RATE_LIMITED: too many order requests")
        adapter, fsm, _pb, ctrl, sess = _resolve_ctx(request, user)
        effective_env = sess.env if sess is not None else cfg.PIP_ENV
        is_shadow = (effective_env == "SHADOW") or bool(ctrl.get("shadow", False)) or (adapter is None)
        _enforce_live_graduation_gate(request, effective_env=effective_env, adapter=adapter, is_shadow=is_shadow)
        if not is_shadow:
            confirm_store: ConfirmTokenStore = getattr(request.app.state, "confirm_token_store", None) or ConfirmTokenStore()
            request.app.state.confirm_token_store = confirm_store
            if not confirm_store.consume(body.confirm_token, uid, body.symbol.upper(), body.direction, body.sl_price):
                raise HTTPException(status_code=400, detail="INVALID_CONFIRM_TOKEN: preview trade first")
        now_utc = datetime.now(timezone.utc)
        now_sec = int(now_utc.timestamp())
        sym = body.symbol.upper()
        is_crypto = is_crypto_symbol(sym)

        # 1. Rollover guard (24/7 exempt for crypto)
        if not is_crypto:
            ro = check_rollover_blackout(now_utc)
            if not ro.allowed:
                raise HTTPException(status_code=403, detail=ro.reason)

        # 2. News Blackout guard from SQLite economic_events
        with db.read() as c:
            rows = c.execute(
                "SELECT * FROM economic_events WHERE available_at_utc <= ? AND release_at_utc BETWEEN ? AND ?",
                (now_sec, now_sec - 10800, now_sec + 3600),
            ).fetchall()
        events = [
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
            for r in rows
        ]
        ng = evaluate_news_guard(sym, now_sec, events)
        if ng.entry_blocked:
            raise HTTPException(status_code=403, detail=ng.reason)

        # 3. Reference price & SL/TP side validation
        direction = 1 if body.direction == "BUY" else -1
        ref_px = (
            mds.last_price_for(sym)
            or getattr(adapter, "_last_prices", {}).get(sym)
            or (mds.last_price() if sym == "XAUUSD" else None)
        )
        if ref_px is not None and float(ref_px) > 0:
            ok_sl, err_sl = validate_sl_tp(direction, float(ref_px), body.sl_price, body.tp1_price)
            if not ok_sl:
                raise HTTPException(status_code=400, detail=err_sl)
            if body.tp2_price is not None:
                ok_tp2, err_tp2 = validate_sl_tp(direction, float(ref_px), body.sl_price, body.tp2_price)
                if not ok_tp2:
                    raise HTTPException(status_code=400, detail=err_tp2)
        entry_px = float(ref_px) if (ref_px is not None and float(ref_px) > 0) else body.sl_price
        if not is_shadow and ref_px is not None and float(ref_px) > 0:
            q_live = mds.live_quotes.get(sym)
            bid_q = float(q_live[0]) if (q_live and len(q_live) >= 2) else None
            ask_q = float(q_live[1]) if (q_live and len(q_live) >= 2) else None
            spread_v = max(0.0, ask_q - bid_q) if (bid_q is not None and ask_q is not None and ask_q >= bid_q) else 0.0
            q_ts_ms = float(q_live[2]) if (q_live and len(q_live) >= 3) else None
            eq_chk = float(adapter.get_equity() or 0.0) if (adapter is not None and hasattr(adapter, "get_equity")) else 0.0
            meta_q = get_symbol_meta(sym)
            spec_q = getattr(adapter, "symbol_specs", {}).get(sym)
            lot_sz_q = spec_q.lot_size if spec_q else meta_q.lot_size_cents
            step_q = spec_q.step_volume if spec_q else (1 if meta_q.is_crypto else 100)
            min_q = spec_q.min_volume if spec_q else (100 if not sym.startswith("XAG") else 5000)
            max_q = spec_q.max_volume if spec_q else 10_000_000
            acct_ccy_q = str(getattr(adapter, "account_currency", "USD") or "USD")
            lev_q = getattr(adapter, "leverage", None)
            fm_q = getattr(adapter, "free_margin", None)
            rk_dec_q = evaluate_unified_order_risk(
                UnifiedRiskRequest(
                    symbol=sym,
                    direction=direction,
                    entry_price=entry_px,
                    sl_price=body.sl_price,
                    tp_price=body.tp2_price or body.tp1_price,
                    equity=eq_chk,
                    account_currency=acct_ccy_q,
                    requested_risk_pct=float(body.risk_pct),
                    max_risk_pct_override=float(
                        getattr(cfg, "MICRO_LIVE_RISK_PCT", 0.25)
                        if effective_env == "LIVE"
                        else getattr(cfg, "AUTO_TRADE_MAX_RISK_PCT", 0.5)
                    ),
                    bid=bid_q,
                    ask=ask_q,
                    spread_usd=spread_v,
                    quote_ts_ms=q_ts_ms,
                    now_sec=now_utc.timestamp(),
                    enforce_quote_age=(q_ts_ms is not None and q_ts_ms > 0),
                    lot_size_cents=lot_sz_q,
                    min_volume_cents=min_q,
                    max_volume_cents=max_q,
                    step_volume_cents=step_q,
                    live_quotes=mds.live_quotes,
                    is_micro_live=(effective_env == "LIVE"),
                    leverage=float(lev_q) if lev_q else None,
                    free_margin=float(fm_q) if fm_q else None,
                )
            )
            if not rk_dec_q.approved:
                raise HTTPException(status_code=400, detail=f"RISK_REJECTED: {rk_dec_q.reason}")
        tp1 = body.tp1_price or (entry_px + abs(entry_px - body.sl_price) * 1.5 * direction)
        sig = Signal(
            strategy_id="MANUAL_ONECLICK",
            symbol=sym,
            direction=direction,
            setup_source="ONE_CLICK",
            planned_entry=entry_px,
            stop_loss=body.sl_price,
            tp1_price=tp1,
            tp2_price=body.tp2_price,
            ts_ms=now_sec * 1000,
        )
        open_exposures: list[OpenExposure] = []
        pending_exposures: list[OpenExposure] = []
        if adapter is not None:
            for op in adapter.get_open_positions():
                be_b = compute_real_be_buffer(op.symbol)
                open_exposures.append(
                    OpenExposure(
                        op.symbol,
                        "LIVE",
                        op.direction,
                        0.25,
                        is_risk_free=is_position_risk_free(op.direction, op.entry_price, op.stop_loss, be_b),
                    )
                )
            if hasattr(adapter, "get_pending_orders"):
                for po in adapter.get_pending_orders():
                    pending_exposures.append(
                        OpenExposure(
                            str(po.get("symbol") or sym).upper(),
                            "PENDING",
                            int(po.get("direction") or 1),
                            0.0,
                            order_id=int(po["order_id"]) if po.get("order_id") is not None else None,
                        )
                    )

        prm = PortfolioRiskManager(
            max_portfolio_heat_pct=cfg.HARD_MAX_PORTFOLIO_HEAT_PCT,
            max_symbol_heat_pct=cfg.HARD_MAX_SYMBOL_HEAT_PCT,
            max_usd_exposure_pct=cfg.HARD_MAX_USD_EXPOSURE_PCT,
        )
        approval = prm.evaluate(
            sig,
            body.risk_pct,
            open_exposures,
            pending_orders=pending_exposures,
            require_risk_free_for_pyramid=True,
            allow_cancel_opposite_pending=True,
        )
        if not approval.approved:
            raise HTTPException(status_code=403, detail=approval.reason)
        if adapter is not None:
            for oid in approval.cancel_pending_ids:
                if hasattr(adapter, "cancel_pending_order_rpc"):
                    await adapter.cancel_pending_order_rpc(int(oid))
                elif hasattr(adapter, "cancel_pending_order"):
                    adapter.cancel_pending_order(int(oid))

        if not is_shadow and effective_env == "LIVE" and body.sizing_mode == "LOTS" and body.lots:
            closed_cnt = _count_closed_trades(db, uid, sess)
            if closed_cnt < cfg.MICRO_LIVE_TRADES_GATE and body.lots > cfg.MICRO_LIVE_MAX_LOTS:
                raise HTTPException(
                    status_code=403,
                    detail=f"Micro-Live safety cap: max {cfg.MICRO_LIVE_MAX_LOTS} lot for first {cfg.MICRO_LIVE_TRADES_GATE} live trades",
                )

        if is_shadow:
            sig_id = drepo.insert_shadow_signal(
                ShadowSignalCreate(
                    strategy_id="MANUAL_ONECLICK",
                    symbol=sym,
                    timeframe="15m",
                    regime=mds.regime_name,
                    direction=1 if direction == 1 else -1,
                    entry_price=entry_px,
                    sl_price=body.sl_price,
                    tp1_price=tp1,
                    tp2_price=body.tp2_price,
                    confidence=100.0,
                    reason_code="ONE_CLICK_SHADOW",
                )
            )
            return {"status": "SHADOW_RECORDED", "shadow_signal_id": sig_id, "risk_pct": approval.adjusted_risk_pct}

        if fsm is not None and not fsm.trading_enabled:
            raise HTTPException(status_code=503, detail="Trading disabled until Startup Reconciliation completes")
        coord_q = getattr(request.app.state, "execution_coordinator", None)
        if coord_q is not None and coord_q.fsm is fsm:
            ok_ent_q, ent_reason_q = coord_q.can_submit_new_entry()
            if not ok_ent_q:
                raise HTTPException(status_code=503, detail=f"Trading disabled ({ent_reason_q})")

        meta = get_symbol_meta(sym)
        spec = getattr(adapter, "symbol_specs", {}).get(sym)
        step_vol = spec.step_volume if spec else (1 if meta.is_crypto else 100)
        min_vol = spec.min_volume if spec else (100 if not sym.startswith("XAG") else 5000)
        max_vol = spec.max_volume if spec else 10_000_000
        lot_size = spec.lot_size if spec else meta.lot_size_cents

        if body.sizing_mode == "LOTS" and body.lots:
            vol_cents = max(min_vol, min(max_vol, int(round(body.lots * lot_size / step_vol)) * step_vol))
        else:
            equity = max(100.0, float(adapter.get_equity() or 10_000.0))
            sl_dist = max(1e-6, abs(entry_px - body.sl_price))
            fx_q2a = compute_fx_quote_to_acct(sym, entry_px, live_quotes=mds.live_quotes)
            cents_per_unit = float(lot_size) / meta.contract_size
            vol_cents = calc_protocol_volume_cents(
                equity=equity,
                risk_pct=approval.adjusted_risk_pct / 100.0,
                sl_dist=sl_dist,
                fx_quote_to_acct=fx_q2a,
                step_volume=step_vol,
                min_volume=min_vol,
                max_volume=max_vol,
                cents_per_unit=cents_per_unit,
            )
            if vol_cents < min_vol:
                raise HTTPException(status_code=400, detail="RISK_REJECTED: MIN_VOLUME_EXCEEDS_RISK_BUDGET")

        group_id = f"MC{now_sec}"
        cids: list[str] = []
        if hasattr(adapter, "submit_market_order_rpc"):
            from brokers.ctrader_scaling import split_two_legs

            acct_mode = sess.account_mode if sess is not None else cfg.CTRADER_ACCOUNT_MODE
            is_ctrader_hedging = (
                (sess is None and getattr(adapter, "account_mode", acct_mode) == "HEDGING")
                or (sess is not None and sess.broker_type == "CTRADER" and sess.account_mode == "HEDGING")
            )
            if is_ctrader_hedging:
                v1, v2 = split_two_legs(vol_cents, step_vol, min_vol)
                legs: list[tuple[str, int, float, str]] = []
                if v1 > 0:
                    legs.append(("L1", v1, tp1, "L1_TP1"))
                if v2 > 0:
                    legs.append(("L2", v2, body.tp2_price or tp1, "L2_TP2"))
            else:
                legs = [("S1", vol_cents, body.tp2_price or tp1, "SINGLE")]

            for leg_suffix, leg_vol, leg_tp, leg_tag in legs:
                cid = make_client_order_id(group_id, leg_suffix)
                rpc_res = await adapter.submit_market_order_rpc(
                    OrderRequest(cid, group_id, "MANUAL_ONECLICK", sym, direction, leg_vol, body.sl_price, leg_tp, leg_tag)
                )
                if not rpc_res.get("ok"):
                    raise HTTPException(
                        status_code=400,
                        detail=f"Broker rejected order [{rpc_res.get('error_code', 'ERR')}]: {rpc_res.get('description', 'Rejected')}",
                    )
                cids.append(cid)
        elif hasattr(adapter, "submit_two_leg_entry"):
            cids = adapter.submit_two_leg_entry(
                group_id,
                "MANUAL_ONECLICK",
                sym,
                direction,
                vol_cents,
                body.sl_price,
                tp1,
                body.tp2_price or tp1,
            )
        else:
            cid = make_client_order_id(group_id, "S1")
            adapter.submit_order(
                OrderRequest(cid, group_id, "MANUAL_ONECLICK", sym, direction, vol_cents, body.sl_price, tp1, "SINGLE")
            )
            cids = [cid]

        build_pos = getattr(request.app.state, "build_positions_payload", None)
        pos_payload = build_pos(adapter) if callable(build_pos) else {"positions": [], "equity": adapter.get_equity()}
        await _broadcast_user_positions(request, uid, adapter, user.get("role") == "admin")

        used_rpc = hasattr(adapter, "submit_market_order_rpc")
        return {
            "status": "FILLED" if used_rpc else "SUBMITTED",
            "symbol": sym,
            "direction": body.direction,
            "risk_pct": approval.adjusted_risk_pct,
            "volume_cents": vol_cents,
            "client_order_ids": cids,
            "positions": pos_payload.get("positions", []),
            "equity": pos_payload.get("equity"),
        }

    @router.get("/positions")
    async def list_positions(request: Request, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        adapter, _fsm, _pb, _ctrl, sess = _resolve_ctx(request, user)
        mds = request.app.state.market_data
        db = request.app.state.db
        if adapter is not None:
            specs = getattr(adapter, "symbol_specs", {})
            pos = []
            total_unrealized = 0.0
            for p in adapter.get_open_positions():
                sym_u = p.symbol.upper()
                meta = get_symbol_meta(sym_u)
                spec = specs.get(p.symbol)
                lot_size = spec.lot_size if spec else meta.lot_size_cents
                lots = round(p.volume_cents / lot_size, 4) if lot_size else 0.0
                q_p = mds.live_quotes.get(sym_u)
                bid_q = float(q_p[0]) if (q_p is not None and len(q_p) >= 2) else None
                ask_q = float(q_p[1]) if (q_p is not None and len(q_p) >= 2) else None
                cur_px = resolve_exit_reference_price(p.direction, bid_q, ask_q, mds.last_price_for(p.symbol))
                if cur_px is not None and p.entry_price > 0 and lots > 0:
                    fx_q2a = compute_fx_quote_to_acct(sym_u, float(cur_px), live_quotes=mds.live_quotes)
                    unrealized = round((float(cur_px) - p.entry_price) * p.direction * lots * meta.contract_size * fx_q2a, 2)
                    total_unrealized += unrealized
                else:
                    unrealized = None
                spd_p = max(0.0, float(q_p[1]) - float(q_p[0])) if (q_p is not None and len(q_p) >= 2) else 0.0
                be_buf_p = compute_real_be_buffer(sym_u, live_spread=spd_p, commission_usd_per_lot_rt=7.0)
                is_rf_p = is_position_risk_free(p.direction, p.entry_price, p.stop_loss, be_buf_p)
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
                    "is_risk_free": is_rf_p,
                    "be_buffer": be_buf_p,
                })
            bal_v = (
                float(adapter.get_balance())
                if hasattr(adapter, "get_balance")
                else float(getattr(adapter, "balance", 0.0) or adapter.get_equity() or 0.0)
            )
            eq_v = float(adapter.get_equity())
            if bal_v > 0 and pos:
                eq_v = round(bal_v + total_unrealized, 2)
            used_margin: float | None = None
            free_margin: float | None = None
            if hasattr(adapter, "get_margin_status"):
                with contextlib.suppress(Exception):
                    mst = adapter.get_margin_status()
                    used_margin = round(float(mst.get("used_margin", 0.0)), 2)
                    free_margin = round(max(0.0, eq_v - used_margin), 2)
            return {
                "balance": round(bal_v, 2),
                "equity": round(eq_v, 2),
                "unrealized_pnl": round(total_unrealized, 2),
                "used_margin": used_margin,
                "free_margin": free_margin,
                "broker_connected": bool(getattr(adapter, "connected", False)),
                "reconciled": bool(getattr(adapter, "reconciled", False)),
                "positions": pos,
            }
        return {
            "balance": None,
            "equity": None,
            "unrealized_pnl": 0.0,
            "used_margin": None,
            "free_margin": None,
            "broker_connected": False,
            "reconciled": False,
            "positions": repo.get_open_positions_db(db) if (user.get("role") == "admin" and sess is None) else [],
        }

    @router.post("/positions/{pos_id}/close-half")
    async def close_half_position(request: Request, pos_id: int, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        adapter, _fsm, _pb, _ctrl, _sess = _resolve_ctx(request, user)
        if adapter is None:
            raise HTTPException(status_code=503, detail="No broker connected. Connect a broker first.")
        target = next((p for p in adapter.get_open_positions() if p.broker_position_id == pos_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail="Position not found")
        spec = getattr(adapter, "symbol_specs", {}).get(target.symbol.upper())
        meta = get_symbol_meta(target.symbol)
        step_v = getattr(spec, "step_volume", 1 if meta.is_crypto else 100) if spec else (1 if meta.is_crypto else 100)
        min_v = getattr(spec, "min_volume", 100 if not target.symbol.upper().startswith("XAG") else 5000) if spec else (100 if not target.symbol.upper().startswith("XAG") else 5000)
        half_vol = max(min_v, ((target.volume_cents // 2) // step_v) * step_v)
        if hasattr(adapter, "close_position_rpc"):
            res = await adapter.close_position_rpc(pos_id, half_vol)
            if not res.get("ok"):
                raise HTTPException(status_code=400, detail=f"{res.get('error_code')}: {res.get('description')}")
        else:
            adapter.close_position(pos_id, half_vol)
        await _broadcast_user_positions(request, int(user["user_id"]), adapter, user.get("role") == "admin")
        return {"ok": True, "closed_volume_cents": half_vol}

    @router.post("/positions/{pos_id}/move-be")
    async def move_position_be(request: Request, pos_id: int, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        adapter, _fsm, _pb, _ctrl, _sess = _resolve_ctx(request, user)
        if adapter is None:
            raise HTTPException(status_code=503, detail="No broker connected. Connect a broker first.")
        target = next((p for p in adapter.get_open_positions() if p.broker_position_id == pos_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail="Position not found")
        if hasattr(adapter, "amend_sl_tp_rpc"):
            res = await adapter.amend_sl_tp_rpc(pos_id, target.entry_price, target.take_profit)
            if not res.get("ok"):
                raise HTTPException(status_code=400, detail=f"{res.get('error_code')}: {res.get('description')}")
        else:
            adapter.amend_sl_tp(pos_id, target.entry_price, target.take_profit)
        await _broadcast_user_positions(request, int(user["user_id"]), adapter, user.get("role") == "admin")
        return {"ok": True, "new_sl": target.entry_price}

    @router.post("/positions/{pos_id}/attach-tp-plan")
    async def attach_manual_tp_plan(request: Request, pos_id: int, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        """Attach TP1->Risk-Free->TP2->TP3 auto-management plan to any manually opened position."""
        adapter, _fsm, _pb, _ctrl, _sess = _resolve_ctx(request, user)
        if adapter is None:
            raise HTTPException(status_code=503, detail="No broker connected. Connect a broker first.")
        target = next((p for p in adapter.get_open_positions() if p.broker_position_id == pos_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail="Position not found")
        sym_u = target.symbol.upper()
        spec = getattr(adapter, "symbol_specs", {}).get(sym_u)
        digits = spec.digits if spec else (2 if sym_u.startswith("XAU") else 5)
        entry = float(target.entry_price)
        sl = float(target.stop_loss or 0.0)
        if sl > 0 and abs(entry - sl) > 1e-6:
            sl_dist = abs(entry - sl)
        else:
            sl_dist = 4.5 if sym_u.startswith("XAU") else 0.0020
            sl = round(entry - target.direction * sl_dist, digits)
        tp1 = round(entry + target.direction * (sl_dist * 1.2), digits)
        tp2 = round(entry + target.direction * (sl_dist * 2.0), digits)
        tp3 = round(entry + target.direction * (sl_dist * 3.0), digits)

        if hasattr(adapter, "amend_sl_tp_rpc"):
            res = await adapter.amend_sl_tp_rpc(pos_id, sl, tp3)
            if not res.get("ok"):
                raise HTTPException(status_code=400, detail=f"{res.get('error_code')}: {res.get('description')}")
        else:
            adapter.amend_sl_tp(pos_id, sl, tp3)

        pos_mgr = getattr(request.app.state, "pos_auto_mgr", None)
        if pos_mgr is not None and hasattr(pos_mgr, "register_targets"):
            pos_mgr.register_targets(pos_id, tp1, tp2, tp3)
        pos_meta = getattr(request.app.state, "position_meta", None)
        if isinstance(pos_meta, dict) and target.client_order_id:
            pos_meta[target.client_order_id] = {
                "strategy_id": "MANUAL_TP3",
                "risk_usd": 1.0,
                "modules": ["MANUAL"],
                "tf": "15m",
                "tp1_price": tp1,
                "tp2_price": tp2,
                "tp3_price": tp3,
            }
            with contextlib.suppress(Exception):
                repo.set_state(request.app.state.db, "position_meta", pos_meta)
        await _broadcast_user_positions(request, int(user["user_id"]), adapter, user.get("role") == "admin")
        return {"ok": True, "sl_price": sl, "tp1_price": tp1, "tp2_price": tp2, "tp3_price": tp3}

    @router.post("/positions/{pos_id}/close")
    async def close_full_position(request: Request, pos_id: int, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        adapter, _fsm, _pb, _ctrl, _sess = _resolve_ctx(request, user)
        if adapter is None:
            raise HTTPException(status_code=503, detail="No broker connected. Connect a broker first.")
        target = next((p for p in adapter.get_open_positions() if p.broker_position_id == pos_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail="Position not found")
        if hasattr(adapter, "close_position_rpc"):
            res = await adapter.close_position_rpc(pos_id, None)
            if not res.get("ok"):
                raise HTTPException(status_code=400, detail=f"{res.get('error_code')}: {res.get('description')}")
        else:
            adapter.close_position(pos_id, None)
        broadcast_pos = getattr(request.app.state, "broadcast_positions_for_user", None)
        if callable(broadcast_pos):
            await broadcast_pos(int(user["user_id"]), adapter)
        build_pos = getattr(request.app.state, "build_positions_payload", None)
        pos_payload = build_pos(adapter) if callable(build_pos) else {"positions": []}
        return {"ok": True, "closed_position_id": pos_id, "positions": pos_payload.get("positions", [])}

    @router.patch("/positions/{pos_id}/sltp")
    async def patch_position_sltp(request: Request, pos_id: int, body: PositionSltpPatch, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        adapter, _fsm, _pb, _ctrl, _sess = _resolve_ctx(request, user)
        if adapter is None:
            raise HTTPException(status_code=503, detail="No broker connected. Connect a broker first.")
        target = next((p for p in adapter.get_open_positions() if p.broker_position_id == pos_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail="Position not found")
        new_sl = None if body.clear_sl else (body.stop_loss if body.stop_loss is not None else (target.stop_loss or None))
        new_tp = None if body.clear_tp else (body.take_profit if body.take_profit is not None else target.take_profit)
        mds = request.app.state.market_data
        sym_u = target.symbol.upper()
        q_live = mds.live_quotes.get(sym_u)
        live_px: float | None = (
            (float(q_live[0]) + float(q_live[1])) * 0.5
            if q_live is not None and len(q_live) >= 2 and q_live[0] > 0 and q_live[1] > 0
            else getattr(adapter, "_last_prices", {}).get(sym_u)
        )
        if live_px and float(live_px) > 0:
            if new_sl is not None:
                if target.direction == 1 and new_sl >= float(live_px):
                    raise HTTPException(status_code=400, detail="BUY Stop Loss must be below current price")
                if target.direction == -1 and new_sl <= float(live_px):
                    raise HTTPException(status_code=400, detail="SELL Stop Loss must be above current price")
            if new_tp is not None:
                if target.direction == 1 and new_tp <= float(live_px):
                    raise HTTPException(status_code=400, detail="BUY Take Profit must be above current price")
                if target.direction == -1 and new_tp >= float(live_px):
                    raise HTTPException(status_code=400, detail="SELL Take Profit must be below current price")
        elif target.entry_price and float(target.entry_price) > 0:
            # Offline/mock fallback: allow breakeven (new_sl == entry_price) while guarding wrong-side SL/TP
            if new_sl is not None:
                if target.direction == 1 and new_sl > float(target.entry_price):
                    raise HTTPException(status_code=400, detail="BUY Stop Loss cannot exceed entry price without live quote")
                if target.direction == -1 and new_sl < float(target.entry_price):
                    raise HTTPException(status_code=400, detail="SELL Stop Loss cannot be below entry price without live quote")
            if new_tp is not None:
                if target.direction == 1 and new_tp <= float(target.entry_price):
                    raise HTTPException(status_code=400, detail="BUY Take Profit must be above entry price")
                if target.direction == -1 and new_tp >= float(target.entry_price):
                    raise HTTPException(status_code=400, detail="SELL Take Profit must be below entry price")
        if hasattr(adapter, "amend_sl_tp_rpc"):
            res = await adapter.amend_sl_tp_rpc(pos_id, new_sl, new_tp, clear_sl=body.clear_sl, clear_tp=body.clear_tp)
            if not res.get("ok"):
                raise HTTPException(status_code=400, detail=f"{res.get('error_code')}: {res.get('description')}")
        else:
            try:
                adapter.amend_sl_tp(pos_id, new_sl, new_tp, clear_sl=body.clear_sl, clear_tp=body.clear_tp)
            except TypeError:
                adapter.amend_sl_tp(pos_id, new_sl, new_tp)
        broadcast_pos = getattr(request.app.state, "broadcast_positions_for_user", None)
        if callable(broadcast_pos):
            await broadcast_pos(int(user["user_id"]), adapter)
        build_pos = getattr(request.app.state, "build_positions_payload", None)
        pos_payload = build_pos(adapter) if callable(build_pos) else {"positions": []}
        return {
            "ok": True,
            "broker_position_id": pos_id,
            "stop_loss": new_sl,
            "take_profit": new_tp,
            "positions": pos_payload.get("positions", []),
        }

    @router.get("/orders/pending")
    async def list_pending_orders(request: Request, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        adapter, _fsm, _pb, _ctrl, _sess = _resolve_ctx(request, user)
        orders = adapter.get_pending_orders() if adapter is not None and hasattr(adapter, "get_pending_orders") else []
        return {"orders": orders}

    @router.delete("/orders/pending/{order_id}")
    async def cancel_pending_order(request: Request, order_id: int, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        adapter, _fsm, _pb, _ctrl, _sess = _resolve_ctx(request, user)
        if adapter is None or (not hasattr(adapter, "cancel_pending_order_rpc") and not hasattr(adapter, "cancel_pending_order")):
            raise HTTPException(status_code=503, detail="Broker adapter not connected")
        if hasattr(adapter, "cancel_pending_order_rpc"):
            res = await adapter.cancel_pending_order_rpc(order_id)
            if not res.get("ok"):
                raise HTTPException(status_code=400, detail=f"{res.get('error_code')}: {res.get('description')}")
        else:
            adapter.cancel_pending_order(order_id)
        broadcast_pos = getattr(request.app.state, "broadcast_positions_for_user", None)
        if callable(broadcast_pos):
            await broadcast_pos(int(user["user_id"]), adapter)
        orders = adapter.get_pending_orders() if hasattr(adapter, "get_pending_orders") else []
        return {"ok": True, "cancelled_order_id": order_id, "orders": orders}

    @router.get("/analytics/sessions")
    async def get_session_analytics(request: Request, _user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        db = request.app.state.db
        tel = quant_repo.list_execution_telemetry(db, limit=500)
        sessions: dict[str, dict[str, Any]] = {}
        weekdays: dict[int, dict[str, Any]] = {}
        day_names = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
        maes: list[float] = []
        mfes: list[float] = []
        slips: list[float] = []
        for r in tel:
            s = str(r.get("session") or "UNKNOWN")
            b = sessions.setdefault(s, {"session": s, "trades": 0})
            b["trades"] += 1
            dow = r.get("day_of_week")
            if dow is not None:
                d_i = int(dow) % 7
                wb = weekdays.setdefault(d_i, {"day": day_names[d_i], "trades": 0})
                wb["trades"] += 1
            if r.get("mae_r") is not None:
                maes.append(float(r["mae_r"]))
            if r.get("mfe_r") is not None:
                mfes.append(float(r["mfe_r"]))
            if r.get("slippage_pts") is not None:
                slips.append(float(r["slippage_pts"]))
        ol = getattr(request.app.state, "online_learner", None)
        return {
            "sessions": list(sessions.values()),
            "weekdays": [weekdays[k] for k in sorted(weekdays)],
            "avg_mae_r": round(sum(maes) / len(maes), 3) if maes else 0.0,
            "avg_mfe_r": round(sum(mfes) / len(mfes), 3) if mfes else 0.0,
            "avg_slippage_pts": round(sum(slips) / len(slips), 3) if slips else 0.0,
            "total_telemetry": len(tel),
            "module_stats": ol.get_module_stats() if ol is not None and hasattr(ol, "get_module_stats") else [],
            "unified_calibration": repo.get_state(db, "unified_calibration_report", None),
        }

    @router.get("/system/health-deep")
    async def get_deep_health(request: Request, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        if user.get("role") != "admin":
            raise HTTPException(status_code=403, detail="Admin privileges required")
        import os
        from pathlib import Path
        import psutil
        from brokers.ctrader_oauth import OAuthTokenManager

        cfg = request.app.state.settings
        db = request.app.state.db
        adapter = getattr(request.app.state, "adapter", None)
        mds = request.app.state.market_data
        ws_hub: WebSocketHub = request.app.state.ws_hub
        proc = psutil.Process()
        rss_mb = round(proc.memory_info().rss / (1024.0 * 1024.0), 2)
        open_fds = int(proc.num_fds()) if hasattr(proc, "num_fds") else (int(proc.num_handles()) if hasattr(proc, "num_handles") else 0)
        wal_path = Path(f"{cfg.DB_PATH}-wal")
        wal_mb = round(wal_path.stat().st_size / (1024.0 * 1024.0), 4) if wal_path.exists() else 0.0
        q_xau = mds.live_quotes.get("XAUUSD")
        tick_age_sec = round(max(0.0, time.time() - (q_xau[2] / 1000.0)), 1) if q_xau and q_xau[2] else None
        oauth_days = OAuthTokenManager(db, cfg.PIP_ENV).days_remaining()
        macro = getattr(request.app.state, "macro_snapshot", None) or {}
        with db.read() as c:
            orphan_cnt = int(c.execute("SELECT COUNT(*) FROM executions WHERE is_orphan = 1").fetchone()[0])
            dup_cids = int(c.execute("SELECT COUNT(*) FROM (SELECT client_order_id FROM position_legs WHERE client_order_id IS NOT NULL GROUP BY client_order_id HAVING COUNT(*) > 1)").fetchone()[0])
        return {
            "pid": os.getpid(),
            "env": cfg.PIP_ENV,
            "rss_mb": rss_mb,
            "open_fds": open_fds,
            "db_wal_mb": wal_mb,
            "ws_clients": len(ws_hub.clients),
            "last_xau_tick_age_sec": tick_age_sec,
            "broker_connected": bool(getattr(adapter, "connected", False)) if adapter is not None else False,
            "reconciled": bool(getattr(adapter, "reconciled", False)) if adapter is not None else False,
            "oauth_days_remaining": oauth_days,
            "fred_active": bool(cfg.FRED_API_KEY) or bool(macro.get("fred_active", False)),
            "orphan_count": orphan_cnt,
            "duplicate_cids": dup_cids,
            "ok": orphan_cnt == 0 and dup_cids == 0 and rss_mb < 750.0,
        }

    @router.get("/readiness")
    async def get_live_readiness(request: Request, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        if user.get("role") != "admin":
            raise HTTPException(status_code=403, detail="Admin privileges required")
        from scripts.live_readiness_check import evaluate_readiness

        cfg = request.app.state.settings
        db = request.app.state.db
        adapter = getattr(request.app.state, "adapter", None)
        macro = getattr(request.app.state, "macro_snapshot", None) or {}
        return evaluate_readiness(cfg=cfg, db=db, adapter=adapter, macro_snapshot=macro)

    @router.get("/audit/reconciliation")
    async def get_reconciliation_audit(request: Request, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        db = request.app.state.db
        uid = int(user["user_id"])
        adapter, _fsm, _pb, _ctrl, sess = _resolve_ctx(request, user)
        if (sess is not None and sess.connection_id is not None) or user.get("role") != "admin":
            u_execs = brokers_repo.list_user_executions(db, uid, limit=10_000)
            orphan_cnt = 0
            dup_cids = 0
            total_execs = len(u_execs)
        else:
            with db.read() as c:
                orphan_cnt = int(c.execute("SELECT COUNT(*) FROM executions WHERE is_orphan = 1").fetchone()[0])
                dup_cids = int(
                    c.execute(
                        "SELECT COUNT(*) FROM (SELECT client_order_id FROM position_legs WHERE client_order_id IS NOT NULL GROUP BY client_order_id HAVING COUNT(*) > 1)"
                    ).fetchone()[0]
                )
                total_execs = int(c.execute("SELECT COUNT(*) FROM executions").fetchone()[0])
        open_cnt = len(adapter.get_open_positions()) if adapter is not None else 0
        pend_cnt = len(adapter.get_pending_orders()) if adapter is not None and hasattr(adapter, "get_pending_orders") else 0
        reconciled = bool(getattr(adapter, "reconciled", False)) if adapter is not None else False
        return {
            "orphan_count": orphan_cnt,
            "duplicate_client_order_ids": dup_cids,
            "total_executions": total_execs,
            "open_positions_count": open_cnt,
            "pending_orders_count": pend_cnt,
            "reconciled": reconciled,
            "ok": orphan_cnt == 0 and dup_cids == 0,
        }

    @router.get("/account/profile")
    async def get_account_profile(request: Request, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        cfg = request.app.state.settings
        db = request.app.state.db
        uid = int(user["user_id"])
        adapter, fsm, _pb, _ctrl, sess = _resolve_ctx(request, user)
        effective_env = sess.env if sess is not None else cfg.PIP_ENV
        if (sess is not None and sess.connection_id is not None) or user.get("role") != "admin":
            u_execs = brokers_repo.list_user_executions(db, uid, limit=10_000)
            closed_cnt = sum(1 for r in u_execs if int(r.get("is_closing", 0)) == 1)
        else:
            with db.read() as c:
                closed_cnt = int(c.execute("SELECT COUNT(*) FROM executions WHERE is_closing = 1").fetchone()[0])
        specs_summary = {}
        if adapter is not None:
            for k, sp in getattr(adapter, "symbol_specs", {}).items():
                specs_summary[k] = {
                    "symbol_id": getattr(sp, "symbol_id", 0),
                    "digits": getattr(sp, "digits", 2),
                    "lot_size": getattr(sp, "lot_size", 10_000),
                    "min_volume": getattr(sp, "min_volume", 100),
                    "step_volume": getattr(sp, "step_volume", 100),
                    "sl_distance": getattr(sp, "sl_distance", 0),
                }
        return {
            "env": effective_env,
            "account_id": sess.account_id if sess is not None else (cfg.CTRADER_ACCOUNT_ID if user.get("role") == "admin" else ""),
            "account_mode": sess.account_mode if sess is not None else cfg.CTRADER_ACCOUNT_MODE,
            "db_path": cfg.DB_PATH if user.get("role") == "admin" else "isolated",
            "ledger_isolated": True,
            "closed_trades_count": closed_cnt,
            "micro_live_cap_active": effective_env == "LIVE" and closed_cnt < cfg.MICRO_LIVE_TRADES_GATE,
            "micro_live_max_lots": cfg.MICRO_LIVE_MAX_LOTS,
            "reconciled": bool(getattr(adapter, "reconciled", False)) if adapter is not None else False,
            "trading_enabled": bool(getattr(fsm, "trading_enabled", False)) if fsm is not None else False,
            "leverage_in_cents": int(getattr(adapter, "leverage_in_cents", 0)) if adapter is not None else 0,
            "symbol_specs": specs_summary,
        }

    @router.post("/orders/pending")
    async def create_pending_order(request: Request, body: PendingOrderRequest, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        uid = int(user["user_id"])
        order_limiter: OrderRateLimiter = getattr(request.app.state, "order_rate_limiter", None) or OrderRateLimiter()
        request.app.state.order_rate_limiter = order_limiter
        if not order_limiter.check(uid):
            raise HTTPException(status_code=429, detail="RATE_LIMITED: too many order requests")
        adapter, fsm, _pb, _ctrl, sess = _resolve_ctx(request, user)
        if adapter is None:
            raise HTTPException(status_code=503, detail="Broker adapter not connected")
        if fsm is not None and not fsm.trading_enabled:
            raise HTTPException(status_code=503, detail="Trading disabled until Startup Reconciliation completes")
        cfg = request.app.state.settings
        db = request.app.state.db
        effective_env = sess.env if sess is not None else cfg.PIP_ENV
        _enforce_live_graduation_gate(request, effective_env=effective_env, adapter=adapter, is_shadow=False)
        if effective_env == "LIVE":
            closed_cnt = _count_closed_trades(db, uid, sess)
            if closed_cnt < cfg.MICRO_LIVE_TRADES_GATE and body.lots > cfg.MICRO_LIVE_MAX_LOTS:
                raise HTTPException(
                    status_code=403,
                    detail=f"Micro-Live safety cap: max {cfg.MICRO_LIVE_MAX_LOTS} lot for first {cfg.MICRO_LIVE_TRADES_GATE} live trades",
                )
        sym = body.symbol.upper()
        now_utc = datetime.now(timezone.utc)
        if not is_crypto_symbol(sym):
            ro = check_rollover_blackout(now_utc)
            if not ro.allowed:
                raise HTTPException(status_code=403, detail=ro.reason)
        direction = 1 if body.direction == "BUY" else -1
        if body.sl_price is not None:
            ok_sl, err_sl = validate_sl_tp(direction, body.target_price, body.sl_price, body.tp_price)
            if not ok_sl:
                raise HTTPException(status_code=400, detail=err_sl)
        elif body.tp_price is not None:
            if (direction == 1 and body.tp_price <= body.target_price) or (direction == -1 and body.tp_price >= body.target_price):
                raise HTTPException(status_code=400, detail="Take Profit is on the wrong side of target_price")

        # Hard Anti-Hedge check on pending order creation
        open_exp_po: list[OpenExposure] = []
        pend_exp_po: list[OpenExposure] = []
        for op in adapter.get_open_positions():
            be_b_po = compute_real_be_buffer(op.symbol)
            open_exp_po.append(
                OpenExposure(
                    op.symbol,
                    "LIVE",
                    op.direction,
                    0.25,
                    is_risk_free=is_position_risk_free(op.direction, op.entry_price, op.stop_loss, be_b_po),
                )
            )
        if hasattr(adapter, "get_pending_orders"):
            for po in adapter.get_pending_orders():
                pend_exp_po.append(
                    OpenExposure(
                        str(po.get("symbol") or sym).upper(),
                        "PENDING",
                        int(po.get("direction") or 1),
                        0.0,
                        order_id=int(po["order_id"]) if po.get("order_id") is not None else None,
                    )
                )
        prm_po = PortfolioRiskManager(
            max_portfolio_heat_pct=cfg.HARD_MAX_PORTFOLIO_HEAT_PCT,
            max_symbol_heat_pct=cfg.HARD_MAX_SYMBOL_HEAT_PCT,
            max_usd_exposure_pct=cfg.HARD_MAX_USD_EXPOSURE_PCT,
        )
        po_approval = prm_po.evaluate(
            Signal("MANUAL_PENDING", sym, direction, "PENDING", body.target_price, body.sl_price or body.target_price, body.tp_price or body.target_price, None, int(now_utc.timestamp() * 1000)),
            0.25,
            open_exp_po,
            pending_orders=pend_exp_po,
            require_risk_free_for_pyramid=False,
            allow_cancel_opposite_pending=False,
        )
        if not po_approval.approved:
            raise HTTPException(status_code=403, detail=po_approval.reason)

        meta = get_symbol_meta(sym)
        spec = getattr(adapter, "symbol_specs", {}).get(sym)
        lot_size = getattr(spec, "lot_size", meta.lot_size_cents) if spec else meta.lot_size_cents
        step_vol = getattr(spec, "step_volume", 1 if meta.is_crypto else 100) if spec else (1 if meta.is_crypto else 100)
        min_vol = getattr(spec, "min_volume", 100) if spec else 100
        max_vol = getattr(spec, "max_volume", 10_000_000) if spec else 10_000_000
        vol_cents = max(min_vol, min(max_vol, int(round(body.lots * lot_size / step_vol)) * step_vol))
        gid = f"PO{int(now_utc.timestamp())}"
        if hasattr(adapter, "submit_pending_order_rpc"):
            res = await adapter.submit_pending_order_rpc(
                gid, "MANUAL_PENDING", sym, direction, body.order_type, vol_cents, body.target_price, body.sl_price, body.tp_price
            )
            if not res.get("ok"):
                raise HTTPException(status_code=400, detail=f"{res.get('error_code')}: {res.get('description')}")
            cid = str(res.get("client_order_id", ""))
        else:
            cid = adapter.submit_pending_order(
                gid, "MANUAL_PENDING", sym, direction, body.order_type, vol_cents, body.target_price, body.sl_price, body.tp_price
            )
        await _broadcast_user_positions(request, uid, adapter, user.get("role") == "admin")
        orders = adapter.get_pending_orders() if hasattr(adapter, "get_pending_orders") else []
        return {"ok": True, "status": "PENDING_SUBMITTED", "client_order_id": cid, "order_type": body.order_type, "lots": body.lots, "orders": orders}

    @router.get("/analytics/equity-curve")
    async def get_equity_curve(request: Request, user: Annotated[dict, Depends(require_jwt)], limit: int = Query(default=200, ge=10, le=1000)) -> dict[str, Any]:
        db = request.app.state.db
        cfg = request.app.state.settings
        _ad, _fsm, _pb, _ctrl, sess = _resolve_ctx(request, user)
        if sess is not None and sess.connection_id is not None:
            snaps = brokers_repo.list_user_equity_snapshots(db, int(user["user_id"]), limit=limit)
            return {"env": sess.env, "snapshots": snaps}
        if user.get("role") != "admin":
            return {"env": cfg.PIP_ENV, "snapshots": []}
        snaps = quant_repo.list_equity_snapshots(db, env=cfg.PIP_ENV, limit=limit)
        return {"env": cfg.PIP_ENV, "snapshots": snaps}

    @router.get("/analytics/attribution")
    async def get_strategy_attribution(request: Request, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        db = request.app.state.db
        uid = int(user["user_id"])
        _ad, _fsm, _pb, _ctrl, sess = _resolve_ctx(request, user)
        buckets: dict[str, dict[str, Any]] = {}
        if (sess is not None and sess.connection_id is not None) or user.get("role") != "admin":
            rows = brokers_repo.list_user_executions(db, uid, limit=1000)
            for r in rows:
                if int(r.get("is_closing", 0)) != 1:
                    continue
                tag = str(r.get("exec_type") or r.get("symbol") or "MANUAL")
                b = buckets.setdefault(tag, {"tag": tag, "trades": 0, "wins": 0, "net_profit": 0.0, "commission": 0.0})
                net = float(r.get("net_profit") or 0.0)
                b["trades"] += 1
                if net > 0:
                    b["wins"] += 1
                b["net_profit"] = round(b["net_profit"] + net, 2)
                b["commission"] = round(b["commission"] + float(r.get("commission") or 0.0), 2)
            return {"attribution": list(buckets.values())}

        with db.read() as c:
            rows = c.execute(
                "SELECT client_order_id, leg_tag, net_profit, commission FROM executions WHERE is_closing = 1"
            ).fetchall()
        for r in rows:
            cid = str(r["client_order_id"] or "")
            tag = cid.split("-")[0] if "-" in cid else str(r["leg_tag"] or "MANUAL")
            b = buckets.setdefault(tag, {"tag": tag, "trades": 0, "wins": 0, "net_profit": 0.0, "commission": 0.0})
            net = float(r["net_profit"] or 0.0)
            b["trades"] += 1
            if net > 0:
                b["wins"] += 1
            b["net_profit"] = round(b["net_profit"] + net, 2)
            b["commission"] = round(b["commission"] + float(r["commission"] or 0.0), 2)
        return {"attribution": list(buckets.values())}

    @router.get("/journal/export.csv")
    async def export_journal_csv(request: Request, user: Annotated[dict, Depends(require_jwt)]) -> Response:
        db = request.app.state.db
        uid = int(user["user_id"])
        _ad, _fsm, _pb, _ctrl, sess = _resolve_ctx(request, user)
        if (sess is not None and sess.connection_id is not None) or user.get("role") != "admin":
            rows = brokers_repo.list_user_executions(db, uid, limit=1000)
            lines = ["broker_deal_id,symbol,trade_side,exec_type,exec_price,volume,gross_profit,commission,net_profit,exec_ts_ms"]
            for r in rows:
                lines.append(
                    f"{r.get('broker_deal_id','')},{r.get('symbol','')},{r.get('trade_side','')},"
                    f"{r.get('exec_type','')},{r.get('exec_price',0)},{r.get('volume',0)},"
                    f"{r.get('gross_profit',0)},{r.get('commission',0)},{r.get('net_profit',0)},{r.get('exec_ts_ms',0)}"
                )
        else:
            rows = repo.get_recent_executions(db, limit=1000)
            lines = ["broker_deal_id,client_order_id,trade_side,exec_type,exec_price,volume_cents,gross_profit,commission,swap,net_profit,exec_ts_ms"]
            for r in rows:
                lines.append(
                    f"{r.get('broker_deal_id','')},{r.get('client_order_id','')},{r.get('trade_side','')},"
                    f"{r.get('exec_type','')},{r.get('exec_price',0)},{r.get('volume_cents',0)},"
                    f"{r.get('gross_profit',0)},{r.get('commission',0)},{r.get('swap',0)},{r.get('net_profit',0)},{r.get('exec_ts_ms',0)}"
                )
        return Response(
            content="\n".join(lines),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="pip_core_journal.csv"'},
        )

    @router.get("/prop-guard")
    async def get_prop_guard(request: Request, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        cfg = request.app.state.settings
        adapter, _fsm, breaker, _ctrl, sess = _resolve_ctx(request, user)
        cur_eq = float(adapter.get_equity() or 0.0) if adapter is not None else 0.0
        day_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        env_lbl = sess.env if sess is not None else cfg.PIP_ENV
        acct_lbl = sess.account_id if sess is not None else cfg.CTRADER_ACCOUNT_ID
        if breaker is not None and cur_eq > 0:
            st = breaker.evaluate(day_utc, cur_eq)
            return {
                "env": env_lbl,
                "account_id": acct_lbl,
                "day_utc": st.day_utc,
                "start_equity": st.start_equity,
                "peak_equity": st.peak_equity,
                "current_equity": st.current_equity,
                "daily_loss_pct": st.daily_loss_pct,
                "max_daily_loss_pct": st.max_daily_loss_pct,
                "trailing_dd_pct": st.trailing_dd_pct,
                "max_dd_pct": st.max_dd_pct,
                "effective_daily_limit_usd": st.effective_daily_limit_usd,
                "effective_dd_limit_usd": st.effective_dd_limit_usd,
                "locked": st.locked,
                "lock_reason": st.lock_reason,
                "daily_profit_usd": st.daily_profit_usd,
                "daily_profit_pct": st.daily_profit_pct,
                "daily_profit_target_usd": st.daily_profit_target_usd,
                "daily_profit_target_mode": st.daily_profit_target_mode,
                "daily_profit_peak_usd": st.daily_profit_peak_usd,
                "daily_target_reached": st.daily_target_reached,
                "daily_trail_floor_usd": st.daily_trail_floor_usd,
                "daily_trail_lock_pct": st.daily_trail_lock_pct,
                "profit_target_realism_warning": st.profit_target_realism_warning,
                "risk_scale_multiplier": st.risk_scale_multiplier,
            }
        return {
            "env": env_lbl,
            "account_id": acct_lbl,
            "day_utc": day_utc,
            "start_equity": 0.0,
            "peak_equity": 0.0,
            "current_equity": cur_eq,
            "daily_loss_pct": 0.0,
            "max_daily_loss_pct": cfg.HARD_MAX_DAILY_LOSS_PCT,
            "trailing_dd_pct": 0.0,
            "max_dd_pct": cfg.HARD_MAX_DRAWDOWN_PCT,
            "effective_daily_limit_usd": cfg.PROP_MIN_DAILY_LOSS_USD if cur_eq < cfg.PROP_SMALL_ACCOUNT_THRESHOLD_USD else 0.0,
            "effective_dd_limit_usd": cfg.PROP_MIN_MAX_DD_USD if cur_eq < cfg.PROP_SMALL_ACCOUNT_THRESHOLD_USD else 0.0,
            "locked": False,
            "lock_reason": None,
        }

    @router.post("/prop-guard/unlock")
    async def unlock_prop_guard(
        request: Request,
        user: Annotated[dict, Depends(require_jwt)],
        body: Optional[PropGuardUnlockRequest] = None,
    ) -> dict[str, Any]:
        if user.get("role") != "admin":
            raise HTTPException(status_code=403, detail="Admin privileges required")
        reason = (body.reason if body is not None else "").strip()
        if len(reason) < 3:
            raise HTTPException(status_code=400, detail="Explicit unlock reason is required (min 3 chars)")
        force_peak_reset = bool(body.force_peak_reset) if body is not None else False
        db = request.app.state.db
        cfg = request.app.state.settings
        adapter, fsm, breaker, _ctrl, sess = _resolve_ctx(request, user)
        cur_eq = float(adapter.get_equity() or 0.0) if adapter is not None else 0.0
        day_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        env_lbl = sess.env if sess is not None else cfg.PIP_ENV
        acct_lbl = sess.account_id if sess is not None else cfg.CTRADER_ACCOUNT_ID
        if breaker is None:
            raise HTTPException(status_code=503, detail="PropGuard not initialized")
        prev_reason = breaker.lock_reason
        st = breaker.unlock(day_utc, cur_eq, reset_peak=force_peak_reset)
        repo.set_state(
            db,
            "last_prop_guard_unlock",
            {
                "user_id": int(user["user_id"]),
                "reason": reason,
                "prev_lock_reason": prev_reason,
                "force_peak_reset": force_peak_reset,
                "ts_utc": int(time.time()),
            },
        )
        if fsm is not None and (adapter is None or getattr(adapter, "reconciled", True)):
            fsm.mark_reconciled()
        if sess is None or sess.connection_id is None:
            quant_repo.upsert_daily_risk_state(
                db,
                {
                    "day_utc": st.day_utc,
                    "start_equity": st.start_equity,
                    "peak_equity": st.peak_equity,
                    "locked": False,
                    "lock_reason": None,
                },
            )
        return {
            "ok": True,
            "env": env_lbl,
            "account_id": acct_lbl,
            "day_utc": st.day_utc,
            "start_equity": st.start_equity,
            "peak_equity": st.peak_equity,
            "current_equity": st.current_equity,
            "daily_loss_pct": st.daily_loss_pct,
            "max_daily_loss_pct": st.max_daily_loss_pct,
            "trailing_dd_pct": st.trailing_dd_pct,
            "max_dd_pct": st.max_dd_pct,
            "effective_daily_limit_usd": st.effective_daily_limit_usd,
            "effective_dd_limit_usd": st.effective_dd_limit_usd,
            "locked": st.locked,
            "lock_reason": st.lock_reason,
        }

    @router.get("/proposals")
    async def list_proposals(
        request: Request,
        user: Annotated[dict, Depends(require_jwt)],
        status: Optional[str] = Query(default=None),
        limit: int = Query(default=25, ge=1, le=100),
    ) -> dict[str, Any]:
        if user.get("role") != "admin":
            return {"proposals": [], "server_ts_utc": int(time.time())}
        db = request.app.state.db
        mds = request.app.state.market_data
        now_sec = int(time.time())

        # Auto-expire overdue PENDING proposals so UI & stats stay honest
        raw_all = quant_repo.list_trade_proposals(db, status="PENDING", limit=200)
        for p_chk in raw_all:
            exp_t = int(p_chk.get("expires_at_utc") or 0)
            if exp_t > 0 and exp_t < now_sec:
                quant_repo.update_proposal_status(db, str(p_chk["proposal_id"]), "EXPIRED")

        items = quant_repo.list_trade_proposals(db, status=status or None, limit=limit)
        enriched: list[dict[str, Any]] = []
        for it in items:
            sym_p = str(it.get("symbol") or "XAUUSD").upper()
            dir_p = int(it.get("direction") or 1)
            created_t = int(it.get("created_at_utc") or now_sec)
            exp_t = int(it.get("expires_at_utc") or 0)
            q_p = mds.live_quotes.get(sym_p)
            bid_q = float(q_p[0]) if (q_p is not None and len(q_p) >= 2) else None
            ask_q = float(q_p[1]) if (q_p is not None and len(q_p) >= 2) else None
            live_px = resolve_entry_reference_price(dir_p, bid_q, ask_q, mds.last_price_for(sym_p))
            entry_p = float(it.get("entry_price") or 0.0)
            drift_pct = (
                round(((float(live_px) - entry_p) / entry_p) * 100.0, 3)
                if (live_px is not None and entry_p > 0)
                else None
            )
            sl_p = float(it.get("sl_price") or 0.0)
            drift_ok, drift_r, drift_reason = check_proposal_price_drift(
                dir_p, entry_p, float(live_px or 0.0), sl_p, max_drift_r=0.45
            )
            enriched.append({
                **it,
                "age_sec": max(0, now_sec - created_t),
                "remaining_sec": max(0, exp_t - now_sec) if exp_t > 0 else 0,
                "live_price": round(float(live_px), get_symbol_meta(sym_p).digits) if live_px is not None else None,
                "price_drift_pct": drift_pct,
                "price_drift_r": drift_r,
                "price_drift_ok": drift_ok,
                "price_drift_reason": drift_reason,
            })
        return {"proposals": enriched, "server_ts_utc": now_sec}

    @router.post("/proposals/{proposal_id}/execute")
    async def execute_proposal(
        request: Request,
        proposal_id: str,
        user: Annotated[dict, Depends(require_jwt)],
        body: Optional[ProposalExecuteRequest] = None,
    ) -> dict[str, Any]:
        if user.get("role") != "admin":
            raise HTTPException(status_code=403, detail="Admin privileges required")
        db = request.app.state.db
        uid = int(user["user_id"])
        order_limiter: OrderRateLimiter = getattr(request.app.state, "order_rate_limiter", None) or OrderRateLimiter()
        request.app.state.order_rate_limiter = order_limiter
        if not order_limiter.check(uid):
            raise HTTPException(status_code=429, detail="RATE_LIMITED: too many order requests")
        adapter, fsm, _pb, _ctrl, sess = _resolve_ctx(request, user)
        hub: WebSocketHub = request.app.state.ws_hub

        props = quant_repo.list_trade_proposals(db, status=None, limit=100)
        prop = next((p for p in props if p["proposal_id"] == proposal_id), None)
        if prop is None:
            raise HTTPException(status_code=404, detail="Proposal not found")
        if prop["status"] != "PENDING":
            raise HTTPException(status_code=409, detail=f"Proposal already {prop['status']}")
        expires_at = int(prop.get("expires_at_utc") or 0)
        if expires_at > 0 and expires_at < int(time.time()):
            quant_repo.update_proposal_status(db, proposal_id, "EXPIRED")
            raise HTTPException(status_code=410, detail="PROPOSAL_EXPIRED")

        lots = float(body.lots) if body is not None else 0.01
        cfg = request.app.state.settings
        effective_env = sess.env if sess is not None else cfg.PIP_ENV
        _enforce_live_graduation_gate(request, effective_env=effective_env, adapter=adapter, is_shadow=bool((_ctrl or {}).get("shadow", False)))
        if effective_env == "LIVE":
            closed_cnt = _count_closed_trades(db, uid, sess)
            if closed_cnt < cfg.MICRO_LIVE_TRADES_GATE and lots > cfg.MICRO_LIVE_MAX_LOTS:
                raise HTTPException(
                    status_code=403,
                    detail=f"Micro-Live safety cap: max {cfg.MICRO_LIVE_MAX_LOTS} lot for first {cfg.MICRO_LIVE_TRADES_GATE} live trades",
                )
        sym = str(prop["symbol"]).upper()
        now_utc = datetime.now(timezone.utc)
        if not is_crypto_symbol(sym):
            ro = check_rollover_blackout(now_utc)
            if not ro.allowed:
                raise HTTPException(status_code=403, detail=ro.reason)

        if adapter is None:
            raise HTTPException(status_code=503, detail="Broker adapter not connected")
        if fsm is not None and not fsm.trading_enabled:
            raise HTTPException(status_code=503, detail="Trading disabled until Startup Reconciliation completes")
        coord_pr = getattr(request.app.state, "execution_coordinator", None)
        if coord_pr is not None and coord_pr.fsm is fsm:
            ok_ent_pr, ent_reason_pr = coord_pr.can_submit_new_entry()
            if not ok_ent_pr:
                raise HTTPException(status_code=503, detail=f"Trading disabled ({ent_reason_pr})")

        mds = request.app.state.market_data
        prop_dir = int(prop["direction"])
        q_pr = mds.live_quotes.get(sym)
        bid_pr = float(q_pr[0]) if (q_pr is not None and len(q_pr) >= 2) else None
        ask_pr = float(q_pr[1]) if (q_pr is not None and len(q_pr) >= 2) else None
        q_ts_pr = float(q_pr[2]) if (q_pr is not None and len(q_pr) >= 3) else None
        live_entry_pr = resolve_entry_reference_price(prop_dir, bid_pr, ask_pr, mds.last_price_for(sym))
        if live_entry_pr is not None and live_entry_pr > 0:
            drift_ok, _drift_r, drift_reason = check_proposal_price_drift(
                prop_dir, float(prop["entry_price"]), float(live_entry_pr), float(prop["sl_price"]), max_drift_r=0.6
            )
            if not drift_ok:
                raise HTTPException(status_code=409, detail=drift_reason)
        eq_pr = float(adapter.get_equity() or 0.0) if hasattr(adapter, "get_equity") else 0.0
        if eq_pr > 0:
            meta_pr = get_symbol_meta(sym)
            spec_pr = getattr(adapter, "symbol_specs", {}).get(sym)
            lot_sz_pr = getattr(spec_pr, "lot_size", meta_pr.lot_size_cents) if spec_pr else meta_pr.lot_size_cents
            step_pr = getattr(spec_pr, "step_volume", 1 if meta_pr.is_crypto else 100) if spec_pr else (1 if meta_pr.is_crypto else 100)
            min_pr = getattr(spec_pr, "min_volume", 100) if spec_pr else 100
            max_pr = getattr(spec_pr, "max_volume", 10_000_000) if spec_pr else 10_000_000
            rk_pr = evaluate_unified_order_risk(
                UnifiedRiskRequest(
                    symbol=sym,
                    direction=prop_dir,
                    entry_price=float(live_entry_pr or prop["entry_price"]),
                    proposal_entry_price=float(prop["entry_price"]),
                    sl_price=float(prop["sl_price"]),
                    tp_price=float(prop.get("tp3_price") or prop.get("tp2_price") or prop["tp1_price"]),
                    equity=eq_pr,
                    account_currency=str(getattr(adapter, "account_currency", "USD") or "USD"),
                    bid=bid_pr,
                    ask=ask_pr,
                    quote_ts_ms=q_ts_pr,
                    now_sec=now_utc.timestamp(),
                    enforce_quote_age=(q_ts_pr is not None and q_ts_pr > 0),
                    lot_size_cents=lot_sz_pr,
                    min_volume_cents=min_pr,
                    max_volume_cents=max_pr,
                    step_volume_cents=step_pr,
                    live_quotes=mds.live_quotes,
                    leverage=float(getattr(adapter, "leverage", 0) or 0) or None,
                    free_margin=float(getattr(adapter, "free_margin", 0) or 0) or None,
                )
            )
            if not rk_pr.approved:
                raise HTTPException(status_code=400, detail=f"RISK_REJECTED: {rk_pr.reason}")

        # Hard Anti-Hedge & Pyramiding check on proposal execution
        open_exp_pr: list[OpenExposure] = []
        pend_exp_pr: list[OpenExposure] = []
        for op in adapter.get_open_positions():
            be_b_pr = compute_real_be_buffer(op.symbol)
            open_exp_pr.append(
                OpenExposure(
                    op.symbol,
                    "LIVE",
                    op.direction,
                    0.5,
                    is_risk_free=is_position_risk_free(op.direction, op.entry_price, op.stop_loss, be_b_pr),
                )
            )
        if hasattr(adapter, "get_pending_orders"):
            for po in adapter.get_pending_orders():
                pend_exp_pr.append(
                    OpenExposure(
                        str(po.get("symbol") or sym).upper(),
                        "PENDING",
                        int(po.get("direction") or 1),
                        0.0,
                        order_id=int(po["order_id"]) if po.get("order_id") is not None else None,
                    )
                )
        prm_pr = PortfolioRiskManager(
            max_portfolio_heat_pct=cfg.HARD_MAX_PORTFOLIO_HEAT_PCT,
            max_symbol_heat_pct=cfg.HARD_MAX_SYMBOL_HEAT_PCT,
            max_usd_exposure_pct=cfg.HARD_MAX_USD_EXPOSURE_PCT,
        )
        pr_approval = prm_pr.evaluate(
            Signal(str(prop["strategy_id"]), sym, prop_dir, "PROPOSAL", float(prop["entry_price"]), float(prop["sl_price"]), float(prop["tp1_price"]), prop.get("tp2_price"), int(now_utc.timestamp() * 1000)),
            0.5,
            open_exp_pr,
            pending_orders=pend_exp_pr,
            require_risk_free_for_pyramid=True,
            allow_cancel_opposite_pending=True,
        )
        if not pr_approval.approved:
            raise HTTPException(status_code=403, detail=pr_approval.reason)
        for oid in pr_approval.cancel_pending_ids:
            if hasattr(adapter, "cancel_pending_order_rpc"):
                await adapter.cancel_pending_order_rpc(int(oid))
            elif hasattr(adapter, "cancel_pending_order"):
                adapter.cancel_pending_order(int(oid))
        meta = get_symbol_meta(sym)
        spec = getattr(adapter, "symbol_specs", {}).get(sym)
        lot_size = getattr(spec, "lot_size", meta.lot_size_cents) if spec else meta.lot_size_cents
        step_vol = getattr(spec, "step_volume", 1 if meta.is_crypto else 100) if spec else (1 if meta.is_crypto else 100)
        min_vol = getattr(spec, "min_volume", 100) if spec else 100
        max_vol = getattr(spec, "max_volume", 10_000_000) if spec else 10_000_000
        vol_cents = max(min_vol, min(max_vol, int(round(lots * lot_size / step_vol)) * step_vol))

        group_id = f"PR{int(now_utc.timestamp())}"
        tp_target = float(prop.get("tp3_price") or prop.get("tp2_price") or prop["tp1_price"])
        cids: list[str] = []
        acct_mode = sess.account_mode if sess is not None else cfg.CTRADER_ACCOUNT_MODE
        is_ctrader_hedging = (
            (sess is None and getattr(adapter, "account_mode", acct_mode) == "HEDGING")
            or (sess is not None and sess.broker_type == "CTRADER" and sess.account_mode == "HEDGING")
        )
        if is_ctrader_hedging and hasattr(adapter, "submit_two_leg_entry_rpc"):
            rpc_res = await adapter.submit_two_leg_entry_rpc(
                group_id,
                str(prop["strategy_id"]),
                sym,
                prop_dir,
                vol_cents,
                float(prop["sl_price"]),
                float(prop["tp1_price"]),
                tp_target,
            )
            if not rpc_res.get("ok"):
                raise HTTPException(
                    status_code=400,
                    detail=f"Broker rejected proposal [{rpc_res.get('error_code', 'ERR')}]: {rpc_res.get('description', 'Rejected')}",
                )
            cids = list(rpc_res.get("client_order_ids") or [])
        elif hasattr(adapter, "submit_market_order_rpc"):
            cid = make_client_order_id(group_id, "S1")
            rpc_res = await adapter.submit_market_order_rpc(
                OrderRequest(
                    cid,
                    group_id,
                    str(prop["strategy_id"]),
                    sym,
                    prop_dir,
                    vol_cents,
                    float(prop["sl_price"]),
                    tp_target,
                    "SINGLE",
                )
            )
            if not rpc_res.get("ok"):
                raise HTTPException(
                    status_code=400,
                    detail=f"Broker rejected proposal [{rpc_res.get('error_code', 'ERR')}]: {rpc_res.get('description', 'Rejected')}",
                )
            cids = [cid]
        elif hasattr(adapter, "submit_two_leg_entry"):
            cids = adapter.submit_two_leg_entry(
                group_id,
                str(prop["strategy_id"]),
                sym,
                prop_dir,
                vol_cents,
                float(prop["sl_price"]),
                float(prop["tp1_price"]),
                tp_target,
            )
        else:
            cid = make_client_order_id(group_id, "S1")
            adapter.submit_order(
                OrderRequest(
                    cid,
                    group_id,
                    str(prop["strategy_id"]),
                    sym,
                    prop_dir,
                    vol_cents,
                    float(prop["sl_price"]),
                    tp_target,
                    "SINGLE",
                )
            )
            cids = [cid]

        quant_repo.update_proposal_status(db, proposal_id, "EXECUTED")
        await hub.broadcast({"type": "proposal_updated", "payload": {"proposal_id": proposal_id, "status": "EXECUTED"}})
        await _broadcast_user_positions(request, uid, adapter, user.get("role") == "admin")
        build_pos = getattr(request.app.state, "build_positions_payload", None)
        pos_payload = build_pos(adapter) if callable(build_pos) else {"positions": [], "equity": adapter.get_equity()}
        return {
            "ok": True,
            "status": "EXECUTED",
            "lots": lots,
            "volume_cents": vol_cents,
            "client_order_ids": cids,
            "positions": pos_payload.get("positions", []),
            "equity": pos_payload.get("equity"),
            "balance": pos_payload.get("balance"),
        }

    @router.post("/proposals/{proposal_id}/dismiss")
    async def dismiss_proposal(request: Request, proposal_id: str, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        if user.get("role") != "admin":
            raise HTTPException(status_code=403, detail="Admin privileges required")
        db = request.app.state.db
        hub: WebSocketHub = request.app.state.ws_hub
        if not quant_repo.update_proposal_status(db, proposal_id, "DISMISSED"):
            raise HTTPException(status_code=404, detail="Proposal not found")
        await hub.broadcast({"type": "proposal_updated", "payload": {"proposal_id": proposal_id, "status": "DISMISSED"}})
        return {"ok": True, "status": "DISMISSED"}

    @router.post("/flatten")
    async def flatten_all(request: Request, body: FlattenRequest, user: Annotated[dict, Depends(require_jwt)]) -> dict[str, Any]:
        order_limiter: OrderRateLimiter = getattr(request.app.state, "order_rate_limiter", None) or OrderRateLimiter()
        request.app.state.order_rate_limiter = order_limiter
        if not order_limiter.check(int(user["user_id"])):
            raise HTTPException(status_code=429, detail="RATE_LIMITED: too many order requests")
        if body.confirm_token != "CONFIRM_FLATTEN":
            raise HTTPException(status_code=400, detail="2-step confirmation token mismatch")
        adapter, fsm, _pb, u_ctrl, u_sess = _resolve_ctx(request, user)
        db = request.app.state.db
        if fsm is not None:
            fsm.halt_trading()
        closed_cnt = 0
        if adapter is not None:
            if hasattr(adapter, "flatten_all"):
                closed_cnt = int(adapter.flatten_all())
            else:
                for p in adapter.get_open_positions():
                    adapter.close_position(p.broker_position_id, None)
                    closed_cnt += 1
        u_ctrl["flatten_requested"] = True
        if u_sess is not None and u_sess.connection_id is not None:
            request.app.state.session_manager.set_control_state(int(user["user_id"]), u_ctrl)
        elif user.get("role") == "admin":
            repo.set_state(db, "control_state", request.app.state.control_state)
        return {"ok": True, "closed": closed_cnt, "trading_enabled": False}

    @router.get("/chart/auto-analysis")
    async def get_chart_auto_analysis(
        request: Request,
        user: Annotated[dict, Depends(require_jwt)],
        symbol: str = "XAUUSD",
        tf: str = "15m",
    ) -> dict[str, Any]:
        from core.strategy_engine import normalize_engine_tf
        from core.structure_analyzer import build_auto_analysis_overlays

        mds = request.app.state.market_data
        sym_u = (symbol or "XAUUSD").strip().upper()
        norm_tf = normalize_engine_tf(tf)
        bars = mds.bars_by_symbol_tf.get(sym_u, {}).get(norm_tf, [])
        if not bars:
            bars = mds.bars_by_symbol_tf.get(sym_u, {}).get(norm_tf.lower(), [])
        if not bars:
            bars = mds.bars_by_symbol_tf.get(sym_u, {}).get(tf, [])
        armed_dict: dict[str, Any] | None = None
        v5_engs = getattr(request.app.state, "v5_entry_engines", None) or {}
        eng = v5_engs.get((sym_u, norm_tf))
        if eng is not None:
            st = eng.get_active_setup(sym_u, norm_tf)
            if st is not None:
                armed_dict = st.to_dict()
        return build_auto_analysis_overlays(bars[-1200:], symbol=sym_u, timeframe=norm_tf, armed_setup=armed_dict)

    @router.get("/risk/controls")
    async def get_risk_controls(
        request: Request,
        user: Annotated[dict, Depends(require_jwt)],
    ) -> dict[str, Any]:
        db = request.app.state.db
        cfg = request.app.state.settings
        adapter, _fsm, breaker, _ctrl, sess = _resolve_ctx(request, user)
        saved = repo.get_state(db, "risk_controls", None)
        rc = saved if isinstance(saved, dict) else {}
        cur_eq = float(adapter.get_equity() or 0.0) if adapter is not None else 0.0
        day_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        pg = breaker.evaluate(day_utc, cur_eq) if (breaker is not None and cur_eq > 0) else None
        return {
            "daily_profit_target_usd": float(rc.get("daily_profit_target_usd", getattr(cfg, "DAILY_PROFIT_TARGET_USD", 0.0))),
            "daily_profit_target_mode": str(rc.get("daily_profit_target_mode", getattr(cfg, "DAILY_PROFIT_TARGET_MODE", "HARD_STOP"))),
            "daily_profit_trail_lock_pct": float(rc.get("daily_profit_trail_lock_pct", getattr(cfg, "DAILY_PROFIT_TRAIL_LOCK_PCT", 0.75))),
            "max_single_trade_risk_pct": float(rc.get("max_single_trade_risk_pct", getattr(cfg, "PROP_MAX_SINGLE_TRADE_RISK_PCT", 3.0))),
            "small_account_strict_skip": bool(rc.get("small_account_strict_skip", getattr(cfg, "SMALL_ACCOUNT_STRICT_SKIP", True))),
            "max_consecutive_losses_session": int(rc.get("max_consecutive_losses_session", getattr(cfg, "MAX_CONSECUTIVE_LOSSES_SESSION", 3))),
            "auto_be_min_r": float(rc.get("auto_be_min_r", getattr(cfg, "AUTO_BE_MIN_R", 1.0))),
            "current_equity": round(cur_eq, 2),
            "daily_profit_usd": pg.daily_profit_usd if pg else 0.0,
            "daily_profit_pct": pg.daily_profit_pct if pg else 0.0,
            "daily_target_reached": pg.daily_target_reached if pg else False,
            "daily_trail_floor_usd": pg.daily_trail_floor_usd if pg else 0.0,
            "profit_target_realism_warning": pg.profit_target_realism_warning if pg else None,
            "locked": pg.locked if pg else False,
            "lock_reason": pg.lock_reason if pg else None,
            "env": sess.env if sess is not None else cfg.PIP_ENV,
        }

    @router.post("/risk/controls")
    async def update_risk_controls(
        request: Request,
        user: Annotated[dict, Depends(require_jwt)],
    ) -> dict[str, Any]:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="JSON object required")
        db = request.app.state.db
        cfg = request.app.state.settings
        prev = repo.get_state(db, "risk_controls", None)
        rc = dict(prev) if isinstance(prev, dict) else {}

        if "daily_profit_target_usd" in payload:
            v = float(payload["daily_profit_target_usd"])
            if not (0.0 <= v <= 100_000.0):
                raise HTTPException(status_code=400, detail="daily_profit_target_usd must be in [0, 100000]")
            rc["daily_profit_target_usd"] = round(v, 2)
        if "daily_profit_target_mode" in payload:
            m = str(payload["daily_profit_target_mode"]).strip().upper()
            if m not in ("HARD_STOP", "TRAIL_LOCK"):
                raise HTTPException(status_code=400, detail="daily_profit_target_mode must be HARD_STOP or TRAIL_LOCK")
            rc["daily_profit_target_mode"] = m
        if "daily_profit_trail_lock_pct" in payload:
            p = float(payload["daily_profit_trail_lock_pct"])
            if not (0.25 <= p <= 0.95):
                raise HTTPException(status_code=400, detail="daily_profit_trail_lock_pct must be in [0.25, 0.95]")
            rc["daily_profit_trail_lock_pct"] = round(p, 2)
        if "max_single_trade_risk_pct" in payload:
            r = float(payload["max_single_trade_risk_pct"])
            if not (0.25 <= r <= 10.0):
                raise HTTPException(status_code=400, detail="max_single_trade_risk_pct must be in [0.25, 10.0]")
            rc["max_single_trade_risk_pct"] = round(r, 2)
        if "small_account_strict_skip" in payload:
            rc["small_account_strict_skip"] = bool(payload["small_account_strict_skip"])
        if "max_consecutive_losses_session" in payload:
            k = int(payload["max_consecutive_losses_session"])
            if not (1 <= k <= 10):
                raise HTTPException(status_code=400, detail="max_consecutive_losses_session must be in [1, 10]")
            rc["max_consecutive_losses_session"] = k
        if "auto_be_min_r" in payload:
            b = float(payload["auto_be_min_r"])
            if not (0.5 <= b <= 2.5):
                raise HTTPException(status_code=400, detail="auto_be_min_r must be in [0.5, 2.5]")
            rc["auto_be_min_r"] = round(b, 2)

        repo.set_state(db, "risk_controls", rc)
        eff_target_usd = float(rc.get("daily_profit_target_usd", getattr(cfg, "DAILY_PROFIT_TARGET_USD", 0.0)))
        eff_target_mode = str(rc.get("daily_profit_target_mode", getattr(cfg, "DAILY_PROFIT_TARGET_MODE", "HARD_STOP")))
        eff_trail_pct = float(rc.get("daily_profit_trail_lock_pct", getattr(cfg, "DAILY_PROFIT_TRAIL_LOCK_PCT", 0.75)))
        sm_rc = getattr(request.app.state, "session_manager", None)
        if sm_rc is not None and hasattr(sm_rc, "sync_daily_profit_target"):
            sm_rc.sync_daily_profit_target(eff_target_usd, eff_target_mode, eff_trail_pct)
        adapter, _fsm, breaker, _ctrl, sess = _resolve_ctx(request, user)
        if breaker is not None:
            breaker.configure_daily_target(eff_target_usd, eff_target_mode, eff_trail_pct)
            cur_eq = float(adapter.get_equity() or 0.0) if adapter is not None else 0.0
            day_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            pg = breaker.evaluate(day_utc, cur_eq) if cur_eq > 0 else None
            if sess is not None and getattr(sess, "connection_id", None) is not None:
                brokers_repo.set_user_state(db, int(sess.user_id), "prop_guard_state", breaker.export_state())
            else:
                repo.set_state(db, "prop_guard_target_state", breaker.export_state())
        else:
            pg = None
        return {
            "ok": True,
            **rc,
            "daily_profit_usd": pg.daily_profit_usd if pg else 0.0,
            "daily_target_reached": pg.daily_target_reached if pg else False,
            "profit_target_realism_warning": pg.profit_target_realism_warning if pg else None,
            "locked": pg.locked if pg else False,
            "lock_reason": pg.lock_reason if pg else None,
        }

    @router.get("/brain/insights")
    async def get_brain_insights(
        request: Request,
        user: Annotated[dict, Depends(require_jwt)],
    ) -> dict[str, Any]:
        from fundamental.macro_proxies import compute_oil_gold_metrics

        db = request.app.state.db
        ol = getattr(request.app.state, "online_learner", None)
        mistakes = ol.get_mistake_insights() if ol is not None and hasattr(ol, "get_mistake_insights") else {
            "total_fingerprints": 0,
            "total_excursion_samples": 0,
            "blocked_patterns": [],
            "throttled_patterns": [],
            "lessons": [],
        }

        # Real Oil/Gold intermarket calculation strictly from broker feed bars (with 15m->1H causal resample fallback)
        from backtest.iterative_trainer_2020 import resample_ohlcv_bars
        from core.quant_brain.feature_engine import extract_quant_features

        mds = request.app.state.market_data
        oil_candidates = ("USOIL", "UKBRENT", "USCRUDE", "WTI", "XTIUSD", "UKOIL", "BRENT")
        oil_info: dict[str, Any] = {"available": False, "source": "UNAVAILABLE"}
        gold_map = mds.bars_by_symbol_tf.get("XAUUSD", {})
        gold_1h = gold_map.get("1H", []) or gold_map.get("1h", [])
        if len(gold_1h) < 6:
            gold_15m = gold_map.get("15m", [])
            if gold_15m:
                gold_1h = resample_ohlcv_bars(gold_15m[-400:], "1H")
        oil_sym = next((s for s in oil_candidates if s in mds.bars_by_symbol_tf), None)
        oil_1h_bars: list[Any] = []
        if oil_sym and gold_1h:
            omap = mds.bars_by_symbol_tf[oil_sym]
            oil_1h_bars = omap.get("1H", []) or omap.get("1h", [])
            if len(oil_1h_bars) < 6:
                oil_15m = omap.get("15m", [])
                if oil_15m:
                    oil_1h_bars = resample_ohlcv_bars(oil_15m[-400:], "1H")
            if len(oil_1h_bars) >= 6 and len(gold_1h) >= 6:
                om = compute_oil_gold_metrics([b.close for b in gold_1h], [b.close for b in oil_1h_bars])
                oil_info = {
                    "available": om.available,
                    "source": oil_sym,
                    "gold_oil_ratio": om.gold_oil_ratio,
                    "gold_oil_ratio_z": om.gold_oil_ratio_z,
                    "oil_chg_5d_pct": om.oil_chg_5d_pct,
                    "oil_intraday_pct": om.oil_intraday_pct,
                    "oil_gold_corr_20": om.oil_gold_corr_20,
                    "regime": om.regime,
                    "oil_macro_bias": om.oil_macro_bias,
                }

        # Real-data Bull/Bear Market Index (0-100) from XAUUSD MTF + Structure + RSI + Macro/Oil
        bull_bear: dict[str, Any] = {
            "available": False,
            "score": 50.0,
            "label": "Mild Bear",
            "fa_label": "خنثی / متعادل",
            "symbol": "XAUUSD",
        }
        g_15m = gold_map.get("15m", [])
        if len(g_15m) >= 210:
            feats_bb = extract_quant_features(
                g_15m[-280:],
                h1_bars=gold_map.get("1H"),
                h4_bars=gold_map.get("4H"),
                d1_bars=gold_map.get("1D"),
                oil_bars=oil_1h_bars if len(oil_1h_bars) >= 6 else None,
            )
            if feats_bb:
                last_f = feats_bb[-1]
                mtf_s = max(0.0, min(100.0, (float(last_f.mtf_consensus_score) + 100.0) / 2.0))
                struct_s = max(0.0, min(100.0, 50.0 + float(last_f.struct_bias) * 30.0 + float(last_f.ema_trend) * 20.0))
                mom_s = max(0.0, min(100.0, float(last_f.rsi14)))
                macro_snap = getattr(request.app.state, "macro_snapshot", None) or {}
                raw_macro = float(macro_snap.get("macro_score", 0.0) or 0.0)
                raw_oil = float(oil_info.get("oil_macro_bias", 0.0) or 0.0) if oil_info.get("available") else 0.0
                macro_oil_s = max(0.0, min(100.0, 50.0 + (raw_macro * 0.5 + raw_oil * 0.3)))
                score = round(max(0.0, min(100.0, 0.45 * mtf_s + 0.25 * struct_s + 0.15 * mom_s + 0.15 * macro_oil_s)), 1)
                if score < 20.0:
                    lbl_en, lbl_fa = "Strong Bear", "نزولی شدید"
                elif score < 40.0:
                    lbl_en, lbl_fa = "Bear", "نزولی"
                elif score < 60.0:
                    lbl_en, lbl_fa = "Mild Bear", "متعادل"
                elif score < 80.0:
                    lbl_en, lbl_fa = "Mild Bull", "صعودی ملایم"
                else:
                    lbl_en, lbl_fa = "Bull", "صعودی قوی"
                bull_bear = {
                    "available": True,
                    "score": score,
                    "label": lbl_en,
                    "fa_label": lbl_fa,
                    "symbol": "XAUUSD",
                    "components": {
                        "mtf": round(mtf_s, 1),
                        "structure": round(struct_s, 1),
                        "momentum": round(mom_s, 1),
                        "macro_oil": round(macro_oil_s, 1),
                    },
                }

        train_rep = repo.get_state(db, "iterative_training_report_2020", None)
        _ad_d, fsm_d, pb_d, ctrl_d, sess_d = _resolve_ctx(request, user)
        rw_d = (getattr(sess_d, "reward_engine", None) if (sess_d is not None and getattr(sess_d, "connection_id", None) is not None) else None) or getattr(request.app.state, "reward_engine", None)
        mode_map_d = repo.get_state(db, "strategy_modes", {})
        cfg_d = getattr(request.app.state, "settings", None)
        entry_diag = {
            "auto_trade": bool(ctrl_d.get("auto_trade", False)) if isinstance(ctrl_d, dict) else False,
            "scalp_trade": bool(ctrl_d.get("scalp_trade", False)) if isinstance(ctrl_d, dict) else False,
            "shadow": bool(ctrl_d.get("shadow", True)) if isinstance(ctrl_d, dict) else True,
            "paused": bool(ctrl_d.get("paused", False)) if isinstance(ctrl_d, dict) else False,
            "uni_mode": mode_map_d.get("PIP_UNIFIED", "SHADOW") if isinstance(mode_map_d, dict) else "SHADOW",
            "trading_enabled": bool(getattr(fsm_d, "trading_enabled", False)) if fsm_d is not None else False,
            "prop_guard_locked": bool(getattr(pb_d, "locked", False)) if pb_d is not None else False,
            "prop_guard_reason": getattr(pb_d, "lock_reason", None) if pb_d is not None else None,
            "last_auto_trade_skip_reason": getattr(request.app.state, "last_auto_trade_skip_reason", None),
            "last_scalp_skip_reason": getattr(request.app.state, "last_scalp_skip_reason", None),
            "active_timeframes": list(getattr(cfg_d, "AUTO_TRADE_TIMEFRAMES", ("15m", "30m", "1H"))),
            "htf_warm_status": {
                "h4_warm": bool((getattr(request.app.state, "unified_eval", None) or {}).get("htf_4h_trend", 0) != 0),
                "d1_warm": bool((getattr(request.app.state, "unified_eval", None) or {}).get("htf_d1_trend", 0) != 0),
            },
        }
        trackers_obj = getattr(request.app.state, "order_trackers", None)
        exp_enabled = bool(getattr(request.app.state, "experiment_registry_enabled", False))
        recent_exp_count = 0
        if exp_enabled:
            try:
                recent_exp_count = len(experiment_repo.list_experiments(db, limit=10))
            except Exception:
                recent_exp_count = 0
        zyphron3_gov = {
            "order_lifecycle_tracker_enabled": trackers_obj is not None,
            "tracked_orders_count": len(trackers_obj) if trackers_obj is not None else 0,
            "model_governance_gate_enabled": getattr(request.app.state, "model_governance_gate", None) is not None,
            "experiment_registry_enabled": exp_enabled,
            "recent_experiments_count": recent_exp_count,
        }
        orch = getattr(request.app.state, "unified_orchestrator", None)
        return {
            "mistake_memory": mistakes,
            "reward_engine": rw_d.status_dict() if rw_d is not None and hasattr(rw_d, "status_dict") else None,
            "entry_gate_diagnostics": entry_diag,
            "oil_gold_macro": oil_info,
            "bull_bear_index": bull_bear,
            "training_report_2020": train_rep if isinstance(train_rep, dict) else None,
            "zyphron3_governance": zyphron3_gov,
            "unified_orchestrator_6m": orch.get_sync_status() if orch is not None and hasattr(orch, "get_sync_status") else None,
        }

    @router.get("/brain/status")
    async def get_brain_status(
        request: Request,
        user: Annotated[dict, Depends(require_jwt)],
    ) -> dict[str, Any]:
        return await get_brain_insights(request, user)

    @router.post("/brain/reward/reset")
    async def reset_brain_reward(
        request: Request,
        user: Annotated[dict, Depends(require_jwt)],
    ) -> dict[str, Any]:
        _ad_r, _fsm_r, _pb_r, _ctrl_r, sess_r = _resolve_ctx(request, user)
        if sess_r is not None and getattr(sess_r, "connection_id", None) is not None and getattr(sess_r, "reward_engine", None) is not None:
            sess_r.reward_engine.reset()
            brokers_repo.set_user_state(request.app.state.db, int(sess_r.user_id), "reward_engine_state", sess_r.reward_engine.export_state())
            return {"ok": True, "reward_engine": sess_r.reward_engine.status_dict()}
        rw = getattr(request.app.state, "reward_engine", None)
        if rw is None or not hasattr(rw, "reset"):
            return {"ok": False}
        rw.reset()
        repo.set_state(request.app.state.db, "reward_engine_state", rw.export_state())
        return {"ok": True, "reward_engine": rw.status_dict()}

    @router.post("/brain/mistakes/reset")
    async def reset_brain_mistakes(
        request: Request,
        user: Annotated[dict, Depends(require_jwt)],
    ) -> dict[str, Any]:
        payload = {}
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        key = payload.get("key") if isinstance(payload, dict) else None
        ol = getattr(request.app.state, "online_learner", None)
        if ol is None or not hasattr(ol, "reset_mistake_memory"):
            return {"ok": False, "cleared": 0}
        cleared = ol.reset_mistake_memory(str(key) if key else None)
        repo.set_state(request.app.state.db, "online_learner_state", ol.export_state())
        return {"ok": True, "cleared": cleared}

    return router
