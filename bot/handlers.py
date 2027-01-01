"""aiogram v3 Dispatcher locked to TELEGRAM_ADMIN_ID with real /chart, /mtf, /stats & 2-step safety."""
from __future__ import annotations

from datetime import datetime, timezone
import logging
import re
import secrets
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, ClassVar
from urllib.parse import quote

import anyio
from aiogram import BaseMiddleware, Dispatcher, F, Router
from aiogram.filters import Command
from aiogram.types import (
    BotCommand,
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    MenuButtonWebApp,
    Message,
    ReplyKeyboardMarkup,
    TelegramObject,
    WebAppInfo,
)

from api.auth_tma import generate_otp_code, hash_auth_secret
from bot.chart_snapshot import render_chart_snapshot_png
from brokers.base import OrderRequest
from core.execution_fsm import make_client_order_id
from core.microstructure import check_rollover_blackout
from core.reward_engine import mode_from_score
from core.sessions import classify as classify_session
from fundamental.macro_scorer import evaluate_news_guard
from fundamental.models import EconomicEvent
from storage import auth_sessions_repo, brokers_repo, quant_repo, repositories as repo
from storage.db import Database

logger = logging.getLogger(__name__)
_LOGIN_CHALLENGE_RE = re.compile(r"^[0-9a-f]{16,64}$")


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


class ApprovedUserMiddleware(BaseMiddleware):
    """Allows admin and approved Mini App users (or any Telegram user when allow_public_users=True)."""

    def __init__(self, admin_id: int, db: Database | None = None, allow_public: bool = True) -> None:
        self.admin_id = admin_id
        self.db = db
        self.allow_public = allow_public

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        if user is None:
            return None
        uid = int(user.id)
        if uid == self.admin_id:
            return await handler(event, data)
        if self.db is not None:
            db_u = brokers_repo.get_user(self.db, uid)
            if db_u is not None and not db_u.get("is_approved"):
                return None
            if not self.allow_public and db_u is None:
                return None
        elif not self.allow_public:
            return None
        return await handler(event, data)


@dataclass(slots=True)
class _PendingAction:
    action: str
    expires_at: float
    user_id: int | None = None


class TwoStepConfirmManager:
    """30-second one-time confirmation gate for PAUSE_NEW_ENTRIES, SHADOW_ONLY, RISK_CHANGE, FLATTEN_ALL."""

    ALLOWED_ACTIONS: ClassVar[frozenset[str]] = frozenset({
        "PAUSE_NEW_ENTRIES",
        "SHADOW_ONLY",
        "RISK_CHANGE",
        "FLATTEN_ALL",
        "UNLOCK_PROP_GUARD",
    })

    def __init__(self, ttl_sec: float = 30.0) -> None:
        self.ttl_sec = ttl_sec
        self._tokens: dict[str, _PendingAction] = {}

    def create(self, action: str, now: float | None = None, user_id: int | None = None) -> str:
        allowed = action in self.ALLOWED_ACTIONS or bool(
            re.fullmatch(r"SET_DAILY_TARGET:\d+(?:\.\d{1,2})?:(?:HARD_STOP|TRAIL_LOCK)", action)
        )
        if not allowed:
            raise ValueError(f"Unsupported action: {action}")
        t = now if now is not None else time.monotonic()
        token = secrets.token_hex(6)
        self._tokens[token] = _PendingAction(action=action, expires_at=t + self.ttl_sec, user_id=user_id)
        return token

    def confirm(self, token: str, now: float | None = None, user_id: int | None = None) -> str | None:
        t = now if now is not None else time.monotonic()
        pending = self._tokens.get(token)
        if pending is None:
            return None
        if t > pending.expires_at:
            self._tokens.pop(token, None)
            return None
        if pending.user_id is not None and user_id != pending.user_id:
            return None
        self._tokens.pop(token, None)
        return pending.action


BTN_STATUS = "📊 وضعیت"
BTN_RISK = "🛡 ریسک"
BTN_CHART = "📈 چارت"
BTN_BACKTEST = "🧪 بکتست"
BTN_HELP = "❓ راهنما"


def build_main_reply_keyboard(webapp_url: str) -> ReplyKeyboardMarkup:
    """Persistent in-chat keyboard with one-tap Mini App button so user never needs to send /start."""
    sep = "&" if "?" in webapp_url else "?"
    brokers_url = f"{webapp_url}{sep}tab=brokers"
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🚀 ترمینال Zyphron Trader", web_app=WebAppInfo(url=webapp_url))],
            [KeyboardButton(text=BTN_STATUS), KeyboardButton(text=BTN_RISK), KeyboardButton(text=BTN_CHART)],
            [KeyboardButton(text=BTN_BACKTEST), KeyboardButton(text="🔗 بروکر", web_app=WebAppInfo(url=brokers_url)), KeyboardButton(text=BTN_HELP)],
        ],
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="یک گزینه را لمس کنید یا دستور / را بزنید…",
    )


def get_bot_commands() -> list[BotCommand]:
    """Registered Telegram `/` command menu."""
    return [
        BotCommand(command="start", description="منوی اصلی و دکمه ترمینال"),
        BotCommand(command="status", description="وضعیت زنده بات، اکانت و بروکر"),
        BotCommand(command="risk", description="خلاصه ریسک، ضد-هج و Prop-Guard"),
        BotCommand(command="stats", description="آمار واقعی معاملات بروکر"),
        BotCommand(command="chart", description="تصویر زنده چارت XAUUSD"),
        BotCommand(command="mtf", description="ماتریس روند ۷ تایم‌فریم"),
        BotCommand(command="backtest", description="گزارش واقعی بکتست ۶ ساله (2021→الان)"),
        BotCommand(command="brokers", description="مدیریت اتصال بروکرها"),
        BotCommand(command="connect", description="اتصال سریع cTrader / Binance / Bybit"),
        BotCommand(command="autotrade", description="روشن/خاموش معامله خودکار"),
        BotCommand(command="scalp", description="روشن/خاموش اسکلپ ۵دقیقه"),
        BotCommand(command="pause", description="توقف موقت ورود جدید (۲مرحله‌ای)"),
        BotCommand(command="shadow", description="حالت سایه فقط‌تحلیل (۲مرحله‌ای)"),
        BotCommand(command="unlock", description="آزادسازی قفل Prop-Guard (۲مرحله‌ای)"),
        BotCommand(command="dailytarget", description="تارگت سود روزانه دلخواه ($20/$50) (۲مرحله‌ای)"),
        BotCommand(command="flatten", description="بستن اضطراری همه معاملات (۲مرحله‌ای)"),
        BotCommand(command="help", description="راهنمای کامل بات و امکانات"),
    ]


