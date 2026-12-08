"""Portfolio Risk Engine 2.0: Heat caps, USD directional exposure, correlation, conflict resolution."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from core.models import Signal

STRATEGY_BUDGETS: dict[str, float] = {
    "S1_SMC": 0.35,
    "S2_SESSION": 0.25,
    "S4_TREND": 0.25,
    "S3_MR": 0.15,
}


@dataclass(slots=True)
class OpenExposure:
    symbol: str
    strategy_id: str
    direction: int
    risk_pct: float
    open_r: float = 0.0


@dataclass(slots=True)
class RiskApproval:
    approved: bool
    adjusted_risk_pct: float
    reason: str = ""
    move_existing_to_be: bool = False


def atr_volatility_scale(atr_14: float, atr_avg_60: float) -> float:
    if atr_14 <= 0 or atr_avg_60 <= 0:
        return 1.0
    ratio = atr_avg_60 / atr_14
    return max(0.60, min(1.25, ratio))


def usd_directional_sign(symbol: str, direction: int) -> int:
    """Returns +1 if trade is net LONG USD, -1 if net SHORT USD, 0 if USD not involved."""
    s = symbol.upper()
    if len(s) < 6:
        return 0
    base, quote = s[:3], s[3:6]
    if quote == "USD":
        return -direction  # +XAUUSD or +EURUSD => short USD (-1)
    if base == "USD":
        return direction   # +USDJPY => long USD (+1)
    return 0


def pearson_corr(xs: list[float], ys: list[float]) -> float:
    n = min(len(xs), len(ys))
    if n < 10:
        return 0.0
    x = xs[-n:]
    y = ys[-n:]
    mx = sum(x) / n
    my = sum(y) / n
    num = sum((a - mx) * (b - my) for a, b in zip(x, y, strict=True))
    dx = math.sqrt(sum((a - mx) ** 2 for a in x))
    dy = math.sqrt(sum((b - my) ** 2 for b in y))
    if dx <= 1e-12 or dy <= 1e-12:
        return 0.0
    return max(-1.0, min(1.0, num / (dx * dy)))


def resolve_simultaneous_conflicts(signals: list[Signal]) -> list[Signal]:
    """If two simultaneous signals on the same symbol oppose each other, cancel both."""
    by_sym: dict[str, list[Signal]] = {}
    for sig in signals:
        by_sym.setdefault(sig.symbol, []).append(sig)
    out: list[Signal] = []
    for sigs in by_sym.values():
        dirs = {s.direction for s in sigs}
        if 1 in dirs and -1 in dirs:
            continue  # cancel both
        out.extend(sigs)
    return out


class PortfolioRiskManager:
    def __init__(
        self,
        max_portfolio_heat_pct: float = 3.0,
        max_symbol_heat_pct: float = 1.5,
        max_usd_exposure_pct: float = 2.0,
    ) -> None:
        self.max_portfolio_heat_pct = max_portfolio_heat_pct
        self.max_symbol_heat_pct = max_symbol_heat_pct
        self.max_usd_exposure_pct = max_usd_exposure_pct

    def evaluate(
        self,
        signal: Signal,
        proposed_risk_pct: float,
        open_positions: list[OpenExposure],
        corr_with_open: Optional[float] = None,
        heat_cap_override: Optional[float] = None,
    ) -> RiskApproval:
        # 1. Conflict check against open position on same symbol
        move_be = False
        for op in open_positions:
            if op.symbol == signal.symbol and op.direction != signal.direction:
                return RiskApproval(
                    approved=False,
                    adjusted_risk_pct=0.0,
                    reason="NO_HEDGE_OPPOSITE_OPEN",
                    move_existing_to_be=(op.open_r >= 0.8),
                )

        risk = proposed_risk_pct
        # 2. Correlation scaling when |rho| > 0.70
        if corr_with_open is not None and abs(corr_with_open) > 0.70 and open_positions:
            risk *= 1.0 - 0.5 * abs(corr_with_open)

        # 3. Hard caps: portfolio heat, symbol heat, net USD directional exposure
        p_cap = min(self.max_portfolio_heat_pct, heat_cap_override) if heat_cap_override is not None else self.max_portfolio_heat_pct
        cur_p_heat = sum(p.risk_pct for p in open_positions)
        if cur_p_heat + risk > p_cap + 1e-9:
            return RiskApproval(False, 0.0, "MAX_PORTFOLIO_HEAT_EXCEEDED")

        cur_s_heat = sum(p.risk_pct for p in open_positions if p.symbol == signal.symbol)
        if cur_s_heat + risk > self.max_symbol_heat_pct + 1e-9:
            return RiskApproval(False, 0.0, "MAX_SYMBOL_HEAT_EXCEEDED")

        cur_usd_net = sum(usd_directional_sign(p.symbol, p.direction) * p.risk_pct for p in open_positions)
        new_usd_net = cur_usd_net + usd_directional_sign(signal.symbol, signal.direction) * risk
        if abs(new_usd_net) > self.max_usd_exposure_pct + 1e-9:
            return RiskApproval(False, 0.0, "MAX_USD_EXPOSURE_EXCEEDED")

        return RiskApproval(True, round(risk, 4), "", move_be)
