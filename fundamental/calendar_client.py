"""Economic calendar clients (FinanceCalendar Build + ForexFactory & Sifting.io fallbacks)."""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import httpx

from fundamental.models import EconomicEvent

_NUM_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")


def parse_numeric_value(raw: Any) -> Optional[float]:
    """Parse numeric calendar values such as '3.7 % y/y', '-0.2%', '215K', '1.45M', or '.' -> None."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw).strip()
    if not s or s in (".", "-", "N/A", "na", "null", "None"):
        return None
    m = _NUM_RE.search(s.replace(",", ""))
    if not m:
        return None
    val = float(m.group(0))
    tail = s[m.end():].strip().upper()
    if tail.startswith("K"):
        val *= 1_000.0
    elif tail.startswith("M"):
        val *= 1_000_000.0
    elif tail.startswith("B"):
        val *= 1_000_000_000.0
    return val


def classify_tier(name: str, impact: str = "MEDIUM") -> int:
    u = name.upper()
    if any(k in u for k in ("FOMC", "NON-FARM", "NONFARM", "NFP", "US CPI", "CPI ", "CORE PCE", "PCE PRICE")):
        return 1
    if any(k in u for k in ("GDP", "RETAIL SALES", "ISM", "PMI", "PPI", "JOBLESS CLAIMS")):
        return 2
    if impact.upper() == "HIGH":
        return 2
    return 3


def _parse_utc_ts(raw: str) -> int:
    s = raw.strip()
    if s.isdigit():
        v = int(s)
        return v if v < 10_000_000_000 else v // 1000
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


class FinanceCalendarClient:
    BASE_URL = "https://www.financecalendar.com/wp-json/fc/v1"

    def __init__(self, api_key: str, client: Optional[httpx.Client] = None, max_409_retries: int = 3) -> None:
        self.api_key = api_key
        self._client = client or httpx.Client(timeout=15.0)
        self.max_409_retries = max_409_retries
        self.last_retry_after: Optional[int] = None

    def _headers(self) -> dict[str, str]:
        return {"X-API-Key": self.api_key, "Accept": "application/json"}

    def fetch_range(self, start_utc: datetime, end_utc: datetime) -> list[EconomicEvent]:
        """Fetch events chunked into <= 92-day windows; restart pagination on HTTP 409 Conflict."""
        events: list[EconomicEvent] = []
        cur = start_utc.astimezone(timezone.utc)
        end = end_utc.astimezone(timezone.utc)

        while cur < end:
            win_end = min(end, cur + timedelta(days=92))
            events.extend(self._fetch_window(cur, win_end))
            cur = win_end
        return events

    def _fetch_window(self, start_utc: datetime, end_utc: datetime) -> list[EconomicEvent]:
        retries_409 = 0
        while True:
            page = 1
            collected: list[EconomicEvent] = []
            restarted = False
            while True:
                params: dict[str, str | int] = {
                    "start": start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "end": end_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "page": page,
                    "per_page": 500,
                }
                resp = self._client.get(f"{self.BASE_URL}/calendar", params=params, headers=self._headers())
                if resp.status_code == 409:
                    retries_409 += 1
                    if retries_409 > self.max_409_retries:
                        raise RuntimeError("FinanceCalendar 409 Conflict exceeded max retries")
                    restarted = True
                    break
                if resp.status_code == 429:
                    ra = resp.headers.get("Retry-After", "1")
                    self.last_retry_after = int(ra) if ra.isdigit() else 1
                    raise RuntimeError(f"FinanceCalendar rate-limited (Retry-After={self.last_retry_after}s)")
                resp.raise_for_status()
                payload = resp.json()
                rows = payload if isinstance(payload, list) else payload.get("data", [])
                if not rows:
                    return collected
                for r in rows:
                    rel_ts = _parse_utc_ts(str(r.get("release_at_utc") or r.get("date_utc") or r.get("date")))
                    avail_ts = _parse_utc_ts(str(r["available_at_utc"])) if r.get("available_at_utc") else rel_ts
                    name = str(r.get("name") or r.get("title") or "")
                    impact = str(r.get("impact") or "MEDIUM").upper()
                    collected.append(
                        EconomicEvent(
                            event_uid=str(r.get("id") or f"fc-{name}-{rel_ts}"),
                            source="financecalendar",
                            name=name,
                            country=str(r.get("country") or "US"),
                            currency=str(r.get("currency") or "USD").upper(),
                            impact=impact,
                            tier=classify_tier(name, impact),
                            release_at_utc=rel_ts,
                            available_at_utc=avail_ts,
                            forecast=parse_numeric_value(r.get("consensus") or r.get("forecast")),
                            previous=parse_numeric_value(r.get("prior") or r.get("previous")),
                            actual=parse_numeric_value(r.get("actual")),
                        )
                    )
                if len(rows) < 500:
                    return collected
                page += 1
            if not restarted:
                return collected


class ForexFactoryFallbackClient:
    URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"

    def __init__(self, client: Optional[httpx.Client] = None, cache_ttl_sec: int = 10800) -> None:
        self._client = client or httpx.Client(timeout=15.0)
        self.cache_ttl_sec = max(10800, cache_ttl_sec)
        self._cached_at: float = 0.0
        self._cache: list[EconomicEvent] = []

    def fetch_week(self, now_monotonic: Optional[float] = None) -> list[EconomicEvent]:
        now_m = now_monotonic if now_monotonic is not None else time.monotonic()
        if self._cache and (now_m - self._cached_at) < self.cache_ttl_sec:
            return list(self._cache)

        resp = self._client.get(self.URL)
        resp.raise_for_status()
        ctype = resp.headers.get("Content-Type", "").lower()
        body = resp.text
        if "html" in ctype or "<!doctype html" in body.lower() or "request denied" in body.lower():
            raise ValueError("ForexFactory returned HTML error / Request Denied")

        rows = json.loads(body)
        out: list[EconomicEvent] = []
        for idx, r in enumerate(rows):
            rel_ts = _parse_utc_ts(str(r["date"]))
            name = str(r.get("title") or "")
            impact = str(r.get("impact") or "LOW").upper()
            out.append(
                EconomicEvent(
                    event_uid=f"ff-{rel_ts}-{idx}",
                    source="forexfactory",
                    name=name,
                    country=str(r.get("country") or ""),
                    currency=str(r.get("country") or "USD").upper(),
                    impact=impact,
                    tier=classify_tier(name, impact),
                    release_at_utc=rel_ts,
                    available_at_utc=rel_ts,
                    forecast=parse_numeric_value(r.get("forecast")),
                    previous=parse_numeric_value(r.get("previous")),
                    actual=None,  # ForexFactory weekly JSON lacks actuals
                )
            )
        self._cache = out
        self._cached_at = now_m
        return list(out)


class SiftingFallbackClient:
    URL = "https://api.sifting.io/v1/fnd/economic-calendar"

    def __init__(self, api_key: str, client: Optional[httpx.Client] = None) -> None:
        self.api_key = api_key
        self._client = client or httpx.Client(timeout=15.0)

    def fetch_us_events(self) -> list[EconomicEvent]:
        resp = self._client.get(self.URL, headers={"X-API-Key": self.api_key})
        resp.raise_for_status()
        payload = resp.json()
        rows = payload if isinstance(payload, list) else payload.get("data", [])
        out: list[EconomicEvent] = []
        for idx, r in enumerate(rows):
            rel_ts = _parse_utc_ts(str(r.get("time") or r.get("date")))
            name = str(r.get("name") or r.get("event") or "")
            impact = str(r.get("impact") or "MEDIUM").upper()
            out.append(
                EconomicEvent(
                    event_uid=str(r.get("id") or f"sift-{rel_ts}-{idx}"),
                    source="sifting",
                    name=name,
                    country="US",
                    currency="USD",
                    impact=impact,
                    tier=classify_tier(name, impact),
                    release_at_utc=rel_ts,
                    available_at_utc=rel_ts,
                    forecast=parse_numeric_value(r.get("forecast")),
                    previous=parse_numeric_value(r.get("previous")),
                    actual=parse_numeric_value(r.get("actual")),
                )
            )
        return out
