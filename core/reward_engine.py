"""Pure-Python Reinforcement Reward/Penalty & Self-Correction Engine (zero external deps).

Anti-Revenge Invariant:
- Losses NEVER increase lot size or loosen entry filters.
- Winning streaks build score/confidence cleanly (still capped by AdaptiveCapitalProfile & PropGuard).
- Losing trades diagnose root cause (MFE_GIVEBACK, WIDE_SPREAD_LOSS, IMMEDIATE_STOPOUT, REPEAT_HOUR_LOSS)
  and tighten the matching parameter within safe, reversible bounds.
"""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(slots=True, frozen=True)
class RewardAdjustments:
    score: float
    mode: str
    risk_multiplier: float
    confluence_offset: float
    be_r_offset: float
    max_cost_r_offset: float
    quarantined_hours: tuple[int, ...]

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["quarantined_hours"] = list(self.quarantined_hours)
        return d


@dataclass(slots=True)
class RewardEvent:
    ts_utc: int
    strategy_id: str
    r_multiple: float
    delta: float
    score_after: float
    mode_after: str
    diagnosis: str
    correction: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def mode_from_score(score: float) -> str:
    s = float(score)
    if s >= 50.0:
        return "PEAK_CONFIDENCE"
    if s >= 15.0:
        return "MOMENTUM"
    if s > -15.0:
        return "NEUTRAL"
    if s > -45.0:
        return "CAUTIOUS"
    return "DEFENSIVE_RECOVERY"


_MODE_BASELINES: dict[str, tuple[float, float, float]] = {
    # mode: (risk_multiplier, confluence_offset, be_r_offset)
    "PEAK_CONFIDENCE": (1.15, -2.0, 0.0),
    "MOMENTUM": (1.05, 0.0, 0.0),
    "NEUTRAL": (1.00, 0.0, 0.0),
    "CAUTIOUS": (0.75, 3.0, -0.10),
    "DEFENSIVE_RECOVERY": (0.50, 6.0, -0.15),
}


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(val)))


