"""Tests for honest MODEL_NOT_READY heatmap, unbiased labeling, and dual-sided density."""
from __future__ import annotations

import numpy as np

from core.models import Bar
from predictive_engine.feature_extractor import extract_features
from predictive_engine.heatmap_builder import build_heatmap_payload, synthesize_horizon_bin_probs
from predictive_engine.inference_service import PredictiveInferenceService
from predictive_engine.labeling import DEFAULT_HORIZONS, NUM_PRICE_BINS, build_labels


def test_untrained_heatmap_never_returns_fake_prior_or_arrows(tmp_path) -> None:
    svc = PredictiveInferenceService(model_dir=tmp_path)
    t0 = 1_704_067_200_000
    bars = [
        Bar(t0 + i * 900_000, 2600.0 + i * 0.1, 2601.5 + i * 0.1, 2599.0 + i * 0.1, 2600.2 + i * 0.1, 50.0, "15m")
        for i in range(260)
    ]
    payload = svc.predict_heatmap(bars, symbol="XAUUSD", timeframe="15m")
    assert payload["model_ready"] is False
    assert payload["status"] == "MODEL_NOT_READY"
    assert payload["cells"] == []
    assert payload["path_a"] is None
    assert payload["path_b"] is None
    assert payload["probabilities"]["bull"] is None
    assert payload["probabilities"]["bear"] is None


def test_ready_heatmap_contains_both_bull_and_bear_density_cells() -> None:
    probs = synthesize_horizon_bin_probs(
        p_bull=0.48,
        p_bear=0.42,
        p_neutral=0.10,
        exp_mean_h=[0.05] * len(DEFAULT_HORIZONS),
        exp_vol_h=[0.9] * len(DEFAULT_HORIZONS),
    )
    assert probs.shape == (len(DEFAULT_HORIZONS), NUM_PRICE_BINS)
    payload = build_heatmap_payload(
        symbol="XAUUSD",
        timeframe="15m",
        bar_ts_ms=1_704_067_200_000,
        last_close=2650.0,
        atr14=5.0,
        p_bull=0.48,
        p_bear=0.42,
        p_neutral=0.10,
        bin_probs_horizons=probs,
        model_ready=True,
        date_from="2021-01-01",
        date_to="2026-12-01",
        total_samples=120_000,
        oos_accuracy=0.56,
    )
    assert payload["status"] == "READY"
    bull_cells = [c for c in payload["cells"] if c["direction_bias"] > 0 and c["prob_density"] > 0.004]
    bear_cells = [c for c in payload["cells"] if c["direction_bias"] < 0 and c["prob_density"] > 0.004]
    assert len(bull_cells) > 0
    assert len(bear_cells) > 0
    assert payload["metrics"]["date_from"] == "2021-01-01"
    assert payload["metrics"]["total_samples"] == 120_000


def test_labeling_ambiguous_intrabar_is_neutral_not_bearish() -> None:
    t0 = 1_704_067_200_000
    bars = [
        Bar(t0 + i * 900_000, 2000.0, 2002.0, 1998.0, 2000.0, 10.0, "15m")
        for i in range(240)
    ]
    # Huge two-sided spike bar right after warmup -> hits both TP and SL in same bar
    bars[220] = Bar(t0 + 220 * 900_000, 2000.0, 2050.0, 1950.0, 2000.0, 100.0, "15m")
    frame = extract_features(bars, symbol="XAUUSD")
    ds = build_labels(bars, frame, tb_horizon=8, tp_atr=1.0, sl_atr=1.0)
    idx_219 = np.flatnonzero(ds.bar_indices == 219)
    assert len(idx_219) == 1
    assert int(ds.y_dir[idx_219[0]]) == 0
