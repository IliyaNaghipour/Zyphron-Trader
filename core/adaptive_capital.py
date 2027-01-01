"""Pure-Python Adaptive Capital Engine (zero external deps, Single Brain invariant).

Adapts position sizing, concurrency, confluence thresholds, BE/step-lock parameters,
and TP mode cleanly across MICRO (<$300), SMALL ($300-$999), and STANDARD (>=$1,000)
account tiers so Gold (XAUUSD) and other instruments stay protected on any equity.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

from core.risk_calculator import get_symbol_meta


@dataclass(slots=True, frozen=True)
class AdaptiveCapitalProfile:
    tier: str  # "MICRO" | "SMALL" | "STANDARD"
    equity_usd: float
    lot_size: float
    est_risk_usd: float
    est_risk_pct: float
    max_single_trade_risk_usd: float
    max_single_trade_risk_pct: float
    max_concurrent_positions: int
    min_confluence_override: float
    min_be_r: float
    step_lock_trigger_r: float
    step_lock_sl_r: float
    single_leg_tp_mode: str  # "TP2" | "TP3"
    trailing_enabled: bool
    allowed: bool
    max_cost_r: float = 0.14
    reject_reason: str | None = None
    recommended_alternatives: tuple[str, ...] = ()
    execution_mode: str = "MARKET"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _floor_lot(raw_lot: float, lot_step: float, min_lot: float, max_lot: float) -> float:
    if lot_step <= 0:
        return round(max(min_lot, min(max_lot, raw_lot)), 4)
    stepped = math.floor((raw_lot + 1e-12) / lot_step) * lot_step
    return round(max(float(min_lot), min(float(max_lot), stepped)), 4)


def compute_adaptive_capital_profile(
    *,
    equity: float,
    symbol: str,
    sl_dist: float,
    base_risk_pct: float = 1.0,
    risk_multiplier: float = 1.0,
    house_money_lot: float | None = None,
    min_lot: float = 0.01,
    max_lot: float = 5.0,
    lot_step: float = 0.01,
    fx_quote_to_acct: float = 1.0,
) -> AdaptiveCapitalProfile:
    """Compute an equity-adaptive risk & execution profile for any account balance."""
    eq = float(equity)
    dist = abs(float(sl_dist))
    meta = get_symbol_meta(symbol)
    usd_per_pt_per_lot = max(1e-9, float(meta.contract_size) * max(1e-9, float(fx_quote_to_acct)))
    eff_mult = max(0.1, min(1.0, float(risk_multiplier)))
    eff_min_lot = max(0.001, float(min_lot))
    eff_max_lot = max(eff_min_lot, float(max_lot))
    eff_step = max(0.001, float(lot_step))

    if not math.isfinite(eq) or eq <= 0:
        return AdaptiveCapitalProfile(
            tier="MICRO",
            equity_usd=0.0,
            lot_size=eff_min_lot,
            est_risk_usd=0.0,
            est_risk_pct=0.0,
            max_single_trade_risk_usd=0.0,
            max_single_trade_risk_pct=0.0,
            max_concurrent_positions=1,
            min_confluence_override=74.0,
            min_be_r=0.90,
            step_lock_trigger_r=1.35,
            step_lock_sl_r=0.50,
            single_leg_tp_mode="TP2",
            trailing_enabled=True,
            allowed=False,
            max_cost_r=0.18,
            reject_reason="INVALID_EQUITY",
        )

    if not math.isfinite(dist) or dist <= 0:
        return AdaptiveCapitalProfile(
            tier="MICRO" if eq < 300.0 else ("SMALL" if eq < 1000.0 else "STANDARD"),
            equity_usd=round(eq, 2),
            lot_size=eff_min_lot,
            est_risk_usd=0.0,
            est_risk_pct=0.0,
            max_single_trade_risk_usd=round(eq * 0.02, 2),
            max_single_trade_risk_pct=2.0,
            max_concurrent_positions=1,
            min_confluence_override=74.0,
            min_be_r=0.90,
            step_lock_trigger_r=1.35,
            step_lock_sl_r=0.50,
            single_leg_tp_mode="TP2",
            trailing_enabled=True,
            allowed=False,
            max_cost_r=0.18,
            reject_reason="INVALID_SL_DIST",
        )

    # ── Tier 1: MICRO (< $300) ────────────────────────────────────────────────
    if eq < 300.0:
        lot_size = eff_min_lot
        if meta.symbol.startswith(("XAU", "GOLD")):
            max_risk_usd = round(min(4.50, max(3.60, eq * 0.055)), 2)
        else:
            max_risk_usd = round(min(4.50, max(2.50, eq * 0.045)), 2)
        max_risk_pct = round((max_risk_usd / eq) * 100.0, 2)
        est_risk_usd = round(dist * lot_size * usd_per_pt_per_lot, 2)
        est_risk_pct = round((est_risk_usd / eq) * 100.0, 2)
        allowed = est_risk_usd <= max_risk_usd + 1e-6
        reject_reason = (
            None
            if allowed
            else f"MICRO_SL_EXCEEDS_CAPITAL_CAP:${est_risk_usd:.2f}>${max_risk_usd:.2f}"
        )
        alts: tuple[str, ...] = ()
        exec_mode = "MARKET"
        if not allowed and meta.symbol.startswith(("XAU", "GOLD")):
            from core.capital_router import route_capital_for_trade

            rd = route_capital_for_trade(equity_usd=eq, symbol=meta.symbol, sl_dist=dist, base_risk_pct=base_risk_pct)
            alts = rd.alternatives
            exec_mode = rd.execution_mode
        return AdaptiveCapitalProfile(
            tier="MICRO",
            equity_usd=round(eq, 2),
            lot_size=lot_size,
            est_risk_usd=est_risk_usd,
            est_risk_pct=est_risk_pct,
            max_single_trade_risk_usd=max_risk_usd,
            max_single_trade_risk_pct=max_risk_pct,
            max_concurrent_positions=1,
            min_confluence_override=74.0,
            min_be_r=0.90,
            step_lock_trigger_r=1.35,
            step_lock_sl_r=0.50,
            single_leg_tp_mode="TP2",
            trailing_enabled=True,
            allowed=allowed,
            max_cost_r=0.18,
            reject_reason=reject_reason,
            recommended_alternatives=alts,
            execution_mode=exec_mode,
        )

    # ── Tier 2: SMALL ($300 - $999.99) ────────────────────────────────────────
    if eq < 1000.0:
        target_pct = max(0.1, min(1.0, float(base_risk_pct))) * eff_mult
        raw_lot = (eq * (target_pct / 100.0)) / (dist * usd_per_pt_per_lot)
        lot_size = _floor_lot(raw_lot, eff_step, eff_min_lot, eff_max_lot)
        max_risk_pct = 2.0
        max_risk_usd = round(eq * (max_risk_pct / 100.0), 2)
        est_risk_usd = round(dist * lot_size * usd_per_pt_per_lot, 2)
        est_risk_pct = round((est_risk_usd / eq) * 100.0, 2)
        allowed = est_risk_usd <= max_risk_usd * 1.15 + 1e-6
        reject_reason = (
            None
            if allowed
            else f"SMALL_SL_EXCEEDS_RISK_CAP:${est_risk_usd:.2f}>${max_risk_usd:.2f}"
        )
        return AdaptiveCapitalProfile(
            tier="SMALL",
            equity_usd=round(eq, 2),
            lot_size=lot_size,
            est_risk_usd=est_risk_usd,
            est_risk_pct=est_risk_pct,
            max_single_trade_risk_usd=max_risk_usd,
            max_single_trade_risk_pct=max_risk_pct,
            max_concurrent_positions=2,
            min_confluence_override=70.0,
            min_be_r=1.05,
            step_lock_trigger_r=1.50,
            step_lock_sl_r=0.50,
            single_leg_tp_mode="TP2" if lot_size < 2.0 * eff_min_lot else "TP3",
            trailing_enabled=True,
            allowed=allowed,
            max_cost_r=0.15,
            reject_reason=reject_reason,
        )

    # ── Tier 3: STANDARD (>= $1,000) ──────────────────────────────────────────
    target_pct = max(0.1, min(2.0, float(base_risk_pct))) * eff_mult
    raw_lot = (eq * (target_pct / 100.0)) / (dist * usd_per_pt_per_lot)
    lot_size = _floor_lot(raw_lot, eff_step, eff_min_lot, eff_max_lot)

    # Optionally boost toward house_money_lot ONLY if resulting risk <= 1.5% of equity
    if house_money_lot is not None and house_money_lot > lot_size:
        hm_cand = _floor_lot(float(house_money_lot), eff_step, eff_min_lot, eff_max_lot)
        hm_risk_usd = dist * hm_cand * usd_per_pt_per_lot
        if hm_risk_usd <= eq * 0.015 + 1e-6:
            lot_size = hm_cand

    max_risk_pct = 2.0
    max_risk_usd = round(eq * (max_risk_pct / 100.0), 2)
    est_risk_usd = round(dist * lot_size * usd_per_pt_per_lot, 2)
    est_risk_pct = round((est_risk_usd / eq) * 100.0, 2)
    allowed = est_risk_usd <= max_risk_usd + 1e-6
    reject_reason = (
        None
        if allowed
        else f"STANDARD_SL_EXCEEDS_RISK_CAP:${est_risk_usd:.2f}>${max_risk_usd:.2f}"
    )
    return AdaptiveCapitalProfile(
        tier="STANDARD",
        equity_usd=round(eq, 2),
        lot_size=lot_size,
        est_risk_usd=est_risk_usd,
        est_risk_pct=est_risk_pct,
        max_single_trade_risk_usd=max_risk_usd,
        max_single_trade_risk_pct=max_risk_pct,
        max_concurrent_positions=3,
        min_confluence_override=68.0,
        min_be_r=1.20,
        step_lock_trigger_r=1.60,
        step_lock_sl_r=0.60,
        single_leg_tp_mode="TP3",
        trailing_enabled=True,
        allowed=allowed,
        max_cost_r=0.12,
        reject_reason=reject_reason,
    )
