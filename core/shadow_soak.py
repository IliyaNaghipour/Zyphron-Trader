"""Pure-Python 8-12 week Shadow/Demo Soak evaluator feeding core/readiness_gate.py."""
from __future__ import annotations

from typing import Any, Sequence


def evaluate_shadow_soak(
    *,
    started_at_utc: int,
    now_utc: int,
    trade_rs: Sequence[float],
    risk_pct_per_trade: float = 0.5,
    reconcile_errors: int = 0,
    min_weeks: float = 8.0,
    min_trades: int = 60,
    min_pf: float = 1.20,
    max_dd_pct: float = 6.0,
) -> dict[str, Any]:
    """Evaluate mandatory 8-12 week shadow/demo soak criteria before micro-live."""
    elapsed_sec = max(0, int(now_utc) - int(started_at_utc))
    weeks_completed = elapsed_sec / (7.0 * 86_400.0)
    rs = [float(r) for r in trade_rs]
    closed_trades = len(rs)

    gross_win = sum(r for r in rs if r > 0.0)
    gross_loss = abs(sum(r for r in rs if r < 0.0))
    pf = round(gross_win / gross_loss, 3) if gross_loss > 0.0 else (round(gross_win, 3) if gross_win > 0.0 else 0.0)
    expectancy_r = round(sum(rs) / closed_trades, 4) if closed_trades > 0 else 0.0
    wins = sum(1 for r in rs if r > 0.0)
    win_rate_pct = round((wins / closed_trades) * 100.0, 2) if closed_trades > 0 else 0.0

    # Peak-to-trough drawdown in R converted to % using risk_pct_per_trade
    peak_r = 0.0
    cum_r = 0.0
    max_dd_r = 0.0
    for r in rs:
        cum_r += r
        if cum_r > peak_r:
            peak_r = cum_r
        dd = peak_r - cum_r
        if dd > max_dd_r:
            max_dd_r = dd
    computed_dd_pct = round(max_dd_r * max(0.0, float(risk_pct_per_trade)), 3)

    failed: list[str] = []
    if weeks_completed < float(min_weeks):
        failed.append("SOAK_WEEKS_LT_8")
    if closed_trades < int(min_trades):
        failed.append("SOAK_TRADES_LT_60")
    if pf < float(min_pf):
        failed.append("SOAK_PF_LT_1_20")
    if expectancy_r <= 0.0:
        failed.append("SOAK_EXPECTANCY_NON_POSITIVE")
    if computed_dd_pct > float(max_dd_pct):
        failed.append("SOAK_MAX_DD_GT_6PCT")
    if int(reconcile_errors) != 0:
        failed.append("SOAK_RECONCILE_ERRORS")

    return {
        "passed": len(failed) == 0,
        "weeks": round(weeks_completed, 2),
        "weeks_completed": round(weeks_completed, 2),
        "closed_trades": closed_trades,
        "win_rate_pct": win_rate_pct,
        "profit_factor": pf,
        "expectancy_r": expectancy_r,
        "max_dd_r": round(max_dd_r, 3),
        "max_dd_pct": computed_dd_pct,
        "reconcile_errors": int(reconcile_errors),
        "failed_criteria": failed,
        "criteria": {
            "min_weeks": float(min_weeks),
            "min_trades": int(min_trades),
            "min_pf": float(min_pf),
            "max_dd_pct": float(max_dd_pct),
            "reconcile_errors": 0,
        },
    }
