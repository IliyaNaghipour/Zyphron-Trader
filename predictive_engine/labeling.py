"""Triple-Barrier directional labeling and K-bin future price distribution targets."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import numpy as np

from core.models import Bar
from predictive_engine.feature_extractor import FeatureFrame

DEFAULT_HORIZONS: tuple[int, ...] = (1, 2, 4, 8, 12, 16)
# 15 bins spanning [-3.0 ATR, +3.0 ATR]; outer bins capture tail excursions
NUM_PRICE_BINS: int = 15
PRICE_BIN_EDGES_ATR: np.ndarray = np.linspace(-2.6, 2.6, NUM_PRICE_BINS - 1, dtype=np.float32)
BIN_CENTERS_ATR: np.ndarray = np.linspace(-2.8, 2.8, NUM_PRICE_BINS, dtype=np.float32)


@dataclass(slots=True)
class LabeledDataset:
    """Training-ready arrays aligned with valid FeatureFrame rows."""

    X: np.ndarray  # float32 (M_valid, F)
    y_dir: np.ndarray  # int8 (M_valid,) in {-1, 0, +1}
    label_end_pos: np.ndarray  # int32 (M_valid,) last bar_idx touched by label span (for purging)
    y_bins: np.ndarray  # int8 (M_valid, len(horizons)) in [0, K-1]
    y_delta_atr: np.ndarray  # float32 (M_valid, len(horizons))
    ts_ms: np.ndarray  # int64 (M_valid,)
    bar_indices: np.ndarray  # int32 (M_valid,)
    closes: np.ndarray  # float64 (M_valid,)
    atr14: np.ndarray  # float64 (M_valid,)
    regimes: list[str]
    news_blocked: np.ndarray  # bool (M_valid,)
    horizons: tuple[int, ...] = DEFAULT_HORIZONS
    y_sym_dir: np.ndarray = None  # type: ignore[assignment]  # int8 {-1, 0, +1} unbiased equal-barrier first-passage
    y_sym_end: np.ndarray = None  # type: ignore[assignment]  # int32 bar index of symmetric barrier hit


def build_labels(
    bars: Sequence[Bar],
    frame: FeatureFrame,
    tb_horizon: int = 16,
    tp_atr: float = 1.5,
    sl_atr: float = 1.0,
    sym_atr: float = 1.2,
    horizons: tuple[int, ...] = DEFAULT_HORIZONS,
) -> LabeledDataset:
    """Generate Triple-Barrier labels, unbiased symmetric first-passage labels, and multi-horizon targets."""
    max_h = max(tb_horizon, max(horizons))
    n_bars = len(bars)
    m = len(frame.bar_indices)

    if m == 0 or n_bars <= max_h:
        return LabeledDataset(
            X=np.zeros((0, frame.X.shape[1] if frame.X.ndim == 2 else 0), dtype=np.float32),
            y_dir=np.zeros(0, dtype=np.int8),
            label_end_pos=np.zeros(0, dtype=np.int32),
            y_bins=np.zeros((0, len(horizons)), dtype=np.int8),
            y_delta_atr=np.zeros((0, len(horizons)), dtype=np.float32),
            ts_ms=np.zeros(0, dtype=np.int64),
            bar_indices=np.zeros(0, dtype=np.int32),
            closes=np.zeros(0, dtype=np.float64),
            atr14=np.zeros(0, dtype=np.float64),
            regimes=[],
            news_blocked=np.zeros(0, dtype=bool),
            horizons=horizons,
            y_sym_dir=np.zeros(0, dtype=np.int8),
            y_sym_end=np.zeros(0, dtype=np.int32),
        )

    highs = np.asarray([b.high for b in bars], dtype=np.float64)
    lows = np.asarray([b.low for b in bars], dtype=np.float64)
    closes = np.asarray([b.close for b in bars], dtype=np.float64)

    valid_mask = (frame.bar_indices + max_h) < n_bars
    valid_rows = np.flatnonzero(valid_mask)
    nv = len(valid_rows)

    y_dir = np.zeros(nv, dtype=np.int8)
    label_end_pos = np.zeros(nv, dtype=np.int32)
    y_sym_dir = np.zeros(nv, dtype=np.int8)
    y_sym_end = np.zeros(nv, dtype=np.int32)
    y_bins = np.zeros((nv, len(horizons)), dtype=np.int8)
    y_delta_atr = np.zeros((nv, len(horizons)), dtype=np.float32)

    for out_k, row_i in enumerate(valid_rows):
        b_idx = int(frame.bar_indices[row_i])
        entry = float(frame.closes[row_i])
        atr = max(1e-6, float(frame.atr14[row_i]))

        # Asymmetric triple-barrier (used for Risk/Reward expectancy evaluation)
        up_px = entry + tp_atr * atr
        dn_px = entry - sl_atr * atr
        lbl = 0
        end_idx = b_idx + tb_horizon
        for j in range(b_idx + 1, b_idx + tb_horizon + 1):
            hit_dn = lows[j] <= dn_px
            hit_up = highs[j] >= up_px
            if hit_dn and not hit_up:
                lbl = -1
                end_idx = j
                break
            if hit_up and not hit_dn:
                lbl = 1
                end_idx = j
                break
            if hit_dn and hit_up:
                # Ambiguous intrabar both-hit -> neutral 0 (eliminates artificial bearish tie-break bias)
                lbl = 0
                end_idx = j
                break
        y_dir[out_k] = lbl
        label_end_pos[out_k] = end_idx

        # Unbiased symmetric equal-distance first-passage (+sym_atr vs -sym_atr -> ~50/50 coin-flip base)
        sup_px = entry + sym_atr * atr
        sdn_px = entry - sym_atr * atr
        slbl = 0
        send_idx = b_idx + tb_horizon
        for j in range(b_idx + 1, b_idx + tb_horizon + 1):
            hit_dn = lows[j] <= sdn_px
            hit_up = highs[j] >= sup_px
            if hit_up and not hit_dn:
                slbl = 1
                send_idx = j
                break
            if hit_dn and not hit_up:
                slbl = -1
                send_idx = j
                break
            if hit_dn and hit_up:
                # Ambiguous intrabar both-hit -> neutral 0
                slbl = 0
                send_idx = j
                break
        y_sym_dir[out_k] = slbl
        y_sym_end[out_k] = max(end_idx, send_idx)

        for h_i, h in enumerate(horizons):
            delta = float((closes[b_idx + h] - entry) / atr)
            y_delta_atr[out_k, h_i] = delta
            bin_idx = int(np.searchsorted(PRICE_BIN_EDGES_ATR, delta, side="right"))
            y_bins[out_k, h_i] = min(NUM_PRICE_BINS - 1, max(0, bin_idx))

    return LabeledDataset(
        X=frame.X[valid_rows].astype(np.float32, copy=False),
        y_dir=y_dir,
        label_end_pos=label_end_pos,
        y_bins=y_bins,
        y_delta_atr=y_delta_atr,
        ts_ms=frame.ts_ms[valid_rows],
        bar_indices=frame.bar_indices[valid_rows],
        closes=frame.closes[valid_rows],
        atr14=frame.atr14[valid_rows],
        regimes=[frame.regimes[r] for r in valid_rows],
        news_blocked=frame.news_blocked[valid_rows],
        horizons=horizons,
        y_sym_dir=y_sym_dir,
        y_sym_end=y_sym_end,
    )
