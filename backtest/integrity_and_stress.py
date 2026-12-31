"""Zyphron 3.0 Backtest Integrity, Daily Equity Return Analytics & Cost-Stress Suite (1.0x / 1.5x / 2.0x)."""
from __future__ import annotations

import datetime
import math
from dataclasses import asdict, dataclass
from typing import Any, Sequence


@dataclass(slots=True, frozen=True)
class EquityPerformanceReport:
    cost_multiplier: float
    start_equity: float
    end_equity: float
    net_profit_usd: float
    net_return_pct: float
    trade_groups: int
    wins: int
    losses: int
    win_rate_pct: float
    profit_factor: float
    expectancy_r: float
    avg_win_usd: float
    avg_loss_usd: float
    payoff_ratio: float
    max_drawdown_pct: float
    recovery_factor: float
    sharpe_daily: float
    sortino_daily: float
    calmar_ratio: float
    cvar_95_daily_pct: float
    risk_of_ruin_est_pct: float
    turnover_lots: float
    days_observed: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def group_closed_executions(executions: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group partial/multi-leg broker executions into authoritative closed trade groups."""
    groups: dict[str, dict[str, Any]] = {}
    for ex in sorted(executions, key=lambda r: int(r.get("exec_ts_ms") or 0)):
        gid = str(ex.get("position_group_id") or "").strip()
        if not gid:
            cid = str(ex.get("client_order_id") or "").strip()
            parts = cid.rsplit("-", 1)
            gid = parts[0] if (len(parts) == 2 and parts[1] in ("L1", "L2", "S1", "P1", "SINGLE")) else (cid or str(ex.get("broker_deal_id") or ""))
        g = groups.setdefault(
            gid,
            {
                "position_group_id": gid,
                "legs": 0,
                "gross_profit": 0.0,
                "commission": 0.0,
                "net_profit": 0.0,
                "volume_lots": 0.0,
                "close_ts_ms": 0,
            },
        )
        g["legs"] += 1
        g["gross_profit"] = round(g["gross_profit"] + float(ex.get("gross_profit") or 0.0), 4)
        g["commission"] = round(g["commission"] + float(ex.get("commission") or 0.0), 4)
        g["net_profit"] = round(g["net_profit"] + float(ex.get("net_profit") or 0.0), 4)
        g["volume_lots"] = round(g["volume_lots"] + float(ex.get("volume_lots") or 0.0), 4)
        g["close_ts_ms"] = max(g["close_ts_ms"], int(ex.get("exec_ts_ms") or 0))
    return sorted(groups.values(), key=lambda g: g["close_ts_ms"])


def compute_daily_equity_returns(equity_snapshots: Sequence[tuple[int, float]]) -> list[float]:
    """Compute true daily account returns from chronological (ts_ms, equity) snapshots."""
    if len(equity_snapshots) < 2:
        return []
    daily_close: dict[str, float] = {}
    for ts_ms, eq in sorted(equity_snapshots, key=lambda x: int(x[0])):
        day = datetime.datetime.fromtimestamp(int(ts_ms) / 1000.0, tz=datetime.timezone.utc).strftime("%Y-%m-%d")
        daily_close[day] = float(eq)
    ordered = [daily_close[k] for k in sorted(daily_close)]
    rets: list[float] = []
    for i in range(1, len(ordered)):
        prev_eq = ordered[i - 1]
        if prev_eq > 0:
            rets.append((ordered[i] - prev_eq) / prev_eq)
    return rets


def evaluate_trades_with_cost_stress(
    trades: Sequence[dict[str, Any]],
    *,
    start_equity: float = 1000.0,
    risk_pct_per_trade: float = 1.0,
    cost_multiplier: float = 1.0,
    base_cost_r: float = 0.08,
) -> EquityPerformanceReport:
    """Evaluate trade sequence under realistic cost expansion (1.0x, 1.5x, 2.0x)."""
    eq = float(start_equity)
    peak = eq
    max_dd_pct = 0.0
    wins = 0
    losses = 0
    gw_usd = 0.0
    gl_usd = 0.0
    net_rs: list[float] = []
    turnover_lots = 0.0
    eq_snaps: list[tuple[int, float]] = []
    extra_cost_r = max(0.0, float(cost_multiplier) - 1.0) * max(0.0, float(base_cost_r))

    for t in sorted(trades, key=lambda x: int(x.get("ts_ms") or 0)):
        if eq <= 1.0:
            break
        r_adj = float(t["r"]) - extra_cost_r
        net_rs.append(r_adj)
        sl_dist = max(0.5, float(t.get("sl_dist") or 3.0))
        risk_usd = eq * (float(risk_pct_per_trade) / 100.0)
        lots = risk_usd / (sl_dist * 100.0)
        turnover_lots += lots
        pnl = risk_usd * r_adj
        eq += pnl
        if pnl > 0:
            wins += 1
            gw_usd += pnl
        elif pnl < 0:
            losses += 1
            gl_usd += abs(pnl)
        if eq > peak:
            peak = eq
        dd = ((peak - eq) / peak * 100.0) if peak > 0 else 0.0
        if dd > max_dd_pct:
            max_dd_pct = dd
        eq_snaps.append((int(t.get("exit_ts_ms") or t.get("ts_ms") or 0), eq))

    daily_rets = compute_daily_equity_returns(eq_snaps)
    n = len(net_rs)
    wr = (wins / n) if n else 0.0
    avg_win = (gw_usd / wins) if wins else 0.0
    avg_loss = (gl_usd / losses) if losses else 0.0
    payoff = (avg_win / avg_loss) if avg_loss > 1e-9 else (0.0 if avg_win == 0 else 9.99)
    pf = (gw_usd / gl_usd) if gl_usd > 1e-9 else (9.99 if gw_usd > 0 else 0.0)
    exp_r = (sum(net_rs) / n) if n else 0.0
    net_profit = eq - start_equity
    net_ret_pct = ((net_profit / start_equity) * 100.0) if start_equity > 0 else 0.0
    rec_factor = (net_ret_pct / max_dd_pct) if max_dd_pct > 1e-6 else (net_ret_pct if net_ret_pct > 0 else 0.0)

    sharpe = 0.0
    sortino = 0.0
    cvar_95 = 0.0
    if len(daily_rets) >= 2:
        mu = sum(daily_rets) / len(daily_rets)
        var = sum((x - mu) ** 2 for x in daily_rets) / max(1, len(daily_rets) - 1)
        sd = math.sqrt(var)
        sharpe = ((mu / sd) * math.sqrt(252.0)) if sd > 1e-12 else 0.0
        down = [x for x in daily_rets if x < 0]
        if down:
            d_sd = math.sqrt(sum(x * x for x in down) / len(down))
            sortino = ((mu / d_sd) * math.sqrt(252.0)) if d_sd > 1e-12 else 0.0
        s_rets = sorted(daily_rets)
        tail_n = max(1, int(len(s_rets) * 0.05))
        cvar_95 = (sum(s_rets[:tail_n]) / tail_n) * 100.0

    # Annualized Calmar estimate (approx 252 trading days/yr)
    yrs = max(0.25, len(daily_rets) / 252.0) if daily_rets else 1.0
    ann_ret_pct = net_ret_pct / yrs
    calmar = (ann_ret_pct / max_dd_pct) if max_dd_pct > 1e-6 else 0.0

    # Simple risk-of-ruin heuristic (Balsara approximation using edge & payoff)
    edge = wr - (1.0 - wr) / max(0.1, payoff)
    if edge <= 0.0:
        ror_pct = 100.0
    else:
        units = max(1.0, 20.0 / max(0.25, risk_pct_per_trade))
        ror_pct = min(100.0, ((1.0 - edge) / (1.0 + edge)) ** units * 100.0)

    return EquityPerformanceReport(
        cost_multiplier=float(cost_multiplier),
        start_equity=round(start_equity, 2),
        end_equity=round(eq, 2),
        net_profit_usd=round(net_profit, 2),
        net_return_pct=round(net_ret_pct, 2),
        trade_groups=n,
        wins=wins,
        losses=losses,
        win_rate_pct=round(wr * 100.0, 2),
        profit_factor=round(pf, 3),
        expectancy_r=round(exp_r, 4),
        avg_win_usd=round(avg_win, 2),
        avg_loss_usd=round(avg_loss, 2),
        payoff_ratio=round(payoff, 3),
        max_drawdown_pct=round(max_dd_pct, 2),
        recovery_factor=round(rec_factor, 3),
        sharpe_daily=round(sharpe, 3),
        sortino_daily=round(sortino, 3),
        calmar_ratio=round(calmar, 3),
        cvar_95_daily_pct=round(cvar_95, 3),
        risk_of_ruin_est_pct=round(ror_pct, 2),
        turnover_lots=round(turnover_lots, 3),
        days_observed=len(daily_rets),
    )
