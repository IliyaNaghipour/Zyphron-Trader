"""Live macro proxies: synthetic DXY, DGS2 delta & Oil-Gold intermarket metrics (pure Python, PIT-safe)."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Optional, Sequence

from fundamental.models import MacroObservation


def compute_synthetic_dxy(
    eurusd: float,
    usdjpy: float,
    gbpusd: float,
    usdcad: float = 1.38,
    usdsek: float = 10.5,
    usdchf: float = 0.88,
) -> float:
    """ICE US Dollar Index formula from Runbook 2.1."""
    return (
        50.14348112
        * (eurusd ** -0.576)
        * (usdjpy ** 0.136)
        * (gbpusd ** -0.119)
        * (usdcad ** 0.091)
        * (usdsek ** 0.042)
        * (usdchf ** 0.036)
    )


def compute_series_change(obs_pit: list[MacroObservation], lookback: int = 5) -> Optional[float]:
    vals = [o.value for o in obs_pit if o.value is not None]
    if len(vals) <= lookback:
        return None
    return vals[-1] - vals[-1 - lookback]


@dataclass(slots=True, frozen=True)
class OilGoldMetrics:
    available: bool
    gold_oil_ratio: float = 0.0
    gold_oil_ratio_z: float = 0.0
    oil_chg_5d_pct: float = 0.0
    oil_intraday_pct: float = 0.0
    oil_gold_corr_20: float = 0.0
    regime: str = "NEUTRAL"  # INFLATION_TAILWIND | RISK_OFF_CRUNCH | NEUTRAL
    oil_macro_bias: float = 0.0  # -100..+100 impact on Gold


def _pearson_corr(xs: Sequence[float], ys: Sequence[float]) -> float:
    n = min(len(xs), len(ys))
    if n < 5:
        return 0.0
    xa = xs[-n:]
    ya = ys[-n:]
    mx = sum(xa) / n
    my = sum(ya) / n
    num = sum((a - mx) * (b - my) for a, b in zip(xa, ya))
    dx = math.sqrt(sum((a - mx) ** 2 for a in xa))
    dy = math.sqrt(sum((b - my) ** 2 for b in ya))
    if dx <= 1e-12 or dy <= 1e-12:
        return 0.0
    return max(-1.0, min(1.0, num / (dx * dy)))


def compute_oil_gold_metrics(
    gold_closes: Sequence[float],
    oil_closes: Sequence[float],
    *,
    intraday_lookback: int = 1,
    momentum_lookback: int = 5,
    corr_window: int = 20,
) -> OilGoldMetrics:
    """Compute real Gold/Oil intermarket metrics (zero mock values)."""
    n = min(len(gold_closes), len(oil_closes))
    if n < 6:
        return OilGoldMetrics(available=False)

    g = [float(x) for x in gold_closes[-n:]]
    o = [float(x) for x in oil_closes[-n:]]
    if o[-1] <= 0.0 or g[-1] <= 0.0:
        return OilGoldMetrics(available=False)

    ratios = [gv / ov for gv, ov in zip(g, o) if ov > 0.0]
    if len(ratios) < 6:
        return OilGoldMetrics(available=False)

    cur_ratio = ratios[-1]
    win_r = ratios[-min(60, len(ratios)):]
    mean_r = sum(win_r) / len(win_r)
    var_r = sum((x - mean_r) ** 2 for x in win_r) / len(win_r)
    std_r = math.sqrt(var_r)
    ratio_z = ((cur_ratio - mean_r) / std_r) if std_r > 1e-9 else 0.0

    lb_i = min(max(1, intraday_lookback), n - 1)
    lb_m = min(max(2, momentum_lookback), n - 1)
    oil_intraday_pct = ((o[-1] - o[-1 - lb_i]) / max(1e-9, o[-1 - lb_i])) * 100.0
    oil_chg_5d_pct = ((o[-1] - o[-1 - lb_m]) / max(1e-9, o[-1 - lb_m])) * 100.0

    # Return correlation over last corr_window bars
    g_rets = [(g[i] - g[i - 1]) / max(1e-9, g[i - 1]) for i in range(1, n)]
    o_rets = [(o[i] - o[i - 1]) / max(1e-9, o[i - 1]) for i in range(1, n)]
    c_win = min(corr_window, len(g_rets))
    corr_20 = _pearson_corr(g_rets[-c_win:], o_rets[-c_win:])

    # Economic interpretation:
    # - Rising Oil with positive Oil-Gold corr -> Inflation/Geopolitical tailwind for Gold
    # - Falling Oil with Gold/Oil Z > +1.5 -> Risk-off / recessionary deflationary crunch (headwind or extreme divergence)
    if oil_chg_5d_pct >= 2.0 and corr_20 >= 0.05:
        regime = "INFLATION_TAILWIND"
    elif oil_chg_5d_pct <= -3.0 or ratio_z >= 2.0:
        regime = "RISK_OFF_CRUNCH"
    else:
        regime = "NEUTRAL"

    # Normalized Oil macro bias score (-100..+100) for Gold
    mom_comp = max(-1.0, min(1.0, oil_chg_5d_pct / 6.0))
    intra_comp = max(-1.0, min(1.0, oil_intraday_pct / 2.5))
    ratio_comp = max(-1.0, min(1.0, -ratio_z / 2.5))  # stretched Gold/Oil ratio moderates chasing Gold highs
    bias = 100.0 * (0.50 * mom_comp + 0.25 * intra_comp + 0.25 * ratio_comp)
    bias = max(-100.0, min(100.0, bias))

    return OilGoldMetrics(
        available=True,
        gold_oil_ratio=round(cur_ratio, 3),
        gold_oil_ratio_z=round(ratio_z, 3),
        oil_chg_5d_pct=round(oil_chg_5d_pct, 3),
        oil_intraday_pct=round(oil_intraday_pct, 3),
        oil_gold_corr_20=round(corr_20, 3),
        regime=regime,
        oil_macro_bias=round(bias, 2),
    )


def align_oil_bars_pit(gold_ts_ms: Sequence[int], oil_bars: Sequence[Any]) -> list[float]:
    """Strictly Point-In-Time alignment: for each gold bar ts, use latest oil bar with ts_ms <= gold_ts_ms."""
    if not gold_ts_ms or not oil_bars:
        return []
    ordered_oil = sorted(oil_bars, key=lambda b: int(b.ts_ms))
    out: list[float] = []
    oi = 0
    last_close = 0.0
    m = len(ordered_oil)
    for g_ts in gold_ts_ms:
        gt = int(g_ts)
        while oi < m and int(ordered_oil[oi].ts_ms) <= gt:
            last_close = float(ordered_oil[oi].close)
            oi += 1
        out.append(last_close)
    return out
