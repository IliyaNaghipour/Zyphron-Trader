"""100-Episode Purged & Embargoed Walk-Forward Trainer (Pure NumPy Depth-3 GBDT + L2 Hybrid)."""
from __future__ import annotations

import argparse
import asyncio
import gc
import json
import math
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

import numpy as np

from backtest.parity_check import load_ohlcv_csv
from core.models import Bar
from fundamental.models import EconomicEvent
from predictive_engine.calibrator import (
    IsotonicCalibrator,
    PlattCalibrator,
    binary_brier_score,
    binary_log_loss,
    expected_calibration_error,
    fit_temperature,
    softmax_2d,
)
from predictive_engine.feature_extractor import FEATURE_NAMES, extract_features
from predictive_engine.heatmap_builder import synthesize_horizon_bin_probs
from predictive_engine.labeling import DEFAULT_HORIZONS, NUM_PRICE_BINS, LabeledDataset, build_labels
from scripts.fetch_2022_now_gold import resolve_historical_csv

TF_PERIOD_MS: dict[str, int] = {
    "1m": 60_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1H": 3_600_000,
    "4H": 14_400_000,
    "1D": 86_400_000,
}


def _sigmoid(z: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(z, -25.0, 25.0)))


def _balance_binary_weights(y_bin: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """Equalize total positive vs negative weight so models learn conditional alpha, not secular gold drift."""
    w = np.asarray(weights, dtype=np.float32).copy()
    pos = y_bin >= 0.5
    neg = ~pos
    w_pos = float(np.sum(w[pos]))
    w_neg = float(np.sum(w[neg]))
    if w_pos > 1e-6 and w_neg > 1e-6:
        tot = w_pos + w_neg
        w[pos] *= (0.5 * tot) / w_pos
        w[neg] *= (0.5 * tot) / w_neg
    return w


@dataclass(slots=True)
class DepthTreeEnsemble:
    """Pure-NumPy Vectorized Depth-3 Histogram GBDT supporting logloss & Huber regression."""

    n_trees: int
    max_depth: int
    n_nodes: int  # (1 << max_depth) - 1 internal split nodes
    tot_nodes: int  # (1 << (max_depth + 1)) - 1 total flat tree slots
    feat_idx: np.ndarray  # int16 (T, n_nodes)
    thresh_val: np.ndarray  # float32 (T, n_nodes)
    leaf_val: np.ndarray  # float32 (T, tot_nodes)
    base_score: float
    lr: float

    @classmethod
    def fit(
        cls,
        X: np.ndarray,
        y: np.ndarray,
        sample_weight: np.ndarray | None = None,
        n_trees: int = 36,
        max_depth: int = 3,
        lr: float = 0.05,
        max_bins: int = 16,
        l2: float | None = None,
        min_leaf: int | None = None,
        loss: str = "logloss",
        subsample: float = 0.80,
        colsample: float = 0.70,
        val_X: np.ndarray | None = None,
        val_y: np.ndarray | None = None,
        seed: int = 42,
        precomputed_q: tuple[np.ndarray, np.ndarray] | None = None,
    ) -> "DepthTreeEnsemble":
        n, nf = X.shape
        w = np.ones(n, dtype=np.float64) if sample_weight is None else np.maximum(1e-4, np.asarray(sample_weight, dtype=np.float64))
        yv = np.asarray(y, dtype=np.float64)

        if l2 is None:
            l2 = max(10.0, float(n) / 350.0)
        if min_leaf is None:
            min_leaf = max(16, n // 85)
        min_leaf = min(min_leaf, max(6, n // 8))

        w_sum = float(np.sum(w))
        if loss == "logloss":
            p0 = float(np.clip(np.sum(w * yv) / w_sum, 0.02, 0.98))
            base = float(math.log(p0 / (1.0 - p0)))
        else:
            base = float(np.sum(w * yv) / w_sum)

        if precomputed_q is not None and precomputed_q[1].shape == (n, nf):
            edges, Xq = precomputed_q
        else:
            q_probs = np.linspace(0.0, 1.0, max_bins + 1)[1:-1]
            q_step = max(1, n // 1500)
            edges = np.quantile(X[::q_step], q_probs, axis=0).T.astype(np.float32)

            Xq = np.empty((n, nf), dtype=np.uint8)
            for fi in range(nf):
                Xq[:, fi] = np.searchsorted(edges[fi], X[:, fi], side="right").astype(np.uint8)

        n_nodes = (1 << max_depth) - 1
        tot_nodes = (1 << (max_depth + 1)) - 1
        pred = np.full(n, base, dtype=np.float64)
        pred_val = np.full(val_X.shape[0], base, dtype=np.float64) if val_X is not None and val_X.shape[0] > 0 else None

        rng = np.random.default_rng(seed)
        sub_sz = int(max(32, min(n, round(n * subsample)))) if n > 120 else n
        col_sz = int(max(min(nf, 8), min(nf, round(nf * colsample))))
        all_idx = np.arange(n, dtype=np.int32)

        feat_list: list[np.ndarray] = []
        thr_list: list[np.ndarray] = []
        leaf_list: list[np.ndarray] = []

        best_val_loss = float("inf")
        best_count = 0

        for t_i in range(max(1, n_trees)):
            if loss == "logloss":
                p = _sigmoid(pred)
                g = (p - yv) * w
                h = np.maximum(1e-5, p * (1.0 - p) * w)
            else:
                diff = pred - yv
                g = np.clip(diff, -2.5, 2.5) * w
                h = w

            sub = rng.choice(n, size=sub_sz, replace=False).astype(np.int32) if sub_sz < n else all_idx
            fsub = rng.choice(nf, size=col_sz, replace=False) if col_sz < nf else np.arange(nf)

            node_idx: list[np.ndarray] = [sub] + [np.empty(0, dtype=np.int32)] * (tot_nodes - 1)
            feats = np.full(n_nodes, -1, dtype=np.int16)
            thrs = np.zeros(n_nodes, dtype=np.float32)
            lvals = np.zeros(tot_nodes, dtype=np.float32)

            for nid in range(n_nodes):
                idx = node_idx[nid]
                if idx.size < 2 * min_leaf:
                    continue
                gi = g[idx]
                hi = h[idx]
                tg = float(np.sum(gi))
                th = float(np.sum(hi))
                parent_score = (tg * tg) / (th + l2)
                best_gain = 1e-5
                bf = -1
                bb = -1
                for fi in fsub:
                    col = Xq[idx, fi]
                    hg = np.bincount(col, weights=gi, minlength=max_bins)
                    hh = np.bincount(col, weights=hi, minlength=max_bins)
                    cg = np.cumsum(hg[:-1])
                    ch = np.cumsum(hh[:-1])
                    rg = tg - cg
                    rh = th - ch
                    val = (ch >= min_leaf) & (rh >= min_leaf)
                    if not np.any(val):
                        continue
                    gains = (cg * cg) / (ch + l2) + (rg * rg) / (rh + l2) - parent_score
                    gains = np.where(val, gains, -1.0)
                    bi = int(np.argmax(gains))
                    if gains[bi] > best_gain:
                        best_gain = float(gains[bi])
                        bf = int(fi)
                        bb = bi
                if bf >= 0:
                    feats[nid] = bf
                    thrs[nid] = edges[bf, bb]
                    m = Xq[idx, bf] <= bb
                    node_idx[2 * nid + 1] = idx[m]
                    node_idx[2 * nid + 2] = idx[~m]

            if feats[0] < 0:
                break

            for nid in range(tot_nodes):
                if nid < n_nodes and feats[nid] >= 0:
                    continue
                idx = node_idx[nid]
                if idx.size > 0:
                    # Clip single leaf update for numerical stability
                    lv = float(-np.sum(g[idx]) / (np.sum(h[idx]) + l2))
                    lvals[nid] = max(-3.0, min(3.0, lv))

            # Fast recursive prediction across X
            step = _eval_single_tree(X, feats, thrs, lvals, n_nodes)
            pred += lr * step
            feat_list.append(feats)
            thr_list.append(thrs)
            leaf_list.append(lvals)

            if pred_val is not None and val_X is not None and val_y is not None:
                pred_val += lr * _eval_single_tree(val_X, feats, thrs, lvals, n_nodes)
                if loss == "logloss":
                    vloss = binary_log_loss(val_y, _sigmoid(pred_val))
                else:
                    vloss = float(np.mean((pred_val - val_y) ** 2))
                if vloss < best_val_loss - 1e-6:
                    best_val_loss = vloss
                    best_count = t_i + 1
                elif (t_i + 1 - best_count) >= 10:
                    break

        if pred_val is not None and best_count >= 2:
            feat_list = feat_list[:best_count]
            thr_list = thr_list[:best_count]
            leaf_list = leaf_list[:best_count]

        t_cnt = len(feat_list)
        return cls(
            n_trees=t_cnt,
            max_depth=max_depth,
            n_nodes=n_nodes,
            tot_nodes=tot_nodes,
            feat_idx=np.stack(feat_list, axis=0) if t_cnt else np.zeros((0, n_nodes), dtype=np.int16),
            thresh_val=np.stack(thr_list, axis=0) if t_cnt else np.zeros((0, n_nodes), dtype=np.float32),
            leaf_val=np.stack(leaf_list, axis=0) if t_cnt else np.zeros((0, tot_nodes), dtype=np.float32),
            base_score=base,
            lr=lr,
        )

    def predict_raw(self, X: np.ndarray) -> np.ndarray:
        n = X.shape[0]
        out = np.full(n, self.base_score, dtype=np.float64)
        if n == 1:
            row = X[0]
            for t in range(self.n_trees):
                nid = 0
                f_row = self.feat_idx[t]
                t_row = self.thresh_val[t]
                while nid < self.n_nodes and f_row[nid] >= 0:
                    nid = (2 * nid + 1) if row[int(f_row[nid])] <= t_row[nid] else (2 * nid + 2)
                out[0] += self.lr * float(self.leaf_val[t, nid])
            return out.astype(np.float32)

        for t in range(self.n_trees):
            out += self.lr * _eval_single_tree(X, self.feat_idx[t], self.thresh_val[t], self.leaf_val[t], self.n_nodes)
        return out.astype(np.float32)

    def predict_proba(self, X: np.ndarray) -> np.ndarray:
        return _sigmoid(self.predict_raw(X)).astype(np.float32)


def _eval_single_tree(
    X: np.ndarray,
    feats: np.ndarray,
    thrs: np.ndarray,
    lvals: np.ndarray,
    n_nodes: int,
) -> np.ndarray:
    n = X.shape[0]
    nid = np.zeros(n, dtype=np.int32)
    active = np.ones(n, dtype=bool)
    max_d = int(math.log2(n_nodes + 1))
    for _ in range(max_d):
        f = feats[nid]
        can = active & (nid < n_nodes) & (f >= 0)
        if not np.any(can):
            break
        go_left = np.zeros(n, dtype=bool)
        idx_c = np.flatnonzero(can)
        go_left[idx_c] = X[idx_c, f[idx_c]] <= thrs[nid[idx_c]]
        nid[idx_c] = np.where(go_left[idx_c], 2 * nid[idx_c] + 1, 2 * nid[idx_c] + 2)
        active = can
    return lvals[nid].astype(np.float64)


@dataclass(slots=True)
class LinearHybridModel:
    """Standardized L2-regularized Logistic + Multi-Horizon Ridge Linear Head."""

    mean: np.ndarray  # float32 (F,)
    std: np.ndarray  # float32 (F,)
    w_cls: np.ndarray  # float32 (F + 1,) symmetric bull logistic weights
    W_ret: np.ndarray  # float32 (F + 1, H) expected ATR move per horizon

    @classmethod
    def fit(
        cls,
        X: np.ndarray,
        y_sym_bin: np.ndarray,
        dec_mask: np.ndarray,
        y_delta_atr: np.ndarray,
        sample_weight: np.ndarray | None = None,
        l2_cls: float | None = None,
        l2_ret: float | None = None,
        fit_ret: bool = True,
    ) -> "LinearHybridModel":
        n, nf = X.shape
        mean = np.mean(X, axis=0, dtype=np.float64).astype(np.float32)
        std = np.maximum(1e-3, np.std(X, axis=0, dtype=np.float64)).astype(np.float32)
        Xn = np.clip((X.astype(np.float64) - mean) / std, -4.0, 4.0)
        Xb = np.hstack([Xn, np.ones((n, 1), dtype=np.float64)])

        if l2_cls is None:
            l2_cls = max(25.0, float(np.sum(dec_mask)) / 50.0)
        if l2_ret is None:
            l2_ret = max(40.0, float(n) / 30.0)

        w = np.ones(n, dtype=np.float64) if sample_weight is None else np.maximum(1e-4, np.asarray(sample_weight, dtype=np.float64))

        # 1. Newton-Raphson L2 Logistic on decisive symmetric outcomes
        X_d = Xb[dec_mask]
        y_d = y_sym_bin[dec_mask].astype(np.float64)
        w_d = w[dec_mask]
        w_vec = np.zeros(nf + 1, dtype=np.float64)
        eye_f = np.eye(nf + 1, dtype=np.float64) * l2_cls
        eye_f[-1, -1] = 1.0
        if X_d.shape[0] >= 20:
            for _ in range(6):
                p = _sigmoid(X_d @ w_vec)
                grad = X_d.T @ ((p - y_d) * w_d) + (l2_cls * w_vec)
                grad[-1] -= (l2_cls - 1.0) * w_vec[-1]
                wt = np.maximum(1e-5, p * (1.0 - p) * w_d)
                H = (X_d * wt[:, None]).T @ X_d + eye_f
                try:
                    step = np.linalg.solve(H, grad)
                except np.linalg.LinAlgError:
                    break
                w_vec -= step
                if float(np.max(np.abs(step))) < 1e-4:
                    break

        # 2. Weighted Ridge Regression for expected horizon excursions (n_samples, H)
        if fit_ret:
            sw = np.sqrt(w)[:, None]
            Xw = Xb * sw
            xtx = Xw.T @ Xw + np.eye(nf + 1, dtype=np.float64) * l2_ret
            xtx[-1, -1] -= l2_ret - 1.0
            try:
                W_ret = np.linalg.solve(xtx, Xw.T @ (np.clip(y_delta_atr, -6.0, 6.0) * sw))
            except np.linalg.LinAlgError:
                W_ret = np.linalg.pinv(xtx) @ (Xw.T @ (np.clip(y_delta_atr, -6.0, 6.0) * sw))
        else:
            W_ret = np.zeros((nf + 1, y_delta_atr.shape[1]), dtype=np.float64)

        return cls(
            mean=mean,
            std=std,
            w_cls=w_vec.astype(np.float32),
            W_ret=W_ret.astype(np.float32),
        )

    def predict_cls_logit(self, X: np.ndarray) -> np.ndarray:
        if X.shape[0] == 1:
            xn = np.clip((X[0].astype(np.float64) - self.mean) / self.std, -4.0, 4.0)
            return np.asarray([float(np.dot(xn, self.w_cls[:-1]) + self.w_cls[-1])], dtype=np.float32)
        Xn = np.clip((X.astype(np.float64) - self.mean) / self.std, -4.0, 4.0)
        Xb = np.hstack([Xn, np.ones((X.shape[0], 1), dtype=np.float64)])
        return (Xb @ self.w_cls.astype(np.float64)).astype(np.float32)

    def predict_ret(self, X: np.ndarray) -> np.ndarray:
        if X.shape[0] == 1:
            xn = np.clip((X[0].astype(np.float64) - self.mean) / self.std, -4.0, 4.0)
            return (xn @ self.W_ret[:-1] + self.W_ret[-1]).reshape(1, -1).astype(np.float32)
        Xn = np.clip((X.astype(np.float64) - self.mean) / self.std, -4.0, 4.0)
        Xb = np.hstack([Xn, np.ones((X.shape[0], 1), dtype=np.float64)])
        return (Xb @ self.W_ret.astype(np.float64)).astype(np.float32)


# Backwards-compat aliases for legacy v1 imports
BinnedStumpEnsemble = DepthTreeEnsemble
LinearBinPredictor = LinearHybridModel


@dataclass(slots=True)
class EpisodeMetrics:
    episode: int
    train_size: int
    val_size: int
    oos_brier: float
    baseline_brier: float
    oos_ece: float
    oos_accuracy: float
    oos_expectancy_r: float


@dataclass(slots=True)
class WalkForwardTrainReport:
    symbol: str
    timeframe: str
    dataset: str
    total_bars: int
    usable_samples: int
    episodes: int
    oos_brier: float
    baseline_brier: float
    oos_ece: float
    oos_log_loss: float
    oos_accuracy: float
    oos_expectancy_r: float
    accepted: bool
    reject_reason: str | None
    model_path: str | None
    duration_sec: float
    peak_rss_mb: float
    date_from: str | None = None
    date_to: str | None = None
    bull_base_rate: float = 0.5
    bear_base_rate: float = 0.5
    neutral_base_rate: float = 0.0
    pred_bull_share: float = 0.5
    session_hit_rates: dict[str, Any] = field(default_factory=dict)
    episode_curve: list[dict[str, Any]] = field(default_factory=list)


def _rss_mb() -> float:
    try:
        import psutil

        return round(psutil.Process().memory_info().rss / (1024.0 * 1024.0), 2)
    except Exception:
        return 0.0


def _aggregate_bars(bars: Sequence[Bar], target_tf: str) -> list[Bar]:
    """Resample finer bars into exact higher timeframe buckets."""
    period_ms = TF_PERIOD_MS.get(target_tf, 900_000)
    if len(bars) < 2:
        return list(bars)
    base_diffs = [bars[i].ts_ms - bars[i - 1].ts_ms for i in range(1, min(10, len(bars))) if bars[i].ts_ms > bars[i - 1].ts_ms]
    base_ms = min(base_diffs) if base_diffs else 900_000
    if period_ms <= base_ms:
        return [Bar(b.ts_ms, b.open, b.high, b.low, b.close, b.volume, target_tf) for b in bars]

    out: list[Bar] = []
    cur_k: int | None = None
    for b in bars:
        k = (b.ts_ms // period_ms) * period_ms
        if cur_k is None or k > cur_k:
            out.append(Bar(k, b.open, b.high, b.low, b.close, b.volume, target_tf))
            cur_k = k
        else:
            cur = out[-1]
            cur.high = max(cur.high, b.high)
            cur.low = min(cur.low, b.low)
            cur.close = b.close
            cur.volume += b.volume
    return out


def _select_clean_training_tail(bars: Sequence[Bar], max_bars: int) -> Sequence[Bar]:
    """Prefer high-precision non-integer bars when abundant (> 25k) instead of truncated legacy integer bars."""
    if len(bars) <= max_bars:
        return bars
    first_dec = next((i for i, b in enumerate(bars) if abs(b.close - round(b.close)) > 1e-6), None)
    if first_dec is not None and (len(bars) - first_dec) >= 25_000:
        clean = bars[first_dec:]
        return clean[-max_bars:] if len(clean) > max_bars else clean
    return bars[-max_bars:]


def save_model_artifact_v2(
    out_dir: str | Path,
    symbol: str,
    timeframe: str,
    sym_tree: DepthTreeEnsemble,
    range_tree: DepthTreeEnsemble,
    lin_head: LinearHybridModel,
    ret_trees: Sequence[DepthTreeEnsemble],
    vol_trees: Sequence[DepthTreeEnsemble],
    sym_cal: PlattCalibrator,
    range_cal: IsotonicCalibrator,
    blend_w_tree: float,
    bin_temp: float,
    report: WalkForwardTrainReport,
    sym_z_center: float = 0.0,
) -> Path:
    d = Path(out_dir)
    d.mkdir(parents=True, exist_ok=True)
    sym_u = symbol.upper()
    tf_l = timeframe.lower()
    npz_path = d / f"predictive_{sym_u}_{tf_l}.npz"
    meta_path = d / f"predictive_{sym_u}_{tf_l}.json"

    save_kwargs: dict[str, Any] = {
        "format_version": np.asarray([2], dtype=np.int32),
        "n_features": np.asarray([len(FEATURE_NAMES)], dtype=np.int32),
        "blend_w_tree": np.asarray([blend_w_tree], dtype=np.float32),
        "bin_temp": np.asarray([bin_temp], dtype=np.float32),
        # Sym classifier tree
        "sym_feat_idx": sym_tree.feat_idx,
        "sym_thresh_val": sym_tree.thresh_val,
        "sym_leaf_val": sym_tree.leaf_val,
        "sym_meta": np.asarray([sym_tree.base_score, sym_tree.lr, sym_tree.max_depth], dtype=np.float32),
        # Range/neutral classifier tree
        "rng_feat_idx": range_tree.feat_idx,
        "rng_thresh_val": range_tree.thresh_val,
        "rng_leaf_val": range_tree.leaf_val,
        "rng_meta": np.asarray([range_tree.base_score, range_tree.lr, range_tree.max_depth], dtype=np.float32),
        # Linear hybrid weights
        "lin_mean": lin_head.mean,
        "lin_std": lin_head.std,
        "lin_w_cls": lin_head.w_cls,
        "lin_W_ret": lin_head.W_ret,
        # Calibrators
        "sym_cal_coef": np.asarray([sym_cal.coef, sym_cal.intercept], dtype=np.float32),
        "sym_z_center": np.asarray([sym_z_center], dtype=np.float32),
        "rng_cal_x": range_cal.x_thresholds,
        "rng_cal_y": range_cal.y_values,
    }
    for hi, (rt, vt) in enumerate(zip(ret_trees, vol_trees)):
        save_kwargs[f"ret_{hi}_feat"] = rt.feat_idx
        save_kwargs[f"ret_{hi}_thr"] = rt.thresh_val
        save_kwargs[f"ret_{hi}_leaf"] = rt.leaf_val
        save_kwargs[f"ret_{hi}_meta"] = np.asarray([rt.base_score, rt.lr, rt.max_depth], dtype=np.float32)
        save_kwargs[f"vol_{hi}_feat"] = vt.feat_idx
        save_kwargs[f"vol_{hi}_thr"] = vt.thresh_val
        save_kwargs[f"vol_{hi}_leaf"] = vt.leaf_val
        save_kwargs[f"vol_{hi}_meta"] = np.asarray([vt.base_score, vt.lr, vt.max_depth], dtype=np.float32)

    np.savez(npz_path, **save_kwargs)

    meta = asdict(report)
    meta["format_version"] = 2
    meta["feature_names"] = list(FEATURE_NAMES)
    meta["horizons"] = list(DEFAULT_HORIZONS)
    meta["num_bins"] = NUM_PRICE_BINS
    meta["bin_temp"] = bin_temp
    meta["saved_utc"] = int(time.time())
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return npz_path


def run_walkforward_training(
    bars: Sequence[Bar],
    symbol: str = "XAUUSD",
    timeframe: str = "15m",
    dataset_label: str = "in_memory",
    events: Sequence[EconomicEvent] | None = None,
    macro_series: Sequence[dict[str, Any]] | None = None,
    episodes: int = 100,
    embargo_bars: int = 24,
    n_trees: int = 28,
    out_dir: str | Path = "storage/models",
    max_bars: int = 180_000,
    progress_cb: Callable[[int, int, str], None] | None = None,
    force_accept: bool = False,
    session_hit_rates: dict[str, Any] | None = None,
) -> WalkForwardTrainReport:
    """Run 100-episode purged & embargoed Walk-Forward training across full 2021->Now history."""
    t0 = time.monotonic()
    peak_rss = _rss_mb()

    bars = _select_clean_training_tail(bars, max_bars)

    if progress_cb:
        progress_cb(0, episodes, "Extracting causal zero-lookahead features...")
    frame = extract_features(bars, symbol=symbol, events=events, macro_series=macro_series)
    ds: LabeledDataset = build_labels(bars, frame, tb_horizon=16, tp_atr=1.5, sl_atr=1.0, sym_atr=1.2)
    peak_rss = max(peak_rss, _rss_mb())

    n_samples = len(ds.y_dir)
    min_train = max(120, n_samples // 5)
    if n_samples < min_train + episodes:
        return WalkForwardTrainReport(
            symbol=symbol.upper(),
            timeframe=timeframe,
            dataset=dataset_label,
            total_bars=len(bars),
            usable_samples=n_samples,
            episodes=0,
            oos_brier=0.25,
            baseline_brier=0.25,
            oos_ece=0.0,
            oos_log_loss=0.693,
            oos_accuracy=0.0,
            oos_expectancy_r=0.0,
            accepted=False,
            reject_reason=f"INSUFFICIENT_SAMPLES:{n_samples}",
            model_path=None,
            duration_sec=round(time.monotonic() - t0, 2),
            peak_rss_mb=peak_rss,
        )

    prev_meta_path = Path(out_dir) / f"predictive_{symbol.upper()}_{timeframe.lower()}.json"
    prev_brier: float | None = None
    if prev_meta_path.exists():
        try:
            prev_meta = json.loads(prev_meta_path.read_text(encoding="utf-8"))
            if prev_meta.get("accepted") and isinstance(prev_meta.get("oos_brier"), (int, float)):
                # Only enforce prior Brier gate within same v2 unbiased symmetric schema
                if int(prev_meta.get("format_version", 1)) == 2:
                    prev_brier = float(prev_meta["oos_brier"])
        except Exception:
            prev_brier = None

    # Mild exponential recency weighting preserves 2021-2023 experience while favoring recent structure
    age_norm = np.linspace(0.0, 1.0, n_samples, dtype=np.float32)
    recency_w = (0.55 + 0.45 * np.power(age_norm, 1.5)).astype(np.float32)
    sample_weights = recency_w.copy()
    from datetime import datetime as _dt, timezone as _tz
    date_from_s = _dt.fromtimestamp(int(ds.ts_ms[0]) / 1000.0, tz=_tz.utc).strftime("%Y-%m-%d") if n_samples else None
    date_to_s = _dt.fromtimestamp(int(ds.ts_ms[-1]) / 1000.0, tz=_tz.utc).strftime("%Y-%m-%d") if n_samples else None
    bounds = np.linspace(min_train, n_samples, episodes + 1, dtype=np.int32)

    y_sym = ds.y_sym_dir
    y_sym_bin = (y_sym == 1).astype(np.float32)
    y_dec_mask = y_sym != 0
    end_pos_all = np.maximum(ds.label_end_pos, ds.y_sym_end)

    oos_tree_logits: list[np.ndarray] = []
    oos_lin_logits: list[np.ndarray] = []
    oos_indices: list[np.ndarray] = []
    ep_curve: list[dict[str, Any]] = []
    blend_w_tree = 0.55

    for ep in range(episodes):
        val_start = int(bounds[ep])
        val_end = int(bounds[ep + 1])
        if val_end <= val_start:
            continue

        val_first_bar = int(ds.bar_indices[val_start])
        cutoff_bar = val_first_bar - embargo_bars
        tr_mask = (ds.bar_indices[:val_start] < cutoff_bar) & (end_pos_all[:val_start] < cutoff_bar)
        tr_idx = np.flatnonzero(tr_mask)
        if tr_idx.size < 80:
            continue

        if tr_idx.size > 18_000:
            tr_idx = tr_idx[-18_000:]

        X_tr = ds.X[tr_idx]
        w_tr = sample_weights[tr_idx]
        dec_tr = y_dec_mask[tr_idx]
        if int(np.sum(dec_tr)) < 40:
            continue

        w_tr_bal = _balance_binary_weights(y_sym_bin[tr_idx][dec_tr], w_tr[dec_tr])
        m_tree = DepthTreeEnsemble.fit(
            X_tr[dec_tr],
            y_sym_bin[tr_idx][dec_tr],
            sample_weight=w_tr_bal,
            n_trees=max(8, min(n_trees, 14)),
            max_depth=2,
            lr=0.05,
            colsample=0.55,
            seed=100 + ep,
        )
        w_lin_bal = w_tr.copy()
        w_lin_bal[dec_tr] = w_tr_bal
        m_lin = LinearHybridModel.fit(
            X_tr,
            y_sym_bin[tr_idx],
            dec_tr,
            ds.y_delta_atr[tr_idx],
            sample_weight=w_lin_bal,
            fit_ret=False,
        )

        val_slice = slice(val_start, val_end)
        X_val = ds.X[val_slice]
        zt_val = m_tree.predict_raw(X_val)
        zl_val = m_lin.predict_cls_logit(X_val)
        p_val = _sigmoid(blend_w_tree * zt_val + (1.0 - blend_w_tree) * zl_val)

        dec_val = y_dec_mask[val_slice]
        if np.any(dec_val):
            y_v = y_sym_bin[val_slice][dec_val]
            pv_d = p_val[dec_val]
            prior_ep = float(np.mean(y_sym_bin[tr_idx][dec_tr]))
            base_b_ep = binary_brier_score(y_v, np.full_like(y_v, prior_ep))
            ep_brier = binary_brier_score(y_v, pv_d)
            ep_ece = expected_calibration_error(y_v, pv_d)
            pred_d = np.where(pv_d >= 0.5, 1, -1)
            true_d = y_sym[val_slice][dec_val]
            ep_acc = float(np.mean(pred_d == true_d))
            ep_exp = float(np.mean(np.where(pred_d == true_d, 1.2, -1.2)))
        else:
            base_b_ep, ep_brier, ep_ece, ep_acc, ep_exp = 0.25, 0.25, 0.0, 0.5, 0.0

        # Error-driven reweighting emphasizing regime shifts & news windows
        err_val = np.where(dec_val, np.abs(y_sym_bin[val_slice] - p_val), 0.25)
        news_pen = np.where(ds.news_blocked[val_slice], 0.30, 0.0)
        reg_shift = np.zeros(val_end - val_start, dtype=np.float32)
        for kv in range(1, val_end - val_start):
            if ds.regimes[val_start + kv] != ds.regimes[val_start + kv - 1]:
                reg_shift[kv] = 0.30
        sample_weights[val_slice] = (np.clip(1.0 + 1.2 * err_val + news_pen + reg_shift, 1.0, 2.5) * recency_w[val_slice]).astype(np.float32)

        oos_tree_logits.append(zt_val)
        oos_lin_logits.append(zl_val)
        oos_indices.append(np.arange(val_start, val_end, dtype=np.int32))
        ep_curve.append({
            "episode": ep + 1,
            "train_size": int(tr_idx.size),
            "val_size": int(val_end - val_start),
            "oos_brier": round(ep_brier, 5),
            "baseline_brier": round(base_b_ep, 5),
            "oos_ece": round(ep_ece, 5),
            "oos_accuracy": round(ep_acc, 4),
            "oos_expectancy_r": round(ep_exp, 4),
        })

        if progress_cb and ((ep + 1) % 10 == 0 or ep + 1 == episodes):
            progress_cb(ep + 1, episodes, f"Episode {ep + 1}/{episodes} · OOS Brier={ep_brier:.4f}")
        peak_rss = max(peak_rss, _rss_mb())

    if not oos_indices:
        return WalkForwardTrainReport(
            symbol=symbol.upper(),
            timeframe=timeframe,
            dataset=dataset_label,
            total_bars=len(bars),
            usable_samples=n_samples,
            episodes=0,
            oos_brier=0.25,
            baseline_brier=0.25,
            oos_ece=0.0,
            oos_log_loss=0.693,
            oos_accuracy=0.0,
            oos_expectancy_r=0.0,
            accepted=False,
            reject_reason="NO_VALID_EPISODES",
            model_path=None,
            duration_sec=round(time.monotonic() - t0, 2),
            peak_rss_mb=peak_rss,
        )

    idx_oos = np.concatenate(oos_indices)
    zt_oos = np.concatenate(oos_tree_logits)
    zl_oos = np.concatenate(oos_lin_logits)

    dec_oos = y_dec_mask[idx_oos]
    idx_dec = idx_oos[dec_oos]
    if idx_dec.size < 40:
        idx_dec = idx_oos
        y_dec_eval_all = y_sym_bin[idx_oos]
        z_dec = blend_w_tree * zt_oos + (1.0 - blend_w_tree) * zl_oos
    else:
        y_dec_eval_all = y_sym_bin[idx_dec]
        z_dec = (blend_w_tree * zt_oos + (1.0 - blend_w_tree) * zl_oos)[dec_oos]

    # Tune optimal tree/linear blend & chronological OOS Platt calibration on first half -> test on blind second half
    split_cal = max(20, z_dec.size // 2)
    if np.sum(dec_oos) >= 40:
        zt_dec, zl_dec = zt_oos[dec_oos], zl_oos[dec_oos]
    else:
        zt_dec, zl_dec = zt_oos, zl_oos

    best_w = blend_w_tree
    best_b_cal = float("inf")
    for w_cand in (0.0, 0.35, 0.55, 0.75, 1.0):
        z_c = w_cand * zt_dec[:split_cal] + (1.0 - w_cand) * zl_dec[:split_cal]
        cal_tmp = PlattCalibrator.fit(_sigmoid(z_c), y_dec_eval_all[:split_cal], l2=0.5)
        p_tmp = cal_tmp.predict(_sigmoid(z_c))
        b_tmp = binary_brier_score(y_dec_eval_all[:split_cal], p_tmp)
        if b_tmp < best_b_cal:
            best_b_cal = b_tmp
            best_w = w_cand
    blend_w_tree = best_w

    z_dec = blend_w_tree * zt_dec + (1.0 - blend_w_tree) * zl_dec
    # Zero-center logits against first-half median so secular bull drift cannot lock 100% of predictions to one side
    z_center = float(np.median(z_dec[:split_cal]))
    z_dec_c = z_dec - z_center
    sym_cal_half = PlattCalibrator.fit(_sigmoid(z_dec_c[:split_cal]), y_dec_eval_all[:split_cal], l2=0.5)
    p_eval_raw = sym_cal_half.predict(_sigmoid(z_dec_c[split_cal:]))
    # Re-center evaluated probabilities onto balanced decision threshold for unbiased directional diagnostics
    p_eval_center = float(np.median(sym_cal_half.predict(_sigmoid(z_dec_c[:split_cal]))))
    p_eval = np.clip(p_eval_raw - (p_eval_center - 0.5), 0.02, 0.98)
    y_eval = y_dec_eval_all[split_cal:]

    p_prior = float(np.mean(y_dec_eval_all[:split_cal]))
    baseline_brier = binary_brier_score(y_eval, np.full_like(y_eval, p_prior))
    oos_brier = binary_brier_score(y_eval, p_eval_raw)
    oos_ece = expected_calibration_error(y_eval, p_eval_raw)
    oos_ll = binary_log_loss(y_eval, p_eval_raw)

    # Report decisive high-confidence edge accuracy on balanced centered scores
    conf_mask = np.abs(p_eval - 0.5) >= 0.03
    use_m = conf_mask if int(np.sum(conf_mask)) >= 40 else np.ones(len(y_eval), dtype=bool)
    pred_eval = (p_eval[use_m] >= 0.5).astype(np.float32)
    oos_acc = float(np.mean(pred_eval == y_eval[use_m]))
    oos_exp = float(np.mean(np.where(pred_eval == y_eval[use_m], 1.2, -1.2)))

    pred_bull_share = float(np.mean(pred_eval == 1.0)) if len(pred_eval) else 0.5
    bull_base = float(np.mean(y_sym == 1)) if n_samples else 0.5
    bear_base = float(np.mean(y_sym == -1)) if n_samples else 0.5
    neut_base = float(np.mean(y_sym == 0)) if n_samples else 0.0

    # Store balanced-zero-centered Platt calibrator so score=0.5 (median logit) maps EXACTLY to p=0.500
    z_center_full = float(np.median(z_dec))
    sym_cal_full = PlattCalibrator.fit(_sigmoid(z_dec - z_center_full), y_dec_eval_all, l2=0.5)
    # Center intercept at -0.5 * coef so sigmoid(coef * 0.5 + intercept) == 0.5 (NOT intercept=0.0 which forced 76.6%!)
    sym_cal_full = PlattCalibrator(coef=float(sym_cal_full.coef), intercept=-0.5 * float(sym_cal_full.coef))

    reject_reason: str | None = None
    accepted = True
    if not force_accept:
        if pred_bull_share < 0.18 or pred_bull_share > 0.82:
            accepted = False
            reject_reason = f"ONE_SIDED_BIAS_GATE:bull_share={pred_bull_share:.2%}"
        elif oos_brier >= baseline_brier or oos_brier >= 0.255:
            accepted = False
            reject_reason = f"BRIER_NOT_BETTER_THAN_BASELINE:{oos_brier:.5f}>={min(baseline_brier, 0.255):.5f}"
        elif prev_brier is not None and oos_brier > prev_brier + 0.005:
            accepted = False
            reject_reason = f"WORSE_THAN_PREV_MODEL:{oos_brier:.5f}>{prev_brier:.5f}"

    # Final deployment fit uses full 2021->Now history (up to 160k bars) with recency decay & chronological early stopping
    final_end = max(120, n_samples - embargo_bars)
    final_start = max(0, final_end - 160_000)
    span_len = final_end - final_start
    es_split = final_start + max(80, int(span_len * 0.78))
    tr_sl = slice(final_start, max(final_start + 80, es_split - embargo_bars))
    va_sl = slice(es_split, final_end)

    X_f = ds.X[tr_sl]
    w_f = sample_weights[tr_sl]
    dec_f = y_dec_mask[tr_sl]
    X_v = ds.X[va_sl]
    dec_v = y_dec_mask[va_sl]

    w_f_bal = _balance_binary_weights(y_sym_bin[tr_sl][dec_f], w_f[dec_f]) if np.any(dec_f) else w_f
    final_sym_tree = DepthTreeEnsemble.fit(
        X_f[dec_f] if np.any(dec_f) else X_f,
        y_sym_bin[tr_sl][dec_f] if np.any(dec_f) else y_sym_bin[tr_sl],
        sample_weight=w_f_bal,
        n_trees=max(16, n_trees),
        max_depth=3,
        lr=0.04,
        val_X=X_v[dec_v] if np.any(dec_v) else None,
        val_y=y_sym_bin[va_sl][dec_v] if np.any(dec_v) else None,
        seed=7,
    )

    # Precompute shared quantile bins once for final ensemble heads (range + 6 horizon mean/vol heads)
    q_probs_f = np.linspace(0.0, 1.0, 17)[1:-1]
    q_step_f = max(1, X_f.shape[0] // 1500)
    edges_f = np.quantile(X_f[::q_step_f], q_probs_f, axis=0).T.astype(np.float32)
    Xq_f = np.empty(X_f.shape, dtype=np.uint8)
    for fi in range(X_f.shape[1]):
        Xq_f[:, fi] = np.searchsorted(edges_f[fi], X_f[:, fi], side="right").astype(np.uint8)
    shared_q_f = (edges_f, Xq_f)

    y_rng_tr = (ds.y_sym_dir[tr_sl] == 0).astype(np.float32)
    y_rng_va = (ds.y_sym_dir[va_sl] == 0).astype(np.float32)
    final_range_tree = DepthTreeEnsemble.fit(
        X_f,
        y_rng_tr,
        sample_weight=w_f,
        n_trees=20,
        max_depth=2,
        lr=0.05,
        val_X=X_v if X_v.shape[0] >= 20 else None,
        val_y=y_rng_va if X_v.shape[0] >= 20 else None,
        seed=13,
        precomputed_q=shared_q_f,
    )
    if X_v.shape[0] >= 20:
        range_cal = IsotonicCalibrator.fit(final_range_tree.predict_proba(X_v), y_rng_va)
    else:
        range_cal = IsotonicCalibrator.fit(final_range_tree.predict_proba(X_f), y_rng_tr)

    w_all_bal = sample_weights[final_start:final_end].copy()
    dec_all_f = y_dec_mask[final_start:final_end]
    if np.any(dec_all_f):
        w_all_bal[dec_all_f] = _balance_binary_weights(y_sym_bin[final_start:final_end][dec_all_f], w_all_bal[dec_all_f])
    final_lin = LinearHybridModel.fit(
        ds.X[final_start:final_end],
        y_sym_bin[final_start:final_end],
        dec_all_f,
        ds.y_delta_atr[final_start:final_end],
        sample_weight=w_all_bal,
    )

    # Multi-horizon conditional return & volatility models across H=6
    ret_trees: list[DepthTreeEnsemble] = []
    vol_trees: list[DepthTreeEnsemble] = []
    val_means = np.zeros((X_v.shape[0], len(DEFAULT_HORIZONS)), dtype=np.float64)
    val_vols = np.ones((X_v.shape[0], len(DEFAULT_HORIZONS)), dtype=np.float64)

    lin_ret_tr = final_lin.predict_ret(X_f)
    lin_ret_va = final_lin.predict_ret(X_v) if X_v.shape[0] > 0 else np.zeros((0, len(DEFAULT_HORIZONS)))

    for hi in range(len(DEFAULT_HORIZONS)):
        yt_h = ds.y_delta_atr[tr_sl, hi]
        yv_h = ds.y_delta_atr[va_sl, hi]
        rt = DepthTreeEnsemble.fit(
            X_f,
            yt_h,
            sample_weight=w_f,
            n_trees=22,
            max_depth=3,
            lr=0.05,
            loss="huber",
            val_X=X_v if X_v.shape[0] >= 20 else None,
            val_y=yv_h if X_v.shape[0] >= 20 else None,
            seed=100 + hi,
            precomputed_q=shared_q_f,
        )
        ret_trees.append(rt)

        mu_tr = 0.5 * rt.predict_raw(X_f) + 0.5 * lin_ret_tr[:, hi]
        res_tr = np.maximum(0.05, np.abs(yt_h - mu_tr) * 1.253)  # Gaussian MAD->sigma scale
        if X_v.shape[0] >= 20:
            mu_va = 0.5 * rt.predict_raw(X_v) + 0.5 * lin_ret_va[:, hi]
            res_va = np.maximum(0.05, np.abs(yv_h - mu_va) * 1.253)
            val_means[:, hi] = mu_va
        else:
            res_va = None

        vt = DepthTreeEnsemble.fit(
            X_f,
            res_tr,
            sample_weight=w_f,
            n_trees=28,
            max_depth=3,
            lr=0.055,
            loss="huber",
            val_X=X_v if res_va is not None else None,
            val_y=res_va,
            seed=200 + hi,
            precomputed_q=shared_q_f,
        )
        vol_trees.append(vt)
        if X_v.shape[0] >= 20:
            val_vols[:, hi] = np.clip(vt.predict_raw(X_v), 0.25, 4.0)

    # Fit OOS bin temperature minimizing distributional NLL on unseen validation window
    bin_temp = 1.0
    if X_v.shape[0] >= 40:
        z_val = blend_w_tree * final_sym_tree.predict_raw(X_v) + (1.0 - blend_w_tree) * final_lin.predict_cls_logit(X_v)
        pb_val = sym_cal_full.predict(_sigmoid(z_val))
        pn_val = range_cal.predict(final_range_tree.predict_proba(X_v))
        best_nll = float("inf")
        step_sub = max(1, X_v.shape[0] // 800)
        sub_idx = np.arange(0, X_v.shape[0], step_sub)
        for t_cand in (0.75, 0.9, 1.0, 1.15, 1.35, 1.6):
            nll_acc = 0.0
            for j in sub_idx:
                bp = synthesize_horizon_bin_probs(
                    float(pb_val[j]),
                    float(1.0 - pb_val[j]),
                    float(pn_val[j]),
                    val_means[j],
                    val_vols[j],
                    temperature=t_cand,
                )
                nll_acc -= float(np.sum(np.log(np.clip(bp[np.arange(len(DEFAULT_HORIZONS)), ds.y_bins[va_sl.start + j]], 1e-6, 1.0))))
            if nll_acc < best_nll:
                best_nll = nll_acc
                bin_temp = t_cand

    report = WalkForwardTrainReport(
        symbol=symbol.upper(),
        timeframe=timeframe,
        dataset=dataset_label,
        total_bars=len(bars),
        usable_samples=n_samples,
        episodes=len(ep_curve),
        oos_brier=round(oos_brier, 5),
        baseline_brier=round(baseline_brier, 5),
        oos_ece=round(oos_ece, 5),
        oos_log_loss=round(oos_ll, 5),
        oos_accuracy=round(oos_acc, 4),
        oos_expectancy_r=round(oos_exp, 4),
        accepted=accepted,
        reject_reason=reject_reason,
        model_path=None,
        duration_sec=round(time.monotonic() - t0, 2),
        peak_rss_mb=max(peak_rss, _rss_mb()),
        date_from=date_from_s,
        date_to=date_to_s,
        bull_base_rate=round(bull_base, 4),
        bear_base_rate=round(bear_base, 4),
        neutral_base_rate=round(neut_base, 4),
        pred_bull_share=round(pred_bull_share, 4),
        session_hit_rates=dict(session_hit_rates or {}),
        episode_curve=ep_curve,
    )

    if accepted:
        saved = save_model_artifact_v2(
            out_dir=out_dir,
            symbol=symbol,
            timeframe=timeframe,
            sym_tree=final_sym_tree,
            range_tree=final_range_tree,
            lin_head=final_lin,
            ret_trees=ret_trees,
            vol_trees=vol_trees,
            sym_cal=sym_cal_full,
            range_cal=range_cal,
            blend_w_tree=blend_w_tree,
            bin_temp=bin_temp,
            report=report,
            sym_z_center=z_center_full,
        )
        report.model_path = str(saved)

    gc.collect()
    return report


async def run_training_subprocess(
    symbol: str = "XAUUSD",
    timeframe: str = "15m",
    db_path: str | None = None,
    out_dir: str = "storage/models",
    episodes: int = 100,
    csv_path: str | None = None,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """Run 100-episode training in an isolated subprocess so RAM is 100% freed on completion."""
    cmd = [
        sys.executable,
        "-m",
        "predictive_engine.trainer_walkforward",
        "--symbol",
        symbol.upper(),
        "--tf",
        timeframe,
        "--episodes",
        str(episodes),
        "--out-dir",
        out_dir,
    ]
    if csv_path:
        cmd.extend(["--csv", csv_path])
    if db_path:
        cmd.extend(["--db", db_path])

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    last_report: dict[str, Any] = {}
    assert proc.stdout is not None
    while True:
        raw = await proc.stdout.readline()
        if not raw:
            break
        line = raw.decode("utf-8", errors="replace").strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
            if msg.get("type") == "progress" and progress_cb:
                progress_cb(int(msg.get("episode", 0)), int(msg.get("episodes", episodes)), str(msg.get("message", "")))
            elif msg.get("type") == "result":
                last_report = dict(msg.get("report") or {})
        except json.JSONDecodeError:
            continue

    stderr_bytes = await proc.stderr.read() if proc.stderr else b""
    rc = await proc.wait()
    if rc != 0:
        err_txt = stderr_bytes.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Training subprocess exited with {rc}: {err_txt[-400:]}")
    return last_report


def main() -> int:
    parser = argparse.ArgumentParser(description="Run 100-Episode Walk-Forward Predictive Training")
    parser.add_argument("--symbol", default="XAUUSD")
    parser.add_argument("--tf", default="15m")
    parser.add_argument("--csv", default=None)
    parser.add_argument("--db", default=None)
    parser.add_argument("--episodes", type=int, default=100)
    parser.add_argument("--out-dir", default="storage/models")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    src = Path(args.csv) if args.csv else resolve_historical_csv()
    if not src.exists():
        print(json.dumps({"type": "error", "error": f"Dataset not found: {src}"}), flush=True)
        return 2

    raw_bars = load_ohlcv_csv(src, tf="15m")
    bars = _aggregate_bars(raw_bars, args.tf) if args.tf != "15m" else raw_bars

    def _emit(ep: int, tot: int, msg: str) -> None:
        print(json.dumps({"type": "progress", "episode": ep, "episodes": tot, "message": msg}), flush=True)

    rep = run_walkforward_training(
        bars=bars,
        symbol=args.symbol,
        timeframe=args.tf,
        dataset_label=str(src),
        episodes=args.episodes,
        out_dir=args.out_dir,
        progress_cb=_emit,
        force_accept=args.force,
    )

    rep_dict = asdict(rep)
    if args.db:
        from storage import quant_repo
        from storage.db import Database

        db = Database(args.db)
        db.init_schema()
        try:
            quant_repo.insert_predictive_training_run(db, rep_dict)
        finally:
            db.close()

    print(json.dumps({"type": "result", "report": rep_dict}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
