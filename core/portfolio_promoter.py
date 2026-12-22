"""Portfolio Promotion Guard: gates strategy promotion from SHADOW to LIVE."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from core.portfolio_risk import pearson_corr


@dataclass(slots=True, frozen=True)
class WalkForwardReport:
    wfe: float
    oos_net_profit: float
    mc_95_max_dd_pct: float
    oos_trades: int


@dataclass(slots=True)
class PromotionDecision:
    approved: bool
    reasons: list[str] = field(default_factory=list)
    max_abs_corr: float = 0.0


def evaluate_promotion(
    strategy_id: str,
    wf_report: WalkForwardReport,
    live_returns_matrix: dict[str, list[float]],
    candidate_returns: Optional[list[float]] = None,
    active_live_count: int = 0,
    max_live_allowed: int = 8,
    min_wfe: float = 0.50,
    max_mc95_dd_pct: float = 15.0,
    min_oos_trades: int = 40,
    max_abs_corr: float = 0.35,
) -> PromotionDecision:
    reasons: list[str] = []

    if wf_report.wfe < min_wfe:
        reasons.append(f"WFE {wf_report.wfe:.2f} < {min_wfe:.2f}")
    if wf_report.oos_net_profit <= 0.0:
        reasons.append(f"OOS net profit {wf_report.oos_net_profit:.2f} <= 0")
    if wf_report.mc_95_max_dd_pct >= max_mc95_dd_pct:
        reasons.append(f"MC95 MaxDD {wf_report.mc_95_max_dd_pct:.2f}% >= {max_mc95_dd_pct:.2f}%")
    if wf_report.oos_trades < min_oos_trades:
        reasons.append(f"OOS trades {wf_report.oos_trades} < {min_oos_trades}")

    max_corr_seen = 0.0
    cand_rets = candidate_returns if candidate_returns is not None else live_returns_matrix.get(strategy_id, [])
    if cand_rets:
        for other_id, other_rets in live_returns_matrix.items():
            if other_id == strategy_id or not other_rets:
                continue
            corr = abs(pearson_corr(cand_rets, other_rets))
            if corr > max_corr_seen:
                max_corr_seen = corr
        if max_corr_seen >= max_abs_corr:
            reasons.append(f"Max correlation {max_corr_seen:.2f} >= {max_abs_corr:.2f}")

    if active_live_count >= max_live_allowed:
        reasons.append(f"Active LIVE strategies {active_live_count} >= {max_live_allowed}")

    return PromotionDecision(
        approved=len(reasons) == 0,
        reasons=reasons,
        max_abs_corr=round(max_corr_seen, 4),
    )