async def configure_bot_ui(bot: Any, webapp_url: str) -> None:
    """Register persistent Chat Menu Button (WebApp), `/` commands, and bot descriptions."""
    if bot is None:
        return
    if hasattr(bot, "set_chat_menu_button") and webapp_url:
        # Keep MenuButtonWebApp text ultra-short and single-direction so Telegram never overflows/clips the pill
        await bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(text="PIP", web_app=WebAppInfo(url=webapp_url))
        )
    if hasattr(bot, "set_my_commands"):
        await bot.set_my_commands(commands=get_bot_commands())
    if hasattr(bot, "set_my_short_description"):
        await bot.set_my_short_description(
            short_description="ترمینال ترید الگوریتمی Zyphron Trader · مدیریت ریسک سخت · هیت‌مپ و بروکر زنده"
        )
    if hasattr(bot, "set_my_description"):
        await bot.set_my_description(
            description=(
                "Zyphron Trader — دستیار و ترمینال ترید هوشمند\n"
                "• قفل سخت ضد-هج و ریسک‌فری واقعی (پوشش اسپرد و کمیسیون)\n"
                "• بکتست ۶ ساله واقعی (2021→الان) و گیتینگ خودکار سشن‌ها\n"
                "• هیت‌مپ احتمالی دوطرفه بدون دیتای ساختگی\n"
                "• مدیریت کامل بروکرها، نمادهای فارکس، نفت، شاخص‌ها و کریپتو\n"
                "⚠️ هشدار ریسک: معاملات مالی با اهرم دارای ریسک بالای از دست رفتن سرمایه است."
            )
        )


