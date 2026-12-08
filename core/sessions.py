"""DST-aware sessions (zoneinfo). Definitions mirror Pine CP1-r5 lines 785-797."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

UTC = timezone.utc

SESSIONS: dict[str, tuple[str, str, str]] = {
    "ASIA": ("00:00", "06:00", "Asia/Tokyo"),
    "LONDON": ("08:00", "16:30", "Europe/London"),
    "NEWYORK": ("09:30", "16:00", "America/New_York"),
    "LONDON_KZ": ("07:00", "09:00", "Europe/London"),
    "NY_KZ": ("07:00", "09:00", "America/New_York"),
}

ALLOWED_SESSIONS: dict[str, tuple[str, ...]] = {
    "S1_SMC": ("ASIA", "LONDON", "NEWYORK"),
    "S3_MR": ("ASIA", "LONDON", "NEWYORK"),
    "S4_TREND": ("LONDON", "NEWYORK"),
    "S2_SESSION": (),  # governed by variant entry windows
}

S2_VARIANTS: dict[str, dict] = {
    "ASIA_TO_LONDON": {
        "range": ("00:00", "06:00", "UTC"),
        "entry": ("08:00", "Europe/London", 90),
        "setup_source": "ASIAN_BO",
    },
    "LONDON_TO_NY": {
        "range": ("08:00", "12:00", "Europe/London"),
        "entry": ("08:00", "America/New_York", 90),
        "setup_source": "LDN_BO",
    },
}


def _hm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def _in_window(ts: datetime, start: str, end: str, tz: str) -> bool:
    t = ts.astimezone(ZoneInfo(tz)).time()
    return _hm(start) <= t < _hm(end)


@dataclass(frozen=True)
class SessionInfo:
    name: str
    in_asia: bool
    in_london: bool
    in_ny: bool
    in_ldn_kz: bool
    in_ny_kz: bool
    overlap: bool
    score_bonus: float


def classify(ts: datetime) -> SessionInfo:
    if ts.tzinfo is None:
        raise ValueError("ts must be timezone-aware (UTC)")
    f = {k: _in_window(ts, *v) for k, v in SESSIONS.items()}
    if f["LONDON_KZ"]:
        name = "LONDON_KZ"
    elif f["NY_KZ"]:
        name = "NY_KZ"
    elif f["LONDON"]:
        name = "LONDON"
    elif f["NEWYORK"]:
        name = "NEWYORK"
    elif f["ASIA"]:
        name = "ASIA"
    else:
        name = "NONE"
    any_kz = f["LONDON_KZ"] or f["NY_KZ"]
    any_sess = any(f.values())
    bonus = 5.0 if any_kz else (2.0 if any_sess else 0.0)
    return SessionInfo(name, f["ASIA"], f["LONDON"], f["NEWYORK"], f["LONDON_KZ"], f["NY_KZ"],
                       f["LONDON"] and f["NEWYORK"], bonus)


def _local_to_utc(d: date, hm: str, tz: str) -> datetime:
    return datetime.combine(d, _hm(hm), tzinfo=ZoneInfo(tz)).astimezone(UTC)


def range_window(variant: str, d: date) -> tuple[datetime, datetime]:
    s, e, tz = S2_VARIANTS[variant]["range"]
    return _local_to_utc(d, s, tz), _local_to_utc(d, e, tz)


def entry_window(variant: str, d: date) -> tuple[datetime, datetime]:
    s, tz, dur = S2_VARIANTS[variant]["entry"]
    start = _local_to_utc(d, s, tz)
    return start, start + timedelta(minutes=dur)


def is_trading_allowed(strategy_id: str, ts: datetime, mode: str = "CORE_5_3") -> bool:
    if mode == "PARITY_5_2":
        return True
    if strategy_id == "S2_SESSION":
        for d in (ts.astimezone(UTC).date(), ts.astimezone(UTC).date() - timedelta(days=1)):
            for v in S2_VARIANTS:
                a, b = entry_window(v, d)
                if a <= ts < b:
                    return True
        return False
    info = classify(ts)
    allowed = ALLOWED_SESSIONS[strategy_id]
    cur = set()
    if info.in_asia:
        cur.add("ASIA")
    if info.in_london or info.in_ldn_kz:
        cur.add("LONDON")
    if info.in_ny or info.in_ny_kz:
        cur.add("NEWYORK")
    return bool(cur & set(allowed))


def in_rollover_blackout(ts: datetime) -> bool:
    """16:45-18:30 America/New_York."""
    return _in_window(ts, "16:45", "18:30", "America/New_York")


def weekend_guard_stage(ts: datetime) -> int:
    """0 none; 1 no new entries (Fri 19:30 UTC); 2 close S2/S3 (20:30); 3 close/halve S1/S4 (21:45). Fri+Sat only."""
    u = ts.astimezone(UTC)
    if u.weekday() == 5:
        return 3
    if u.weekday() != 4:
        return 0
    hm = (u.hour, u.minute)
    if hm >= (21, 45):
        return 3
    if hm >= (20, 30):
        return 2
    if hm >= (19, 30):
        return 1
    return 0
