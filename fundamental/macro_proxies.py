"""Live macro proxies: synthetic DXY from FX feed and DGS2 delta."""
from __future__ import annotations

from typing import Optional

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
