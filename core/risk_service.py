"""Unified Authoritative Risk Execution Service (pure Python, zero forbidden imports).

Single reusable contract across automated strategies, Telegram manual orders, API quick-orders,
and proposal executions. Reuses existing AdaptiveCapital, RiskEngine, RiskCalculator, and
ExecutionService helpers without duplicating risk engines.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any

from core.adaptive_capital import compute_adaptive_capital_profile
from core.execution_service import check_proposal_price_drift, validate_and_normalize_sltp
from core.risk_calculator import _FALLBACK_QUOTE_TO_USD, _split_base_quote, compute_fx_quote_to_acct, get_symbol_meta
from core.risk_engine import RiskEngine


@dataclass(slots=True, frozen=True)
class UnifiedRiskRequest:
    symbol: str
    direction: int  # 1=BUY, -1=SELL
    entry_price: float
    sl_price: float
    tp_price: float | None
    equity: float
    account_currency: str = "USD"
    requested_risk_pct: float | None = None
    max_risk_pct_override: float | None = None
    proposal_entry_price: float | None = None
    max_drift_r: float = 0.60
    bid: float | None = None
    ask: float | None = None
    spread_usd: float | None = None
    quote_ts_ms: float | None = None
    now_sec: float | None = None
    enforce_quote_age: bool = True
    max_quote_age_sec: float = 10.0
    commission_per_lot_usd: float = 7.0
    slippage_usd: float | None = None
    min_lot: float = 0.01
    max_lot: float = 5.0
    lot_step: float = 0.01
    lot_size_cents: int | None = None
    min_volume_cents: int | None = None
    max_volume_cents: int | None = None
    step_volume_cents: int | None = None
    digits: int | None = None
    fx_quote_to_acct: float | None = None
    live_quotes: dict[str, tuple[float, float, int]] | None = None
    is_micro_live: bool = False
    leverage: float | None = None
    free_margin: float | None = None
    max_margin_util_pct: float = 40.0
    stop_out_level_pct: float = 50.0
    contract_size_override: float | None = None


@dataclass(slots=True, frozen=True)
class UnifiedRiskDecision:
    approved: bool
    reason: str
    tier: str
    lots: float
    volume_cents: int
    norm_sl: float | None
    norm_tp: float | None
    fx_quote_to_acct: float
    spread_used: float
    commission_per_lot_usd: float
    effective_cap_pct: float
    final_risk_usd: float
    final_risk_pct: float
    cost_r: float
    quote_age_sec: float | None
    required_margin_usd: float = 0.0
    margin_util_pct: float = 0.0
    leverage_used: float = 100.0
    execution_mode: str = "MARKET"
    recommended_alternatives: tuple[str, ...] = ()


def _resolve_strict_fx_quote_to_acct(
    symbol: str,
    entry_price: float,
    account_currency: str,
    explicit_fx: float | None,
    live_quotes: dict[str, tuple[float, float, int]] | None,
) -> tuple[bool, float, str]:
    acct = (account_currency or "USD").strip().upper()
    sym = (symbol or "").strip().upper()
    base, quote = _split_base_quote(sym)
    if explicit_fx is not None:
        fx_f = float(explicit_fx)
        if not math.isfinite(fx_f) or fx_f <= 0:
            return (False, 0.0, "INVALID_FX_CONVERSION")
        return (True, fx_f, "OK")

    if quote == acct or (quote in ("USDT", "USDC", "BUSD") and acct == "USD"):
        return (True, 1.0, "OK")

    # Compute quote -> USD strictly (reject unknown quote currencies instead of silent 1.0)
    if quote not in ("USD", "USDT", "USDC", "BUSD"):
        has_live = False
        if live_quotes:
            if (f"{quote}USD" in live_quotes) or (f"USD{quote}" in live_quotes) or (f"{base}USD" in live_quotes) or (f"USD{base}" in live_quotes):
                has_live = True
        if base == "USD" and entry_price > 0:
            q_to_usd = 1.0 / entry_price
        elif has_live or (quote in _FALLBACK_QUOTE_TO_USD):
            q_to_usd = compute_fx_quote_to_acct(sym, entry_price, live_quotes=live_quotes)
        else:
            return (False, 0.0, f"MISSING_FX_CONVERSION:{quote}->{acct}")
    else:
        q_to_usd = 1.0

    if acct in ("USD", "USDT", "USDC", "BUSD"):
        return (True, q_to_usd, "OK")

    # USD -> acct conversion
    acct_to_usd = _FALLBACK_QUOTE_TO_USD.get(acct)
    if live_quotes:
        if f"{acct}USD" in live_quotes and live_quotes[f"{acct}USD"][0] > 0:
            acct_to_usd = (float(live_quotes[f"{acct}USD"][0]) + float(live_quotes[f"{acct}USD"][1])) * 0.5
        elif f"USD{acct}" in live_quotes and live_quotes[f"USD{acct}"][0] > 0:
            usd_acct = (float(live_quotes[f"USD{acct}"][0]) + float(live_quotes[f"USD{acct}"][1])) * 0.5
            acct_to_usd = (1.0 / usd_acct) if usd_acct > 0 else acct_to_usd
    if acct_to_usd is None or acct_to_usd <= 0:
        return (False, 0.0, f"MISSING_FX_CONVERSION:{quote}->{acct}")
    return (True, q_to_usd / acct_to_usd, "OK")


def _reject(
    reason: str,
    *,
    tier: str = "MICRO",
    quote_age_sec: float | None = None,
    recommended_alternatives: tuple[str, ...] = (),
) -> UnifiedRiskDecision:
    return UnifiedRiskDecision(
        approved=False,
        reason=reason,
        tier=tier,
        lots=0.0,
        volume_cents=0,
        norm_sl=None,
        norm_tp=None,
        fx_quote_to_acct=0.0,
        spread_used=0.0,
        commission_per_lot_usd=0.0,
        effective_cap_pct=0.0,
        final_risk_usd=0.0,
        final_risk_pct=0.0,
        cost_r=0.0,
        quote_age_sec=quote_age_sec,
        recommended_alternatives=recommended_alternatives,
    )


def evaluate_unified_order_risk(req: UnifiedRiskRequest) -> UnifiedRiskDecision:
    """Single authoritative pre-trade risk validation & conservative floor-based volume sizing."""
    if not math.isfinite(req.equity) or req.equity <= 0:
        return _reject("EQUITY_UNAVAILABLE")
    if not math.isfinite(req.entry_price) or req.entry_price <= 0:
        return _reject("INVALID_ENTRY_PRICE")

    meta = get_symbol_meta(req.symbol)
    digits = int(req.digits if req.digits is not None else meta.digits)

    ok_sltp, sltp_err, norm_sl, norm_tp = validate_and_normalize_sltp(
        req.direction, req.entry_price, req.sl_price, req.tp_price, digits=digits
    )
    if not ok_sltp or norm_sl is None:
        return _reject(sltp_err or "INVALID_SL_TP")

    if req.proposal_entry_price is not None and req.proposal_entry_price > 0:
        drift_ok, _dr, drift_reason = check_proposal_price_drift(
            req.direction, float(req.proposal_entry_price), float(req.entry_price), float(norm_sl), max_drift_r=req.max_drift_r
        )
        if not drift_ok:
            return _reject(drift_reason)

    now_s = float(req.now_sec) if req.now_sec is not None else time.time()
    q_age: float | None = None
    if req.enforce_quote_age:
        if req.quote_ts_ms is None or req.quote_ts_ms <= 0:
            return _reject("MISSING_QUOTE")
        q_age = max(0.0, now_s - (float(req.quote_ts_ms) / 1000.0))
        if q_age > float(req.max_quote_age_sec):
            return _reject("STALE_QUOTE", quote_age_sec=round(q_age, 3))
    elif req.quote_ts_ms is not None and req.quote_ts_ms > 0:
        q_age = max(0.0, now_s - (float(req.quote_ts_ms) / 1000.0))

    fx_ok, fx_q2a, fx_err = _resolve_strict_fx_quote_to_acct(
        req.symbol, req.entry_price, req.account_currency, req.fx_quote_to_acct, req.live_quotes
    )
    if not fx_ok:
        return _reject(fx_err, quote_age_sec=round(q_age, 3) if q_age is not None else None)

    if req.spread_usd is not None and req.spread_usd >= 0:
        spread_used = float(req.spread_usd)
    elif req.bid is not None and req.ask is not None and req.ask >= req.bid and req.bid > 0:
        spread_used = float(req.ask - req.bid)
    else:
        spread_used = 0.0

    eff_slip = (
        float(req.slippage_usd)
        if req.slippage_usd is not None
        else (0.10 if meta.symbol.startswith(("XAU", "GOLD")) else 0.5 * meta.pip_size)
    )
    sl_dist = abs(float(req.entry_price) - float(norm_sl))
    acp = compute_adaptive_capital_profile(
        equity=float(req.equity),
        symbol=req.symbol,
        sl_dist=sl_dist,
        min_lot=float(req.min_lot),
        max_lot=float(req.max_lot),
        lot_step=float(req.lot_step),
        fx_quote_to_acct=fx_q2a,
    )
    # Cap may ONLY be tightened, NEVER raised via max(0.25, ...).
    eff_cap_pct = float(acp.max_single_trade_risk_pct)
    if req.max_risk_pct_override is not None and req.max_risk_pct_override > 0:
        eff_cap_pct = min(eff_cap_pct, float(req.max_risk_pct_override))
    if not acp.allowed:
        gold_alts = ("XAUUSDC", "XAUUSDM", "EURUSD", "GBPUSD") if meta.symbol.startswith(("XAU", "GOLD")) else ()
        return _reject(
            acp.reject_reason or "MIN_VOLUME_EXCEEDS_RISK_BUDGET",
            tier=acp.tier,
            quote_age_sec=q_age,
            recommended_alternatives=gold_alts,
        )

    eff_contract_sz = (
        float(req.contract_size_override)
        if (req.contract_size_override is not None and req.contract_size_override > 0)
        else float(meta.contract_size)
    )
    target_risk_pct = min(
        float(req.requested_risk_pct if (req.requested_risk_pct is not None and req.requested_risk_pct > 0) else acp.est_risk_pct),
        eff_cap_pct,
    )
    risk_budget_acct = float(req.equity) * (target_risk_pct / 100.0)
    loss_per_lot = (sl_dist + spread_used + eff_slip) * eff_contract_sz * fx_q2a + max(0.0, float(req.commission_per_lot_usd))
    if loss_per_lot <= 0:
        return _reject("INVALID_SL_DIST", tier=acp.tier, quote_age_sec=q_age)

    lot_size_cents = int(req.lot_size_cents if req.lot_size_cents is not None else meta.lot_size_cents)
    step_vol_c = int(req.step_volume_cents if req.step_volume_cents is not None else max(1, round(req.lot_step * lot_size_cents)))
    min_vol_c = int(req.min_volume_cents if req.min_volume_cents is not None else max(step_vol_c, round(req.min_lot * lot_size_cents)))
    max_vol_c = int(req.max_volume_cents if req.max_volume_cents is not None else max(min_vol_c, round(req.max_lot * lot_size_cents)))

    # Conservative floor-based normalization: two independent caps (Risk AND Leverage/Margin)
    raw_lots = risk_budget_acct / loss_per_lot
    eff_lev = float(req.leverage) if (req.leverage is not None and math.isfinite(req.leverage) and req.leverage > 0) else 0.0
    eff_free_margin = float(req.free_margin) if (req.free_margin is not None and math.isfinite(req.free_margin) and req.free_margin > 0) else float(req.equity)
    if eff_lev > 0.0:
        max_util = max(5.0, min(85.0, float(req.max_margin_util_pct)))
        margin_per_lot = (eff_contract_sz * float(req.entry_price) * fx_q2a) / eff_lev
        if margin_per_lot > 0.0:
            lot_margin = (eff_free_margin * (max_util / 100.0)) / margin_per_lot
            raw_lots = min(raw_lots, lot_margin)

    raw_vol_c = raw_lots * lot_size_cents
    norm_vol_c = int(math.floor((raw_vol_c + 1e-9) / step_vol_c) * step_vol_c)
    norm_vol_c = min(norm_vol_c, max_vol_c)
    if norm_vol_c < min_vol_c:
        min_lot_calc = min_vol_c / float(lot_size_cents)
        min_risk_acct = min_lot_calc * loss_per_lot
        hard_cap_acct = float(req.equity) * (eff_cap_pct / 100.0)
        gold_alts = ("XAUUSDC", "XAUUSDM", "EURUSD", "GBPUSD") if meta.symbol.startswith(("XAU", "GOLD")) else ()
        if eff_lev > 0.0:
            min_margin = (min_lot_calc * eff_contract_sz * float(req.entry_price) * fx_q2a) / eff_lev
            max_util = max(5.0, min(85.0, float(req.max_margin_util_pct)))
            if min_margin > eff_free_margin * (max_util / 100.0) + 1e-6:
                return _reject(
                    f"MIN_VOLUME_EXCEEDS_MARGIN:{min_margin:.2f}>{eff_free_margin * (max_util / 100.0):.2f}",
                    tier=acp.tier,
                    quote_age_sec=round(q_age, 3) if q_age is not None else None,
                    recommended_alternatives=gold_alts,
                )
        if min_risk_acct > hard_cap_acct + 1e-6:
            return _reject(
                f"MIN_VOLUME_EXCEEDS_RISK_BUDGET:{min_risk_acct:.2f}>{hard_cap_acct:.2f}",
                tier=acp.tier,
                quote_age_sec=round(q_age, 3) if q_age is not None else None,
                recommended_alternatives=gold_alts,
            )
        norm_vol_c = min_vol_c

    final_lots = round(norm_vol_c / float(lot_size_cents), 6)
    final_risk_usd = round(final_lots * loss_per_lot, 2)
    final_risk_pct = round((final_risk_usd / float(req.equity)) * 100.0, 4)

    req_margin_usd = 0.0
    margin_util_pct = 0.0
    if eff_lev > 0.0:
        req_margin_usd = round((final_lots * eff_contract_sz * float(req.entry_price) * fx_q2a) / eff_lev, 2)
        margin_util_pct = round((req_margin_usd / max(1e-9, eff_free_margin)) * 100.0, 2)
        max_util = max(5.0, min(85.0, float(req.max_margin_util_pct)))
        stop_out_floor = max(0.0, float(req.stop_out_level_pct)) + 50.0
        post_sl_ml = ((float(req.equity) - final_risk_usd) / max(1e-9, req_margin_usd)) * 100.0 if req_margin_usd > 0 else 999.0
        if margin_util_pct > max_util + 0.5 or post_sl_ml < stop_out_floor:
            gold_alts = ("XAUUSDC", "XAUUSDM", "EURUSD", "GBPUSD") if meta.symbol.startswith(("XAU", "GOLD")) else ()
            return _reject(
                f"MARGIN_OR_STOPOUT_BREACH:util={margin_util_pct:.1f}%,ml={post_sl_ml:.0f}%",
                tier=acp.tier,
                quote_age_sec=round(q_age, 3) if q_age is not None else None,
                recommended_alternatives=gold_alts,
            )

    hard_cap_acct = float(req.equity) * (eff_cap_pct / 100.0)
    if final_risk_usd > hard_cap_acct + 0.01:
        return _reject(
            f"FINAL_RISK_EXCEEDS_CAP:{final_risk_pct:.2f}%>{eff_cap_pct:.2f}%",
            tier=acp.tier,
            quote_age_sec=round(q_age, 3) if q_age is not None else None,
        )

    rk = RiskEngine(
        max_auto_risk_pct=eff_cap_pct,
        micro_live_risk_pct=eff_cap_pct if req.is_micro_live else min(0.25, eff_cap_pct),
        max_cost_r=acp.max_cost_r,
        max_quote_age_sec=float(req.max_quote_age_sec),
    ).evaluate(
        symbol=req.symbol,
        direction=req.direction,
        entry_price=req.entry_price,
        sl_price=norm_sl,
        equity=float(req.equity),
        requested_risk_pct=max(0.0001, final_risk_pct),
        spread_usd=spread_used,
        commission_per_lot_usd=float(req.commission_per_lot_usd),
        slippage_usd=eff_slip,
        quote_ts_ms=req.quote_ts_ms,
        now_sec=now_s,
        is_micro_live=req.is_micro_live,
        enforce_quote_age=req.enforce_quote_age,
        fx_quote_to_acct=fx_q2a,
    )
    if not rk.approved:
        return _reject(rk.reason, tier=acp.tier, quote_age_sec=rk.quote_age_sec)

    return UnifiedRiskDecision(
        approved=True,
        reason="OK",
        tier=acp.tier,
        lots=final_lots,
        volume_cents=norm_vol_c,
        norm_sl=norm_sl,
        norm_tp=norm_tp,
        fx_quote_to_acct=round(fx_q2a, 6),
        spread_used=round(spread_used, 6),
        commission_per_lot_usd=float(req.commission_per_lot_usd),
        effective_cap_pct=round(eff_cap_pct, 4),
        final_risk_usd=final_risk_usd,
        final_risk_pct=final_risk_pct,
        cost_r=rk.cost_r,
        quote_age_sec=rk.quote_age_sec,
        required_margin_usd=req_margin_usd,
        margin_util_pct=margin_util_pct,
        leverage_used=eff_lev if eff_lev > 0 else 100.0,
        execution_mode="MARKET",
    )
