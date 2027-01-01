"""Pure-Python Universal Capital & Leverage Router v2: ANY equity ($10..$100k+) x ANY leverage (1:10..1:1000).

Zero forbidden imports (Single Brain invariant). Enforces TWO independent mathematical constraints:
1. Risk Constraint:     lot_risk   = (equity * risk_pct / 100) / (sl_dist * contract_size * fx_rate)
2. Leverage/Margin Cap: lot_margin = (free_margin * max_margin_util_pct/100 * leverage) / (contract_size * price * fx_rate)
Plus a Stop-Out Shield guaranteeing post-SL Margin Level > stop_out_level_pct + 50%.

Empirical multi-symbol validation (2020-2026) proved Binance PAXGUSDT Spot (0.12% fee) kills 15m/1H edge
(PF 0.38-0.43), so Cent Gold CFD (XAUUSDC, contract_size=1.0) and Micro Gold CFD (XAUUSDM, contract_size=10.0)
are the PRIMARY Gold paths for small / low-leverage accounts.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

from core.risk_calculator import get_symbol_meta

MICRO_GOLD_ALTERNATIVES: tuple[str, ...] = ("XAUUSDC", "XAUUSDM", "EURUSD", "GBPUSD")


@dataclass(slots=True, frozen=True)
class CapitalRouteDecision:
    tier: str  # "NANO" | "MICRO" | "SMALL" | "STANDARD" | "INSTITUTIONAL"
    equity_usd: float
    requested_symbol: str
    routed_symbol: str
    execution_mode: str  # "MARKET" | "SNIPER_LIMIT" | "FRACTIONAL_CFD" | "FRACTIONAL_SPOT" | "BLOCKED"
    lot_size: float
    effective_sl_dist: float
    est_risk_usd: float
    est_risk_pct: float
    max_concurrent: int
    tp_mode: str  # "TP2" | "SPLIT_TP2_TP3"
    allowed: bool
    reason: str
    alternatives: tuple[str, ...] = ()
    sniper_limit_offset_r: float = 0.0
    portfolio_heat_cap_pct: float = 2.0
    required_margin_usd: float = 0.0
    margin_util_pct: float = 0.0
    post_sl_margin_level_pct: float = 999.0
    leverage_used: float = 100.0
    margin_capped: bool = False

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["alternatives"] = list(self.alternatives)
        return d


def classify_capital_tier(equity_usd: float) -> str:
    eq = float(equity_usd)
    if eq < 100.0:
        return "NANO"
    if eq < 300.0:
        return "MICRO"
    if eq < 1000.0:
        return "SMALL"
    if eq < 10000.0:
        return "STANDARD"
    return "INSTITUTIONAL"


def _floor_step(val: float, step: float, lo: float, hi: float) -> float:
    if step <= 0.0:
        return round(max(lo, min(hi, val)), 4)
    floored = math.floor((val + 1e-12) / step) * step
    return round(max(lo, min(hi, floored)), 4)


def _is_cent_gold(sym_u: str) -> bool:
    return sym_u in ("XAUUSDC", "GOLD_CENT", "XAUCENT") or (sym_u.startswith("XAU") and sym_u.endswith("C"))


def _is_micro_gold(sym_u: str) -> bool:
    return sym_u in ("XAUUSDM", "GOLD_MICRO", "XAUMICRO") or (sym_u.startswith("XAU") and sym_u.endswith("M"))


def _is_std_gold(sym_u: str) -> bool:
    return sym_u.startswith(("XAU", "GOLD")) and not _is_cent_gold(sym_u) and not _is_micro_gold(sym_u)


def _is_paxg(sym_u: str) -> bool:
    return sym_u.startswith("PAXG")


def _calc_margin(lot: float, contract_sz: float, price: float, fx_rate: float, leverage: float) -> float:
    if leverage <= 0.0 or price <= 0.0 or lot <= 0.0:
        return 0.0
    return (lot * contract_sz * price * fx_rate) / leverage


def _post_sl_margin_level(equity: float, risk_usd: float, req_margin: float) -> float:
    if req_margin <= 1e-9:
        return 999.0
    return max(0.0, ((equity - risk_usd) / req_margin) * 100.0)


def _dynamic_concurrency(
    tier_cap: int,
    heat_cap_pct: float,
    est_risk_pct: float,
    max_margin_util_pct: float,
    margin_util_pct: float,
) -> int:
    by_heat = int(heat_cap_pct / max(0.10, est_risk_pct)) if est_risk_pct > 0 else tier_cap
    by_margin = int(max_margin_util_pct / max(0.10, margin_util_pct)) if margin_util_pct > 0 else tier_cap
    return max(1, min(tier_cap, by_heat, by_margin))


def _effective_contract_size(sym_u: str, override: float | None) -> float:
    if override is not None and override > 0.0:
        return float(override)
    if _is_cent_gold(sym_u) or _is_paxg(sym_u):
        return 1.0
    if _is_micro_gold(sym_u):
        return 10.0
    return float(get_symbol_meta(sym_u).contract_size)


def route_capital_for_trade(
    *,
    equity_usd: float,
    symbol: str,
    sl_dist: float,
    base_risk_pct: float = 1.0,
    entry_price: float = 2600.0,
    leverage: float = 100.0,
    free_margin: float | None = None,
    max_margin_util_pct: float = 40.0,
    stop_out_level_pct: float = 50.0,
    contract_size_override: float | None = None,
    broker_supports_paxg: bool = False,
    broker_supports_cent: bool = True,
    allow_sniper_limit: bool = True,
    fx_quote_to_acct: float = 1.0,
) -> CapitalRouteDecision:
    """Route ANY equity ($10..$100k+) x ANY leverage (1:10..1:1000) safely with Stop-Out Shield."""
    eq = float(equity_usd)
    dist = abs(float(sl_dist))
    sym_u = (symbol or "XAUUSD").strip().upper()
    tier = classify_capital_tier(eq if math.isfinite(eq) and eq > 0 else 0.0)
    eff_lev = max(1.0, float(leverage)) if math.isfinite(leverage) and leverage > 0 else 100.0
    eff_fx = max(1e-9, float(fx_quote_to_acct))
    eff_price = max(1e-6, float(entry_price)) if math.isfinite(entry_price) and entry_price > 0 else 2600.0
    eff_free_margin = float(free_margin) if (free_margin is not None and math.isfinite(free_margin) and free_margin > 0) else eq
    eff_max_util = max(5.0, min(85.0, float(max_margin_util_pct)))
    stop_out_floor = max(0.0, float(stop_out_level_pct)) + 50.0

    if not math.isfinite(eq) or eq <= 0.0:
        return CapitalRouteDecision(
            tier="NANO", equity_usd=0.0, requested_symbol=sym_u, routed_symbol=sym_u,
            execution_mode="BLOCKED", lot_size=0.0, effective_sl_dist=dist, est_risk_usd=0.0, est_risk_pct=0.0,
            max_concurrent=1, tp_mode="TP2", allowed=False, reason="INVALID_EQUITY",
            alternatives=MICRO_GOLD_ALTERNATIVES, portfolio_heat_cap_pct=1.5, leverage_used=eff_lev,
        )

    if not math.isfinite(dist) or dist <= 0.0:
        return CapitalRouteDecision(
            tier=tier, equity_usd=round(eq, 2), requested_symbol=sym_u, routed_symbol=sym_u,
            execution_mode="BLOCKED", lot_size=0.0, effective_sl_dist=0.0, est_risk_usd=0.0, est_risk_pct=0.0,
            max_concurrent=1, tp_mode="TP2", allowed=False, reason="INVALID_SL_DIST",
            alternatives=MICRO_GOLD_ALTERNATIVES if tier in ("NANO", "MICRO") else (),
            portfolio_heat_cap_pct=1.5 if tier in ("NANO", "MICRO") else 2.0, leverage_used=eff_lev,
        )

    meta = get_symbol_meta(sym_u)
    contract_sz = _effective_contract_size(sym_u, contract_size_override)
    usd_per_pt = max(1e-9, contract_sz * eff_fx)
    is_cent = _is_cent_gold(sym_u)
    is_micro = _is_micro_gold(sym_u)
    is_paxg = _is_paxg(sym_u)
    is_std_g = _is_std_gold(sym_u)

    # For FX pairs if caller left default Gold price 2600.0, use realistic FX reference price
    if not (is_cent or is_micro or is_std_g or is_paxg) and not meta.is_crypto and eff_price == 2600.0:
        eff_price = 150.0 if "JPY" in sym_u else 1.15

    # Tier risk/heat/concurrency defaults
    tier_cap = 1 if tier in ("NANO", "MICRO") else (2 if tier == "SMALL" else (3 if tier == "STANDARD" else 5))
    heat_cap = 1.5 if tier == "NANO" else (2.0 if tier in ("MICRO", "SMALL") else 2.5)
    max_risk_cap_pct = 2.0 if tier != "INSTITUTIONAL" else 1.5
    if tier in ("NANO", "MICRO"):
        max_risk_cap_pct = 5.5 if is_std_g else (2.5 if (is_cent or is_micro or is_paxg) else 4.0)

    eff_risk_pct = max(0.20, min(max_risk_cap_pct, float(base_risk_pct)))
    step = 0.001 if (is_paxg or meta.is_crypto) else 0.01
    min_lot = 0.001 if (is_paxg or meta.is_crypto) else 0.01
    max_lot = 1000.0 if (is_cent or is_micro or is_paxg) else (50.0 if tier == "INSTITUTIONAL" else 10.0)

    # Primary Fractional Gold paths: XAUUSDC (Cent), XAUUSDM (Micro), PAXGUSDT (Spot - demoted due to fees)
    if is_cent or is_micro or is_paxg:
        target_pct = max(0.25, min(1.5, float(base_risk_pct)))
        lot_risk = (eq * (target_pct / 100.0)) / (dist * usd_per_pt)
        lot_margin = (eff_free_margin * (eff_max_util / 100.0) * eff_lev) / (contract_sz * eff_price * eff_fx)
        margin_capped = lot_margin < lot_risk
        raw_lot = min(lot_risk, lot_margin, max_lot)
        lot = _floor_step(raw_lot, step, min_lot, max_lot)
        est_usd = round(lot * dist * usd_per_pt, 2)
        est_pct = round((est_usd / eq) * 100.0, 2)
        req_m = round(_calc_margin(lot, contract_sz, eff_price, eff_fx, eff_lev), 2)
        m_util = round((req_m / max(1e-9, eff_free_margin)) * 100.0, 2)
        post_ml = round(_post_sl_margin_level(eq, est_usd, req_m), 1)
        ok = (est_pct <= 2.5 or (is_cent and eq < 25.0 and est_pct <= 6.0)) and (m_util <= eff_max_util + 0.5) and (post_ml >= stop_out_floor)
        if not ok and m_util > eff_max_util + 0.5:
            reason = f"MARGIN_CAP_BREACH:{m_util:.1f}%>{eff_max_util:.1f}%"
        elif not ok and post_ml < stop_out_floor:
            reason = f"STOP_OUT_BUFFER_BREACH:{post_ml:.0f}%<{stop_out_floor:.0f}%"
        elif not ok:
            reason = "FRACTIONAL_MIN_QTY_EXCEEDS_CAP"
        elif is_paxg:
            reason = "PAXG_SPOT_HIGH_FEE_WARNING"
        else:
            reason = "CENT_GOLD_EXACT_RISK" if is_cent else "MICRO_GOLD_EXACT_RISK"
        max_conc = _dynamic_concurrency(tier_cap, heat_cap, est_pct, eff_max_util, m_util)
        exec_mode = "FRACTIONAL_SPOT" if is_paxg else "FRACTIONAL_CFD"
        tp_mode = "TP2" if (tier in ("NANO", "MICRO", "SMALL") or lot < 2.0 * min_lot) else "SPLIT_TP2_TP3"
        alts = ("XAUUSDC",) if (not ok and is_micro) else (("XAUUSDC", "XAUUSDM") if is_paxg else ())
        return CapitalRouteDecision(
            tier=tier, equity_usd=round(eq, 2), requested_symbol=sym_u, routed_symbol=sym_u,
            execution_mode=exec_mode if ok else "BLOCKED", lot_size=lot, effective_sl_dist=round(dist, 4),
            est_risk_usd=est_usd, est_risk_pct=est_pct, max_concurrent=max_conc, tp_mode=tp_mode,
            allowed=ok, reason=reason, alternatives=alts, portfolio_heat_cap_pct=heat_cap,
            required_margin_usd=req_m, margin_util_pct=m_util, post_sl_margin_level_pct=post_ml,
            leverage_used=eff_lev, margin_capped=margin_capped,
        )

    # Standard XAUUSD / FX / Crypto — two-constraint (Risk + Leverage/Margin) + Stop-Out Shield
    lot_risk = (eq * (eff_risk_pct / 100.0)) / (dist * usd_per_pt)
    lot_margin = (eff_free_margin * (eff_max_util / 100.0) * eff_lev) / (contract_sz * eff_price * eff_fx)
    margin_capped = lot_margin < lot_risk
    lot = _floor_step(min(lot_risk, lot_margin, max_lot), step, min_lot, max_lot)
    est_usd = round(lot * dist * usd_per_pt, 2)
    est_pct = round((est_usd / eq) * 100.0, 2)
    req_m = round(_calc_margin(lot, contract_sz, eff_price, eff_fx, eff_lev), 2)
    m_util = round((req_m / max(1e-9, eff_free_margin)) * 100.0, 2)
    post_ml = round(_post_sl_margin_level(eq, est_usd, req_m), 1)

    alts_gold = tuple(
        a for a in (
            "XAUUSDC" if broker_supports_cent else "",
            "XAUUSDM",
            "PAXGUSDT" if broker_supports_paxg else "",
            "EURUSD",
            "GBPUSD",
        ) if a
    ) or MICRO_GOLD_ALTERNATIVES

    # Check margin & stop-out first
    margin_ok = (m_util <= eff_max_util + 0.5) and (post_ml >= stop_out_floor)
    risk_cap_ok = (
        (est_pct <= 5.0 and est_usd <= max(4.50, eq * 0.055))
        if (is_std_g and tier in ("NANO", "MICRO"))
        else (est_pct <= max_risk_cap_pct + 0.30 if tier == "SMALL" else est_pct <= max_risk_cap_pct + 0.05)
    )
    if tier in ("NANO", "MICRO") and not is_std_g:
        risk_cap_ok = est_pct <= 4.0

    if risk_cap_ok and margin_ok:
        max_conc = _dynamic_concurrency(tier_cap, heat_cap, est_pct, eff_max_util, m_util)
        tp_mode = "TP2" if (tier in ("NANO", "MICRO") or lot < 2.0 * min_lot) else "SPLIT_TP2_TP3"
        reason = "MARGIN_CAPPED_OK" if margin_capped else f"{tier}_RISK_AND_MARGIN_OK"
        return CapitalRouteDecision(
            tier=tier, equity_usd=round(eq, 2), requested_symbol=sym_u, routed_symbol=sym_u,
            execution_mode="MARKET", lot_size=lot, effective_sl_dist=round(dist, meta.digits),
            est_risk_usd=est_usd, est_risk_pct=est_pct, max_concurrent=max_conc, tp_mode=tp_mode,
            allowed=True, reason=reason, alternatives=alts_gold if (is_std_g and tier in ("NANO", "MICRO")) else (),
            portfolio_heat_cap_pct=heat_cap, required_margin_usd=req_m, margin_util_pct=m_util,
            post_sl_margin_level_pct=post_ml, leverage_used=eff_lev, margin_capped=margin_capped,
        )

    # GoldMicroSniper 55%-retracement LIMIT fallback when standard Gold risk is slightly too wide (and margin allows!)
    if is_std_g and allow_sniper_limit and margin_ok:
        sniper_sl = round(max(2.2, dist * 0.45), 2)
        sr_usd = round(sniper_sl * min_lot * usd_per_pt, 2)
        sr_pct = round((sr_usd / eq) * 100.0, 2)
        sr_post_ml = round(_post_sl_margin_level(eq, sr_usd, req_m), 1)
        sniper_risk_ok = (sr_usd <= max(3.50, eq * 0.06) and sr_pct <= 7.0) if tier in ("NANO", "MICRO") else (sr_pct <= 2.3)
        if sniper_risk_ok and sr_post_ml >= stop_out_floor:
            max_conc = _dynamic_concurrency(tier_cap, heat_cap, sr_pct, eff_max_util, m_util)
            return CapitalRouteDecision(
                tier=tier, equity_usd=round(eq, 2), requested_symbol=sym_u, routed_symbol=sym_u,
                execution_mode="SNIPER_LIMIT", lot_size=min_lot, effective_sl_dist=sniper_sl,
                est_risk_usd=sr_usd, est_risk_pct=sr_pct, max_concurrent=max_conc, tp_mode="TP2",
                allowed=True, reason="SNIPER_LIMIT_55PCT_RETRACEMENT_GOLD", alternatives=alts_gold,
                sniper_limit_offset_r=0.55, portfolio_heat_cap_pct=heat_cap,
                required_margin_usd=req_m, margin_util_pct=m_util, post_sl_margin_level_pct=sr_post_ml,
                leverage_used=eff_lev, margin_capped=margin_capped,
            )

    if not margin_ok:
        fail_reason = f"MARGIN_OR_STOPOUT_BREACH:util={m_util:.1f}%,ml={post_ml:.0f}%,lev=1:{int(eff_lev)}"
    else:
        fail_reason = "MICRO_EQUITY_USE_CENT_OR_MICRO_GOLD" if is_std_g else f"{tier}_SL_EXCEEDS_RISK_CAP"

    routed_fallback = "XAUUSDC" if (is_std_g and broker_supports_cent) else ("XAUUSDM" if is_std_g else sym_u)
    return CapitalRouteDecision(
        tier=tier, equity_usd=round(eq, 2), requested_symbol=sym_u, routed_symbol=routed_fallback,
        execution_mode="BLOCKED", lot_size=lot, effective_sl_dist=round(dist, meta.digits),
        est_risk_usd=est_usd, est_risk_pct=est_pct, max_concurrent=1, tp_mode="TP2",
        allowed=False, reason=fail_reason, alternatives=alts_gold,
        portfolio_heat_cap_pct=heat_cap, required_margin_usd=req_m, margin_util_pct=m_util,
        post_sl_margin_level_pct=post_ml, leverage_used=eff_lev, margin_capped=margin_capped,
    )
