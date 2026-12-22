"""Exit Gate 2: 100-Episode Purged Walk-Forward Training, Calibration, Rejection Gate & Memory Profiling."""
from __future__ import annotations

import asyncio
import math
from pathlib import Path

import numpy as np
import psutil

from core.models import Bar
from predictive_engine.calibrator import IsotonicCalibrator, binary_brier_score, expected_calibration_error
from predictive_engine.trainer_walkforward import (
    run_training_subprocess,
    run_walkforward_training,
)
from storage import quant_repo
from storage.db import Database


def _make_learnable_regime_bars(count: int = 2400) -> list[Bar]:
    """Generate deterministic multi-regime bars with realistic trend/pullback autocorrelation."""
    bars: list[Bar] = []
    t0 = 1_577_836_800_000  # 2020-01-01 00:00 UTC
    px = 1600.0
    vel = 0.25
    for i in range(count):
        # Slow regime-switching trend wave so causal features predict continuation/mean-reversion better than coin flip
        regime_wave = math.sin(i / 65.0)
        vel = 0.85 * vel + 0.18 * regime_wave + 0.04 * math.cos(i / 11.0)
        o = px
        c = px + vel * 2.2
        h = max(o, c) + 1.4 + (i % 3) * 0.25
        l = min(o, c) - 1.4 - ((i + 1) % 3) * 0.25
        bars.append(Bar(t0 + i * 900_000, round(o, 2), round(h, 2), round(l, 2), round(c, 2), 150.0 + (i % 40), "15m"))
        px = c
    return bars


def test_isotonic_calibrator_monotonic_and_brier_ece() -> None:
    rng = np.random.default_rng(7)
    scores = rng.uniform(0.0, 1.0, size=300)
    probs_true = 0.15 + 0.70 * (scores ** 1.5)
    y = (rng.uniform(0.0, 1.0, size=300) < probs_true).astype(np.float32)

    cal = IsotonicCalibrator.fit(scores[:200], y[:200])
    p_eval = cal.predict(scores[200:])
    assert np.all((p_eval >= 0.01) & (p_eval <= 0.99))
    # Monotonic check on grid
    grid = np.linspace(0.0, 1.0, 50)
    g_pred = cal.predict(grid)
    assert np.all(np.diff(g_pred) >= -1e-6)

    brier = binary_brier_score(y[200:], p_eval)
    ece = expected_calibration_error(y[200:], p_eval)
    assert brier < 0.25
    assert 0.0 <= ece <= 0.25


def test_100_episode_walkforward_and_memory_gate(tmp_path: Path) -> None:
    bars = _make_learnable_regime_bars(2400)
    out_dir = tmp_path / "models"
    rss_before = psutil.Process().memory_info().rss / (1024.0 * 1024.0)

    rep = run_walkforward_training(
        bars=bars,
        symbol="XAUUSD",
        timeframe="15m",
        dataset_label="synthetic_2020_test",
        episodes=100,
        embargo_bars=24,
        n_trees=14,
        out_dir=out_dir,
    )
    rss_after = psutil.Process().memory_info().rss / (1024.0 * 1024.0)

    assert rep.episodes == 100
    assert len(rep.episode_curve) == 100
    assert rep.accepted is True, f"Rejected unexpectedly: {rep.reject_reason}"
    assert rep.oos_brier < rep.baseline_brier
    assert rep.oos_brier < 0.25
    assert rep.model_path is not None and Path(rep.model_path).exists()
    assert rep.peak_rss_mb < 650.0
    assert (rss_after - rss_before) < 150.0


def test_reject_gate_blocks_degraded_model(tmp_path: Path) -> None:
    # Pure random walk -> model should NOT beat baseline or should be rejected cleanly
    rng = np.random.default_rng(123)
    t0 = 1_577_836_800_000
    px = 1800.0
    bars: list[Bar] = []
    for i in range(900):
        step = float(rng.normal(0.0, 2.5))
        o = px
        c = px + step
        h = max(o, c) + 1.5
        l = min(o, c) - 1.5
        bars.append(Bar(t0 + i * 900_000, round(o, 2), round(h, 2), round(l, 2), round(c, 2), 100.0, "15m"))
        px = c

    out_dir = tmp_path / "models_reject"
    # Seed an existing strong accepted model metadata
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "predictive_XAUUSD_15m.json").write_text(
        '{"accepted": true, "oos_brier": 0.12}',
        encoding="utf-8",
    )
    rep = run_walkforward_training(
        bars=bars,
        symbol="XAUUSD",
        timeframe="15m",
        episodes=20,
        n_trees=8,
        out_dir=out_dir,
    )
    assert rep.accepted is False
    assert rep.reject_reason is not None
    assert not (out_dir / "predictive_XAUUSD_15m.npz").exists()


def test_isolated_subprocess_training_and_sqlite_logging(tmp_path: Path) -> None:
    bars = _make_learnable_regime_bars(1600)
    csv_path = tmp_path / "xau_test.csv"
    with csv_path.open("w", encoding="utf-8", newline="\n") as f:
        f.write("timestamp,open,high,low,close,volume\n")
        for b in bars:
            f.write(f"{b.ts_ms},{b.open},{b.high},{b.low},{b.close},{b.volume}\n")

    db_path = tmp_path / "demo_pred_train.db"
    out_dir = tmp_path / "sub_models"

    import sys

    async def _run_sub() -> dict:
        cmd = [
            sys.executable,
            "-m",
            "predictive_engine.trainer_walkforward",
            "--symbol",
            "XAUUSD",
            "--tf",
            "15m",
            "--csv",
            str(csv_path),
            "--db",
            str(db_path),
            "--episodes",
            "25",
            "--out-dir",
            str(out_dir),
            "--force",
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out_b, err_b = await proc.communicate()
        assert proc.returncode == 0, err_b.decode("utf-8", errors="replace")
        import json

        for line in reversed(out_b.decode("utf-8").splitlines()):
            if line.strip().startswith("{"):
                obj = json.loads(line)
                if obj.get("type") == "result":
                    return obj["report"]
        raise AssertionError("Missing result JSON from subprocess")

    # Also validate run_training_subprocess helper symbol importability
    assert callable(run_training_subprocess)
    rep = asyncio.run(_run_sub())
    assert rep["episodes"] == 25
    assert rep["peak_rss_mb"] < 650.0

    db = Database(db_path)
    latest = quant_repo.get_latest_predictive_training_run(db, "XAUUSD")
    db.close()
    assert latest is not None
    assert latest["episodes"] == 25
    assert len(latest["episode_curve"]) == 25
