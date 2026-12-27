"""Pure-Python RiskEngine: percentage-only sizing, cost-to-R gate, and stale-quote protection."""
from __future__ import annotations

import math
import time
from dataclasses import dataclass

from core.risk_calculator import get_symbol_meta, validate_sl_tp


@dataclass(slots=True, frozen=True)
class RiskCheckResult:
    approved: bool
    reason: str
    effective_risk_pct: float
    risk_usd: float
    cost_usd_per_lot: float
    cost_r: float
    quote_age_sec: float | None


class RiskEngine:
    """Enforces hard percentage risk caps, total friction <= 0.10R, and quote freshness <= 5s."""

    def __init__(
        self,
        *,
        max_auto_risk_pct: float = 0.5,
        micro_live_risk_pct: float = 0.25,
        max_cost_r: float = 0.10,
        max_quote_age_sec: float = 5.0,
    ) -> None:
        self.max_auto_risk_pct = float(max_auto_risk_pct)
        self.micro_live_risk_pct = float(micro_live_risk_pct)
        self.max_cost_r = float(max_cost_r)
        self.max_quote_age_sec = float(max_quote_age_sec)

    def evaluate(
        self,
        *,
        symbol: str,
        direction: int,
        entry_price: float,
        sl_price: float,
        equity: float,
        requested_risk_pct: float,
        spread_usd: float = 0.0,
        commission_per_lot_usd: float = 7.0,
        slippage_usd: float | None = None,
        quote_ts_ms: float | None = None,
        now_sec: float | None = None,
        is_micro_live: bool = False,
        enforce_quote_age: bool = True,
        fx_quote_to_acct: float = 1.0,
    ) -> RiskCheckResult:
        ok_sl, err_sl = validate_sl_tp(direction, entry_price, sl_price)
        if not ok_sl:
            return RiskCheckResult(False, err_sl or "INVALID_SL_TP", 0.0, 0.0, 0.0, 0.0, None)

        if not math.isfinite(equity) or equity <= 0:
            return RiskCheckResult(False, "INVALID_EQUITY", 0.0, 0.0, 0.0, 0.0, None)
        if not math.isfinite(requested_risk_pct) or requested_risk_pct <= 0:
            return RiskCheckResult(False, "INVALID_RISK_PCT", 0.0, 0.0, 0.0, 0.0, None)

        now_s = float(now_sec) if now_sec is not None else time.time()
        q_age: float | None = None
        if quote_ts_ms is not None and quote_ts_ms > 0:
            q_age = max(0.0, now_s - (float(quote_ts_ms) / 1000.0))
            if enforce_quote_age and q_age > self.max_quote_age_sec:
                return RiskCheckResult(False, "STALE_QUOTE", 0.0, 0.0, 0.0, 0.0, round(q_age, 3))

        cap = self.micro_live_risk_pct if is_micro_live else self.max_auto_risk_pct
        eff_risk_pct = min(float(requested_risk_pct), cap)
        risk_usd = equity * (eff_risk_pct / 100.0)

        meta = get_symbol_meta(symbol)
        eff_slip_pts = (
            float(slippage_usd)
            if slippage_usd is not None
            else (0.10 if meta.symbol.startswith(("XAU", "GOLD")) else 0.5 * meta.pip_size)
        )
        sl_dist = abs(float(entry_price) - float(sl_price))
        risk_per_lot = sl_dist * meta.contract_size * max(1e-9, float(fx_quote_to_acct))
        spread_cost_per_lot = max(0.0, float(spread_usd)) * meta.contract_size * max(1e-9, float(fx_quote_to_acct))
        slip_cost_per_lot = max(0.0, eff_slip_pts) * meta.contract_size * max(1e-9, float(fx_quote_to_acct))
        comm_per_lot = max(0.0, float(commission_per_lot_usd))
        total_cost_per_lot = spread_cost_per_lot + slip_cost_per_lot + comm_per_lot
        cost_r = (total_cost_per_lot / risk_per_lot) if risk_per_lot > 0 else 999.0

        if cost_r > self.max_cost_r + 1e-9:
            return RiskCheckResult(
                False,
                "COST_TOO_HIGH",
                round(eff_risk_pct, 4),
                round(risk_usd, 2),
                round(total_cost_per_lot, 2),
                round(cost_r, 4),
                round(q_age, 3) if q_age is not None else None,
            )

        return RiskCheckResult(
            True,
            "OK",
            round(eff_risk_pct, 4),
            round(risk_usd, 2),
            round(total_cost_per_lot, 2),
            round(cost_r, 4),
            round(q_age, 3) if q_age is not None else None,
        )


def evaluate_order_risk(**kwargs) -> RiskCheckResult:
    """Convenience helper using default hard limits."""
    return RiskEngine().evaluate(**kwargs)
