"""Shock & tone feeds: GDELT DOC 2.0 (fail-open) and Fed Press RSS (ETag)."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Optional

import feedparser
import httpx


class GdeltClient:
    URL = "https://api.gdeltproject.org/api/v2/doc/doc"

    def __init__(self, client: Optional[httpx.Client] = None, timeout: float = 5.0) -> None:
        self._client = client or httpx.Client(timeout=timeout)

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


class FedPressRssClient:
    URL = "https://www.federalreserve.gov/feeds/press_all.xml"

    def __init__(self, client: Optional[httpx.Client] = None) -> None:
        self._client = client or httpx.Client(timeout=10.0)
        self.etag: Optional[str] = None

    def poll(self) -> FedRssResult:
        headers = {"If-None-Match": self.etag} if self.etag else {}
        resp = self._client.get(self.URL, headers=headers)
        if resp.status_code == 304:
            return FedRssResult(not_modified=True, etag=self.etag, titles=[])
        resp.raise_for_status()
        self.etag = resp.headers.get("ETag") or self.etag
        parsed = feedparser.parse(resp.text)
        titles = [str(e.get("title", "")) for e in getattr(parsed, "entries", [])]
        return FedRssResult(not_modified=False, etag=self.etag, titles=titles)
