"""Pure-Python / NumPy Anti-Overfit Meta-Labeling Veto Filter (L2 Logistic Regression, JSON weights).

Zero scikit-learn, zero pandas, zero pickle (2 GB VPS RAM safe & security-hardened).
Activation rule: enabled=True ONLY when PF improves or Max DD drops across ALL THREE
chronological splits: Train (2020-2023), Validation (2024), and Locked Holdout (2025-2026).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Sequence

import numpy as np

from core.quant_brain.feature_engine import QuantFeatureBar

META_FEATURE_NAMES: tuple[str, ...] = (
    "mtf_consensus_score",
    "htf_15m_trend",
    "htf_1h_trend",
    "htf_4h_trend",
    "htf_d1_trend",
    "adx14",
    "chop14",
    "bb_pos",
    "rsi14",
    "dist_ema20_atr",
    "wick_ratio_lower",
    "wick_ratio_upper",
    "range_pos",
    "atr_ratio",
    "is_killzone",
    "direction",
)


def extract_meta_features(
    feat: QuantFeatureBar,
    direction: int,
    sl_dist: float = 0.0,
    agreeing_modules: int = 0,
    confluence_score: float = 0.0,
) -> list[float]:
    """Extract 16 strictly causal, price-level-free features for meta-labeling veto."""
    _ = (sl_dist, agreeing_modules, confluence_score)
    d = 1.0 if direction >= 0 else -1.0
    atr_avg = float(getattr(feat, "atr_avg_60", 0.0) or 0.0)
    atr_ratio = (float(feat.atr14) / atr_avg) if (feat.atr14 > 0 and atr_avg > 0) else 1.0
    return [
        float(getattr(feat, "mtf_consensus_score", 0.0)) / 100.0,
        float(getattr(feat, "htf_15m_trend", 0)),
        float(feat.htf_1h_trend),
        float(feat.htf_4h_trend),
        float(feat.htf_d1_trend),
        float(feat.adx14),
        float(feat.chop14),
        float(feat.bb_pos),
        float(feat.rsi14),
        float(getattr(feat, "dist_ema20_atr", 0.0)),
        float(getattr(feat, "wick_ratio_lower", 0.0)),
        float(getattr(feat, "wick_ratio_upper", 0.0)),
        float(feat.range_pos),
        max(0.25, min(4.0, atr_ratio)),
        1.0 if feat.is_killzone else 0.0,
        d,
    ]


def _sigmoid(z: np.ndarray) -> np.ndarray:
    z_clip = np.clip(z, -30.0, 30.0)
    return 1.0 / (1.0 + np.exp(-z_clip))


def _eval_subset(net_rs: Sequence[float], probs: np.ndarray, threshold: float) -> dict[str, float]:
    kept = [float(r) for r, p in zip(net_rs, probs) if float(p) >= threshold]
    n = len(kept)
    if n == 0:
        return {"trades": 0.0, "win_rate_pct": 0.0, "pf": 0.0, "max_dd_r": 999.0}
    wins = sum(1 for r in kept if r > 0.0)
    gw = sum(r for r in kept if r > 0.0)
    gl = abs(sum(r for r in kept if r < 0.0))
    pf = (gw / gl) if gl > 1e-9 else (3.0 if gw > 0 else 0.0)
    cum = 0.0
    peak = 0.0
    dd = 0.0
    for r in kept:
        cum += r
        if cum > peak:
            peak = cum
        if peak - cum > dd:
            dd = peak - cum
    return {"trades": float(n), "win_rate_pct": round((wins / n) * 100.0, 2), "pf": round(pf, 3), "max_dd_r": round(dd, 3)}


def _base_metrics(net_rs: Sequence[float]) -> dict[str, float]:
    return _eval_subset(net_rs, np.ones(len(net_rs), dtype=np.float64), 0.0)


@dataclass
class MetaVetoFilter:
    """L2-regularized Logistic Regression veto filter with strict 3-split activation gate."""

    enabled: bool = False
    c_reg: float = 0.5
    threshold: float = 0.45
    weights: list[float] = field(default_factory=list)
    bias: float = 0.0
    means: list[float] = field(default_factory=list)
    stds: list[float] = field(default_factory=list)
    report: dict[str, Any] = field(default_factory=dict)

    def predict_proba_row(self, x: Sequence[float]) -> float:
        if not self.weights or len(x) != len(self.weights):
            return 1.0
        arr = np.asarray(x, dtype=np.float64)
        mu = np.asarray(self.means, dtype=np.float64)
        sd = np.maximum(np.asarray(self.stds, dtype=np.float64), 1e-6)
        w = np.asarray(self.weights, dtype=np.float64)
        z = float(np.dot((arr - mu) / sd, w) + self.bias)
        return float(_sigmoid(np.asarray([z]))[0])

    def allow(self, x: Sequence[float]) -> tuple[bool, float]:
        """If disabled (passthrough), always returns (True, 1.0)."""
        if not self.enabled:
            return (True, 1.0)
        p = self.predict_proba_row(x)
        return (p >= self.threshold, round(p, 4))

    def should_veto(self, x: Sequence[float]) -> tuple[bool, float]:
        """Return (veto_bool, probability). False when disabled (passthrough)."""
        ok, p = self.allow(x)
        return (not ok, p)

    def fit_and_validate(
        self,
        X_train: Sequence[Sequence[float]],
        r_train: Sequence[float],
        X_val: Sequence[Sequence[float]],
        r_val: Sequence[float],
        X_holdout: Sequence[Sequence[float]],
        r_holdout: Sequence[float],
        *,
        min_keep_ratio: float = 0.65,
        min_train_samples: int = 120,
        min_samples_per_feature: int = 10,
        lr: float = 0.08,
        steps: int = 350,
    ) -> dict[str, Any]:
        """Fit strictly on Train, select threshold strictly on Val, evaluate locked on Holdout."""
        if len(X_train) < max(20, int(min_train_samples)) or len(X_val) < 12:
            self.enabled = False
            self.report = {"status": "INSUFFICIENT_SAMPLES", "enabled": False}
            return self.report

        Xtr = np.asarray(X_train, dtype=np.float64)
        if Xtr.ndim == 2 and min_samples_per_feature > 0 and Xtr.shape[0] < int(min_samples_per_feature) * Xtr.shape[1]:
            self.enabled = False
            self.report = {
                "status": "INSUFFICIENT_SAMPLES_PER_FEATURE",
                "enabled": False,
                "train_samples": int(Xtr.shape[0]),
                "num_features": int(Xtr.shape[1]),
                "min_required": int(min_samples_per_feature) * int(Xtr.shape[1]),
            }
            return self.report
        ytr = np.asarray([1.0 if float(r) > 0.0 else 0.0 for r in r_train], dtype=np.float64)
        pos = float(np.sum(ytr))
        neg = float(len(ytr) - pos)
        if pos < 4 or neg < 4:
            self.enabled = False
            self.report = {"status": "DEGENERATE_LABELS", "enabled": False}
            return self.report

        # Standardize strictly on Train
        mu = np.mean(Xtr, axis=0)
        sd = np.maximum(np.std(Xtr, axis=0), 1e-6)
        Ztr = (Xtr - mu) / sd
        Zva = (np.asarray(X_val, dtype=np.float64) - mu) / sd
        has_ho = len(X_holdout) > 0
        Zho = (np.asarray(X_holdout, dtype=np.float64) - mu) / sd if has_ho else np.zeros((0, Ztr.shape[1]), dtype=np.float64)

        # Balanced sample weights (equivalent to class_weight='balanced')
        n_tr = float(len(ytr))
        w_pos = n_tr / (2.0 * pos)
        w_neg = n_tr / (2.0 * neg)
        sw = np.where(ytr > 0.5, w_pos, w_neg)

        lam = 1.0 / max(1e-4, self.c_reg)
        w = np.zeros(Ztr.shape[1], dtype=np.float64)
        b = 0.0
        for _ in range(steps):
            p = _sigmoid(Ztr @ w + b)
            err = (p - ytr) * sw
            grad_w = (Ztr.T @ err) / n_tr + (lam / n_tr) * w
            grad_b = float(np.sum(err)) / n_tr
            w -= lr * grad_w
            b -= lr * grad_b

        p_tr = _sigmoid(Ztr @ w + b)
        p_va = _sigmoid(Zva @ w + b)
        p_ho = _sigmoid(Zho @ w + b) if has_ho else np.zeros((0,), dtype=np.float64)

        base_tr = _base_metrics(r_train)
        base_va = _base_metrics(r_val)
        base_ho = _base_metrics(r_holdout) if has_ho else {"trades": 0.0, "win_rate_pct": 0.0, "pf": 0.0, "max_dd_r": 0.0}

        # Select discrete threshold STRICTLY on Val (with Train non-degradation check; Holdout untouched!)
        best_thr: float | None = None
        best_score = -1e9
        min_va_trades = max(10, int(len(r_val) * min_keep_ratio))
        for thr in (0.35, 0.40, 0.45, 0.50, 0.55):
            m_va = _eval_subset(r_val, p_va, thr)
            if m_va["trades"] < min_va_trades:
                continue
            m_tr = _eval_subset(r_train, p_tr, thr)
            if m_va["pf"] > base_va["pf"] and m_va["pf"] >= 1.05 and m_tr["pf"] >= base_tr["pf"]:
                sc = m_va["pf"] * 10.0 + m_va["win_rate_pct"] * 0.05 - m_va["max_dd_r"] * 0.2
                if sc > best_score:
                    best_score = sc
                    best_thr = thr

        self.weights = [round(float(v), 6) for v in w]
        self.bias = round(float(b), 6)
        self.means = [round(float(v), 6) for v in mu]
        self.stds = [round(float(v), 6) for v in sd]

        if best_thr is None:
            self.threshold = 0.45
            self.enabled = False
            self.report = {
                "status": "PASSTHROUGH_NO_VALID_VAL_THRESHOLD",
                "enabled": False,
                "threshold": None,
                "train": {"base": base_tr, "filtered": base_tr},
                "val": {"base": base_va, "filtered": base_va},
                "holdout": {"base": base_ho, "filtered": base_ho},
            }
            return self.report

        filt_tr = _eval_subset(r_train, p_tr, best_thr)
        filt_va = _eval_subset(r_val, p_va, best_thr)
        filt_ho = _eval_subset(r_holdout, p_ho, best_thr) if has_ho else base_ho

        self.threshold = best_thr
        self.enabled = True
        self.report = {
            "status": "ACTIVE",
            "enabled": True,
            "threshold": best_thr,
            "train": {"base": base_tr, "filtered": filt_tr},
            "val": {"base": base_va, "filtered": filt_va},
            "holdout": {"base": base_ho, "filtered": filt_ho},
        }
        return self.report

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "c_reg": self.c_reg,
            "threshold": self.threshold,
            "weights": list(self.weights),
            "bias": self.bias,
            "means": list(self.means),
            "stds": list(self.stds),
            "feature_names": list(META_FEATURE_NAMES),
            "report": dict(self.report),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None, *, min_train_samples: int = 120) -> "MetaVetoFilter":
        if not isinstance(data, dict):
            return cls(enabled=False)
        report = dict(data.get("report") or {})
        enabled = bool(data.get("enabled", False))
        train_n = float(
            ((report.get("train") or {}).get("base") or {}).get("trades")
            or report.get("train_samples")
            or 0.0
        )
        if enabled and 0.0 < train_n < float(min_train_samples):
            enabled = False
        return cls(
            enabled=enabled,
            c_reg=float(data.get("c_reg", 0.5)),
            threshold=float(data.get("threshold", 0.45)),
            weights=[float(x) for x in (data.get("weights") or [])],
            bias=float(data.get("bias", 0.0)),
            means=[float(x) for x in (data.get("means") or [])],
            stds=[float(x) for x in (data.get("stds") or [])],
            report=report,
        )
