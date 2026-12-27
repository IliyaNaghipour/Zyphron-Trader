"""Portfolio Risk Engine 2.0: Heat caps, USD directional exposure, correlation, conflict resolution."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Sequence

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
    is_risk_free: bool = False
    order_id: int | None = None


@dataclass(slots=True)
class RiskApproval:
    approved: bool
    adjusted_risk_pct: float
    reason: str = ""
    move_existing_to_be: bool = False
    cancel_pending_ids: tuple[int, ...] = ()


def compute_real_be_buffer(
    symbol: str,
    live_spread: float = 0.0,
    commission_usd_per_lot_rt: float = 7.0,
    lot_size: float = 0.01,
    slippage_buffer: float | None = None,
) -> float:
    """Compute realistic break-even price buffer covering spread + round-trip commission + slippage."""
    s = symbol.upper()
    if s.startswith("XAU"):
        default_spread = 0.25
        default_slip = 0.10
        usd_per_price_per_lot = 100.0
        min_floor = 0.30
    elif s.startswith("XAG"):
        default_spread = 0.025
        default_slip = 0.010
        usd_per_price_per_lot = 5000.0
        min_floor = 0.025
    elif "JPY" in s:
        default_spread = 0.02
        default_slip = 0.008
        usd_per_price_per_lot = 667.0
        min_floor = 0.02
    else:
        default_spread = 0.00018
        default_slip = 0.00006
        usd_per_price_per_lot = 100_000.0
        min_floor = 0.00020

    eff_spread = max(0.0, float(live_spread)) if live_spread > 0 else default_spread
    # Commission per unit of price movement (independent of lot size when expressed in price)
    comm_price = max(0.0, float(commission_usd_per_lot_rt)) / max(1e-6, usd_per_price_per_lot)
    slip_price = default_slip if slippage_buffer is None else max(0.0, float(slippage_buffer))
    _ = lot_size  # kept for call-site clarity/compatibility
    return round(max(min_floor, eff_spread + comm_price + slip_price), 5)


def is_position_risk_free(direction: int, entry_price: float, stop_loss: float, be_buffer: float = 0.0) -> bool:
    """True only when SL is already moved to at least entry + be_buffer in the trade direction."""
    if entry_price <= 0 or stop_loss <= 0 or direction not in (1, -1):
        return False
    buf = max(0.0, float(be_buffer))
    if direction == 1:
        return stop_loss >= entry_price + buf - 1e-6
    return stop_loss <= entry_price - buf + 1e-6


def find_opposite_pending_ids(
    symbol: str,
    direction: int,
    pending_orders: Sequence[OpenExposure],
) -> list[int]:
    """Return broker order_ids for pending orders on the same symbol in the opposite direction."""
    sym_u = symbol.upper()
    ids: list[int] = []
    for po in pending_orders:
        if po.symbol.upper() == sym_u and po.direction != direction and po.order_id is not None:
            ids.append(int(po.order_id))
    return ids


def atr_volatility_scale(atr_14: float, atr_avg_60: float) -> float:
    if atr_14 <= 0 or atr_avg_60 <= 0:
        return 1.0
    ratio = atr_avg_60 / atr_14
    return max(0.60, min(1.25, ratio))


def usd_directional_sign(symbol: str, direction: int) -> int:
    """Returns +1 if trade is net LONG USD, -1 if net SHORT USD, 0 if USD/USDT/USDC not involved."""
    s = symbol.upper()
    if s.endswith("USDT") or s.endswith("USDC"):
        return -direction
    if len(s) < 6:
        return 0
    base, quote = s[:3], s[3:6]
    if quote == "USD":
        return -direction  # +XAUUSD or +EURUSD => short USD (-1)
    if base == "USD":
        return direction   # +USDJPY => long USD (+1)
    return 0


def compute_usd_exposure_pct(open_positions: Sequence[OpenExposure]) -> float:
    """Signed net USD directional exposure across open metals, FX, and USD-quoted crypto."""
    return round(sum(usd_directional_sign(p.symbol, p.direction) * p.risk_pct for p in open_positions), 4)


def compute_portfolio_risk_summary(
    open_positions: Sequence[OpenExposure],
    max_portfolio_heat_pct: float = 3.0,
    max_usd_exposure_pct: float = 2.0,
) -> dict[str, float | int | bool]:
    total_heat = round(sum(max(0.0, float(p.risk_pct)) for p in open_positions), 4)
    net_usd = compute_usd_exposure_pct(open_positions)
    by_sym: dict[str, float] = {}
    for p in open_positions:
        k = p.symbol.upper()
        by_sym[k] = round(by_sym.get(k, 0.0) + max(0.0, float(p.risk_pct)), 4)
    return {
        "open_count": len(open_positions),
        "unique_symbols": len(by_sym),
        "total_heat_pct": total_heat,
        "max_portfolio_heat_pct": float(max_portfolio_heat_pct),
        "net_usd_exposure_pct": net_usd,
        "max_usd_exposure_pct": float(max_usd_exposure_pct),
        "usd_cap_breached": abs(net_usd) > float(max_usd_exposure_pct) + 1e-9,
        "heat_cap_breached": total_heat > float(max_portfolio_heat_pct) + 1e-9,
    }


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
        pending_orders: Sequence[OpenExposure] = (),
        require_risk_free_for_pyramid: bool = False,
        allow_cancel_opposite_pending: bool = False,
    ) -> RiskApproval:
        sig_sym = signal.symbol.upper()
        # 1. Hard Anti-Hedge lock against ANY open position on same symbol (even Risk-Free!)
        move_be = False
        has_same_dir_not_rf = False
        for op in open_positions:
            if op.symbol.upper() != sig_sym:
                continue
            if op.direction != signal.direction:
                return RiskApproval(
                    approved=False,
                    adjusted_risk_pct=0.0,
                    reason="NO_HEDGE_OPPOSITE_OPEN",
                    move_existing_to_be=(op.open_r >= 0.8),
                )
            if not op.is_risk_free:
                has_same_dir_not_rf = True

        # 2. Opposite pending order check (block or signal auto-cancel)
        opp_pending_ids = find_opposite_pending_ids(sig_sym, signal.direction, pending_orders)
        has_opp_pending_untracked = any(
            po.symbol.upper() == sig_sym and po.direction != signal.direction
            for po in pending_orders
        )
        if has_opp_pending_untracked and not allow_cancel_opposite_pending:
            return RiskApproval(
                approved=False,
                adjusted_risk_pct=0.0,
                reason="NO_HEDGE_OPPOSITE_PENDING",
                cancel_pending_ids=tuple(opp_pending_ids),
            )

        # 3. Pyramiding guard: block 2nd same-direction trade until existing trade(s) are Risk-Free
        if require_risk_free_for_pyramid and has_same_dir_not_rf:
            return RiskApproval(
                approved=False,
                adjusted_risk_pct=0.0,
                reason="PYRAMID_WAIT_RISK_FREE",
                cancel_pending_ids=tuple(opp_pending_ids) if allow_cancel_opposite_pending else (),
            )

        risk = proposed_risk_pct
        # 4. Correlation scaling when |rho| > 0.70
        if corr_with_open is not None and abs(corr_with_open) > 0.70 and open_positions:
            risk *= 1.0 - 0.5 * abs(corr_with_open)

        # 5. Hard caps: portfolio heat, symbol heat, net USD directional exposure
        p_cap = min(self.max_portfolio_heat_pct, heat_cap_override) if heat_cap_override is not None else self.max_portfolio_heat_pct
        cur_p_heat = sum(p.risk_pct for p in open_positions)
        if cur_p_heat + risk > p_cap + 1e-9:
            return RiskApproval(False, 0.0, "MAX_PORTFOLIO_HEAT_EXCEEDED")

        cur_s_heat = sum(p.risk_pct for p in open_positions if p.symbol.upper() == sig_sym)
        if cur_s_heat + risk > self.max_symbol_heat_pct + 1e-9:
            return RiskApproval(False, 0.0, "MAX_SYMBOL_HEAT_EXCEEDED")

        cur_usd_net = compute_usd_exposure_pct(open_positions)
        new_usd_net = cur_usd_net + usd_directional_sign(sig_sym, signal.direction) * risk
        if abs(new_usd_net) > self.max_usd_exposure_pct + 1e-9:
            return RiskApproval(False, 0.0, "MAX_USD_EXPOSURE_EXCEEDED")

        return RiskApproval(
            True,
            round(risk, 4),
            "",
            move_be,
            tuple(opp_pending_ids) if allow_cancel_opposite_pending else (),
        )
