"""Build calibrated 2D Price x Time probability density Heatmap, P25-P75 Cone, and Clear Trader Scenarios."""
from __future__ import annotations

from typing import Any, Sequence

import numpy as np

from predictive_engine.labeling import BIN_CENTERS_ATR, DEFAULT_HORIZONS, NUM_PRICE_BINS, PRICE_BIN_EDGES_ATR

FULL_OFFSETS: tuple[int, ...] = tuple(range(1, 17))


def _symbol_digits(symbol: str) -> int:
    s = symbol.upper()
    if s.startswith("XAU"):
        return 2
    if s.startswith("XAG") or "JPY" in s:
        return 3
    return 5


def _full_bin_edges_atr() -> np.ndarray:
    return np.concatenate([
        np.asarray([-3.0], dtype=np.float64),
        PRICE_BIN_EDGES_ATR.astype(np.float64),
        np.asarray([3.0], dtype=np.float64),
    ])


def _norm_cdf_vec(x: np.ndarray) -> np.ndarray:
    """Fast vectorized Standard Normal CDF via Abramowitz & Stegun 7.1.26 (max err < 1.5e-7)."""
    z = np.asarray(x, dtype=np.float64) / 1.4142135623730951
    sign = np.sign(z)
    ax = np.abs(z)
    t = 1.0 / (1.0 + 0.3275911 * ax)
    poly = (((((1.061405429 * t - 1.453152027) * t + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t)
    erf_abs = 1.0 - poly * np.exp(-(ax * ax))
    return 0.5 * (1.0 + sign * erf_abs)


def synthesize_horizon_bin_probs(
    p_bull: float,
    p_bear: float,
    p_neutral: float,
    exp_mean_h: Sequence[float],
    exp_vol_h: Sequence[float],
    temperature: float = 1.0,
    bsl_dist_atr: float | None = None,
    ssl_dist_atr: float | None = None,
) -> np.ndarray:
    """Build exact CDF-integrated (len(H), 15) probability distributions conditioned on direction & volatility."""
    # Equal-width [-3.0 .. +3.0] bin edges so outer bins do not absorb unbounded tail mass
    edges = _full_bin_edges_atr()
    n_h = len(exp_mean_h)
    out = np.zeros((n_h, NUM_PRICE_BINS), dtype=np.float64)

    tot_dir = max(1e-6, p_bull + p_bear)
    wb = (1.0 - p_neutral) * (p_bull / tot_dir)
    ws = (1.0 - p_neutral) * (p_bear / tot_dir)
    wn = max(0.02, p_neutral)
    s_tot = wb + ws + wn
    wb, ws, wn = wb / s_tot, ws / s_tot, wn / s_tot

    temp_scale = max(0.7, min(1.8, float(temperature)))
    h_vals = DEFAULT_HORIZONS[:n_h] if n_h <= len(DEFAULT_HORIZONS) else tuple(range(1, n_h + 1))

    for hi in range(n_h):
        h = float(h_vals[hi])
        prog = min(1.0, np.sqrt(h / 16.0))
        mu_cond = float(np.clip(exp_mean_h[hi], -2.2, 2.2))
        sig_base = max(0.28, float(exp_vol_h[hi]) * temp_scale)

        # Bull & Bear conditional branch centers scale cleanly with volatility cone & nearby magnets
        bull_anchor = max(0.25 * prog, mu_cond + 0.55 * sig_base)
        bear_anchor = min(-0.25 * prog, mu_cond - 0.55 * sig_base)
        if bsl_dist_atr is not None and 0.4 <= bsl_dist_atr <= 3.0:
            bull_anchor = 0.72 * bull_anchor + 0.28 * (bsl_dist_atr * prog)
        if ssl_dist_atr is not None and 0.4 <= ssl_dist_atr <= 3.0:
            bear_anchor = 0.72 * bear_anchor - 0.28 * (ssl_dist_atr * prog)

        sig_branch = max(0.25, sig_base * 0.78)
        sig_neut = max(0.22, sig_base * 0.55)

        cdf_b = _norm_cdf_vec((edges - bull_anchor) / sig_branch)
        cdf_s = _norm_cdf_vec((edges - bear_anchor) / sig_branch)
        cdf_n = _norm_cdf_vec((edges - mu_cond * 0.35) / sig_neut)

        p_b = np.maximum(0.0, np.diff(cdf_b))
        p_s = np.maximum(0.0, np.diff(cdf_s))
        p_n = np.maximum(0.0, np.diff(cdf_n))

        mix = wb * p_b + ws * p_s + wn * p_n
        mix = np.maximum(1e-6, mix)
        out[hi] = mix / np.sum(mix)

    return out


def _apply_news_damping(probs: np.ndarray) -> np.ndarray:
    """Diffuse concentration across price bins during Tier-1 news uncertainty (sum stays 1.0)."""
    p = np.asarray(probs, dtype=np.float64).copy()
    kernel = np.asarray([0.22, 0.56, 0.22], dtype=np.float64)
    for _ in range(2):
        padded = np.pad(p, 1, mode="edge")
        p = np.convolve(padded, kernel, mode="valid")
    uniform = np.full_like(p, 1.0 / p.size)
    p = 0.65 * p + 0.35 * uniform
    p = np.maximum(1e-6, p)
    p /= np.sum(p)
    return p


def _interpolate_horizons(
    bin_probs_h: np.ndarray,
    model_horizons: Sequence[int] = DEFAULT_HORIZONS,
    target_offsets: Sequence[int] = FULL_OFFSETS,
) -> np.ndarray:
    """Interpolate (len(H), K) probability distributions cleanly onto offsets 1..16."""
    h_arr = np.asarray(model_horizons, dtype=np.float64)
    k_bins = bin_probs_h.shape[1]
    out = np.zeros((len(target_offsets), k_bins), dtype=np.float64)
    for t_i, off in enumerate(target_offsets):
        if off <= h_arr[0]:
            row = bin_probs_h[0]
        elif off >= h_arr[-1]:
            row = bin_probs_h[-1]
        else:
            hi = int(np.searchsorted(h_arr, off, side="left"))
            lo = hi - 1
            if h_arr[hi] == off:
                row = bin_probs_h[hi]
            else:
                alpha = (off - h_arr[lo]) / max(1e-9, h_arr[hi] - h_arr[lo])
                row = (1.0 - alpha) * bin_probs_h[lo] + alpha * bin_probs_h[hi]
        row = np.maximum(1e-6, row.astype(np.float64))
        out[t_i] = row / np.sum(row)
    return out


def _quantile_atr(probs: np.ndarray, edges_atr: np.ndarray, q: float) -> float:
    """Continuous quantile interpolation across bin edges in ATR units."""
    cdf = np.cumsum(probs)
    idx = int(np.searchsorted(cdf, q, side="left"))
    idx = min(NUM_PRICE_BINS - 1, max(0, idx))
    c_prev = 0.0 if idx == 0 else float(cdf[idx - 1])
    span = max(1e-9, float(cdf[idx]) - c_prev)
    frac = max(0.0, min(1.0, (q - c_prev) / span))
    return float(edges_atr[idx] + frac * (edges_atr[idx + 1] - edges_atr[idx]))


def build_heatmap_payload(
    symbol: str,
    timeframe: str,
    bar_ts_ms: int,
    last_close: float,
    atr14: float,
    p_bull: float,
    p_bear: float,
    bin_probs_horizons: np.ndarray,
    nearest_bsl: float | None = None,
    nearest_ssl: float | None = None,
    nearest_bull_ob: float | None = None,
    nearest_bear_ob: float | None = None,
    nearest_pdh: float | None = None,
    nearest_pdl: float | None = None,
    news_blocked: bool = False,
    mins_to_tier1: int | None = None,
    model_ready: bool = True,
    oos_brier: float = 0.25,
    oos_ece: float = 0.0,
    inference_ms: float = 0.0,
    p_neutral: float | None = None,
    exp_mean_h: Sequence[float] | None = None,
    exp_vol_h: Sequence[float] | None = None,
    drivers: Sequence[str] | None = None,
    model_source: str = "prior",
    date_from: str | None = None,
    date_to: str | None = None,
    total_samples: int = 0,
    oos_accuracy: float = 0.0,
    session_edge: dict[str, Any] | None = None,
    bull_rate: float | None = None,
    bear_rate: float | None = None,
    bars_analyzed: int = 0,
    atr_vol_ratio: float = 1.0,
    structure_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build lightweight JSON-ready 2D Heatmap, P25-P75 Cone, Path A / Path B & Drivers.

    Never fabricates fake directional arrows or 33/33/34% mock probabilities when model_ready=False.
    """
    sym_u = symbol.upper()
    digits = _symbol_digits(sym_u)
    safe_atr = max(1e-6, float(atr14))
    news_damped = bool(news_blocked or (mins_to_tier1 is not None and mins_to_tier1 <= 30))

    if not model_ready:
        return {
            "symbol": sym_u,
            "timeframe": timeframe,
            "bar_ts_ms": int(bar_ts_ms),
            "last_close": round(last_close, digits),
            "atr14": round(safe_atr, digits),
            "horizons": list(FULL_OFFSETS),
            "num_bins": NUM_PRICE_BINS,
            "status": "MODEL_NOT_READY",
            "model_ready": False,
            "model_source": model_source or "Not Trained",
            "news_damped": news_damped,
            "mins_to_tier1": mins_to_tier1,
            "verdict": "UNAVAILABLE",
            "verdict_fa": "مدل آموزش‌دیده واقعی آماده نیست — نیاز به آموزش روی دیتای 2021→الان",
            "verdict_en": "Trained model unavailable — run 2021→Now walk-forward training",
            "confidence_tier": "NONE",
            "drivers": [str(d) for d in (drivers or ["مدل واقعی پذیرفته‌شده یافت نشد"])][:4],
            "target_zone": None,
            "cone": [],
            "probabilities": {
                "bull": None,
                "bear": None,
                "neutral": None,
            },
            "metrics": {
                "oos_brier": round(float(oos_brier), 5),
                "oos_ece": round(float(oos_ece), 5),
                "oos_accuracy": 0.0,
                "inference_ms": round(float(inference_ms), 2),
                "total_samples": int(total_samples),
                "date_from": date_from,
                "date_to": date_to,
                "bull_rate": bull_rate,
                "bear_rate": bear_rate,
                "bars_analyzed": int(bars_analyzed),
                "atr_vol_ratio": round(float(atr_vol_ratio), 3),
            },
            "bars_analyzed": int(bars_analyzed),
            "rr_estimate": None,
            "confidence_score": 0.0,
            "structure_alignment": "NEUTRAL",
            "structure_context": structure_context,
            "session_edge": session_edge,
            "peak_density_target": None,
            "path_a": None,
            "path_b": None,
            "invalidation_price": None,
            "cells": [],
        }

    # Calibrated probabilities (bounded and mutually consistent)
    if p_neutral is not None:
        pn = float(np.clip(p_neutral, 0.02, 0.65))
        rem = max(0.05, 1.0 - pn)
        pb_raw = float(np.clip(p_bull, 0.01, 0.99))
        ps_raw = float(np.clip(p_bear, 0.01, 0.99))
        s_dir = max(1e-6, pb_raw + ps_raw)
        pb = round(rem * (pb_raw / s_dir), 4)
        ps = round(rem * (ps_raw / s_dir), 4)
        pn = round(max(0.02, 1.0 - pb - ps), 4)
    else:
        pb = float(np.clip(p_bull, 0.01, 0.98))
        ps = float(np.clip(p_bear, 0.01, 0.98))
        if pb + ps > 0.98:
            tot = pb + ps
            pb = round(pb / tot * 0.96, 4)
            ps = round(ps / tot * 0.96, 4)
        pn = round(max(0.02, 1.0 - pb - ps), 4)

    if news_damped:
        # Shrink directional edge toward uncertainty during Tier-1 news windows
        pb = round(0.55 * pb + 0.45 * 0.36, 4)
        ps = round(0.55 * ps + 0.45 * 0.36, 4)
        pn = round(max(0.04, 1.0 - pb - ps), 4)

    dense_h = _interpolate_horizons(bin_probs_horizons, DEFAULT_HORIZONS, FULL_OFFSETS)
    edges_atr = _full_bin_edges_atr()
    centers_atr = BIN_CENTERS_ATR.astype(np.float64)

    # Precompute bin bounds & biases once for the 15-bin grid (instead of 16x redundant loops)
    bin_lows = [round(last_close + float(edges_atr[k]) * safe_atr, digits) for k in range(NUM_PRICE_BINS)]
    bin_highs = [round(last_close + float(edges_atr[k + 1]) * safe_atr, digits) for k in range(NUM_PRICE_BINS)]
    bin_biases = [1 if float(centers_atr[k]) > 0.1 else (-1 if float(centers_atr[k]) < -0.1 else 0) for k in range(NUM_PRICE_BINS)]

    # 500-bar volatility-regime funnel modulation (gentle sharpening in quiet regimes, wider tails in volatile regimes)
    vol_ratio_clamped = max(0.70, min(1.45, float(atr_vol_ratio)))
    vol_power = 1.0 / (0.85 + 0.15 * vol_ratio_clamped)

    cells: list[dict[str, Any]] = []
    cone: list[dict[str, Any]] = []
    mean_path_offsets: list[float] = []

    for t_idx, off in enumerate(FULL_OFFSETS):
        probs = dense_h[t_idx]
        if news_damped:
            probs = _apply_news_damping(probs)
        else:
            probs = np.maximum(1e-6, probs)
            if abs(vol_power - 1.0) > 1e-3:
                probs = np.power(probs, vol_power)
            probs /= np.sum(probs)

        rounded = np.round(probs, 6)
        diff = 1.0 - float(np.sum(rounded))
        max_k = int(np.argmax(rounded))
        rounded[max_k] = round(max(0.0, float(rounded[max_k]) + diff), 6)

        exp_atr = float(np.sum(rounded * centers_atr))
        mean_path_offsets.append(exp_atr)

        q25 = _quantile_atr(rounded, edges_atr, 0.25)
        q50 = _quantile_atr(rounded, edges_atr, 0.50)
        q75 = _quantile_atr(rounded, edges_atr, 0.75)
        cone.append({
            "time_offset_bars": off,
            "low": round(last_close + q25 * safe_atr, digits),
            "mid": round(last_close + q50 * safe_atr, digits),
            "high": round(last_close + q75 * safe_atr, digits),
        })

        probs_list = rounded.tolist()
        for k in range(NUM_PRICE_BINS):
            cells.append({
                "time_offset_bars": off,
                "price_low": bin_lows[k],
                "price_high": bin_highs[k],
                "prob_density": probs_list[k],
                "direction_bias": bin_biases[k],
            })

    # Honest Confidence & Verdict Gate
    edge_diff = pb - ps
    abs_edge = abs(edge_diff)
    dom_dir = 1 if edge_diff >= 0 else -1
    dom_prob = pb if dom_dir == 1 else ps
    alt_dir = -dom_dir
    alt_prob = ps if dom_dir == 1 else pb

    if (not model_ready) or abs_edge < 0.04 or pn >= 0.45:
        verdict = "NEUTRAL"
        confidence_tier = "LOW"
        verdict_fa = "رنج / بدون برتری جهت"
    elif abs_edge >= 0.14 and not news_damped:
        verdict = "BULL" if dom_dir == 1 else "BEAR"
        confidence_tier = "HIGH"
        verdict_fa = "صعودی قوی" if dom_dir == 1 else "نزولی قوی"
    else:
        verdict = "BULL" if dom_dir == 1 else "BEAR"
        confidence_tier = "MODERATE"
        verdict_fa = "تمایل صعودی" if dom_dir == 1 else "تمایل نزولی"

    # Conditional Path A & Structural Magnet alignment (including V5.1 confirmed walls)
    sctx = structure_context or {}
    v5_res_cands = [
        float(v) for v in (sctx.get("major_res"), sctx.get("next_supply_tp1"))
        if isinstance(v, (int, float)) and v > 0
    ]
    v5_sup_cands = [
        float(v) for v in (sctx.get("major_sup"), sctx.get("next_demand_tp1"))
        if isinstance(v, (int, float)) and v > 0
    ]
    mag_bull = None
    for cand in (nearest_bsl, nearest_pdh, *v5_res_cands):
        if cand is not None and 0.65 * safe_atr <= (cand - last_close) <= 2.8 * safe_atr:
            mag_bull = cand if mag_bull is None else min(mag_bull, cand)
    mag_bear = None
    for cand in (nearest_ssl, nearest_pdl, *v5_sup_cands):
        if cand is not None and 0.65 * safe_atr <= (last_close - cand) <= 2.8 * safe_atr:
            mag_bear = cand if mag_bear is None else max(mag_bear, cand)

    sig_scale = float(np.clip(exp_vol_h[-1], 0.6, 2.2)) if (exp_vol_h and len(exp_vol_h) > 0) else 1.25
    edge_gain = 1.0 + min(0.55, abs_edge * 2.2)

    if verdict == "NEUTRAL":
        t1_a = round(last_close + dom_dir * (0.65 * safe_atr), digits)
        t2_a = round(last_close + dom_dir * (1.10 * safe_atr), digits)
    elif dom_dir == 1:
        base_t1 = max(0.85 * safe_atr, min(2.0 * safe_atr, 0.85 * sig_scale * edge_gain * safe_atr))
        t1_val = mag_bull if mag_bull is not None else (last_close + base_t1)
        t1_a = round(t1_val, digits)
        t2_a = round(t1_val + 0.75 * sig_scale * safe_atr, digits)
    else:
        base_t1 = max(0.85 * safe_atr, min(2.0 * safe_atr, 0.85 * sig_scale * edge_gain * safe_atr))
        t1_val = mag_bear if mag_bear is not None else (last_close - base_t1)
        t1_a = round(t1_val, digits)
        t2_a = round(t1_val - 0.75 * sig_scale * safe_atr, digits)

    # Path B pullback / OB retest target
    if dom_dir == 1 and nearest_bull_ob is not None and 0.25 * safe_atr <= (last_close - nearest_bull_ob) <= 2.3 * safe_atr:
        t1_b = round(nearest_bull_ob, digits)
    elif dom_dir == -1 and nearest_bear_ob is not None and 0.25 * safe_atr <= (nearest_bear_ob - last_close) <= 2.3 * safe_atr:
        t1_b = round(nearest_bear_ob, digits)
    else:
        t1_b = round(last_close + alt_dir * (0.9 * sig_scale * safe_atr), digits)

    # Highest density node at bar +12 in dominant half (and high-prob zone corridor)
    h12_probs = dense_h[11]
    if verdict == "NEUTRAL":
        best_bin = int(np.argmax(h12_probs))
    else:
        dom_mask = centers_atr > 0 if dom_dir == 1 else centers_atr < 0
        dom_indices = np.flatnonzero(dom_mask)
        best_bin = int(dom_indices[np.argmax(h12_probs[dom_indices])]) if dom_indices.size else NUM_PRICE_BINS // 2
    peak_node_price = round(last_close + float(centers_atr[best_bin]) * safe_atr, digits)
    target_zone = {
        "low": round(last_close + float(edges_atr[best_bin]) * safe_atr, digits),
        "high": round(last_close + float(edges_atr[best_bin + 1]) * safe_atr, digits),
    }

    # Smooth trajectory for Path A modulated by normalized model mean curve
    exp_interp = None
    if exp_mean_h is not None and len(exp_mean_h) >= 2:
        h_grid = np.asarray(DEFAULT_HORIZONS[: len(exp_mean_h)], dtype=np.float64)
        exp_interp = np.interp(np.asarray(FULL_OFFSETS, dtype=np.float64), h_grid, np.asarray(exp_mean_h, dtype=np.float64))

    key_offsets = (1, 2, 4, 8, 12, 16)
    path_a_pts: list[dict[str, Any]] = []
    for off in key_offsets:
        frac = min(1.0, off / 12.0)
        base_px = last_close + (t1_a - last_close) * frac + (t2_a - t1_a) * max(0.0, (off - 12) / 4.0)
        if exp_interp is not None and exp_interp[off - 1] * dom_dir > 0:
            mdl_px = last_close + float(exp_interp[off - 1]) * safe_atr
            px = 0.55 * base_px + 0.45 * mdl_px
        else:
            px = base_px
        path_a_pts.append({"time_offset_bars": off, "price": round(px, digits)})

    path_b_pts = [
        {
            "time_offset_bars": off,
            "price": round(
                last_close + (t1_b - last_close) * min(1.0, off / 6.0)
                if off <= 8
                else t1_b + (last_close + dom_dir * 0.45 * safe_atr - t1_b) * ((off - 8) / 8.0),
                digits,
            ),
        }
        for off in key_offsets
    ]

    # Snap invalidation cleanly just beyond confirmed V5.1 structural wall within [0.80*ATR, 1.85*ATR]
    invalidation_px = round(last_close - dom_dir * (1.20 * safe_atr), digits)
    inval_wall_cands = v5_sup_cands if dom_dir == 1 else v5_res_cands
    best_wall_dist: float | None = None
    for w in inval_wall_cands:
        dist = (last_close - w) if dom_dir == 1 else (w - last_close)
        if 0.80 * safe_atr <= dist <= 1.85 * safe_atr:
            if best_wall_dist is None or dist < best_wall_dist:
                best_wall_dist = dist
                invalidation_px = round(w - dom_dir * (0.12 * safe_atr), digits)

    # Institutional metrics: R:R, normalized Shannon entropy confidence score, and V5.1 structure alignment
    risk_dist = max(abs(last_close - invalidation_px), 1e-9)
    reward_dist = abs(t1_a - last_close)
    rr_estimate = round(reward_dist / risk_dist, 2)

    probs_3 = np.asarray([max(1e-9, pb), max(1e-9, pn), max(1e-9, ps)], dtype=np.float64)
    probs_3 /= np.sum(probs_3)
    entropy_3 = -float(np.sum(probs_3 * np.log(probs_3)))
    confidence_score = round(max(0.0, min(100.0, (1.0 - entropy_3 / float(np.log(3.0))) * 100.0)), 1)

    structure_alignment = "NEUTRAL"
    blocking_wall: float | None = None
    if structure_context:
        st_state = str(sctx.get("state") or "")
        tl_dir = int(sctx.get("trendline_break_dir") or 0)
        st_dir = 0
        if "BULL" in st_state:
            st_dir = 1
        elif "BEAR" in st_state:
            st_dir = -1
        # Check for a major blocking wall sitting too close inside the target path
        wall_check = v5_res_cands if dom_dir == 1 else v5_sup_cands
        for w in wall_check:
            wd = (w - last_close) if dom_dir == 1 else (last_close - w)
            if 0.15 * safe_atr <= wd < 0.65 * reward_dist:
                blocking_wall = round(float(w), digits)
                break
        if verdict != "NEUTRAL":
            if blocking_wall is not None or (st_dir == -dom_dir and tl_dir != dom_dir):
                structure_alignment = "CONFLICT"
            elif st_dir == dom_dir or tl_dir == dom_dir:
                structure_alignment = "ALIGNED"
    sctx_out = {**sctx, "blocking_wall": blocking_wall} if structure_context else None

    driver_list = [str(d) for d in (drivers or [])][:5]
    if not driver_list:
        if verdict == "NEUTRAL":
            driver_list = ["عدم برتری جهت مشخص (بازار در تعادل)"]
        elif dom_dir == 1:
            driver_list = ["برآیند صعودی اندیکاتورها و ساختار"]
        else:
            driver_list = ["برآیند نزولی اندیکاتورها و ساختار"]

    return {
        "symbol": sym_u,
        "timeframe": timeframe,
        "bar_ts_ms": int(bar_ts_ms),
        "last_close": round(last_close, digits),
        "atr14": round(safe_atr, digits),
        "horizons": list(FULL_OFFSETS),
        "num_bins": NUM_PRICE_BINS,
        "status": "READY",
        "model_ready": bool(model_ready),
        "model_source": model_source,
        "news_damped": news_damped,
        "mins_to_tier1": mins_to_tier1,
        "verdict": verdict,
        "verdict_fa": verdict_fa,
        "verdict_en": (
            "Range / No Clear Edge"
            if verdict == "NEUTRAL"
            else ("Strong Bullish" if verdict == "BULL" and confidence_tier == "HIGH" else ("Strong Bearish" if verdict == "BEAR" and confidence_tier == "HIGH" else ("Bullish Bias" if verdict == "BULL" else "Bearish Bias")))
        ),
        "confidence_tier": confidence_tier,
        "confidence_score": confidence_score,
        "bars_analyzed": int(bars_analyzed),
        "rr_estimate": rr_estimate,
        "structure_alignment": structure_alignment,
        "structure_context": sctx_out,
        "drivers": driver_list,
        "target_zone": target_zone,
        "cone": cone,
        "probabilities": {
            "bull": round(pb, 4),
            "bear": round(ps, 4),
            "neutral": round(pn, 4),
        },
        "metrics": {
            "oos_brier": round(float(oos_brier), 5),
            "oos_ece": round(float(oos_ece), 5),
            "oos_accuracy": round(float(oos_accuracy), 4),
            "inference_ms": round(float(inference_ms), 2),
            "total_samples": int(total_samples),
            "date_from": date_from,
            "date_to": date_to,
            "bull_rate": round(float(bull_rate), 4) if bull_rate is not None else None,
            "bear_rate": round(float(bear_rate), 4) if bear_rate is not None else None,
            "bars_analyzed": int(bars_analyzed),
            "atr_vol_ratio": round(vol_ratio_clamped, 3),
        },
        "session_edge": session_edge,
        "peak_density_target": peak_node_price,
        "path_a": {
            "direction": dom_dir,
            "label": "BULL" if dom_dir == 1 else "BEAR",
            "prob": round(dom_prob, 4),
            "t1": t1_a,
            "t2": t2_a,
            "waypoints": path_a_pts,
        },
        "path_b": {
            "direction": alt_dir,
            "label": "PULLBACK_RETEST" if dom_dir == 1 else "BOUNCE_RETEST",
            "prob": round(alt_prob, 4),
            "t1": t1_b,
            "waypoints": path_b_pts,
        },
        "invalidation_price": invalidation_px,
        "cells": cells,
    }
