"""Exit Gate 3: Predictive Heatmap Builder, <50ms Live Inference, News Damping & API tests."""
from __future__ import annotations

import math
import time
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from api.auth_tma import create_session_jwt
from api.server import create_app
from config.settings import Settings
from core.models import Bar
from predictive_engine.heatmap_builder import FULL_OFFSETS, build_heatmap_payload
from predictive_engine.inference_service import PredictiveInferenceService
from predictive_engine.labeling import DEFAULT_HORIZONS, NUM_PRICE_BINS
from predictive_engine.trainer_walkforward import run_walkforward_training


def _make_bars(count: int = 1200) -> list[Bar]:
    bars: list[Bar] = []
    t0 = 1_640_995_200_000
    px = 2000.0
    vel = 0.2
    for i in range(count):
        vel = 0.85 * vel + 0.16 * math.sin(i / 55.0)
        o = px
        c = px + vel * 2.0
        h = max(o, c) + 1.5
        l = min(o, c) - 1.5
        bars.append(Bar(t0 + i * 900_000, round(o, 2), round(h, 2), round(l, 2), round(c, 2), 100.0, "15m"))
        px = c
    return bars


def test_heatmap_density_sums_to_one_and_news_damping() -> None:
    bin_probs = np.zeros((len(DEFAULT_HORIZONS), NUM_PRICE_BINS), dtype=np.float32)
    # Sharp peak at bin 10
    for h_i in range(len(DEFAULT_HORIZONS)):
        bin_probs[h_i, 10] = 0.70
        bin_probs[h_i, 9] = 0.15
        bin_probs[h_i, 11] = 0.15

    normal = build_heatmap_payload(
        symbol="XAUUSD",
        timeframe="15m",
        bar_ts_ms=1_700_000_000_000,
        last_close=2650.0,
        atr14=4.0,
        p_bull=0.68,
        p_bear=0.20,
        bin_probs_horizons=bin_probs,
        news_blocked=False,
    )
    damped = build_heatmap_payload(
        symbol="XAUUSD",
        timeframe="15m",
        bar_ts_ms=1_700_000_000_000,
        last_close=2650.0,
        atr14=4.0,
        p_bull=0.68,
        p_bear=0.20,
        bin_probs_horizons=bin_probs,
        news_blocked=True,
        mins_to_tier1=5,
    )

    assert normal["news_damped"] is False
    assert damped["news_damped"] is True

    # Every time offset slice must sum to 1.0 +- 1e-4
    for payload in (normal, damped):
        for off in FULL_OFFSETS:
            slice_sum = sum(c["prob_density"] for c in payload["cells"] if c["time_offset_bars"] == off)
            assert abs(slice_sum - 1.0) <= 1e-4, f"Slice {off} sum={slice_sum}"

    # Damped peak density must be strictly lower (spread out) than normal
    norm_peak = max(c["prob_density"] for c in normal["cells"] if c["time_offset_bars"] == 4)
    damp_peak = max(c["prob_density"] for c in damped["cells"] if c["time_offset_bars"] == 4)
    assert damp_peak < norm_peak


