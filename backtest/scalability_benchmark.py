"""Zyphron 3.0 11-Tier Account Scalability & $50->$300/mo Mathematical Reality Analyzer."""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any, Sequence

from core.adaptive_capital import compute_adaptive_capital_profile

REFERENCE_TIERS_USD: tuple[float, ...] = (
    50.0, 100.0, 250.0, 500.0, 1000.0, 2500.0, 5000.0, 10000.0, 25000.0, 50000.0, 100000.0
)


@dataclass(slots=True, frozen=True)
class TierScalabilityRow:
    equity_usd: float
    adaptive_tier: str
    typical_sl_dist_usd: float
    lot_size: float
    min_lot_risk_usd: float
    min_lot_risk_pct: float
    allowed_with_micro_cap: bool
    margin_est_usd_1_100: float
    margin_util_pct: float
    cost_r_at_35c: float
    suitability: str
    capacity_note: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def evaluate_11_tiers(
    *,
    symbol: str = "XAUUSD",
    ref_price: float = 3600.0,
    typical_sl_dist: float = 5.0,
    leverage: float = 100.0,
    cost_usd_per_lot: float = 35.0,
) -> list[TierScalabilityRow]:
    """Evaluate broker min-lot feasibility, actual risk %, margin utilization & capacity across all 11 tiers."""
    rows: list[TierScalabilityRow] = []
    min_lot_risk_usd = round(typical_sl_dist * 100.0 * 0.01, 2)  # 0.01 lot XAU = $1/pt
    for eq in REFERENCE_TIERS_USD:
        acp = compute_adaptive_capital_profile(equity=eq, symbol=symbol, sl_dist=typical_sl_dist, base_risk_pct=1.0)
        notional = acp.lot_size * 100.0 * ref_price
        margin_est = round(notional / max(1.0, leverage), 2)
        margin_util = round((margin_est / eq) * 100.0, 2) if eq > 0 else 100.0
        min_risk_pct = round((min_lot_risk_usd / eq) * 100.0, 2)
        cost_r = round(cost_usd_per_lot / max(1.0, typical_sl_dist * 100.0), 4)
        if eq < 100.0:
            suit = "INFEASIBLE_STD_XAU" if not acp.allowed else "MARGINAL_MICRO"
            note = "Standard 0.01 lot XAU SL exceeds safe risk %. Use FX pairs or Cent account."
        elif eq < 300.0:
            suit = "CONSTRAINED_MICRO"
            note = "0.01 lot floor forces 2%-5% risk; single concurrent position only."
        elif eq < 1000.0:
            suit = "VIABLE_SMALL"
            note = "1% sizing feasible on tight 15m setups; limited multi-leg scaling."
        elif eq < 25000.0:
            suit = "OPTIMAL_STANDARD"
            note = "Full risk-normalized sizing, multi-leg TP1/TP2/TP3 & portfolio diversification."
        else:
            suit = "HIGH_CAPACITY"
            note = "Check broker liquidity depth, variable slippage & max-lot tier caps."
        rows.append(
            TierScalabilityRow(
                equity_usd=eq,
                adaptive_tier=acp.tier,
                typical_sl_dist_usd=typical_sl_dist,
                lot_size=acp.lot_size,
                min_lot_risk_usd=min_lot_risk_usd,
                min_lot_risk_pct=min_risk_pct,
                allowed_with_micro_cap=acp.allowed,
                margin_est_usd_1_100=margin_est,
                margin_util_pct=margin_util,
                cost_r_at_35c=cost_r,
                suitability=suit,
                capacity_note=note,
            )
        )
    return rows


def analyze_50_to_300_monthly_scenario(
    *,
    start_usd: float = 50.0,
    target_usd: float = 300.0,
    days: int = 22,
    assumed_expectancy_r: float = 0.25,
    trades_per_month: int = 20,
) -> dict[str, Any]:
    """Honest mathematical breakdown of the illustrative $50 -> $300/month (+500%) scenario."""
    mult_needed = target_usd / max(1e-6, start_usd)
    ret_pct = (mult_needed - 1.0) * 100.0
    daily_comp_pct = (mult_needed ** (1.0 / max(1, days)) - 1.0) * 100.0
    required_total_r_at_1pct = ret_pct  # ~500R at 1% flat risk
    required_risk_pct_for_expected_r = (
        round((math.log(mult_needed) / max(0.01, assumed_expectancy_r * trades_per_month)) * 100.0, 2)
    )
    return {
        "start_usd": start_usd,
        "target_usd": target_usd,
        "monthly_return_required_pct": round(ret_pct, 1),
        "daily_compounded_return_required_pct": round(daily_comp_pct, 2),
        "assumed_trades_per_month": trades_per_month,
        "assumed_expectancy_r": assumed_expectancy_r,
        "required_net_r_at_1pct_risk": round(required_total_r_at_1pct, 1),
        "implied_risk_per_trade_pct_approx": required_risk_pct_for_expected_r,
        "risk_assessment": "EXTREME_RUIN_RISK",
        "conclusion": (
            "500% monthly growth requires ~8.5% compounded daily return or ~35% risk/trade at +0.25R expectancy. "
            "Not sustainable without extreme probability of total account ruin. Risk controls MUST NOT be relaxed "
            "to chase this target."
        ),
    }
