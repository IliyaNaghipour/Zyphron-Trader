"""Honest Walk-Forward Backtester for XAUUSD 15m (real spread/commission/slippage, purge/embargo, locked 6m holdout, random baseline & bootstrap 95% CI)."""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Any, Sequence

from core.models import Bar
from core.strategy_engine import MarketSnapshot, StrategyEngine


@dataclass(slots=True, frozen=True)
class CostModel:
    """Realistic XAUUSD friction model (all converted to price points per oz for R calculation)."""

    spread_usd: float = 1.20
    commission_per_001_lot_usd: float = 0.07  # $7 per 1.00 lot round-turn -> $0.07/oz
    slippage_usd: float = 0.10

    def total_friction_pts(self) -> float:
        return max(0.0, float(self.spread_usd)) + max(0.0, float(self.commission_per_001_lot_usd)) + max(0.0, float(self.slippage_usd))


def _bootstrap_ci95(values: Sequence[float], *, iters: int = 500, seed: int = 42) -> tuple[tuple[float, float], tuple[float, float]]:
    if len(values) < 2:
        mean_v = float(values[0]) if values else 0.0
        pf_v = 1.0 if mean_v > 0 else 0.0
        return (round(mean_v, 4), round(mean_v, 4)), (round(pf_v, 3), round(pf_v, 3))
    rng = random.Random(seed)
    n = len(values)
    means: list[float] = []
    pfs: list[float] = []
    for _ in range(max(50, int(iters))):
        sample = [values[rng.randrange(n)] for _ in range(n)]
        means.append(sum(sample) / n)
        gw = sum(x for x in sample if x > 0.0)
        gl = abs(sum(x for x in sample if x < 0.0))
        pfs.append((gw / gl) if gl > 0.0 else (gw if gw > 0.0 else 0.0))
    means.sort()
    pfs.sort()
    lo_i = max(0, int(0.025 * len(means)))
    hi_i = min(len(means) - 1, int(0.975 * len(means)))
    return (round(means[lo_i], 4), round(means[hi_i], 4)), (round(pfs[lo_i], 3), round(pfs[hi_i], 3))


def _simulate_slice(
    bars: Sequence[Bar],
    strategy: StrategyEngine,
    cost_model: CostModel,
    *,
    warmup: int = 215,
    start_idx: int = 0,
    end_idx: int | None = None,
) -> list[float]:
    """Causal bar-by-bar simulation with realistic friction & time_stop_bars enforcement."""
    n = len(bars)
    end = n if end_idx is None else min(n, end_idx)
    friction = cost_model.total_friction_pts()
    trade_rs: list[float] = []

    i = max(warmup, start_idx)
    while i < end - 1:
        # Strictly closed bars up to i inclusive (zero lookahead)
        win_start = max(0, i - 300)
        snap = MarketSnapshot(symbol="XAUUSD", timeframe="15m", bars=bars[win_start : i + 1], spread_usd=cost_model.spread_usd)
        intent = strategy.evaluate(snap)
        if intent is None:
            i += 1
            continue

        sl_dist = abs(intent.entry_price - intent.sl_price)
        if sl_dist <= 0.0 or not math.isfinite(sl_dist):
            i += 1
            continue

        # Simulate execution starting on next bar (no same-bar fill lookahead)
        entry_px = intent.entry_price
        filled = False
        fill_idx = i + 1
        if intent.entry_type == "MARKET":
            filled = True
            entry_px = bars[i + 1].open
            fill_idx = i + 1
        else:
            # Allow up to 4 bars for LIMIT fill
            for j in range(i + 1, min(end, i + 5)):
                b = bars[j]
                if intent.direction == 1 and b.low <= entry_px <= b.high:
                    filled = True
                    fill_idx = j
                    break
                if intent.direction == -1 and b.low <= entry_px <= b.high:
                    filled = True
                    fill_idx = j
                    break
        if not filled:
            i += 1
            continue

        exit_r: float | None = None
        exit_idx = min(end - 1, fill_idx + max(1, intent.time_stop_bars))
        for j in range(fill_idx + 1, exit_idx + 1):
            b = bars[j]
            if intent.direction == 1:
                if b.low <= intent.sl_price:
                    exit_r = -1.0
                    exit_idx = j
                    break
                if b.high >= intent.tp_price:
                    exit_r = (intent.tp_price - entry_px) / sl_dist
                    exit_idx = j
                    break
            else:
                if b.high >= intent.sl_price:
                    exit_r = -1.0
                    exit_idx = j
                    break
                if b.low <= intent.tp_price:
                    exit_r = (entry_px - intent.tp_price) / sl_dist
                    exit_idx = j
                    break

        if exit_r is None:
            # Time-stop exit at bar close
            c_px = bars[exit_idx].close
            exit_r = ((c_px - entry_px) * intent.direction) / sl_dist

        cost_r = friction / sl_dist
        trade_rs.append(round(exit_r - cost_r, 4))
        i = exit_idx + 1

    return trade_rs


def _summarize_rs(rs: Sequence[float]) -> dict[str, Any]:
    n = len(rs)
    if n == 0:
        return {"trades": 0, "win_rate_pct": 0.0, "profit_factor": 0.0, "expectancy_r": 0.0, "net_r": 0.0, "max_dd_r": 0.0}
    wins = sum(1 for x in rs if x > 0.0)
    gw = sum(x for x in rs if x > 0.0)
    gl = abs(sum(x for x in rs if x < 0.0))
    pf = round(gw / gl, 3) if gl > 0.0 else (round(gw, 3) if gw > 0.0 else 0.0)
    peak = 0.0
    cum = 0.0
    max_dd = 0.0
    for x in rs:
        cum += x
        if cum > peak:
            peak = cum
        dd = peak - cum
        if dd > max_dd:
            max_dd = dd
    return {
        "trades": n,
        "win_rate_pct": round((wins / n) * 100.0, 2),
        "profit_factor": pf,
        "expectancy_r": round(cum / n, 4),
        "net_r": round(cum, 3),
        "max_dd_r": round(max_dd, 3),
    }