def build_dispatcher(
    admin_id: int,
    webapp_url: str,
    confirm_mgr: TwoStepConfirmManager | None = None,
    state_ref: dict[str, Any] | None = None,
    market_data: Any = None,
    db: Database | None = None,
    env_name: str = "DEMO",
    adapter: Any = None,
    fsm: Any = None,
    session_manager: Any = None,
    allow_public_users: bool = True,
    vault: Any = None,
    auth_secret: str = "",
    app_domain: str = "zafroon.zyphron.ir",
) -> Dispatcher:
    dp = Dispatcher()
    mgr = confirm_mgr or TwoStepConfirmManager()
    state = state_ref if state_ref is not None else {"paused": False, "shadow": False}

    router = Router()
    router.message.middleware(ApprovedUserMiddleware(admin_id, db=db, allow_public=allow_public_users))
    router.callback_query.middleware(ApprovedUserMiddleware(admin_id, db=db, allow_public=allow_public_users))

    def _ctx_for(uid: int) -> tuple[Any, Any, dict[str, Any], str, Any]:
        if session_manager is not None:
            sess = session_manager.get_session(uid)
            if sess is not None:
                return sess.adapter, sess.fsm, sess.control_state, sess.env, sess
            if uid != admin_id:
                return None, None, session_manager.get_control_state(uid), env_name, None
        return adapter, fsm, state, env_name, None

    def _save_user_state(uid: int, u_state: dict[str, Any], u_sess: Any) -> None:
        if session_manager is not None and ((u_sess is not None and u_sess.connection_id is not None) or uid != admin_id):
            session_manager.set_control_state(uid, u_state)
        elif db is not None and uid == admin_id:
            repo.set_state(db, "control_state", u_state)

    @router.message(Command("start"))
    async def cmd_start(msg: Message) -> None:
        raw_text = (getattr(msg, "text", None) or "").strip()
        parts = raw_text.split(maxsplit=1)
        if len(parts) == 2 and parts[1].startswith("login_"):
            challenge_id = parts[1][len("login_") :].strip().lower()
            try:
                if db is None or not auth_secret or not _LOGIN_CHALLENGE_RE.match(challenge_id):
                    await msg.answer("درخواست ورود نامعتبر یا منقضی است. لطفاً دوباره از داخل اپلیکیشن Zyphron Trader تلاش کنید.")
                    return
                uid = int(msg.from_user.id) if msg.from_user else 0
                if uid <= 0:
                    await msg.answer("شناسه کاربری تلگرام شناسایی نشد.")
                    return
                if not allow_public_users and uid != admin_id:
                    existing_u = brokers_repo.get_user(db, uid)
                    if existing_u is None or not existing_u.get("is_approved"):
                        await msg.answer("حساب شما مجوز ورود به اپلیکیشن را ندارد.")
                        return
                # Ensure user profile metadata stays synced with Telegram without disturbing approval flags.
                uname = str(getattr(msg.from_user, "username", "") or "")
                fname = str(getattr(msg.from_user, "first_name", "") or "")
                is_adm = bool(admin_id and uid == admin_id)
                brokers_repo.upsert_user(
                    db,
                    uid,
                    username=uname,
                    first_name=fname,
                    role="admin" if is_adm else "user",
                    is_approved=True if (is_adm or allow_public_users) else False,
                )
                code = generate_otp_code()
                code_hash = hash_auth_secret(code, auth_secret)
                ok, reason = auth_sessions_repo.bind_otp_code(db, challenge_id, uid, code_hash)
                if not ok:
                    if reason == "EXPIRED":
                        await msg.answer("⏳ این درخواست ورود منقضی شده است. لطفاً در اپلیکیشن روی «ورود با تلگرام» بزنید و کد جدید بگیرید.")
                    elif reason == "CONSUMED":
                        await msg.answer("این لینک ورود قبلاً استفاده شده است. لطفاً درخواست جدید بسازید.")
                    else:
                        await msg.answer("درخواست ورود پیدا نشد. لطفاً دوباره از داخل اپلیکیشن Zyphron Trader تلاش کنید.")
                    return
                safe_domain = (app_domain or "zafroon.zyphron.ir").strip()
                auth_link = f"https://{safe_domain}/app-auth?challenge={quote(challenge_id)}&code={quote(code)}"
                auth_kb = InlineKeyboardMarkup(
                    inline_keyboard=[
                        [InlineKeyboardButton(text="📲 بازگشت خودکار به Zyphron Trader", url=auth_link)],
                    ]
                )
                otp_msg = (
                    "🔐 <b>کد ورود به اپلیکیشن Zyphron Trader</b>\n\n"
                    f"کد یک‌بارمصرف شما: <code>{code}</code>\n"
                    "اعتبار کد: ۵ دقیقه\n\n"
                    "می‌توانید دکمه زیر را لمس کنید یا این کد ۶ رقمی را در اپلیکیشن وارد نمایید.\n"
                    "⚠️ اگر خودتان درخواست ورود نداده‌اید، این کد را به هیچ‌کس ندهید."
                )
                try:
                    await msg.answer(otp_msg, parse_mode="HTML", reply_markup=auth_kb)
                except TypeError:
                    await msg.answer(otp_msg, reply_markup=auth_kb)
                return
            except Exception as exc:
                logger.warning("Android OTP /start handler failed; falling back gracefully: %s", exc)
                await msg.answer("در تولید کد ورود خطای موقتی رخ داد. لطفاً دوباره تلاش کنید.")
                return

        sep = "&" if "?" in webapp_url else "?"
        brokers_url = f"{webapp_url}{sep}tab=brokers"
        orders_url = f"{webapp_url}{sep}tab=positions"
        strat_url = f"{webapp_url}{sep}tab=strategies"
        inline_kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="🚀 باز کردن ترمینال Zyphron Trader", web_app=WebAppInfo(url=webapp_url))],
                [
                    InlineKeyboardButton(text="📂 معاملات و تاریخچه", web_app=WebAppInfo(url=orders_url)),
                    InlineKeyboardButton(text="🧠 هوش و هیت‌مپ", web_app=WebAppInfo(url=strat_url)),
                ],
                [InlineKeyboardButton(text="🔗 اتصال / مدیریت بروکر", web_app=WebAppInfo(url=brokers_url))],
            ]
        )
        welcome = (
            "👋 به <b>Zyphron Trader</b> خوش آمدید!\n\n"
            "ترمینال معاملاتی الگوریتمی شما آماده است:\n"
            "• 🛡 <b>قفل سخت ضد-هج</b> (حداکثر ۱ جهت فعال در هر نماد)\n"
            "• 🔒 <b>ریسک‌فری واقعی</b> (پوشش کامل اسپرد و کمیسیون)\n"
            "• 🎯 <b>هیت‌مپ واقعی 2021→الان</b> (دوطرفه و بدون دیتای ماک)\n"
            "• 🌍 <b>پشتیبانی از نمادهای بروکر</b> (طلا، فارکس، نفت، شاخص‌ها و کریپتو)\n\n"
            "⚠️ <b>هشدار ریسک مالی:</b> معاملات فارکس/طلا/کریپتو با اهرم دارای ریسک بالای زیان است؛ مسئولیت تصمیم‌های معاملاتی با کاربر است.\n\n"
            "دکمه <b>«ترمینال Zyphron Trader»</b> همیشه در پایین چت فعال است."
        )
        try:
            await msg.answer(welcome, parse_mode="HTML", reply_markup=build_main_reply_keyboard(webapp_url))
            await msg.answer("دسترسی سریع بخش‌های ترمینال:", reply_markup=inline_kb)
        except TypeError:
            await msg.answer(welcome, reply_markup=inline_kb)

    @router.message(Command("help"))
    async def cmd_help(msg: Message) -> None:
        lines = [
            "📖 راهنمای دستورات Zyphron Trader:",
            "/status — وضعیت زنده اتصال بروکر و حساب",
            "/risk — خلاصه ریسک، Prop-Guard و سشن فعال",
            "/stats — آمار واقعی معاملات ثبت‌شده در بروکر",
            "/chart — تصویر زنده چارت XAUUSD",
            "/mtf — ماتریس روند ۷ تایم‌فریم",
            "/backtest — نتایج بکتست ۶ ساله واقعی (2021→الان)",
            "/brokers — لیست و مدیریت بروکرهای متصل",
            "/connect — اتصال سریع بروکر جدید (cTrader / Binance / Bybit)",
            "/autotrade — روشن/خاموش کردن معامله خودکار",
            "/scalp — روشن/خاموش کردن اسکلپ ۵دقیقه",
            "/pause · /shadow · /unlock · /flatten — دستورات کنترلی (تایید ۲مرحله‌ای)",
            "",
            "⚠️ هشدار ریسک: این ابزار مشاوره سرمایه‌گذاری نیست و معاملات دارای ریسک بالای از دست رفتن سرمایه است.",
        ]
        await msg.answer("\n".join(lines), reply_markup=build_main_reply_keyboard(webapp_url))

    @router.message(F.text == BTN_STATUS)
    async def kb_status(msg: Message) -> None:
        await cmd_status(msg)

    @router.message(F.text == BTN_RISK)
    async def kb_risk(msg: Message) -> None:
        await cmd_risk(msg)

    @router.message(F.text == BTN_CHART)
    async def kb_chart(msg: Message) -> None:
        await cmd_chart(msg)

    @router.message(F.text == BTN_BACKTEST)
    async def kb_backtest(msg: Message) -> None:
        await cmd_backtest(msg)

    @router.message(F.text == BTN_HELP)
    async def kb_help(msg: Message) -> None:
        await cmd_help(msg)

    @router.message(Command("connect"))
    async def cmd_connect(msg: Message) -> None:
        sep = "&" if "?" in webapp_url else "?"
        brokers_url = f"{webapp_url}{sep}tab=brokers"
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="Connect cTrader / Binance / Bybit", web_app=WebAppInfo(url=brokers_url))]
            ]
        )
        await msg.answer("Open the Brokers page to connect your personal cTrader or crypto exchange account:", reply_markup=kb)

    @router.message(Command("brokers"))
    async def cmd_brokers(msg: Message) -> None:
        uid = int(msg.from_user.id) if msg.from_user else admin_id
        sep = "&" if "?" in webapp_url else "?"
        brokers_url = f"{webapp_url}{sep}tab=brokers"
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="Manage Brokers", web_app=WebAppInfo(url=brokers_url))]
            ]
        )
        if db is None:
            await msg.answer("Broker storage not initialized.", reply_markup=kb)
            return
        conns = brokers_repo.list_connections_for_user(db, vault, uid)
        if not conns:
            await msg.answer("No saved broker profiles yet. Tap below to connect cTrader, Binance, or Bybit.", reply_markup=kb)
            return
        lines = [f"Saved Brokers ({len(conns)}):"]
        for c in conns:
            badge = " [ACTIVE]" if c.get("is_active") else ""
            oauth_info = f" · OAuth {c['oauth_days_remaining']}d" if c.get("oauth_days_remaining") is not None else ""
            lines.append(f"• {c['label']} ({c['broker_type']} {c['env']}){badge} — {c['status']}{oauth_info}")
        await msg.answer("\n".join(lines), reply_markup=kb)

    @router.message(Command("risk"))
    async def cmd_risk(msg: Message) -> None:
        uid = int(msg.from_user.id) if msg.from_user else admin_id
        u_ad, _u_fsm, _u_state, u_env, u_sess = _ctx_for(uid)
        eq = float(u_ad.get_equity() or 0.0) if u_ad is not None else 0.0
        positions = u_ad.get_open_positions() if u_ad is not None else []
        longs = sum(1 for p in positions if p.direction == 1)
        shorts = sum(1 for p in positions if p.direction == -1)

        daily_loss_pct = 0.0
        trailing_dd_pct = 0.0
        locked_txt = ""
        now_utc = datetime.now(timezone.utc)
        day_utc = now_utc.strftime("%Y-%m-%d")
        pb = getattr(u_sess, "prop_breaker", None) if u_sess is not None else None
        if pb is not None and eq > 0:
            st = pb.evaluate(day_utc, eq)
            daily_loss_pct = st.daily_loss_pct
            trailing_dd_pct = st.trailing_dd_pct
            if st.locked:
                locked_txt = f" | LOCKED ({st.lock_reason})"

        s_info = classify_session(now_utc)
        ro = check_rollover_blackout(now_utc)
        now_sec = int(now_utc.timestamp())
        news_txt = "CLEAR"
        if db is not None:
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
            ng = evaluate_news_guard("XAUUSD", now_sec, events)
            if ng.entry_blocked:
                news_txt = f"BLOCKED ({ng.reason})"

        hm = getattr(db, "_hm_cache", None)
        hm_txt = ""
        if db is not None:
            hm_state = repo.get_state(db, "house_money_state", None)
            if isinstance(hm_state, dict):
                floor_v = float(hm_state.get("principal_baseline_usd", 0.0)) + float(hm_state.get("locked_profit_usd", 0.0))
                net_v = float(hm_state.get("realized_net_usd", 0.0))
                free_v = max(0.0, net_v - float(hm_state.get("locked_profit_usd", 0.0)))
                hm_txt = f"\nHouse-Money: Floor ${floor_v:.2f} | Free Cushion ${free_v:.2f} | Brake={'ON' if hm_state.get('brake_active') else 'OFF'}"

        await msg.answer(
            f"Risk Summary [{u_env}]\n"
            f"Equity: ${eq:.2f} | Positions: {len(positions)} (L:{longs} / S:{shorts})\n"
            f"Prop-Guard: Daily Loss {daily_loss_pct:.2f}% | Trailing DD {trailing_dd_pct:.2f}%{locked_txt}\n"
            f"Session: {s_info.name} | Rollover: {'BLOCKED' if not ro.allowed else 'OK'} | News: {news_txt}"
            f"{hm_txt}"
        )

    @router.message(Command("status"))
    async def cmd_status(msg: Message) -> None:
        uid = int(msg.from_user.id) if msg.from_user else admin_id
        u_ad, u_fsm, u_state, u_env, _u_sess = _ctx_for(uid)
        px = market_data.last_price() if market_data is not None else None
        reg = market_data.regime_name if market_data is not None else "N/A"
        brk = u_ad.connected if u_ad is not None else False
        rec = u_ad.reconciled if u_ad is not None else False
        trd = u_fsm.trading_enabled if u_fsm is not None else False
        pos_cnt = len(u_ad.get_open_positions()) if u_ad is not None else 0
        eq = u_ad.get_equity() if u_ad is not None else 0.0
        feed = getattr(u_ad, "feed_source", "CTRADER" if u_ad is not None else "NOT_CONNECTED")
        v4_line = ""
        if db is not None:
            rep_v4 = repo.get_state(db, "iterative_training_report_2020", None)
            if isinstance(rep_v4, dict) and isinstance(rep_v4.get("timeframes"), dict):
                tfs_v4 = rep_v4["timeframes"]
                live_v4 = [k for k, v in tfs_v4.items() if isinstance(v, dict) and v.get("graduation_passed") is True]
                mv_cnt = sum(1 for v in tfs_v4.values() if isinstance(v, dict) and bool((v.get("meta_veto") or {}).get("enabled", False)))
                v4_line = f"\nV4 LIVE TFs: {', '.join(live_v4) if live_v4 else 'NONE (SHADOW)'} | MetaVeto ACTIVE: {mv_cnt}"
            rc_st = repo.get_state(db, "risk_controls", None)
            if isinstance(rc_st, dict) and float(rc_st.get("daily_profit_target_usd", 0.0) or 0.0) > 0.0:
                v4_line += f" | Daily Target: ${float(rc_st['daily_profit_target_usd']):.0f} ({rc_st.get('daily_profit_target_mode', 'HARD_STOP')})"
        tier_lbl = "MICRO" if eq < 300.0 else ("SMALL" if eq < 1000.0 else "STANDARD")
        rw_line = f"\nTier: {tier_lbl}"
        rw_obj = getattr(_u_sess, "reward_engine", None) if _u_sess is not None else None
        if rw_obj is not None and hasattr(rw_obj, "status_dict"):
            rw_st = rw_obj.status_dict()
            rw_adj = rw_st.get("active_adjustments") if isinstance(rw_st.get("active_adjustments"), dict) else {}
            rw_line += (
                f" | Reward: {float(rw_st.get('score', 0.0)):+.1f} "
                f"({rw_st.get('mode', 'NEUTRAL')}, Risk x{float(rw_adj.get('risk_multiplier', 1.0)):.2f})"
            )
        elif db is not None:
            rw_saved = repo.get_state(db, "reward_engine_state", None)
            if isinstance(rw_saved, dict):
                rw_score = float(rw_saved.get("score", 0.0) or 0.0)
                rw_line += f" | Reward: {rw_score:+.1f} ({mode_from_score(rw_score)})"
        await msg.answer(
            f"Zyphron Trader [{u_env}] · {feed}\n"
            f"XAUUSD: {px} | Regime: {reg}\n"
            f"Feed: {'UP' if brk else 'OFF'} | Reconciled: {rec} | Trading: {trd}\n"
            f"Equity: ${eq:.2f} | Open Positions: {pos_cnt}\n"
            f"auto_trade={u_state.get('auto_trade', True)} | scalp_trade={u_state.get('scalp_trade', False)} | paused={u_state.get('paused', False)} | shadow={u_state.get('shadow', False)}"
            f"{rw_line}{v4_line}"
        )

    @router.message(Command("stats"))
    async def cmd_stats(msg: Message) -> None:
        uid = int(msg.from_user.id) if msg.from_user else admin_id
        _u_ad, _u_fsm, _u_state, u_env, u_sess = _ctx_for(uid)
        if db is None:
            await msg.answer("دیتابیس در دسترس نیست.")
            return
        if u_sess is not None and u_sess.connection_id is not None:
            with db.read() as c:
                rows = c.execute(
                    "SELECT net_profit, commission FROM user_executions WHERE user_id = ? AND is_closing = 1",
                    (uid,),
                ).fetchall()
        else:
            with db.read() as c:
                rows = c.execute(
                    "SELECT net_profit, commission FROM executions WHERE is_closing = 1"
                ).fetchall()
        total = len(rows)
        if total == 0:
            await msg.answer(f"📊 آمار واقعی بروکر [{u_env}]\nهنوز معامله بسته‌شده واقعی ثبت نشده است. (برای گزارش بکتست ۶ ساله دستور /backtest را بزنید.)")
            return
        wins = sum(1 for r in rows if float(r["net_profit"] or 0.0) > 0)
        losses = sum(1 for r in rows if float(r["net_profit"] or 0.0) < 0)
        gw = sum(float(r["net_profit"] or 0.0) for r in rows if float(r["net_profit"] or 0.0) > 0)
        gl = abs(sum(float(r["net_profit"] or 0.0) for r in rows if float(r["net_profit"] or 0.0) < 0))
        net_pl = round(sum(float(r["net_profit"] or 0.0) for r in rows), 2)
        comm = round(sum(float(r["commission"] or 0.0) for r in rows), 2)
        wr = round((wins / total) * 100.0, 2)
        pf = round(gw / gl, 2) if gl > 0 else "—"
        await msg.answer(
            f"📊 آمار واقعی معاملات بروکر [{u_env}]\n"
            f"تعداد: {total} (برد: {wins} / باخت: {losses})\n"
            f"نرخ برد: {wr}% | Profit Factor: {pf}\n"
            f"سود/زیان خالص: ${net_pl:+.2f} (کمیسیون: ${comm:.2f})"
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
        png = await anyio.to_thread.run_sync(render_chart_snapshot_png, bars, "XAUUSD 15m (Zyphron Trader)", zones)
        await msg.answer_photo(
            photo=BufferedInputFile(png, filename="xauusd_15m.png"),
            caption=f"XAUUSD 15m | Regime: {market_data.regime_name} | Last: {market_data.last_price()}",
        )

    async def _ask_confirm(msg: Message, action: str, label: str) -> None:
        uid = int(msg.from_user.id) if msg.from_user else admin_id
        tok = mgr.create(action, user_id=uid)
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text=f"Confirm {label} (30s)", callback_data=f"cfm:{tok}")]]
        )
        await msg.answer(f"2-Step Confirmation required for {action}:", reply_markup=kb)

    @router.message(Command("autotrade"))
    async def cmd_autotrade(msg: Message) -> None:
        uid = int(msg.from_user.id) if msg.from_user else admin_id
        _u_ad, _u_fsm, u_state, _u_env, u_sess = _ctx_for(uid)
        u_state["auto_trade"] = not bool(u_state.get("auto_trade", False))
        u_state["auto_trade_explicit"] = True
        if u_state["auto_trade"]:
            u_state["flatten_requested"] = False
        _save_user_state(uid, u_state, u_sess)
        await msg.answer(f"🤖 Auto-Trade is now {'ON' if u_state['auto_trade'] else 'OFF'}.")

    @router.message(Command("scalp"))
    async def cmd_scalp(msg: Message) -> None:
        uid = int(msg.from_user.id) if msg.from_user else admin_id
        _u_ad, _u_fsm, u_state, _u_env, u_sess = _ctx_for(uid)
        u_state["scalp_trade"] = not bool(u_state.get("scalp_trade", True))
        _save_user_state(uid, u_state, u_sess)
        await msg.answer(f"⚡ M5 Gold Scalp Engine is now {'ON' if u_state['scalp_trade'] else 'OFF'}.")

    @router.message(Command("backtest"))
    async def cmd_backtest(msg: Message) -> None:
        if db is None:
            await msg.answer("Database unavailable.")
            return
        rep = repo.get_state(db, "real_spot_backtest_report", None)
        if not isinstance(rep, dict) or rep.get("status") != "COMPLETED":
            await msg.answer("No real Spot XAU/USD backtest report saved yet. Trigger from Operations Hub.")
            return
        n_s = rep.get("normal_engine") or {}
        sc_s = rep.get("scalp_engine") or {}
        c_s = rep.get("combined") or {}
        await msg.answer(
            f"📊 Real Spot XAU/USD Backtest ({rep.get('date_from')} -> {rep.get('date_to')})\n"
            f"Combined: {c_s.get('trades')} trades ({c_s.get('trades_per_day')}/wkday) | WR {c_s.get('win_rate_pct')}% | PF {c_s.get('profit_factor')} | Net {c_s.get('net_r')}R\n"
            f"Normal (15m+5m): {n_s.get('trades')}t ({n_s.get('trades_per_day')}/d) | WR {n_s.get('win_rate_pct')}% | PF {n_s.get('profit_factor')}\n"
            f"Scalp (5m EarlyRF): {sc_s.get('trades')}t ({sc_s.get('trades_per_day')}/d) | WR {sc_s.get('win_rate_pct')}% | PF {sc_s.get('profit_factor')}\n"
            f"House-Money Equity: ${rep.get('start_equity')} -> ${rep.get('end_equity')} (MaxDD {rep.get('max_dd_pct')}%)"
        )

    @router.message(Command("pause"))
    async def cmd_pause(msg: Message) -> None:
        await _ask_confirm(msg, "PAUSE_NEW_ENTRIES", "PAUSE")

    @router.message(Command("shadow"))
    async def cmd_shadow(msg: Message) -> None:
        await _ask_confirm(msg, "SHADOW_ONLY", "SHADOW")

    @router.message(Command("flatten"))
    async def cmd_flatten(msg: Message) -> None:
        await _ask_confirm(msg, "FLATTEN_ALL", "FLATTEN ALL")

    @router.message(Command("unlock"))
    async def cmd_unlock(msg: Message) -> None:
        await _ask_confirm(msg, "UNLOCK_PROP_GUARD", "UNLOCK PROP GUARD")

    @router.message(Command("dailytarget"))
    async def cmd_dailytarget(msg: Message) -> None:
        if db is None:
            await msg.answer("Database unavailable.")
            return
        parts = (msg.text or "").strip().split()
        prev = repo.get_state(db, "risk_controls", None)
        rc = dict(prev) if isinstance(prev, dict) else {}
        if len(parts) == 1:
            tgt = float(rc.get("daily_profit_target_usd", 0.0))
            mode = str(rc.get("daily_profit_target_mode", "HARD_STOP"))
            await msg.answer(
                f"🎯 تارگت سود روزانه فعلی: ${tgt:.2f} | حالت: {mode}\n"
                "برای تغییر:\n/dailytarget 20 HARD_STOP\n/dailytarget 50 TRAIL_LOCK\n/dailytarget 0 (غیرفعال)"
            )
            return
        try:
            tgt_val = max(0.0, min(100_000.0, float(parts[1])))
        except ValueError:
            await msg.answer("عدد نامعتبر است. مثال: /dailytarget 20 HARD_STOP")
            return
        mode_val = parts[2].strip().upper() if len(parts) >= 3 else str(rc.get("daily_profit_target_mode", "HARD_STOP"))
        if mode_val not in ("HARD_STOP", "TRAIL_LOCK"):
            await msg.answer("حالت باید HARD_STOP یا TRAIL_LOCK باشد.")
            return
        pending_action = f"SET_DAILY_TARGET:{tgt_val:.2f}:{mode_val}"
        await _ask_confirm(msg, pending_action, f"TARGET ${tgt_val:.2f} ({mode_val})")

    @router.callback_query(F.data.startswith("cfm:"))
    async def on_confirm(cb: CallbackQuery) -> None:
        uid = int(cb.from_user.id) if cb.from_user else admin_id
        tok = (cb.data or "").split(":", 1)[1]
        action = mgr.confirm(tok, user_id=uid)
        if action is None:
            await cb.answer("Expired or invalid confirmation.", show_alert=True)
            return
        u_ad, u_fsm, u_state, _u_env, u_sess = _ctx_for(uid)
        if action == "PAUSE_NEW_ENTRIES":
            u_state["paused"] = not bool(u_state.get("paused", False))
            if not u_state["paused"]:
                u_state["flatten_requested"] = False
        elif action == "SHADOW_ONLY":
            u_state["shadow"] = not bool(u_state.get("shadow", False))
        elif action.startswith("SET_DAILY_TARGET:"):
            parts_t = action.split(":")
            if len(parts_t) == 3 and db is not None:
                t_usd = float(parts_t[1])
                t_mode = parts_t[2]
                prev = repo.get_state(db, "risk_controls", None)
                rc = dict(prev) if isinstance(prev, dict) else {}
                rc["daily_profit_target_usd"] = round(t_usd, 2)
                rc["daily_profit_target_mode"] = t_mode
                repo.set_state(db, "risk_controls", rc)
                pb = getattr(u_sess, "prop_breaker", None) if u_sess is not None else None
                if pb is not None and hasattr(pb, "configure_daily_target"):
                    pb.configure_daily_target(t_usd, t_mode)
                if session_manager is not None and hasattr(session_manager, "sync_daily_profit_target"):
                    trail_pct = float(rc.get("daily_profit_trail_lock_pct", 0.75) or 0.75)
                    session_manager.sync_daily_profit_target(t_usd, t_mode, trail_pct)
                await cb.answer(f"Daily target saved: ${t_usd:.2f} ({t_mode})", show_alert=True)
            else:
                await cb.answer("Failed to save daily target.", show_alert=True)
            return
        elif action == "UNLOCK_PROP_GUARD":
            pb = getattr(u_sess, "prop_breaker", None) if u_sess is not None else None
            if pb is not None:
                eq_now = float(u_ad.get_equity() or 0.0) if u_ad is not None else 0.0
                d_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                st = pb.unlock(d_utc, eq_now)
                if u_fsm is not None and (u_ad is None or getattr(u_ad, "reconciled", True)):
                    u_fsm.mark_reconciled()
                if db is not None and (u_sess is None or getattr(u_sess, "connection_id", None) is None):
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
                await cb.answer(f"Prop-Guard unlocked (anchor ${st.start_equity:.2f})", show_alert=True)
            else:
                await cb.answer("Prop-Guard not active for this session.", show_alert=True)
            return
        elif action == "FLATTEN_ALL":
            u_state["flatten_requested"] = True
            if u_fsm is not None:
                u_fsm.halt_trading()
            closed_cnt = 0
            if u_ad is not None:
                if hasattr(u_ad, "flatten_all"):
                    closed_cnt = int(u_ad.flatten_all())
                else:
                    for pos in u_ad.get_open_positions():
                        u_ad.close_position(pos.broker_position_id, None)
                        closed_cnt += 1
            _save_user_state(uid, u_state, u_sess)
            await cb.answer(f"Executed: FLATTEN_ALL (closed={closed_cnt})", show_alert=True)
            return
        _save_user_state(uid, u_state, u_sess)
        await cb.answer(f"Executed: {action}", show_alert=True)

    @router.callback_query(F.data.startswith("prop_exec:"))
    async def on_prop_exec(cb: CallbackQuery) -> None:
        uid = int(cb.from_user.id) if cb.from_user else 0
        if uid != admin_id:
            await cb.answer("Admin only.", show_alert=True)
            return
        u_ad, u_fsm, _u_state, _u_env, _u_sess = _ctx_for(uid)
        prop_id = (cb.data or "").split(":", 1)[1]
        if db is None or u_ad is None:
            await cb.answer("Broker adapter not connected.", show_alert=True)
            return
        if u_fsm is not None and not u_fsm.trading_enabled:
            await cb.answer("Trading locked until Reconciliation completes.", show_alert=True)
            return
        props = quant_repo.list_trade_proposals(db, status=None, limit=100)
        prop = next((p for p in props if p["proposal_id"] == prop_id), None)
        if prop is None or prop["status"] != "PENDING":
            await cb.answer("Proposal not pending or not found.", show_alert=True)
            return
        expires_at = int(prop.get("expires_at_utc") or 0)
        if expires_at > 0 and expires_at < int(time.time()):
            quant_repo.update_proposal_status(db, prop_id, "EXPIRED")
            await cb.answer("Proposal has expired.", show_alert=True)
            if cb.message:
                await cb.message.edit_reply_markup(reply_markup=None)
            return
        sym = str(prop["symbol"]).upper()
        prop_dir = int(prop["direction"])
        # Hard Anti-Hedge & Pyramiding check on Telegram manual proposal execution
        from core.models import Signal
        from core.portfolio_risk import OpenExposure, PortfolioRiskManager, compute_real_be_buffer, is_position_risk_free

        open_list = u_ad.get_open_positions() if hasattr(u_ad, "get_open_positions") else []
        pend_list = u_ad.get_pending_orders() if hasattr(u_ad, "get_pending_orders") else []
        be_buf_tg = compute_real_be_buffer(sym)
        exposures = [
            OpenExposure(
                op.symbol,
                "LIVE",
                op.direction,
                0.5,
                is_risk_free=is_position_risk_free(op.direction, op.entry_price, op.stop_loss, be_buf_tg),
            )
            for op in open_list
        ]
        pending_exps = [
            OpenExposure(
                str(po.get("symbol") or sym).upper(),
                "PENDING",
                int(po.get("direction") or 1),
                0.0,
                order_id=int(po["order_id"]) if po.get("order_id") is not None else None,
            )
            for po in pend_list
        ]
        prm = PortfolioRiskManager()
        approval = prm.evaluate(
            Signal(str(prop["strategy_id"]), sym, prop_dir, "TG_PROP", float(prop["entry_price"]), float(prop["sl_price"]), float(prop["tp1_price"]), prop.get("tp2_price"), int(time.time() * 1000)),
            0.5,
            exposures,
            pending_orders=pending_exps,
            require_risk_free_for_pyramid=True,
            allow_cancel_opposite_pending=True,
        )
        if not approval.approved:
            await cb.answer(f"Blocked ({approval.reason}): Anti-Hedge / Risk Guard active.", show_alert=True)
            return
        for oid in approval.cancel_pending_ids:
            if hasattr(u_ad, "cancel_pending_order_rpc"):
                await u_ad.cancel_pending_order_rpc(int(oid))
            elif hasattr(u_ad, "cancel_pending_order"):
                u_ad.cancel_pending_order(int(oid))
        spec = getattr(u_ad, "symbol_specs", {}).get(sym)
        lot_size = spec.lot_size if spec else 10_000
        step_vol = spec.step_volume if spec else 100
        min_vol = spec.min_volume if spec else 100
        max_vol = getattr(spec, "max_volume", 10_000_000) if spec else 10_000_000
        digits = int(getattr(spec, "digits", 2) or 2)
        min_lot = max(0.001, round(min_vol / max(1, lot_size), 4))
        prop_entry_px = float(prop["entry_price"])
        sl_px = float(prop["sl_price"])
        tp_target = float(prop.get("tp3_price") or prop.get("tp2_price") or prop["tp1_price"])
        eq_tg = float(u_ad.get_equity() or 0.0) if hasattr(u_ad, "get_equity") else 0.0
        if eq_tg <= 0:
            await cb.answer("Blocked (EQUITY_UNAVAILABLE): Cannot size risk without broker equity.", show_alert=True)
            return
        from core.execution_service import resolve_entry_reference_price
        from core.risk_service import UnifiedRiskRequest, evaluate_unified_order_risk

        live_quotes_tg = getattr(market_data, "live_quotes", None) if market_data is not None else None
        q_tg = live_quotes_tg.get(sym) if isinstance(live_quotes_tg, dict) else None
        bid_tg = float(q_tg[0]) if (q_tg is not None and len(q_tg) >= 2) else None
        ask_tg = float(q_tg[1]) if (q_tg is not None and len(q_tg) >= 2) else None
        q_ts_tg = float(q_tg[2]) if (q_tg is not None and len(q_tg) >= 3) else None
        live_entry_tg = resolve_entry_reference_price(prop_dir, bid_tg, ask_tg, prop_entry_px) or prop_entry_px
        acct_ccy_tg = str(getattr(u_ad, "account_currency", "USD") or "USD")
        rk_dec = evaluate_unified_order_risk(
            UnifiedRiskRequest(
                symbol=sym,
                direction=prop_dir,
                entry_price=live_entry_tg,
                proposal_entry_price=prop_entry_px,
                sl_price=sl_px,
                tp_price=tp_target,
                equity=eq_tg,
                account_currency=acct_ccy_tg,
                bid=bid_tg,
                ask=ask_tg,
                quote_ts_ms=q_ts_tg,
                enforce_quote_age=True,
                max_quote_age_sec=10.0,
                min_lot=min_lot,
                lot_size_cents=lot_size,
                min_volume_cents=min_vol,
                max_volume_cents=max_vol,
                step_volume_cents=step_vol,
                digits=digits,
                live_quotes=live_quotes_tg if isinstance(live_quotes_tg, dict) else None,
                leverage=float(getattr(u_ad, "leverage", 0) or 0) or None,
                free_margin=float(getattr(u_ad, "free_margin", 0) or 0) or None,
            )
        )
        if not rk_dec.approved or rk_dec.norm_sl is None:
            await cb.answer(f"Blocked ({rk_dec.reason}): Unified RiskService rejected order.", show_alert=True)
            return
        norm_sl = rk_dec.norm_sl
        norm_tp = rk_dec.norm_tp
        vol_cents = rk_dec.volume_cents
        gid = f"TG{int(time.time())}"
        prop["sl_price"] = norm_sl
        tp_target = float(norm_tp or tp_target)
        if hasattr(u_ad, "submit_two_leg_entry_rpc"):
            rpc_res = await u_ad.submit_two_leg_entry_rpc(
                gid, str(prop["strategy_id"]), sym, int(prop["direction"]),
                vol_cents, float(prop["sl_price"]), float(prop["tp1_price"]), tp_target,
            )
            if not rpc_res.get("ok"):
                await cb.answer(
                    f"Broker rejected [{rpc_res.get('error_code', 'ERR')}]: {rpc_res.get('description', 'Rejected')}",
                    show_alert=True,
                )
                return
        elif hasattr(u_ad, "submit_market_order_rpc"):
            cid = make_client_order_id(gid, "S1")
            rpc_res = await u_ad.submit_market_order_rpc(
                OrderRequest(cid, gid, str(prop["strategy_id"]), sym, int(prop["direction"]), vol_cents, float(prop["sl_price"]), tp_target, "SINGLE")
            )
            if not rpc_res.get("ok"):
                await cb.answer(
                    f"Broker rejected [{rpc_res.get('error_code', 'ERR')}]: {rpc_res.get('description', 'Rejected')}",
                    show_alert=True,
                )
                return
        elif hasattr(u_ad, "submit_two_leg_entry"):
            u_ad.submit_two_leg_entry(
                gid, str(prop["strategy_id"]), sym, int(prop["direction"]),
                vol_cents, float(prop["sl_price"]), float(prop["tp1_price"]), tp_target,
            )
        else:
            cid = make_client_order_id(gid, "S1")
            u_ad.submit_order(
                OrderRequest(cid, gid, str(prop["strategy_id"]), sym, int(prop["direction"]), vol_cents, float(prop["sl_price"]), tp_target, "SINGLE")
            )
        quant_repo.update_proposal_status(db, prop_id, "EXECUTED")
        await cb.answer(f"Executed 0.01 lot {sym}!", show_alert=True)
        if cb.message:
            await cb.message.edit_reply_markup(reply_markup=None)

    @router.callback_query(F.data.startswith("prop_dismiss:"))
    async def on_prop_dismiss(cb: CallbackQuery) -> None:
        uid = int(cb.from_user.id) if cb.from_user else 0
        if uid != admin_id:
            await cb.answer("Admin only.", show_alert=True)
            return
        prop_id = (cb.data or "").split(":", 1)[1]
        if db is not None:
            quant_repo.update_proposal_status(db, prop_id, "DISMISSED")
        await cb.answer("Proposal dismissed.", show_alert=False)
        if cb.message:
            await cb.message.edit_reply_markup(reply_markup=None)

    @router.message(F.text.startswith("/"))
    async def cmd_unknown_fallback(msg: Message) -> None:
        await msg.answer(
            "دستور ناشناخته است در Zyphron Trader.\n"
            "برای دیدن لیست دستورات /help را بزنید یا از دکمه‌های منوی پایین استفاده کنید.",
            reply_markup=build_main_reply_keyboard(webapp_url),
        )

    @router.message(F.text)
    async def msg_unknown_text_fallback(msg: Message) -> None:
        await msg.answer(
            "سلام! در Zyphron Trader برای دریافت وضعیت، ریسک، چارت یا راهنما از دکمه‌های پایین صفحه یا دستور /help استفاده کنید.",
            reply_markup=build_main_reply_keyboard(webapp_url),
        )

    dp.include_router(router)
    return dp
