"""Shock & tone feeds: GDELT DOC 2.0 (fail-open) and Fed Press RSS (ETag, fallback URLs, backoff)."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Optional

import feedparser
import httpx

_DEFAULT_HEADERS = {"User-Agent": "PIP-Core-5.3/1.0 (+https://zafroon.zyphron.ir)"}


class GdeltClient:
    URL = "https://api.gdeltproject.org/api/v2/doc/doc"

    def __init__(self, client: Optional[httpx.Client] = None, timeout: float = 5.0) -> None:
        self._client = client or httpx.Client(timeout=timeout, headers=_DEFAULT_HEADERS)

    def fetch_timeline_tone(self, query: str = "federal reserve OR inflation OR gold") -> Optional[float]:
        """Fail-open: GDELT sometimes returns HTTP 200 with non-JSON error text."""
        params = {
            "query": query,
            "mode": "TimelineTone",
            "format": "json",
            "timespan": "24h",
        }
        try:
            resp = self._client.get(self.URL, params=params)
            if resp.status_code != 200:
                return None
            data = json.loads(resp.text)
            timeline = data.get("timeline") or []
            if not timeline:
                return None
            pts = timeline[0].get("data") or []
            if not pts:
                return None
            return float(pts[-1]["value"])
        except (httpx.HTTPError, json.JSONDecodeError, ValueError, KeyError, TypeError):
            return None


@dataclass(slots=True)
class FedRssResult:
    not_modified: bool
    etag: Optional[str]
    titles: list[str]
    last_source_url: Optional[str] = None
    in_backoff: bool = False


class FedPressRssClient:
    URL = "https://www.federalreserve.gov/feeds/press_all.xml"
    FALLBACK_URLS: tuple[str, ...] = (
        "https://www.federalreserve.gov/feeds/press_all.xml",
        "https://www.federalreserve.gov/feeds/press_monetary.xml",
        "https://www.federalreserve.gov/feeds/speeches_and_testimony.xml",
    )

    def __init__(
        self,
        client: Optional[httpx.Client] = None,
        urls: Optional[tuple[str, ...]] = None,
        base_backoff_sec: float = 60.0,
        max_backoff_sec: float = 1800.0,
    ) -> None:
        self._client = client or httpx.Client(timeout=10.0, headers=_DEFAULT_HEADERS)
        self.urls: tuple[str, ...] = urls or self.FALLBACK_URLS
        self.etag: Optional[str] = None
        self._etags: dict[str, str] = {}
        self._consecutive_failures: int = 0
        self._next_retry_at: float = 0.0
        self._base_backoff_sec = max(5.0, float(base_backoff_sec))
        self._max_backoff_sec = max(self._base_backoff_sec, float(max_backoff_sec))
        self.last_source_url: Optional[str] = None

    @property
    def consecutive_failures(self) -> int:
        return self._consecutive_failures

    @property
    def backoff_seconds_remaining(self) -> float:
        return max(0.0, self._next_retry_at - time.monotonic())

    def poll(self) -> FedRssResult:
        now = time.monotonic()
        if self._consecutive_failures > 0 and now < self._next_retry_at:
            return FedRssResult(
                not_modified=True,
                etag=self.etag,
                titles=[],
                last_source_url=self.last_source_url,
                in_backoff=True,
            )

        last_exc: Exception | None = None
        for url in self.urls:
            cur_etag = self._etags.get(url) or (self.etag if url == self.URL else None)
            headers = {"If-None-Match": cur_etag} if cur_etag else {}
            try:
                resp = self._client.get(url, headers=headers)
                if resp.status_code == 304:
                    self._consecutive_failures = 0
                    self._next_retry_at = 0.0
                    self.last_source_url = url
                    return FedRssResult(not_modified=True, etag=cur_etag, titles=[], last_source_url=url)
                resp.raise_for_status()
                new_etag = resp.headers.get("ETag") or cur_etag
                if new_etag:
                    self._etags[url] = new_etag
                    self.etag = new_etag
                parsed = feedparser.parse(resp.text)
                titles = [str(e.get("title", "")) for e in getattr(parsed, "entries", []) if e.get("title")]
                self._consecutive_failures = 0
                self._next_retry_at = 0.0
                self.last_source_url = url
                return FedRssResult(not_modified=False, etag=self.etag, titles=titles, last_source_url=url)
            except Exception as exc:
                last_exc = exc

        self._consecutive_failures += 1
        delay = min(self._max_backoff_sec, self._base_backoff_sec * (2 ** min(5, self._consecutive_failures - 1)))
        self._next_retry_at = time.monotonic() + delay
        if last_exc is not None:
            raise last_exc
        raise RuntimeError("FedPressRssClient: no feed URLs configured")
