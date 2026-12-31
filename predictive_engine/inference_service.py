"""Lightweight (<50ms) live predictive inference service (v2 Depth-3 GBDT + Hybrid & Legacy v1 support)."""
from __future__ import annotations

import json
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from core.models import Bar
from core.quant_brain.structure_entry_engine import CausalStructureTracker, get_v5_profile
from core.sessions import classify as classify_session
from fundamental.models import EconomicEvent
from predictive_engine.calibrator import IsotonicCalibrator, PlattCalibrator
from predictive_engine.feature_extractor import FEATURE_NAMES, extract_features
from predictive_engine.heatmap_builder import build_heatmap_payload, synthesize_horizon_bin_probs
from predictive_engine.labeling import DEFAULT_HORIZONS, NUM_PRICE_BINS
from predictive_engine.trainer_walkforward import DepthTreeEnsemble, LinearHybridModel, _sigmoid


@dataclass(slots=True)
class LoadedArtifactV2:
    version: int
    symbol: str
    timeframe: str
    source_label: str
    mtime_ns: int
    n_features: int
    oos_brier: float
    oos_ece: float
    bin_temp: float
    oos_accuracy: float = 0.0
    total_samples: int = 0
    date_from: str | None = None
    date_to: str | None = None
    bull_rate: float | None = None
    bear_rate: float | None = None
    session_hit_rates: dict[str, Any] | None = None
    # v2 fields
    blend_w_tree: float = 0.55
    sym_tree: DepthTreeEnsemble | None = None
    range_tree: DepthTreeEnsemble | None = None
    lin_head: LinearHybridModel | None = None
    ret_trees: list[DepthTreeEnsemble] | None = None
    vol_trees: list[DepthTreeEnsemble] | None = None
    sym_cal: PlattCalibrator | None = None
    range_cal: IsotonicCalibrator | None = None
    sym_z_center: float = 0.0


def _load_tree(z: Any, prefix: str) -> DepthTreeEnsemble:
    f_idx = z[f"{prefix}_feat"] if f"{prefix}_feat" in z else z[f"{prefix}_feat_idx"]
    t_val = z[f"{prefix}_thr"] if f"{prefix}_thr" in z else z[f"{prefix}_thresh_val"]
    l_val = z[f"{prefix}_leaf"] if f"{prefix}_leaf" in z else z[f"{prefix}_leaf_val"]
    meta = z[f"{prefix}_meta"]
    depth = int(meta[2]) if len(meta) > 2 else 3
    n_nodes = (1 << depth) - 1
    tot_nodes = (1 << (depth + 1)) - 1
    return DepthTreeEnsemble(
        n_trees=int(f_idx.shape[0]),
        max_depth=depth,
        n_nodes=n_nodes,
        tot_nodes=tot_nodes,
        feat_idx=f_idx,
        thresh_val=t_val,
        leaf_val=l_val,
        base_score=float(meta[0]),
        lr=float(meta[1]),
    )


