"""Pure bidirectional order execution helpers (zero external deps, Single Brain invariant)."""
from __future__ import annotations

from typing import Optional


def resolve_entry_reference_price(
    direction: int,
    bid: float | None,
    ask: float | None,
    fallback_mid: float | None = None,
) -> float | None:
    """Return executable entry reference price: ASK for BUY (1), BID for SELL (-1)."""
    if direction == 1:
        if ask is not None and ask > 0:
            return float(ask)
    elif direction == -1:
        if bid is not None and bid > 0:
            return float(bid)
    if fallback_mid is not None and fallback_mid > 0:
        return float(fallback_mid)
    if bid is not None and ask is not None and bid > 0 and ask > 0:
        return (float(bid) + float(ask)) * 0.5
    if bid is not None and bid > 0:
        return float(bid)
    if ask is not None and ask > 0:
        return float(ask)
    return None


def resolve_exit_reference_price(
    direction: int,
    bid: float | None,
    ask: float | None,
    fallback_mid: float | None = None,
) -> float | None:
    """Return executable exit/valuation reference price: BID for BUY (1), ASK for SELL (-1)."""
    if direction == 1:
        if bid is not None and bid > 0:
            return float(bid)
    elif direction == -1:
        if ask is not None and ask > 0:
            return float(ask)
    if fallback_mid is not None and fallback_mid > 0:
        return float(fallback_mid)
    if bid is not None and ask is not None and bid > 0 and ask > 0:
        return (float(bid) + float(ask)) * 0.5
    if bid is not None and bid > 0:
        return float(bid)
    if ask is not None and ask > 0:
        return float(ask)
    return None


def validate_and_normalize_sltp(
    direction: int,
    ref_price: float,
    sl: float | None,
    tp: float | None,
    min_sl_dist: float = 0.0,
    digits: int = 2,
) -> tuple[bool, str, float | None, float | None]:
    """Validate BUY/SELL SL and TP strictly relative to ref_price and normalize to digits.

    Never abs()-flips a wrong-side stop loss.
    """
    if direction not in (1, -1):
        return (False, "INVALID_DIRECTION", None, None)
    if ref_price <= 0:
        return (False, "INVALID_REFERENCE_PRICE", None, None)

    eff_min = max(0.0, float(min_sl_dist))
    norm_sl: float | None = None
    norm_tp: float | None = None

    if sl is not None and float(sl) > 0:
        sl_f = float(sl)
        if direction == 1:
            if sl_f >= ref_price:
                return (False, "BUY_SL_MUST_BE_BELOW_ENTRY", None, None)
            if ref_price - sl_f < eff_min:
                sl_f = ref_price - eff_min
        else:
            if sl_f <= ref_price:
                return (False, "SELL_SL_MUST_BE_ABOVE_ENTRY", None, None)
            if sl_f - ref_price < eff_min:
                sl_f = ref_price + eff_min
        norm_sl = round(sl_f, digits)

    if tp is not None and float(tp) > 0:
        tp_f = float(tp)
        if direction == 1:
            if tp_f <= ref_price:
                return (False, "BUY_TP_MUST_BE_ABOVE_ENTRY", None, None)
        else:
            if tp_f >= ref_price:
                return (False, "SELL_TP_MUST_BE_BELOW_ENTRY", None, None)
        norm_tp = round(tp_f, digits)

    return (True, "OK", norm_sl, norm_tp)


def check_proposal_price_drift(
    direction: int,
    proposal_entry: float,
    live_entry: float,
    sl_price: float,
    max_drift_r: float = 0.45,
) -> tuple[bool, float, str]:
    """Check whether a proposal's live entry price drifted too far or invalidated SL.

    Returns (allowed, drift_r, reason).
    """
    if direction not in (1, -1):
        return (False, 0.0, "INVALID_DIRECTION")
    if proposal_entry <= 0 or live_entry <= 0 or sl_price <= 0:
        return (True, 0.0, "NO_LIVE_REF")

    if direction == 1 and live_entry <= sl_price:
        return (False, 1.0, "PROPOSAL_SL_ALREADY_BREACHED")
    if direction == -1 and live_entry >= sl_price:
        return (False, 1.0, "PROPOSAL_SL_ALREADY_BREACHED")

    risk_dist = abs(proposal_entry - sl_price)
    if risk_dist <= 1e-9:
        return (True, 0.0, "ZERO_RISK_DIST")

    drift_r = abs(live_entry - proposal_entry) / risk_dist
    if drift_r > float(max_drift_r):
        return (False, round(drift_r, 3), f"PRICE_DRIFT_TOO_HIGH:{drift_r:.2f}R")

    return (True, round(drift_r, 3), "OK")


def make_correlation_id(symbol: str, timeframe: str, bar_ts_ms: int, strategy_id: str = "PIP_UNIFIED") -> str:
    """Create a deterministic, traceable UTC correlation ID linking signal -> order -> deal -> analytics."""
    sym_u = (symbol or "XAUUSD").strip().upper()
    tf_c = (timeframe or "15m").strip()
    st_c = (strategy_id or "GEN").strip().upper().replace("PIP_", "")
    ts_s = int(bar_ts_ms // 1000) if int(bar_ts_ms) > 10_000_000_000 else int(bar_ts_ms)
    return f"CID-{st_c}-{sym_u}-{tf_c}-{ts_s}"
