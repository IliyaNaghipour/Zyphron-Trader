"""Block Bootstrap Monte Carlo (2000 iters, 5-10 day blocks) & Page-Hinkley threshold calibration."""
from __future__ import annotations

import random
from dataclasses import dataclass

from core.derisking_drift import PageHinkleyDown


@dataclass(slots=True)
class MonteCarloResult:
    mc_95_max_dd_pct: float
    median_return_pct: float
    p05_return_pct: float
    iterations: int


def block_bootstrap_mc(
    daily_returns: list[float],
    n_iter: int = 2000,
    block_min: int = 5,
    block_max: int = 10,
    seed: int = 42,
) -> MonteCarloResult:
    """Resamples 5-10 day blocks to preserve volatility clustering and loss streaks."""
    if not daily_returns:
        return MonteCarloResult(0.0, 0.0, 0.0, n_iter)

    rng = random.Random(seed)
    n = len(daily_returns)
    max_dds: list[float] = []
    tot_rets: list[float] = []

    for _ in range(n_iter):
        sample: list[float] = []
        while len(sample) < n:
            b_len = rng.randint(block_min, block_max)
            start = rng.randint(0, max(0, n - b_len))
            sample.extend(daily_returns[start:start + b_len])
        sample = sample[:n]

        eq = 1.0
        peak = 1.0
        max_dd = 0.0
        for r in sample:
            eq *= max(0.01, 1.0 + r)
            if eq > peak:
                peak = eq
            dd = (peak - eq) / peak * 100.0 if peak > 0 else 0.0
            if dd > max_dd:
                max_dd = dd
        max_dds.append(max_dd)
        tot_rets.append((eq - 1.0) * 100.0)

    max_dds.sort()
    tot_rets.sort()
    idx_95 = min(len(max_dds) - 1, int(0.95 * len(max_dds)))
    idx_50 = len(tot_rets) // 2
    idx_05 = int(0.05 * len(tot_rets))
    return MonteCarloResult(
        mc_95_max_dd_pct=round(max_dds[idx_95], 2),
        median_return_pct=round(tot_rets[idx_50], 2),
        p05_return_pct=round(tot_rets[idx_05], 2),
        iterations=n_iter,
    )


def calibrate_page_hinkley_threshold(
    r_multiples: list[float],
    n_iter: int = 500,
    target_fpr: float = 0.05,
    delta: float = 0.05,
    min_instances: int = 30,
    seed: int = 42,
) -> float:
    """Finds threshold lambda on bootstrapped healthy trades so false-positive rate < target_fpr."""
    if len(r_multiples) < min_instances:
        return 8.0

    rng = random.Random(seed)
    n = len(r_multiples)
    peak_stats: list[float] = []
    for _ in range(n_iter):
        det = PageHinkleyDown(min_instances=min_instances, delta=delta, threshold=1e9)
        max_u = 0.0
        for _j in range(n):
            r = r_multiples[rng.randint(0, n - 1)]
            det.update(r)
            if det.n >= min_instances and det.sum_down > max_u:
                max_u = det.sum_down
        peak_stats.append(max_u)

    peak_stats.sort()
    idx = min(len(peak_stats) - 1, int((1.0 - target_fpr) * len(peak_stats)))
    return round(max(4.0, peak_stats[idx]), 2)