class RewardSelfCorrectionEngine:
    """Tracks trading score (-100..+100), streaks, error diagnosis, and bounded auto-corrections."""

    def __init__(self) -> None:
        self.score: float = 0.0
        self.xp: float = 0.0
        self.win_streak: int = 0
        self.loss_streak: int = 0
        self.total_wins: int = 0
        self.total_losses: int = 0
        self.total_be: int = 0
        self.be_r_offset: float = 0.0
        self.confluence_offset: float = 0.0
        self.max_cost_r_offset: float = 0.0
        self.hour_r_history: dict[int, list[float]] = {}
        self.quarantined_hours: set[int] = set()
        self.recent_events: list[dict[str, Any]] = []

    def get_adjustments(self) -> RewardAdjustments:
        mode = mode_from_score(self.score)
        base_mult, base_conf, base_be = _MODE_BASELINES[mode]
        return RewardAdjustments(
            score=round(self.score, 2),
            mode=mode,
            risk_multiplier=round(_clamp(base_mult, 0.50, 1.15), 3),
            confluence_offset=round(_clamp(base_conf + self.confluence_offset, -4.0, 10.0), 2),
            be_r_offset=round(_clamp(base_be + self.be_r_offset, -0.25, 0.20), 3),
            max_cost_r_offset=round(_clamp(self.max_cost_r_offset, -0.03, 0.0), 4),
            quarantined_hours=tuple(sorted(self.quarantined_hours)),
        )

    def record_trade(
        self,
        *,
        strategy_id: str,
        r_multiple: float,
        mae_r: float = 0.0,
        mfe_r: float = 0.0,
        entry_utc_hour: int | None = None,
        spread_bucket: str = "NORMAL",
        ts_utc: int | None = None,
    ) -> RewardEvent:
        r = float(r_multiple)
        now_s = int(ts_utc) if ts_utc is not None else int(time.time())
        spd_b = (spread_bucket or "NORMAL").strip().upper()
        diagnosis = "NORMAL"
        correction = "None"

        if r > 0.05:
            self.win_streak += 1
            self.loss_streak = 0
            self.total_wins += 1
            clean_bonus = 3.0 if abs(float(mae_r)) <= 0.45 else 0.0
            delta = 10.0 * min(r, 3.0) + 2.0 * min(self.win_streak, 5) + clean_bonus
            self.xp += max(1.0, delta)
            if self.win_streak >= 2 and (self.score + delta) > 0.0:
                relaxed = False
                if self.confluence_offset > 0.0:
                    self.confluence_offset = round(max(0.0, self.confluence_offset - 1.0), 2)
                    relaxed = True
                if self.be_r_offset < 0.0:
                    self.be_r_offset = round(min(0.0, self.be_r_offset + 0.04), 3)
                    relaxed = True
                if self.max_cost_r_offset < 0.0:
                    self.max_cost_r_offset = round(min(0.0, self.max_cost_r_offset + 0.005), 4)
                    relaxed = True
                diagnosis = "CLEAN_WIN_RECOVERY"
                correction = "Relaxed defensive offsets toward baseline" if relaxed else "Rewarded clean win streak"
            else:
                diagnosis = "CLEAN_WIN" if clean_bonus > 0.0 else "WIN"
                correction = "Positive reward recorded"
        elif r < -0.05:
            self.loss_streak += 1
            self.win_streak = 0
            self.total_losses += 1
            delta = -(12.0 * min(abs(r), 2.0) + 2.5 * min(self.loss_streak, 5))
            if float(mfe_r) >= 0.85:
                self.be_r_offset = round(_clamp(self.be_r_offset - 0.08, -0.25, 0.20), 3)
                diagnosis = "MFE_GIVEBACK"
                correction = f"Tightened BE offset -> {self.be_r_offset:+.2f}R"
            elif spd_b == "HIGH":
                self.max_cost_r_offset = round(_clamp(self.max_cost_r_offset - 0.01, -0.03, 0.0), 4)
                diagnosis = "WIDE_SPREAD_LOSS"
                correction = f"Tightened max_cost_r offset -> {self.max_cost_r_offset:+.3f}"
            elif float(mfe_r) < 0.25 and r <= -0.80:
                self.confluence_offset = round(_clamp(self.confluence_offset + 2.0, -4.0, 10.0), 2)
                diagnosis = "IMMEDIATE_STOPOUT"
                correction = f"Raised confluence offset -> {self.confluence_offset:+.1f}"
            else:
                diagnosis = "NORMAL_LOSS"
                correction = "Recorded penalty & monitoring"
        else:
            self.total_be += 1
            delta = 1.0 if float(mfe_r) >= 0.9 else 0.0
            diagnosis = "RISK_FREE_PROTECTED"
            correction = "Disciplined breakeven exit"

        self.score = round(_clamp(self.score + delta, -100.0, 100.0), 2)

        if entry_utc_hour is not None and 0 <= int(entry_utc_hour) <= 23:
            h = int(entry_utc_hour)
            arr = self.hour_r_history.setdefault(h, [])
            arr.append(round(r, 4))
            if len(arr) > 12:
                del arr[:-12]
            if len(arr) >= 3:
                mean_h = sum(arr) / len(arr)
                if mean_h < -0.45 and h not in self.quarantined_hours:
                    self.quarantined_hours.add(h)
                    if diagnosis in ("NORMAL_LOSS", "WIN", "CLEAN_WIN"):
                        diagnosis = "REPEAT_HOUR_LOSS"
                    correction = f"{correction}; quarantined UTC hour {h:02d} (meanR={mean_h:+.2f})"
                elif mean_h >= 0.0 and h in self.quarantined_hours:
                    self.quarantined_hours.discard(h)

        mode_after = mode_from_score(self.score)
        ev = RewardEvent(
            ts_utc=now_s,
            strategy_id=str(strategy_id or "PIP_UNIFIED"),
            r_multiple=round(r, 3),
            delta=round(delta, 2),
            score_after=self.score,
            mode_after=mode_after,
            diagnosis=diagnosis,
            correction=correction,
        )
        self.recent_events.append(ev.to_dict())
        if len(self.recent_events) > 50:
            del self.recent_events[:-50]
        return ev

    def reset(self) -> None:
        self.score = 0.0
        self.xp = 0.0
        self.win_streak = 0
        self.loss_streak = 0
        self.total_wins = 0
        self.total_losses = 0
        self.total_be = 0
        self.be_r_offset = 0.0
        self.confluence_offset = 0.0
        self.max_cost_r_offset = 0.0
        self.hour_r_history.clear()
        self.quarantined_hours.clear()
        self.recent_events.clear()

    def export_state(self) -> dict[str, Any]:
        return {
            "score": round(self.score, 2),
            "xp": round(self.xp, 2),
            "win_streak": int(self.win_streak),
            "loss_streak": int(self.loss_streak),
            "total_wins": int(self.total_wins),
            "total_losses": int(self.total_losses),
            "total_be": int(self.total_be),
            "be_r_offset": round(self.be_r_offset, 3),
            "confluence_offset": round(self.confluence_offset, 2),
            "max_cost_r_offset": round(self.max_cost_r_offset, 4),
            "hour_r_history": {str(k): list(v[-12:]) for k, v in self.hour_r_history.items()},
            "quarantined_hours": sorted(self.quarantined_hours),
            "recent_events": list(self.recent_events[-50:]),
        }

    def load_state(self, data: Any) -> None:
        if not isinstance(data, dict):
            return
        self.score = round(_clamp(float(data.get("score", 0.0) or 0.0), -100.0, 100.0), 2)
        self.xp = round(max(0.0, float(data.get("xp", 0.0) or 0.0)), 2)
        self.win_streak = max(0, int(data.get("win_streak", 0) or 0))
        self.loss_streak = max(0, int(data.get("loss_streak", 0) or 0))
        self.total_wins = max(0, int(data.get("total_wins", 0) or 0))
        self.total_losses = max(0, int(data.get("total_losses", 0) or 0))
        self.total_be = max(0, int(data.get("total_be", 0) or 0))
        self.be_r_offset = round(_clamp(float(data.get("be_r_offset", 0.0) or 0.0), -0.25, 0.20), 3)
        self.confluence_offset = round(_clamp(float(data.get("confluence_offset", 0.0) or 0.0), -4.0, 10.0), 2)
        self.max_cost_r_offset = round(_clamp(float(data.get("max_cost_r_offset", 0.0) or 0.0), -0.03, 0.0), 4)
        self.hour_r_history = {}
        hr_raw = data.get("hour_r_history")
        if isinstance(hr_raw, dict):
            for k, v in hr_raw.items():
                try:
                    hk = int(k)
                    if 0 <= hk <= 23 and isinstance(v, list):
                        self.hour_r_history[hk] = [float(x) for x in v[-12:]]
                except (TypeError, ValueError):
                    continue
        qh_raw = data.get("quarantined_hours")
        self.quarantined_hours = set()
        if isinstance(qh_raw, list):
            for h in qh_raw:
                try:
                    hi = int(h)
                    if 0 <= hi <= 23:
                        self.quarantined_hours.add(hi)
                except (TypeError, ValueError):
                    continue
        ev_raw = data.get("recent_events")
        self.recent_events = [e for e in ev_raw[-50:] if isinstance(e, dict)] if isinstance(ev_raw, list) else []

    def status_dict(self) -> dict[str, Any]:
        adj = self.get_adjustments()
        return {
            "score": adj.score,
            "xp": round(self.xp, 2),
            "mode": adj.mode,
            "win_streak": self.win_streak,
            "loss_streak": self.loss_streak,
            "total_wins": self.total_wins,
            "total_losses": self.total_losses,
            "total_be": self.total_be,
            "active_adjustments": adj.to_dict(),
            "quarantined_hours": list(adj.quarantined_hours),
            "recent_events": list(self.recent_events[-15:]),
        }