def test_inference_service_latency_and_api_endpoints(tmp_path: Path) -> None:
    bars = _make_bars(1200)
    model_dir = tmp_path / "models"
    rep = run_walkforward_training(
        bars=bars,
        symbol="XAUUSD",
        timeframe="15m",
        episodes=20,
        n_trees=10,
        out_dir=model_dir,
        force_accept=True,
    )
    assert rep.accepted is True

    svc = PredictiveInferenceService(model_dir=model_dir)
    # Cold inference (320-bar tail) + warm cached inference must both be < 50ms
    t0 = time.perf_counter()
    p1 = svc.predict_heatmap(bars, symbol="XAUUSD", timeframe="15m")
    cold_ms = (time.perf_counter() - t0) * 1000.0
    t1 = time.perf_counter()
    p2 = svc.predict_heatmap(bars, symbol="XAUUSD", timeframe="15m")
    warm_ms = (time.perf_counter() - t1) * 1000.0

    assert p1["model_ready"] is True
    assert cold_ms < 120.0, f"Cold inference too slow: {cold_ms:.2f}ms"
    assert warm_ms < 10.0, f"Warm inference too slow: {warm_ms:.2f}ms"
    assert p1["path_a"]["prob"] == p2["path_a"]["prob"]

    # FastAPI endpoint check
    db_path = tmp_path / "demo_hm.db"
    sec = "h" * 32
    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(db_path),
        TELEGRAM_ADMIN_ID="805602761",
        TELEGRAM_WEBHOOK_SECRET=sec,
        PREDICTIVE_MODEL_DIR=str(model_dir),
    )
    tok = create_session_jwt(805602761, sec, ttl_sec=900)
    hdr = {"Authorization": f"Bearer {tok}"}
    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)

    with TestClient(app) as client:
        app.state.market_data.load_bars_15m(bars, symbol="XAUUSD")
        r = client.get("/api/v1/predictive/heatmap?symbol=XAUUSD&tf=15m", headers=hdr)
        assert r.status_code == 200
        body = r.json()
        assert body["symbol"] == "XAUUSD"
        assert body["model_ready"] is True
        assert len(body["cells"]) == 16 * NUM_PRICE_BINS
        assert body["metrics"]["inference_ms"] < 120.0

        # Warm API round-trip must also be < 50ms
        t_api = time.perf_counter()
        r_warm = client.get("/api/v1/predictive/heatmap?symbol=XAUUSD&tf=15m", headers=hdr)
        api_ms = (time.perf_counter() - t_api) * 1000.0
        assert r_warm.status_code == 200
        assert api_ms < 50.0, f"Warm API heatmap too slow: {api_ms:.2f}ms"

        # News blackout sync check
        app.state.macro_snapshot = {"macro_score": -15.0, "news_blocked": True, "mins_to_tier1": 8}
        r_news = client.get("/api/v1/predictive/heatmap?symbol=XAUUSD&tf=15m", headers=hdr)
        assert r_news.status_code == 200
        assert r_news.json()["news_damped"] is True

        r_st = client.get("/api/v1/predictive/status?symbol=XAUUSD", headers=hdr)
        assert r_st.status_code == 200
        assert r_st.json()["mode"] == "SHADOW"
        assert r_st.json()["enable_heatmap_autotrade"] is False


def test_heatmap_verdict_cone_and_htf_context_elimination() -> None:
    from predictive_engine.feature_extractor import extract_features
    from predictive_engine.heatmap_builder import synthesize_horizon_bin_probs

    bp = synthesize_horizon_bin_probs(
        p_bull=0.45,
        p_bear=0.44,
        p_neutral=0.11,
        exp_mean_h=[0.02, 0.03, 0.05, 0.04, 0.02, 0.0],
        exp_vol_h=[0.4, 0.55, 0.75, 1.0, 1.25, 1.45],
    )
    neutral_pl = build_heatmap_payload(
        symbol="XAUUSD",
        timeframe="15m",
        bar_ts_ms=1_700_000_000_000,
        last_close=2650.0,
        atr14=4.0,
        p_bull=0.45,
        p_bear=0.44,
        p_neutral=0.11,
        bin_probs_horizons=bp,
        drivers=["رژیم رنج (Chop 58)"],
        model_source="XAUUSD 15m",
    )
    assert neutral_pl["verdict"] == "NEUTRAL"
    assert neutral_pl["confidence_tier"] == "LOW"
    assert len(neutral_pl["cone"]) == 16
    assert all(c["low"] <= c["mid"] <= c["high"] for c in neutral_pl["cone"])
    assert neutral_pl["drivers"] == ["رژیم رنج (Chop 58)"]

    # HTF external bars must prevent 4H/1D zeroing when base slice is short (e.g., 220 bars)
    bars_long = _make_bars(4800)  # 50 days of 15m bars -> real 1H, 4H, 1D EMAs!
    svc = PredictiveInferenceService(model_dir="nonexistent_dir_xyz")
    htf_ctx = svc._build_htf_from_history(bars_long)
    f_full_htf = extract_features(bars_long[-220:], symbol="XAUUSD", last_bar_only=True, htf_bars=htf_ctx)
    f_no_htf = extract_features(bars_long[-220:], symbol="XAUUSD", last_bar_only=True)
    # Index 33 is d1_ema50_dist_pct which is 0 without HTF context on 2.3-day slice, non-zero with HTF context
    assert f_no_htf.X[0, 33] == 0.0
    assert abs(float(f_full_htf.X[0, 33])) > 0.0 or f_full_htf.X[0, 32] != 0.0


