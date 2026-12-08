"""Pure data models for fundamental & macro engine (zero broker/web/telegram/pandas imports)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(slots=True)
class EconomicEvent:
    event_uid: str
    source: str  # financecalendar | forexfactory | sifting | archive
    name: str
    country: str
    currency: str
    impact: str  # HIGH | MEDIUM | LOW
    tier: int    # 1 | 2 | 3
    release_at_utc: int
    available_at_utc: int  # PIT lock: <= current_utc
    series_code: Optional[str] = None
    forecast: Optional[float] = None
    previous: Optional[float] = None
    revised_previous: Optional[float] = None
    actual: Optional[float] = None
    surprise_z: Optional[float] = None
    unit: Optional[str] = None


@dataclass(slots=True)
class MacroObservation:
    series_id: str
    observation_date: str  # YYYY-MM-DD
    vintage_date: str      # YYYY-MM-DD
    available_at_utc: int  # PIT lock: <= current_utc
    value: Optional[float]


@dataclass(slots=True)
class NewsGuardState:
    entry_blocked: bool = False
    should_reduce_open_positions: bool = False
    post_news_shock: bool = False
    shock_blocked_dir: Optional[int] = None  # 1 or -1 if counter-shock blocked
    mins_to_tier1: Optional[int] = None
    reason: str = ""


@dataclass(slots=True)
class MacroBias:
    score: float = 0.0  # -100..+100 (positive = bullish for symbol, e.g. XAUUSD)
    risk_multiplier: float = 1.0
    min_ob_score_override: Optional[float] = None