class PredictiveInferenceService:
    """Thread-safe lightweight inference & Heatmap payload generator (<20MB RAM, <50ms)."""

    def __init__(self, model_dir: str | Path = "storage/models", max_cache: int = 32) -> None:
        self.model_dir = Path(model_dir)
        self.max_cache = max_cache
        self._artifacts: dict[tuple[str, str], LoadedArtifactV2] = {}
        self._cache: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()
        try:
            classify_session(datetime(2024, 1, 1, tzinfo=timezone.utc))
            art = self._get_artifact("XAUUSD", "15m")
            # Warm up vector math & tree evaluation once so the very first live call stays < 40ms
            if art is not None and art.sym_tree is not None and art.lin_head is not None:
                dummy_x = np.zeros((1, art.n_features), dtype=np.float32)
                _ = art.sym_tree.predict_raw(dummy_x)
                _ = art.lin_head.predict_cls_logit(dummy_x)
            _ = synthesize_horizon_bin_probs(0.5, 0.4, 0.1, [0.0] * 6, [0.8] * 6)
        except Exception:
            pass

    def _artifact_paths(self, symbol: str, timeframe: str) -> tuple[Path, Path]:
        sym_u = symbol.upper()
        tf_l = timeframe.lower()
        return (
            self.model_dir / f"predictive_{sym_u}_{tf_l}.npz",
            self.model_dir / f"predictive_{sym_u}_{tf_l}.json",
        )

    def _resolve_artifact_paths(self, symbol: str, timeframe: str) -> tuple[Path, Path, str]:
        sym_u = symbol.upper()
        tf_l = timeframe.lower()
        candidates = [
            (sym_u, tf_l, f"{sym_u} {timeframe}"),
            (sym_u, "15m", f"{sym_u} 15m (Transfer -> {timeframe})"),
            ("XAUUSD", tf_l, f"XAUUSD {timeframe} (Universal -> {sym_u})"),
            ("XAUUSD", "15m", f"Universal 15m (Transfer -> {sym_u} {timeframe})"),
        ]
        for s_c, t_c, lbl in candidates:
            npz_p, meta_p = self._artifact_paths(s_c, t_c)
            if npz_p.exists():
                return npz_p, meta_p, lbl
        return self._artifact_paths(sym_u, tf_l)[0], self._artifact_paths(sym_u, tf_l)[1], "prior"

    def _get_artifact(self, symbol: str, timeframe: str) -> LoadedArtifactV2 | None:
        sym_u = symbol.upper()
        tf_l = timeframe.lower()
        npz_path, meta_path, src_label = self._resolve_artifact_paths(sym_u, tf_l)
        if not npz_path.exists():
            return None

        mtime = npz_path.stat().st_mtime_ns
        key = (sym_u, tf_l)
        cached = self._artifacts.get(key)
        if cached is not None and cached.mtime_ns == mtime:
            return cached

        oos_brier = 0.24
        oos_ece = 0.04
        oos_acc = 0.0
        tot_samples = 0
        date_from: str | None = None
        date_to: str | None = None
        bull_rate: float | None = None
        bear_rate: float | None = None
        sess_hr: dict[str, Any] | None = None
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                oos_brier = float(meta.get("oos_brier", 0.24))
                oos_ece = float(meta.get("oos_ece", 0.04))
                oos_acc = float(meta.get("oos_accuracy", 0.0))
                tot_samples = int(meta.get("usable_samples", 0))
                date_from = meta.get("date_from")
                date_to = meta.get("date_to")
                bull_rate = float(meta["bull_base_rate"]) if meta.get("bull_base_rate") is not None else None
                bear_rate = float(meta["bear_base_rate"]) if meta.get("bear_base_rate") is not None else None
                if isinstance(meta.get("session_hit_rates"), dict):
                    sess_hr = meta["session_hit_rates"]
            except Exception:
                pass

        with np.load(npz_path, allow_pickle=False) as z:
            ver = int(z["format_version"][0]) if "format_version" in z else 1
            if ver < 2 or "sym_feat_idx" not in z:
                return None
            n_feat = int(z["n_features"][0]) if "n_features" in z else len(FEATURE_NAMES)
            if n_feat != len(FEATURE_NAMES):
                return None

            sym_tree = _load_tree(z, "sym")
            range_tree = _load_tree(z, "rng")
            lin_head = LinearHybridModel(
                mean=z["lin_mean"],
                std=z["lin_std"],
                w_cls=z["lin_w_cls"],
                W_ret=z["lin_W_ret"],
            )
            ret_trees = [_load_tree(z, f"ret_{hi}") for hi in range(len(DEFAULT_HORIZONS))]
            vol_trees = [_load_tree(z, f"vol_{hi}") for hi in range(len(DEFAULT_HORIZONS))]
            sc = z["sym_cal_coef"]
            sym_cal = PlattCalibrator(coef=float(sc[0]), intercept=float(sc[1]))
            sym_z_center = float(z["sym_z_center"][0]) if "sym_z_center" in z else 0.0
            range_cal = IsotonicCalibrator(x_thresholds=z["rng_cal_x"], y_values=z["rng_cal_y"])
            blend_w = float(z["blend_w_tree"][0])
            bin_temp = float(z["bin_temp"][0])

        art = LoadedArtifactV2(
            version=2,
            symbol=sym_u,
            timeframe=tf_l,
            source_label=src_label,
            mtime_ns=mtime,
            n_features=n_feat,
            oos_brier=oos_brier,
            oos_ece=oos_ece,
            bin_temp=bin_temp,
            oos_accuracy=oos_acc,
            total_samples=tot_samples,
            date_from=date_from,
            date_to=date_to,
            bull_rate=bull_rate,
            bear_rate=bear_rate,
            session_hit_rates=sess_hr,
            blend_w_tree=blend_w,
            sym_tree=sym_tree,
            range_tree=range_tree,
            lin_head=lin_head,
            ret_trees=ret_trees,
            vol_trees=vol_trees,
            sym_cal=sym_cal,
            range_cal=range_cal,
            sym_z_center=sym_z_center,
        )
        self._artifacts[key] = art
        return art

    def reload(self) -> None:
        self._artifacts.clear()
        self._cache.clear()

    def get_model_metadata(self, symbol: str = "XAUUSD", timeframe: str = "15m") -> dict[str, Any] | None:
        _npz, meta_path, _ = self._resolve_artifact_paths(symbol, timeframe)
        if not meta_path.exists():
            return None
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if int(meta.get("format_version", 1)) != 2:
                return None
            return meta
        except Exception:
            return None

    def _build_htf_from_history(self, bars: Sequence[Bar]) -> dict[str, list[Bar]]:
        """Single-pass O(N) closed-bar bucket builder so single-TF callers still populate 1H/4H/1D EMA50."""
        sub = bars[-2400:] if len(bars) > 2400 else bars
        b1h: list[Bar] = []
        b4h: list[Bar] = []
        b1d: list[Bar] = []
        k1h = k4h = k1d = -1
        for b in sub:
            ts = b.ts_ms
            c1 = (ts // 3_600_000) * 3_600_000
            if c1 > k1h:
                b1h.append(Bar(c1, b.open, b.high, b.low, b.close, b.volume, "1H"))
                k1h = c1
            else:
                cur = b1h[-1]
                if b.high > cur.high: cur.high = b.high
                if b.low < cur.low: cur.low = b.low
                cur.close = b.close
            c4 = (ts // 14_400_000) * 14_400_000
            if c4 > k4h:
                b4h.append(Bar(c4, b.open, b.high, b.low, b.close, b.volume, "4H"))
                k4h = c4
            else:
                cur = b4h[-1]
                if b.high > cur.high: cur.high = b.high
                if b.low < cur.low: cur.low = b.low
                cur.close = b.close
            cd = (ts // 86_400_000) * 86_400_000
            if cd > k1d:
                b1d.append(Bar(cd, b.open, b.high, b.low, b.close, b.volume, "1D"))
                k1d = cd
            else:
                cur = b1d[-1]
                if b.high > cur.high: cur.high = b.high
                if b.low < cur.low: cur.low = b.low
                cur.close = b.close
        return {"1H": b1h[-160:], "4H": b4h[-160:], "1D": b1d[-160:]}

    def predict_heatmap(
        self,
        bars: Sequence[Bar],
        symbol: str = "XAUUSD",
        timeframe: str = "15m",
        events: Sequence[EconomicEvent] | None = None,
        macro_snapshot: dict[str, Any] | None = None,
        news_blocked_override: bool | None = None,
        mins_to_tier1_override: int | None = None,
        htf_bars: dict[str, Sequence[Bar]] | None = None,
        anchor_close: float | None = None,
        anchor_ts_ms: int | None = None,
        atr_scale: float = 1.0,
    ) -> dict[str, Any]:
        """Compute or return cached Heatmap payload in < 50ms without HTF train/serve skew."""
        t0 = time.perf_counter()
        sym_u = symbol.upper()
        tf_str = timeframe

        if len(bars) < 220:
            last_c = float(anchor_close) if anchor_close is not None else (bars[-1].close if bars else 0.0)
            last_ts = int(anchor_ts_ms) if anchor_ts_ms is not None else (bars[-1].ts_ms if bars else 0)
            empty_h = np.zeros((len(DEFAULT_HORIZONS), NUM_PRICE_BINS), dtype=np.float32)
            return build_heatmap_payload(
                symbol=sym_u,
                timeframe=tf_str,
                bar_ts_ms=last_ts,
                last_close=last_c,
                atr14=max(1e-4, last_c * 0.002),
                p_bull=0.5,
                p_bear=0.5,
                bin_probs_horizons=empty_h,
                news_blocked=bool(news_blocked_override),
                mins_to_tier1=mins_to_tier1_override,
                model_ready=False,
                oos_brier=0.25,
                oos_ece=0.0,
                inference_ms=(time.perf_counter() - t0) * 1000.0,
                p_neutral=0.0,
                drivers=["داده تاریخی کافی برای تحلیل مدل موجود نیست"],
                model_source="Insufficient History",
                bars_analyzed=len(bars),
                atr_vol_ratio=1.0,
                structure_context=None,
            )

        win_bars = bars[-500:] if len(bars) > 500 else bars
        last_bar = win_bars[-1]
        eff_close = float(anchor_close) if anchor_close is not None and anchor_close > 0 else float(last_bar.close)
        eff_ts_ms = int(anchor_ts_ms) if anchor_ts_ms is not None and anchor_ts_ms > 0 else int(last_bar.ts_ms)

        art = self._get_artifact(sym_u, tf_str)
        art_mtime = art.mtime_ns if art is not None else 0
        macro_val = round(float((macro_snapshot or {}).get("macro_score", 0.0) or 0.0), 1)
        nb_key = news_blocked_override if news_blocked_override is not None else bool((macro_snapshot or {}).get("news_blocked", False))
        m2t1_key = mins_to_tier1_override if mins_to_tier1_override is not None else (macro_snapshot or {}).get("mins_to_tier1")
        digits_round = 2 if sym_u.startswith("XAU") else 5

        cache_key = (
            sym_u,
            tf_str,
            len(win_bars),
            int(last_bar.ts_ms),
            round(eff_close, digits_round),
            bool(nb_key),
            m2t1_key,
            macro_val,
            art_mtime,
            round(float(atr_scale), 3),
        )
        if cache_key in self._cache:
            self._cache.move_to_end(cache_key)
            hit = dict(self._cache[cache_key])
            hit["metrics"] = {**hit["metrics"], "inference_ms": round((time.perf_counter() - t0) * 1000.0, 2)}
            return hit

        use_htf = htf_bars if htf_bars else self._build_htf_from_history(bars)
        frame = extract_features(
            win_bars,
            symbol=sym_u,
            events=events,
            static_macro=macro_snapshot,
            last_bar_only=True,
            htf_bars=use_htf,
        )
        if frame.X.shape[0] == 0:
            uniform_h = np.full((len(DEFAULT_HORIZONS), NUM_PRICE_BINS), 1.0 / NUM_PRICE_BINS, dtype=np.float32)
            return build_heatmap_payload(
                symbol=sym_u,
                timeframe=tf_str,
                bar_ts_ms=eff_ts_ms,
                last_close=eff_close,
                atr14=max(1e-4, eff_close * 0.002),
                p_bull=0.33,
                p_bear=0.33,
                bin_probs_horizons=uniform_h,
                news_blocked=bool(nb_key),
                mins_to_tier1=m2t1_key,
                model_ready=False,
                inference_ms=(time.perf_counter() - t0) * 1000.0,
                p_neutral=0.34,
                model_source="Warmup",
                bars_analyzed=len(win_bars),
                atr_vol_ratio=1.0,
                structure_context=None,
            )

        x_last = frame.X[-1:]
        atr14 = float(frame.atr14[-1]) * max(0.25, min(6.0, float(atr_scale)))
        nb_final = bool(news_blocked_override) if news_blocked_override is not None else bool(frame.news_blocked[-1] or nb_key)
        m2t1_final = mins_to_tier1_override if mins_to_tier1_override is not None else (frame.mins_to_tier1[-1] if frame.mins_to_tier1[-1] is not None else m2t1_key)
        bsl_dist = float((frame.nearest_bsl[-1] - eff_close) / max(1e-6, atr14))
        ssl_dist = float((eff_close - frame.nearest_ssl[-1]) / max(1e-6, atr14))

        # 500-bar causal realized ATR regime ratio (current ATR14 / 500-bar median TR14)
        atr_vol_ratio = 1.0
        structure_context: dict[str, Any] | None = None
        try:
            n_w = len(win_bars)
            highs_arr = np.fromiter((float(b.high) for b in win_bars), dtype=np.float64, count=n_w)
            lows_arr = np.fromiter((float(b.low) for b in win_bars), dtype=np.float64, count=n_w)
            closes_arr = np.fromiter((float(b.close) for b in win_bars), dtype=np.float64, count=n_w)
            prev_c = np.concatenate(([closes_arr[0]], closes_arr[:-1]))
            tr_arr = np.maximum(
                highs_arr - lows_arr,
                np.maximum(np.abs(highs_arr - prev_c), np.abs(lows_arr - prev_c)),
            )
            if n_w >= 28:
                cs = np.concatenate(([0.0], np.cumsum(tr_arr)))
                tr14_roll = (cs[14:] - cs[:-14]) / 14.0
                med_atr = float(np.median(tr14_roll))
                raw_atr = float(frame.atr14[-1])
                if med_atr > 1e-9 and raw_atr > 0:
                    atr_vol_ratio = max(0.70, min(1.45, raw_atr / med_atr))

            # V5.1 CausalStructureTracker fusion over trailing lookback window (strictly causal)
            prof = get_v5_profile(tf_str)
            t_bars = win_bars[-240:] if n_w > 240 else win_bars
            n_t = len(t_bars)
            tracker = CausalStructureTracker(profile=prof, lookback=n_t, compute_touches=False)
            opens_l = [float(b.open) for b in t_bars]
            highs_l = highs_arr[-n_t:].tolist()
            lows_l = lows_arr[-n_t:].tolist()
            closes_l = closes_arr[-n_t:].tolist()
            ts_l = [int(b.ts_ms) for b in t_bars]
            tr_l = tr_arr[-n_t:].tolist()
            ema_atr = tr_l[0]
            alpha_atr = 1.0 / 14.0
            snap = None
            for i in range(n_t):
                ema_atr = (1.0 - alpha_atr) * ema_atr + alpha_atr * tr_l[i]
                snap = tracker.update(i, opens_l, highs_l, lows_l, closes_l, ts_l, ema_atr)
            if snap is not None:
                z = snap.zones
                structure_context = {
                    "state": str(snap.structure_state),
                    "trendline_break_dir": int(snap.trendline_break_dir),
                    "major_res": round(float(z.major_immediate_res), digits_round) if z.major_immediate_res > 0 else None,
                    "major_sup": round(float(z.major_immediate_sup), digits_round) if z.major_immediate_sup > 0 else None,
                    "next_supply_tp1": round(float(z.next_supply_tp1), digits_round) if z.next_supply_tp1 > 0 else None,
                    "next_demand_tp1": round(float(z.next_demand_tp1), digits_round) if z.next_demand_tp1 > 0 else None,
                }
        except Exception:
            structure_context = None

        if art is not None and art.sym_tree is not None and art.lin_head is not None and art.sym_cal is not None:
            zt = float(art.sym_tree.predict_raw(x_last)[0])
            zl = float(art.lin_head.predict_cls_logit(x_last)[0])
            z_blend = art.blend_w_tree * zt + (1.0 - art.blend_w_tree) * zl
            p_sym_bull = float(art.sym_cal.predict(_sigmoid(np.asarray([z_blend - art.sym_z_center])))[0])

            if art.range_tree is not None and art.range_cal is not None:
                p_range = float(art.range_cal.predict(art.range_tree.predict_proba(x_last))[0])
            else:
                p_range = 0.08
            p_neutral = float(np.clip(p_range, 0.04, 0.55))
            p_bull = (1.0 - p_neutral) * p_sym_bull
            p_bear = (1.0 - p_neutral) * (1.0 - p_sym_bull)

            lin_ret = art.lin_head.predict_ret(x_last)[0]
            exp_mean_h: list[float] = []
            exp_vol_h: list[float] = []
            for hi in range(len(DEFAULT_HORIZONS)):
                mu_t = float(art.ret_trees[hi].predict_raw(x_last)[0]) if art.ret_trees else 0.0
                mu_h = 0.5 * mu_t + 0.5 * float(lin_ret[hi])
                vol_h = float(art.vol_trees[hi].predict_raw(x_last)[0]) if art.vol_trees else 0.9
                exp_mean_h.append(float(np.clip(mu_h, -2.5, 2.5)))
                exp_vol_h.append(float(np.clip(vol_h, 0.30, 3.8)))

            bin_probs = synthesize_horizon_bin_probs(
                p_bull=p_bull,
                p_bear=p_bear,
                p_neutral=p_neutral,
                exp_mean_h=exp_mean_h,
                exp_vol_h=exp_vol_h,
                temperature=art.bin_temp,
                bsl_dist_atr=bsl_dist,
                ssl_dist_atr=ssl_dist,
            )
            model_ready = True
            brier = art.oos_brier
            ece = art.oos_ece
            m_src = art.source_label
        else:
            p_bull = 0.5
            p_bear = 0.5
            p_neutral = 0.0
            exp_mean_h = [0.0 for _ in DEFAULT_HORIZONS]
            exp_vol_h = [0.55 + 0.16 * np.sqrt(h) for h in DEFAULT_HORIZONS]
            bin_probs = np.zeros((len(DEFAULT_HORIZONS), NUM_PRICE_BINS), dtype=np.float64)
            model_ready = False
            brier = 0.25
            ece = 0.0
            m_src = "Not Trained (Run 2021->Now Training)"

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        sess_edge = None
        if art is not None and art.session_hit_rates and frame.sessions:
            cur_s = frame.sessions[-1]
            for prefix in ("NORMAL_15M", "SCALP_5M"):
                k_s = f"{prefix}:{cur_s}"
                if k_s in art.session_hit_rates:
                    sess_edge = {"session": cur_s, "engine": prefix, **art.session_hit_rates[k_s]}
                    break
        drivers_out = list(frame.drivers_last) if model_ready else ["مدل آموزش‌دیده واقعی روی دیتای 2021→الان موجود نیست"]
        if model_ready and structure_context:
            st_s = str(structure_context.get("state") or "")
            tl_d = int(structure_context.get("trendline_break_dir") or 0)
            if "BULL" in st_s or tl_d == 1:
                drivers_out.append("هم‌گرایی ساختار V5.1 صعودی")
            elif "BEAR" in st_s or tl_d == -1:
                drivers_out.append("هم‌گرایی ساختار V5.1 نزولی")
        if model_ready and atr_vol_ratio >= 1.25:
            drivers_out.append(f"نوسان بالاتر از میانه ۵۰۰ کندل (×{atr_vol_ratio:.2f})")
        elif model_ready and atr_vol_ratio <= 0.80:
            drivers_out.append(f"نوسان فشرده نسبت به ۵۰۰ کندل (×{atr_vol_ratio:.2f})")

        payload = build_heatmap_payload(
            symbol=sym_u,
            timeframe=tf_str,
            bar_ts_ms=eff_ts_ms,
            last_close=eff_close,
            atr14=atr14,
            p_bull=p_bull,
            p_bear=p_bear,
            bin_probs_horizons=bin_probs,
            nearest_bsl=float(frame.nearest_bsl[-1]),
            nearest_ssl=float(frame.nearest_ssl[-1]),
            nearest_bull_ob=float(frame.nearest_bull_ob[-1]),
            nearest_bear_ob=float(frame.nearest_bear_ob[-1]),
            nearest_pdh=float(frame.nearest_pdh[-1]) if len(frame.nearest_pdh) else None,
            nearest_pdl=float(frame.nearest_pdl[-1]) if len(frame.nearest_pdl) else None,
            news_blocked=nb_final,
            mins_to_tier1=m2t1_final,
            model_ready=model_ready,
            oos_brier=brier,
            oos_ece=ece,
            inference_ms=elapsed_ms,
            p_neutral=p_neutral,
            exp_mean_h=exp_mean_h,
            exp_vol_h=exp_vol_h,
            drivers=drivers_out,
            model_source=m_src,
            date_from=art.date_from if art is not None else None,
            date_to=art.date_to if art is not None else None,
            total_samples=art.total_samples if art is not None else 0,
            oos_accuracy=art.oos_accuracy if art is not None else 0.0,
            session_edge=sess_edge,
            bull_rate=art.bull_rate if art is not None else None,
            bear_rate=art.bear_rate if art is not None else None,
            bars_analyzed=len(win_bars),
            atr_vol_ratio=atr_vol_ratio,
            structure_context=structure_context,
        )

        self._cache[cache_key] = payload
        while len(self._cache) > self.max_cache:
            self._cache.popitem(last=False)
        return payload
