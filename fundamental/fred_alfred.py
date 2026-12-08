"""FRED / ALFRED Point-in-Time client (output_type=4, daily Treasury 22:00 UTC lock)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

import httpx

from fundamental.models import MacroObservation

DAILY_TREASURY_SERIES = {"DFII10", "DFII5", "DGS10", "DGS2", "T10YIE", "T10Y2Y"}


def _daily_release_utc(obs_date: str) -> int:
    dt = datetime.strptime(obs_date, "%Y-%m-%d").replace(hour=22, minute=0, second=0, tzinfo=timezone.utc)
    return int(dt.timestamp())


class FredAlfredClient:
    URL = "https://api.stlouisfed.org/fred/series/observations"

    def __init__(self, api_key: str, client: Optional[httpx.Client] = None) -> None:
        self.api_key = api_key
        self._client = client or httpx.Client(timeout=15.0)

    def fetch_initial_releases(self, series_id: str) -> list[MacroObservation]:
        """Fetch ALFRED initial releases (output_type=4) without future revision leakage."""
        params: dict[str, str | int] = {
            "series_id": series_id,
            "api_key": self.api_key,
            "file_type": "json",
            "output_type": 4,
            "realtime_start": "1776-07-04",
            "realtime_end": "9999-12-31",
        }
        resp = self._client.get(self.URL, params=params)
        resp.raise_for_status()
        data = resp.json()
        out: list[MacroObservation] = []
        for row in data.get("observations", []):
            raw_val = str(row.get("value", "")).strip()
            val: Optional[float] = None if (raw_val == "." or raw_val == "") else float(raw_val)
            obs_date = str(row["date"])
            vint_date = str(row.get("realtime_start") or obs_date)
            if series_id in DAILY_TREASURY_SERIES:
                avail_utc = _daily_release_utc(obs_date)
            else:
                avail_utc = _daily_release_utc(vint_date)
            out.append(
                MacroObservation(
                    series_id=series_id,
                    observation_date=obs_date,
                    vintage_date=vint_date,
                    available_at_utc=avail_utc,
                    value=val,
                )
            )
        return out


def query_observations_pit(
    observations: list[MacroObservation],
    series_id: str,
    current_utc: int,
) -> list[MacroObservation]:
    """Strict PIT query: returns only observations with available_at_utc <= current_utc and non-None value."""
    filtered = [
        o
        for o in observations
        if o.series_id == series_id and o.available_at_utc <= current_utc and o.value is not None
    ]
    filtered.sort(key=lambda o: (o.observation_date, o.available_at_utc))
    return filtered