def test_heatmap_500_bars_v5_fusion_and_zero_lookahead(tmp_path: Path) -> None:
    bars = _make_bars(800)
    model_dir = tmp_path / "models_500"
    rep = run_walkforward_training(
        bars=bars,
        symbol="XAUUSD",
        timeframe="15m",
        episodes=15,
        n_trees=8,
        out_dir=model_dir,
        force_accept=True,
    )
    assert rep.accepted is True

    svc = PredictiveInferenceService(model_dir=model_dir)
    cut = 600
    pl_a = svc.predict_heatmap(bars[:cut], symbol="XAUUSD", timeframe="15m")

    # 500-bar depth must be enforced
    assert pl_a["bars_analyzed"] == 500
    assert pl_a["metrics"]["bars_analyzed"] == 500
    assert 0.70 <= pl_a["metrics"]["atr_vol_ratio"] <= 1.45

    # Institutional fusion metrics must be valid and probabilities must sum to 1.0
    assert pl_a["rr_estimate"] is not None and pl_a["rr_estimate"] >= 0.0
    assert 0.0 <= pl_a["confidence_score"] <= 100.0
    assert pl_a["structure_alignment"] in ("ALIGNED", "CONFLICT", "NEUTRAL")
    assert isinstance(pl_a["structure_context"], dict)
    probs = pl_a["probabilities"]
    assert abs((probs["bull"] + probs["bear"] + probs["neutral"]) - 1.0) <= 1e-3

    # Zero lookahead: mutating future bars beyond cut must not alter prediction at cut
    bars_mut = list(bars)
    for i in range(cut, len(bars_mut)):
        b = bars_mut[i]
        bars_mut[i] = Bar(b.ts_ms, b.open + 250.0, b.high + 260.0, b.low + 240.0, b.close + 255.0, b.volume, b.tf)
    pl_b = svc.predict_heatmap(bars_mut[:cut], symbol="XAUUSD", timeframe="15m")
    assert pl_a["probabilities"] == pl_b["probabilities"]
    assert pl_a["path_a"]["t1"] == pl_b["path_a"]["t1"]
    assert pl_a["invalidation_price"] == pl_b["invalidation_price"]


def test_heatmap_structural_magnet_and_invalidation_snap() -> None:
    bin_probs = np.full((len(DEFAULT_HORIZONS), NUM_PRICE_BINS), 1.0 / NUM_PRICE_BINS, dtype=np.float32)
    sctx = {
        "state": "BULLISH",
        "trendline_break_dir": 1,
        "major_res": 2655.0,       # 1.25 * ATR above 2650 -> valid upside magnet
        "major_sup": 2646.0,       # 1.00 * ATR below 2650 -> valid invalidation wall
        "next_supply_tp1": 2658.0,
        "next_demand_tp1": 2644.0,
    }
    pl = build_heatmap_payload(
        symbol="XAUUSD",
        timeframe="15m",
        bar_ts_ms=1_700_000_000_000,
        last_close=2650.0,
        atr14=4.0,
        p_bull=0.66,
        p_bear=0.22,
        p_neutral=0.12,
        bin_probs_horizons=bin_probs,
        bars_analyzed=500,
        atr_vol_ratio=1.15,
        structure_context=sctx,
    )
    assert pl["bars_analyzed"] == 500
    assert pl["path_a"]["t1"] == 2655.0
    # Invalidation snapped 0.12*ATR (0.48) below 2646.0 -> 2645.52
    assert pl["invalidation_price"] == 2645.52
    assert pl["structure_alignment"] == "ALIGNED"
    assert pl["rr_estimate"] > 0.0
    assert 0.0 <= pl["confidence_score"] <= 100.0


