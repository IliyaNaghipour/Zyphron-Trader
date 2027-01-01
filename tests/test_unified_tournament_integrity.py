"""Integrity tests for Zyphron 3.5 FeatureStore (zero pickle) & Unified Tournament (zero leakage)."""
from __future__ import annotations

import ast
from pathlib import Path

from backtest.feature_store import load_features_gz, save_features_gz
from core.quant_brain.feature_engine import QuantFeatureBar


def test_feature_store_gzip_json_roundtrip_and_zero_pickle(tmp_path) -> None:
    src = Path(__file__).resolve().parents[1] / "backtest" / "feature_store.py"
    text = src.read_text(encoding="utf-8")
    assert "import pickle" not in text
    assert "pickle." not in text

    sample = [
        QuantFeatureBar(
            idx=1, ts_ms=1_704_103_200_000, open=2050.0, high=2055.0, low=2048.0, close=2054.0,
            volume=120.0, utc_hour=13, day_of_week=1, session="NEWYORK", is_killzone=True,
            ema20=2051.0, ema50=2045.0, ema200=2030.0, ema_trend=1, rsi14=55.0, atr14=5.0,
            atr_pct=0.0024, adx14=24.0, chop14=45.0, ker10=0.6, bb_pos=0.3, donchian_break=0,
            sweep_dir=1, bos_dir=0, fvg_dir=0, regime="TRENDING", htf_1h_trend=1, htf_4h_trend=1,
        )
    ]
    out = tmp_path / "feats_test.json.gz"
    save_features_gz(out, sample)
    loaded = load_features_gz(out)
    assert len(loaded) == 1
    assert loaded[0].ts_ms == sample[0].ts_ms
    assert loaded[0].close == sample[0].close
    assert loaded[0].session == sample[0].session
    assert loaded[0].regime == sample[0].regime


def test_tournament_selection_has_zero_holdout_leakage() -> None:
    tpath = Path(__file__).resolve().parents[1] / "backtest" / "unified_tournament.py"
    tree = ast.parse(tpath.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "_select_champions_tv_only":
            names = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
            strs = {n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
            assert "later_slice" not in names
            assert "reporting_only_2025_26" not in strs
            return
    raise AssertionError("_select_champions_tv_only not found in unified_tournament.py")
