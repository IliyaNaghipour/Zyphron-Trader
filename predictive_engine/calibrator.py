"""Pure-NumPy probability calibration (Isotonic PAVA, Platt Scaling, Temperature Scaling) & Brier/ECE metrics."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np


def _clip_probs(p: np.ndarray, eps: float = 1e-4) -> np.ndarray:
    return np.clip(np.asarray(p, dtype=np.float64), eps, 1.0 - eps)


def binary_brier_score(y_true: np.ndarray, p_pred: np.ndarray) -> float:
    """Mean squared probability error for binary labels in {0, 1}."""
    yt = np.asarray(y_true, dtype=np.float64)
    pp = np.asarray(p_pred, dtype=np.float64)
    if yt.size == 0:
        return 0.25
    return float(np.mean((pp - yt) ** 2))


def binary_log_loss(y_true: np.ndarray, p_pred: np.ndarray) -> float:
    yt = np.asarray(y_true, dtype=np.float64)
    pp = _clip_probs(p_pred, 1e-6)
    if yt.size == 0:
        return math.log(2.0)
    return float(-np.mean(yt * np.log(pp) + (1.0 - yt) * np.log(1.0 - pp)))


def expected_calibration_error(y_true: np.ndarray, p_pred: np.ndarray, n_bins: int = 10) -> float:
    """Compute Expected Calibration Error (ECE) across equal-width probability bins."""
    yt = np.asarray(y_true, dtype=np.float64)
    pp = np.clip(np.asarray(p_pred, dtype=np.float64), 0.0, 1.0)
    if yt.size == 0:
        return 0.0
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    n = float(yt.size)
    for i in range(n_bins):
        lo, hi = edges[i], edges[i + 1]
        if i == n_bins - 1:
            mask = (pp >= lo) & (pp <= hi)
        else:
            mask = (pp >= lo) & (pp < hi)
        cnt = int(np.sum(mask))
        if cnt == 0:
            continue
        acc = float(np.mean(yt[mask]))
        conf = float(np.mean(pp[mask]))
        ece += (cnt / n) * abs(acc - conf)
    return float(ece)


@dataclass(slots=True)
class IsotonicCalibrator:
    """Pool Adjacent Violators Algorithm (PAVA) monotonic probability calibrator."""

    x_thresholds: np.ndarray  # float32 sorted anchors
    y_values: np.ndarray  # float32 calibrated probs in [0.01, 0.99]

    @classmethod
    def fit(
        cls,
        scores: np.ndarray,
        y_true: np.ndarray,
        sample_weight: np.ndarray | None = None,
        min_prob: float = 0.01,
        max_prob: float = 0.99,
    ) -> "IsotonicCalibrator":
        s = np.asarray(scores, dtype=np.float64)
        y = np.asarray(y_true, dtype=np.float64)
        w = np.ones_like(y) if sample_weight is None else np.maximum(1e-6, np.asarray(sample_weight, dtype=np.float64))

        if s.size < 4 or float(np.std(s)) < 1e-9:
            prior = float(np.clip(np.average(y, weights=w) if y.size else 0.5, min_prob, max_prob))
            return cls(
                x_thresholds=np.asarray([0.0, 1.0], dtype=np.float32),
                y_values=np.asarray([prior, prior], dtype=np.float32),
            )

        order = np.argsort(s, kind="mergesort")
        s_sorted = s[order]
        y_sorted = y[order]
        w_sorted = w[order]

        # Collapse identical x values first so PAVA stays strictly well-defined
        uniq_x, idx_start, counts = np.unique(s_sorted, return_index=True, return_counts=True)
        ux_len = uniq_x.size
        uy = np.empty(ux_len, dtype=np.float64)
        uw = np.empty(ux_len, dtype=np.float64)
        for k in range(ux_len):
            a = int(idx_start[k])
            b = a + int(counts[k])
            wk = float(np.sum(w_sorted[a:b]))
            uw[k] = wk
            uy[k] = float(np.sum(w_sorted[a:b] * y_sorted[a:b]) / wk)

        # PAVA stack of blocks: [sum_wy, sum_w, min_x, max_x]
        blocks: list[list[float]] = []
        for k in range(ux_len):
            blocks.append([uy[k] * uw[k], uw[k], float(uniq_x[k]), float(uniq_x[k])])
            while len(blocks) >= 2:
                m_prev = blocks[-2][0] / blocks[-2][1]
                m_curr = blocks[-1][0] / blocks[-1][1]
                if m_prev <= m_curr:
                    break
                b_last = blocks.pop()
                blocks[-1][0] += b_last[0]
                blocks[-1][1] += b_last[1]
                blocks[-1][3] = b_last[3]

        xs: list[float] = []
        ys: list[float] = []
        for b in blocks:
            prob = float(np.clip(b[0] / b[1], min_prob, max_prob))
            xs.append(b[2])
            ys.append(prob)
            if b[3] > b[2]:
                xs.append(b[3])
                ys.append(prob)

        return cls(
            x_thresholds=np.asarray(xs, dtype=np.float32),
            y_values=np.asarray(ys, dtype=np.float32),
        )

    def predict(self, scores: np.ndarray) -> np.ndarray:
        s = np.asarray(scores, dtype=np.float64)
        if self.x_thresholds.size == 0:
            return np.full(s.shape, 0.5, dtype=np.float32)
        out = np.interp(s, self.x_thresholds.astype(np.float64), self.y_values.astype(np.float64))
        return np.clip(out, 0.01, 0.99).astype(np.float32)

    def to_dict(self) -> dict[str, Any]:
        return {
            "x_thresholds": [float(v) for v in self.x_thresholds.tolist()],
            "y_values": [float(v) for v in self.y_values.tolist()],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "IsotonicCalibrator":
        return cls(
            x_thresholds=np.asarray(d.get("x_thresholds", [0.0, 1.0]), dtype=np.float32),
            y_values=np.asarray(d.get("y_values", [0.5, 0.5]), dtype=np.float32),
        )


@dataclass(slots=True)
class PlattCalibrator:
    """1D regularized logistic calibration: sigmoid(coef * score + intercept)."""

    coef: float = 1.0
    intercept: float = 0.0

    @classmethod
    def fit(cls, scores: np.ndarray, y_true: np.ndarray, l2: float = 1e-2, max_iter: int = 25) -> "PlattCalibrator":
        x = np.asarray(scores, dtype=np.float64)
        y = np.asarray(y_true, dtype=np.float64)
        if x.size < 4 or float(np.std(x)) < 1e-9:
            prior = float(np.clip(np.mean(y) if y.size else 0.5, 0.01, 0.99))
            return cls(coef=0.0, intercept=math.log(prior / (1.0 - prior)))

        # Target smoothing prevents extreme logits on finite samples
        n_pos = float(np.sum(y > 0.5))
        n_neg = float(y.size - n_pos)
        t_pos = (n_pos + 1.0) / (n_pos + 2.0)
        t_neg = 1.0 / (n_neg + 2.0)
        t = np.where(y > 0.5, t_pos, t_neg)

        a = 1.0
        b = 0.0
        for _ in range(max_iter):
            z = np.clip(a * x + b, -30.0, 30.0)
            p = 1.0 / (1.0 + np.exp(-z))
            w = np.maximum(1e-6, p * (1.0 - p))
            g_a = float(np.sum((p - t) * x)) + l2 * a
            g_b = float(np.sum(p - t)) + l2 * b
            h_aa = float(np.sum(w * x * x)) + l2
            h_ab = float(np.sum(w * x))
            h_bb = float(np.sum(w)) + l2
            det = h_aa * h_bb - h_ab * h_ab
            if abs(det) < 1e-12:
                break
            da = (h_bb * g_a - h_ab * g_b) / det
            db = (-h_ab * g_a + h_aa * g_b) / det
            a -= da
            b -= db
            if abs(da) < 1e-6 and abs(db) < 1e-6:
                break
        return cls(coef=float(a), intercept=float(b))

    def predict(self, scores: np.ndarray) -> np.ndarray:
        z = np.clip(self.coef * np.asarray(scores, dtype=np.float64) + self.intercept, -30.0, 30.0)
        p = 1.0 / (1.0 + np.exp(-z))
        return np.clip(p, 0.01, 0.99).astype(np.float32)


def softmax_2d(logits: np.ndarray, temperature: float = 1.0) -> np.ndarray:
    """Numerically stable row-wise softmax."""
    z = np.asarray(logits, dtype=np.float64) / max(0.05, float(temperature))
    z = z - np.max(z, axis=-1, keepdims=True)
    ez = np.exp(np.clip(z, -40.0, 40.0))
    denom = np.sum(ez, axis=-1, keepdims=True)
    return (ez / np.maximum(1e-12, denom)).astype(np.float32)


def fit_temperature(logits: np.ndarray, y_bins: np.ndarray) -> float:
    """Fit scalar temperature T in [0.5, 4.0] minimizing OOS categorical NLL."""
    if logits.shape[0] < 10:
        return 1.0
    best_t = 1.0
    best_nll = float("inf")
    row_idx = np.arange(logits.shape[0])
    for t in np.linspace(0.5, 4.0, 36):
        probs = softmax_2d(logits, float(t))
        p_true = np.clip(probs[row_idx, y_bins], 1e-7, 1.0)
        nll = float(-np.mean(np.log(p_true)))
        if nll < best_nll:
            best_nll = nll
            best_t = float(t)
    return round(best_t, 3)