def _random_baseline(
    bars: Sequence[Bar],
    cost_model: CostModel,
    *,
    n_samples: int,
    start_idx: int,
    end_idx: int,
    seed: int = 123,
) -> dict[str, Any]:
    if n_samples <= 0 or end_idx - start_idx < 30:
        return _summarize_rs([])
    rng = random.Random(seed)
    friction = cost_model.total_friction_pts()
    rs: list[float] = []
    for _ in range(n_samples):
        idx = rng.randint(start_idx, max(start_idx, end_idx - 17))
        d = rng.choice((1, -1))
        entry = bars[idx].close
        sl_dist = max(2.0, abs(bars[idx].high - bars[idx].low) * 2.0)
        sl = entry - d * sl_dist
        tp = entry + d * sl_dist * 2.0
        exit_r: float | None = None
        for j in range(idx + 1, min(end_idx, idx + 17)):
            b = bars[j]
            if d == 1:
                if b.low <= sl:
                    exit_r = -1.0
                    break
                if b.high >= tp:
                    exit_r = 2.0
                    break
            else:
                if b.high >= sl:
                    exit_r = -1.0
                    break
                if b.low <= tp:
                    exit_r = 2.0
                    break
        if exit_r is None:
            exit_r = ((bars[min(end_idx - 1, idx + 16)].close - entry) * d) / sl_dist
        rs.append(exit_r - (friction / sl_dist))
    return _summarize_rs(rs)


def run_honest_walkforward(
    bars: Sequence[Bar],
    strategy: StrategyEngine,
    *,
    cost_model: CostModel | None = None,
    n_folds: int = 5,
    purge_bars: int = 16,
    embargo_bars: int = 8,
    holdout_bars: int = 12_000,
    unlock_holdout: bool = False,
    bootstrap_iters: int = 500,
) -> dict[str, Any]:
    """Run purged/embargoed walk-forward evaluation with locked 6m holdout, 3 cost scenarios & bootstrap 95% CI."""
    cm = cost_model or CostModel()
    n = len(bars)
    eff_holdout = min(int(holdout_bars), max(0, n // 4))
    dev_end = n - eff_holdout
    warmup = min(215, max(20, dev_end // 6))

    usable = max(0, dev_end - warmup)
    fold_len = max(1, usable // max(1, int(n_folds)))
    oos_rs: list[float] = []
    fold_summaries: list[dict[str, Any]] = []

    for f in range(max(1, int(n_folds))):
        f_start = warmup + f * fold_len + (purge_bars if f > 0 else 0)
        f_end = dev_end if f == n_folds - 1 else min(dev_end, warmup + (f + 1) * fold_len - embargo_bars)
        if f_end <= f_start + 5:
            continue
        f_rs = _simulate_slice(bars, strategy, cm, warmup=warmup, start_idx=f_start, end_idx=f_end)
        oos_rs.extend(f_rs)
        fold_summaries.append({"fold": f + 1, "start_idx": f_start, "end_idx": f_end, **_summarize_rs(f_rs)})

    # 3 friction scenarios on identical OOS span
    scenarios = {
        "raw_025": _summarize_rs(
            _simulate_slice(bars, strategy, CostModel(spread_usd=0.25, commission_per_001_lot_usd=cm.commission_per_001_lot_usd, slippage_usd=0.0), warmup=warmup, start_idx=warmup, end_idx=dev_end)
        ),
        "base_120": _summarize_rs(
            _simulate_slice(bars, strategy, cm, warmup=warmup, start_idx=warmup, end_idx=dev_end)
        ),
        "pessimistic_15x": _summarize_rs(
            _simulate_slice(
                bars,
                strategy,
                CostModel(
                    spread_usd=cm.spread_usd * 1.5,
                    commission_per_001_lot_usd=cm.commission_per_001_lot_usd * 1.5,
                    slippage_usd=cm.slippage_usd * 1.5,
                ),
                warmup=warmup,
                start_idx=warmup,
                end_idx=dev_end,
            )
        ),
    }

    holdout_rs = (
        _simulate_slice(bars, strategy, cm, warmup=warmup, start_idx=dev_end, end_idx=n)
        if (unlock_holdout and eff_holdout > 0)
        else []
    )
    exp_ci, pf_ci = _bootstrap_ci95(oos_rs, iters=bootstrap_iters)
    rand_base = _random_baseline(bars, cm, n_samples=max(20, len(oos_rs)), start_idx=warmup, end_idx=dev_end)

    return {
        "strategy_id": strategy.strategy_id,
        "total_bars": n,
        "dev_bars": dev_end,
        "holdout_bars": eff_holdout,
        "holdout_locked": not unlock_holdout,
        "holdout_trades": len(holdout_rs),
        "holdout_summary": _summarize_rs(holdout_rs) if unlock_holdout else None,
        "purge_bars": int(purge_bars),
        "embargo_bars": int(embargo_bars),
        "cost_model": {
            "spread_usd": cm.spread_usd,
            "commission_per_001_lot_usd": cm.commission_per_001_lot_usd,
            "slippage_usd": cm.slippage_usd,
            "total_friction_pts": round(cm.total_friction_pts(), 4),
        },
        "oos_summary": _summarize_rs(oos_rs),
        "folds": fold_summaries,
        "cost_scenarios": scenarios,
        "random_baseline": rand_base,
        "expectancy_r_ci95": list(exp_ci),
        "profit_factor_ci95": list(pf_ci),
    }
