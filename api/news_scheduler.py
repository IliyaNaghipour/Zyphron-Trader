"""Live asyncio background scheduler for Economic Calendar, Fed Press RSS, GDELT, and MacroBias."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import time
from datetime import datetime, timezone
from typing import Any, Optional

import httpx

from config.settings import Settings
from fundamental.calendar_client import FinanceCalendarClient, classify_tier, parse_numeric_value
from fundamental.fred_alfred import FredAlfredClient
from fundamental.macro_proxies import compute_synthetic_dxy
from fundamental.macro_scorer import compute_macro_bias, evaluate_news_guard
from fundamental.models import EconomicEvent
from fundamental.shock_feeds import FedPressRssClient, GdeltClient
from storage import quant_repo, repositories as repo
from storage.db import Database

logger = logging.getLogger(__name__)

FF_CALENDAR_JSON = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
FF_CALENDAR_NEXTWEEK_JSON = "https://nfs.faireconomy.media/ff_calendar_nextweek.json"
_CAL_HEADERS = {"User-Agent": "PIP-Core-5.3/1.0 (+https://zafroon.zyphron.ir)"}


def _upsert_events(db: Database, events: list[EconomicEvent]) -> int:
    if not events:
        return 0
    with db.write() as c:
        for ev in events:
            c.execute(
                """
                INSERT INTO economic_events(
                    event_uid, source, name, country, currency, impact, tier,
                    release_at_utc, available_at_utc, actual, forecast, previous, surprise_z
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(event_uid) DO UPDATE SET
                    actual=COALESCE(excluded.actual, economic_events.actual),
                    forecast=COALESCE(excluded.forecast, economic_events.forecast),
                    previous=COALESCE(excluded.previous, economic_events.previous),
                    surprise_z=COALESCE(excluded.surprise_z, economic_events.surprise_z)
                """,
                (
                    ev.event_uid,
                    ev.source,
                    ev.name,
                    ev.country,
                    ev.currency,
                    ev.impact,
                    ev.tier,
                    ev.release_at_utc,
                    ev.available_at_utc,
                    ev.actual,
                    ev.forecast,
                    ev.previous,
                    ev.surprise_z,
                ),
            )
    return len(events)


async def _fetch_ff_url(client: httpx.AsyncClient, url: str) -> list[Any]:
    resp = await client.get(url)
    resp.raise_for_status()
    ctype = (resp.headers.get("content-type") or "").lower()
    text_head = resp.text[:256].lstrip().lower()
    if "html" in ctype or text_head.startswith("<!doctype") or text_head.startswith("<html") or "request denied" in text_head:
        raise ValueError(f"Non-JSON response from {url}")
    data = resp.json()
    if not isinstance(data, list):
        raise ValueError(f"Expected JSON list from {url}, got {type(data).__name__}")
    return data


async def fetch_ff_calendar_async() -> list[EconomicEvent]:
    rows: list[Any] = []
    thisweek_ok = False
    thisweek_err: Exception | None = None
    async with httpx.AsyncClient(timeout=12.0, headers=_CAL_HEADERS) as client:
        try:
            rows.extend(await _fetch_ff_url(client, FF_CALENDAR_JSON))
            thisweek_ok = True
        except Exception as exc:
            thisweek_err = exc
            logger.warning("FF calendar thisweek fetch failed: %s", exc)

        # Fetch nextweek only Friday..Sunday UTC when published (avoids noisy Thu 404 logs)
        if datetime.now(timezone.utc).weekday() >= 4 or not thisweek_ok:
            try:
                rows.extend(await _fetch_ff_url(client, FF_CALENDAR_NEXTWEEK_JSON))
            except Exception as exc:
                if thisweek_ok:
                    logger.debug("FF calendar nextweek optional fetch skipped (%s)", exc)
                elif thisweek_err is not None:
                    raise thisweek_err from exc
                else:
                    raise
    if not rows:
        return []
    now_sec = int(time.time())
    out: list[EconomicEvent] = []
    for r in rows:
        title = str(r.get("title") or "").strip()
        ccy = str(r.get("country") or r.get("currency") or "USD").upper()
        impact = str(r.get("impact") or "Low").upper()
        raw_dt = str(r.get("date") or "")
        if not title or not raw_dt:
            continue
        try:
            dt = datetime.fromisoformat(raw_dt.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            rel_ts = int(dt.astimezone(timezone.utc).timestamp())
        except ValueError:
            continue
        uid = hashlib.sha1(f"ff:{title}:{ccy}:{rel_ts}".encode("utf-8")).hexdigest()[:24]
        out.append(
            EconomicEvent(
                event_uid=uid,
                source="forexfactory",
                name=title,
                country=ccy,
                currency=ccy,
                impact=impact,
                tier=classify_tier(title, impact),
                release_at_utc=rel_ts,
                available_at_utc=min(now_sec, rel_ts),
                actual=parse_numeric_value(r.get("actual")),
                forecast=parse_numeric_value(r.get("forecast")),
                previous=parse_numeric_value(r.get("previous")),
            )
        )
    return out


_HAWKISH_TERMS = ("hike", "inflation", "tighten", "restrictive", "higher for longer", "elevated", "hawkish", "rate increase")
_DOVISH_TERMS = ("cut", "easing", "slowdown", "recession", "liquidity", "support", "dovish", "rate reduction", "accommodative")


def _score_fed_headlines(titles: list[str]) -> float:
    """Return bounded -3.0..+3.0 tone score (positive = dovish/bullish Gold, negative = hawkish/bearish Gold)."""
    if not titles:
        return 0.0
    score = 0.0
    for t in titles[:8]:
        low = t.lower()
        for w in _DOVISH_TERMS:
            if w in low:
                score += 0.6
        for w in _HAWKISH_TERMS:
            if w in low:
                score -= 0.6
    return round(max(-3.0, min(3.0, score)), 2)


def _repair_future_available_at(db: Database, now_sec: int) -> int:
    """Fix legacy scheduled rows where available_at_utc was set to future release_at_utc."""
    with db.write() as c:
        cur = c.execute(
            "UPDATE economic_events SET available_at_utc = ? WHERE available_at_utc > ? AND actual IS NULL",
            (now_sec, now_sec),
        )
        return int(cur.rowcount or 0)


class NewsMacroScheduler:
    """Periodically polls Calendar (15m), GDELT (15m), and Fed Press RSS (60s)."""

    def __init__(self, settings: Settings, db: Database, app_state: Any, ws_hub: Any = None, market_data: Any = None) -> None:
        self.settings = settings
        self.db = db
        self.app_state = app_state
        self.ws_hub = ws_hub
        self.market_data = market_data
        self._fed_rss = FedPressRssClient()
        self._gdelt = GdeltClient()
        self._task: Optional[asyncio.Task[None]] = None
        self._stopped = False
        self._last_cal_ts = 0.0
        self._cal_backoff_sec = 1800.0
        self._calendar_last_ok_utc: Optional[int] = None
        self._fred_last_ok_utc: Optional[int] = None
        self._last_gdelt_ts = 0.0
        self._last_fred_ts = 0.0
        self._dfii10_chg_5d = 0.0
        self._dgs2_chg_5d = 0.0
        self._latest_tone: Optional[float] = None
        self._latest_headlines: list[str] = []
        self._dxy_ref_day: str = ""
        self._dxy_ref_value: Optional[float] = None
        self._repaired_pit = False
        self._last_errors: dict[str, str] = {}

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stopped = False
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._stopped = True
        if self._task is not None and not self._task.done():
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def run_once(self) -> dict[str, Any]:
        now = time.monotonic()
        now_sec = int(time.time())
        if not self._repaired_pit:
            self._repaired_pit = True
            with contextlib.suppress(Exception):
                fixed = _repair_future_available_at(self.db, now_sec)
                if fixed > 0:
                    logger.info("Repaired %d future economic_events available_at_utc rows", fixed)

        # 1. Calendar every 30 minutes (persistent anti-429 cache across restarts + exponential backoff)
        if now - self._last_cal_ts >= self._cal_backoff_sec or self._last_cal_ts == 0.0:
            cached_ts = repo.get_state(self.db, "last_calendar_fetch_utc", 0)
            cached_sec = int(cached_ts) if isinstance(cached_ts, (int, float)) else 0
            with self.db.read() as c:
                has_upcoming = int(
                    c.execute("SELECT COUNT(*) FROM economic_events WHERE release_at_utc >= ?", (now_sec,)).fetchone()[0]
                ) > 0
            if self._last_cal_ts == 0.0 and cached_sec > 0 and (now_sec - cached_sec) < 1800 and has_upcoming:
                self._last_cal_ts = now
                self._calendar_last_ok_utc = cached_sec
                self._last_errors.pop("calendar", None)
            else:
                self._last_cal_ts = now
                try:
                    if self.settings.FINANCECALENDAR_API_KEY:
                        fc = FinanceCalendarClient(self.settings.FINANCECALENDAR_API_KEY)
                        start_dt = datetime.fromtimestamp(now_sec - 86_400, tz=timezone.utc)
                        end_dt = datetime.fromtimestamp(now_sec + 7 * 86_400, tz=timezone.utc)
                        evs = await asyncio.to_thread(fc.fetch_range, start_dt, end_dt)
                        _upsert_events(self.db, evs)
                    else:
                        evs = await fetch_ff_calendar_async()
                        _upsert_events(self.db, evs)
                    self._cal_backoff_sec = 1800.0
                    self._calendar_last_ok_utc = now_sec
                    repo.set_state(self.db, "last_calendar_fetch_utc", now_sec)
                    self._last_errors.pop("calendar", None)
                except Exception as exc:
                    if "429" in str(exc):
                        self._cal_backoff_sec = min(3600.0, max(1800.0, self._cal_backoff_sec * 1.5))
                    logger.warning("Calendar fetch failed (next retry in %.0fs): %s", self._cal_backoff_sec, exc)
                    self._last_errors["calendar"] = str(exc)

        # 2. GDELT tone every 15 minutes
        if now - self._last_gdelt_ts >= 900 or self._last_gdelt_ts == 0.0:
            self._last_gdelt_ts = now
            try:
                tone = await asyncio.to_thread(self._gdelt.fetch_timeline_tone)
                if tone is not None:
                    self._latest_tone = tone
                self._last_errors.pop("gdelt", None)
            except Exception as exc:
                logger.warning("GDELT tone fetch failed: %s", exc)
                self._last_errors["gdelt"] = str(exc)

        # 3. Fed Press RSS every 60 seconds (with fallback URLs & exponential backoff on failure)
        try:
            rss = await asyncio.to_thread(self._fed_rss.poll)
            if not getattr(rss, "in_backoff", False):
                if not getattr(rss, "not_modified", False) and getattr(rss, "titles", None):
                    self._latest_headlines = rss.titles[:5]
                self._last_errors.pop("fed_rss", None)
        except Exception as exc:
            wait_s = getattr(self._fed_rss, "backoff_seconds_remaining", 60.0)
            logger.warning("Fed RSS poll failed (backing off %.0fs): %s", wait_s, exc)
            self._last_errors["fed_rss"] = str(exc)

        fed_tone = _score_fed_headlines(self._latest_headlines)

        # 3b. Hourly FRED DFII10 & DGS2 (when FRED_API_KEY configured)
        if self.settings.FRED_API_KEY and (now - self._last_fred_ts >= 3600 or self._last_fred_ts == 0.0):
            self._last_fred_ts = now
            try:
                fc_fred = FredAlfredClient(self.settings.FRED_API_KEY)
                for sid_f in ("DFII10", "DGS2"):
                    obs = await asyncio.to_thread(fc_fred.fetch_observations, sid_f)
                    if len(obs) >= 6 and obs[-1].value is not None and obs[-6].value is not None:
                        chg = float(obs[-1].value) - float(obs[-6].value)
                        if sid_f == "DFII10":
                            self._dfii10_chg_5d = chg
                        else:
                            self._dgs2_chg_5d = chg
                self._fred_last_ok_utc = now_sec
                self._last_errors.pop("fred", None)
                logger.info(
                    "FRED yields updated: DFII10_5d=%+.4f DGS2_5d=%+.4f",
                    self._dfii10_chg_5d,
                    self._dgs2_chg_5d,
                )
            except Exception as exc:
                logger.warning("FRED fetch failed: %s", exc)
                self._last_errors["fred"] = str(exc)

        # 3c. Live synthetic DXY proxy & intraday % change from FX quotes
        dxy_proxy: Optional[float] = None
        dxy_intraday_pct = 0.0
        if self.market_data is not None:
            lq = getattr(self.market_data, "live_quotes", {})
            eur_q = lq.get("EURUSD")
            jpy_q = lq.get("USDJPY")
            gbp_q = lq.get("GBPUSD")
            if eur_q and jpy_q and gbp_q:
                eur = (eur_q[0] + eur_q[1]) / 2.0
                jpy = (jpy_q[0] + jpy_q[1]) / 2.0
                gbp = (gbp_q[0] + gbp_q[1]) / 2.0
                if eur > 0 and jpy > 0 and gbp > 0:
                    dxy_proxy = round(compute_synthetic_dxy(eurusd=eur, usdjpy=jpy, gbpusd=gbp), 3)
                    day_str = datetime.fromtimestamp(now_sec, tz=timezone.utc).strftime("%Y-%m-%d")
                    if self._dxy_ref_day != day_str or self._dxy_ref_value is None:
                        self._dxy_ref_day = day_str
                        # Try to seed reference from ~24h ago 15m FX bars if available
                        b_map = getattr(self.market_data, "bars_by_symbol_tf", {})
                        eb = b_map.get("EURUSD", {}).get("15m", [])
                        jb = b_map.get("USDJPY", {}).get("15m", [])
                        gb = b_map.get("GBPUSD", {}).get("15m", [])
                        if len(eb) >= 16 and len(jb) >= 16 and len(gb) >= 16:
                            idx_r = max(-96, -min(len(eb), len(jb), len(gb)))
                            self._dxy_ref_value = compute_synthetic_dxy(
                                eurusd=eb[idx_r].close, usdjpy=jb[idx_r].close, gbpusd=gb[idx_r].close
                            )
                        else:
                            self._dxy_ref_value = dxy_proxy
                    if self._dxy_ref_value and self._dxy_ref_value > 0:
                        dxy_intraday_pct = round(((dxy_proxy - self._dxy_ref_value) / self._dxy_ref_value) * 100.0, 3)

        # 4. Evaluate News Guard & MacroBias for XAUUSD
        with self.db.read() as c:
            rows = c.execute(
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
                actual=r["actual"],
                forecast=r["forecast"],
                previous=r["previous"],
                surprise_z=r["surprise_z"],
            )
            for r in rows
        ]
        ng = evaluate_news_guard("XAUUSD", now_sec, events)
        combined_tone = self._latest_tone if self._latest_tone is not None else fed_tone
        if self._latest_tone is not None and fed_tone != 0.0:
            combined_tone = round(max(-5.0, min(5.0, 0.7 * self._latest_tone + 0.3 * fed_tone)), 2)

        bias = compute_macro_bias(
            dfii10_chg_5d=self._dfii10_chg_5d,
            dxy_intraday_pct=dxy_intraday_pct,
            dgs2_chg_5d=self._dgs2_chg_5d,
            shock_tone=combined_tone,
        )
        upcoming_cnt = sum(1 for e in events if e.release_at_utc >= now_sec)
        snap = {
            "ts_utc": now_sec,
            "symbol": "XAUUSD",
            "macro_score": bias.score,
            "shock_tone": combined_tone,
            "fed_tone": fed_tone,
            "dxy_proxy": dxy_proxy,
            "dxy_intraday_pct": dxy_intraday_pct,
            "dfii10_chg_5d": round(self._dfii10_chg_5d, 4),
            "dgs2_chg_5d": round(self._dgs2_chg_5d, 4),
            "fred_active": bool(self.settings.FRED_API_KEY),
            "fred_last_ok_utc": self._fred_last_ok_utc,
            "calendar_last_ok_utc": self._calendar_last_ok_utc,
            "calendar_upcoming_count": upcoming_cnt,
            "mins_to_tier1": ng.mins_to_tier1,
            "news_blocked": ng.entry_blocked,
            "reason": ng.reason,
            "fed_headlines": self._latest_headlines,
            "last_errors": dict(self._last_errors),
        }
        quant_repo.insert_macro_snapshot(self.db, snap)
        self.app_state.macro_snapshot = snap
        if self.ws_hub is not None and self.ws_hub.clients:
            with contextlib.suppress(Exception):
                await self.ws_hub.broadcast({"type": "macro_update", "payload": snap})
        return snap

    async def _loop(self) -> None:
        while not self._stopped:
            with contextlib.suppress(Exception):
                await self.run_once()
            await asyncio.sleep(60.0)
