"""News Guard windows, Surprise Z-Score, and MacroBiasScore (-100..+100)."""
from __future__ import annotations

import math
from typing import Optional

from fundamental.models import EconomicEvent, MacroBias, NewsGuardState


def symbol_currencies(symbol: str) -> set[str]:
    s = symbol.upper()
    if s.startswith("XAU") or s.startswith("XAG"):
        return {"USD"}
    if len(s) >= 6:
        return {s[:3], s[3:6]}
    return {"USD"}


def compute_surprise_z(
    actual: Optional[float],
    forecast: Optional[float],
    prior_surprises: list[float],
    min_history: int = 8,
) -> Optional[float]:
    if actual is None or forecast is None or len(prior_surprises) < min_history:
        return None
    mean = sum(prior_surprises) / len(prior_surprises)
    var = sum((x - mean) ** 2 for x in prior_surprises) / len(prior_surprises)
    std = math.sqrt(var)
    if std <= 1e-12:
        return None
    return (actual - forecast) / std


def evaluate_news_guard(
    symbol: str,
    current_utc: int,
    events: list[EconomicEvent],
    spread_ratio: float = 1.0,
    first_m15_closed: bool = True,
    shock_hours: float = 3.0,
) -> NewsGuardState:
    ccys = symbol_currencies(symbol)
    state = NewsGuardState()
    shock_sec = int(shock_hours * 3600)

    for ev in events:
        if ev.currency.upper() not in ccys:
            continue
        diff_min = (ev.release_at_utc - current_utc) / 60.0

        if ev.tier == 1:
            if diff_min >= 0 and (state.mins_to_tier1 is None or int(diff_min) < state.mins_to_tier1):
                state.mins_to_tier1 = int(diff_min)
            if -15.0 <= diff_min <= 30.0:
                state.entry_blocked = True
                state.reason = f"TIER1_WINDOW:{ev.name}"
                if 0.0 <= diff_min <= 5.0:
                    state.should_reduce_open_positions = True
            elif -45.0 <= diff_min < -15.0 and (spread_ratio > 2.0 or not first_m15_closed):
                state.entry_blocked = True
                state.reason = f"TIER1_REOPEN_GATE:{ev.name}"

        elif ev.tier == 2 and -10.0 <= diff_min <= 15.0:
            state.entry_blocked = True
            if not state.reason:
                state.reason = f"TIER2_WINDOW:{ev.name}"

        # Post-news shock (PIT enforced: available_at_utc <= current_utc)
        if (
            ev.available_at_utc <= current_utc
            and 0 <= (current_utc - ev.release_at_utc) <= shock_sec
            and ev.surprise_z is not None
            and abs(ev.surprise_z) >= 1.5
        ):
            state.post_news_shock = True
            # Positive USD surprise -> bearish XAUUSD (-1), blocks counter-shock LONG (+1)
            state.shock_blocked_dir = 1 if ev.surprise_z > 0 else -1

    return state


def compute_macro_bias(
    dfii10_chg_5d: float = 0.0,
    slope_chg: float = 0.0,
    dxy_intraday_pct: float = 0.0,
    dgs2_chg_5d: float = 0.0,
    shock_tone: float = 0.0,
    signal_dir: int = 1,
    oil_chg_5d_pct: float = 0.0,
    oil_intraday_pct: float = 0.0,
    gold_oil_ratio_z: float = 0.0,
) -> MacroBias:
    """Speed-brake MacroBiasScore (-100..+100) for Gold/USD-quoted symbols.

    Positive score = bullish Gold (falling real yields, falling DXY, dovish DGS2, inflationary Oil tailwind).
    When oil arguments are all 0.0, preserves legacy 4-factor weights exactly.
    """
    real_yield_comp = max(-1.0, min(1.0, -(dfii10_chg_5d + 0.5 * slope_chg) / 0.25))
    dxy_comp = max(-1.0, min(1.0, -dxy_intraday_pct / 1.0))
    dgs2_comp = max(-1.0, min(1.0, -dgs2_chg_5d / 0.25))
    tone_comp = max(-1.0, min(1.0, shock_tone / 5.0))

    has_oil = (oil_chg_5d_pct != 0.0) or (oil_intraday_pct != 0.0) or (gold_oil_ratio_z != 0.0)
    if has_oil:
        oil_mom = max(-1.0, min(1.0, oil_chg_5d_pct / 6.0))
        oil_intra = max(-1.0, min(1.0, oil_intraday_pct / 2.5))
        ratio_z_comp = max(-1.0, min(1.0, -gold_oil_ratio_z / 2.5))
        oil_comp = 0.50 * oil_mom + 0.25 * oil_intra + 0.25 * ratio_z_comp
        raw = 100.0 * (
            0.34 * real_yield_comp
            + 0.26 * dxy_comp
            + 0.17 * dgs2_comp
            + 0.08 * tone_comp
            + 0.15 * oil_comp
        )
    else:
        raw = 100.0 * (0.40 * real_yield_comp + 0.30 * dxy_comp + 0.20 * dgs2_comp + 0.10 * tone_comp)

    score = max(-100.0, min(100.0, raw))

    counter_strong = abs(score) > 35.0 and (signal_dir * score < 0)
    return MacroBias(
        score=round(score, 2),
        risk_multiplier=0.5 if counter_strong else 1.0,
        min_ob_score_override=70.0 if counter_strong else None,
    )
