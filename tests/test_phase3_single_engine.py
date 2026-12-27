"""Phase 3 Tests: Restored requested subsystems + pure StrategyEngine (XAUUSD 15m) + preserved safety gates."""
from __future__ import annotations

import ast
from pathlib import Path

from fastapi.testclient import TestClient

from api.auth_tma import create_session_jwt
from api.server import create_app
from config.settings import Settings
from core.models import Bar
from core.risk_engine import RiskEngine
from core.strategy_engine import (
    MarketSnapshot,
    SessionBreakoutRetestStrategy,
    SingleEngineOrchestrator,
    TrendPullbackLimitStrategy,
    should_time_stop,
)

ROOT = Path(__file__).resolve().parent.parent

RESTORED_PATHS = [
    "core/self_learning.py",
    "core/quant_brain/online_learner.py",
    "backtest/learning_runner.py",
    "scripts/weekly_retrain.py",
    "core/quant_brain/scalp_strategy.py",
    "backtest/real_spot_backtest.py",
    "brokers/crypto_adapter.py",
    "brokers/binance_paper_adapter.py",
    "webapp/src/screens/WatchlistScreen.tsx",
    "webapp/src/chart/heatmapPrimitive.ts",
    "webapp/src/chart/heatmapPrimitive.test.ts",
    "predictive_engine",
    "api/routes_predictive.py",
]


def _make_bars(n: int = 260, base_px: float = 2650.0, slope: float = 0.25) -> list[Bar]:
    t0 = 1_767_571_200_000
    bars: list[Bar] = []
    px = base_px
    for i in range(n):
        wave = -0.9 if (i % 7 == 0) else slope
        o = px
        c = px + wave
        h = max(o, c) + 0.8
        lo = min(o, c) - 0.8
        bars.append(Bar(t0 + i * 900_000, o, h, lo, c, 100.0, "15m"))
        px = c
    return bars


def test_requested_subsystems_restored() -> None:
    missing = [p for p in RESTORED_PATHS if not (ROOT / p).exists()]
    assert missing == [], f"Requested restored paths missing: {missing}"


def test_strategy_engine_protocol_zero_lookahead_xauusd_only_and_time_stop() -> None:
    forbidden = {"ctrader_open_api", "fastapi", "aiogram", "pandas", "talib"}
    tree = ast.parse((ROOT / "core/strategy_engine.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                assert a.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden

    bars = _make_bars(280)
    orch = SingleEngineOrchestrator([TrendPullbackLimitStrategy(), SessionBreakoutRetestStrategy()])

    assert orch.evaluate(MarketSnapshot(symbol="EURUSD", timeframe="15m", bars=bars)) == []
    assert orch.evaluate(MarketSnapshot(symbol="XAUUSD", timeframe="5m", bars=bars)) == []

    for k in (230, 240, 250, 260):
        res_a = orch.evaluate(MarketSnapshot(symbol="XAUUSD", timeframe="15m", bars=bars[:k]))
        res_b = orch.evaluate(MarketSnapshot(symbol="XAUUSD", timeframe="15m", bars=tuple(bars[:k])))
        assert res_a == res_b

    entry_ts = 1_767_571_200_000
    assert should_time_stop(entry_ts, entry_ts + 15 * 15 * 60_000, tf_minutes=15, max_hold_bars=16) is False
    assert should_time_stop(entry_ts, entry_ts + 16 * 15 * 60_000, tf_minutes=15, max_hold_bars=16) is True
    assert RiskEngine is not None


def test_restored_routes_present_and_safety_defaults_intact(tmp_path: Path) -> None:
    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "demo_p3r.db"),
        TELEGRAM_ADMIN_ID="999000111",
        TELEGRAM_WEBHOOK_SECRET="sec-p3-test-32-bytes-minimum-key!",
        JWT_SECRET="jwt-p3-test-32-bytes-minimum-key!",
        BROKER_MASTER_KEY="brk-p3-test-32-bytes-minimum-key!",
    )
    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)
    tok = create_session_jwt(999000111, cfg.JWT_SECRET, role="admin")
    hdr = {"Authorization": f"Bearer {tok}"}

    with TestClient(app) as client:
        # Phase 1 safe defaults strictly preserved
        assert app.state.control_state["auto_trade"] is False
        assert app.state.control_state["scalp_trade"] is False
        assert app.state.control_state["shadow"] is True

        # Restored endpoints respond properly
        assert client.get("/api/v1/predictive/heatmap?symbol=XAUUSD&tf=15m", headers=hdr).status_code == 200
        assert client.get("/api/v2/learning/summary", headers=hdr).status_code == 200
        # New strategies registered in SHADOW mode
        r_s = client.get("/api/v2/strategies", headers=hdr)
        assert r_s.status_code == 200
        s_map = {s["id"]: s for s in r_s.json()["strategies"]}
        assert s_map["TREND_PULLBACK_LIMIT"]["mode"] == "SHADOW"
        assert s_map["SESSION_BREAKOUT_RETEST"]["mode"] == "SHADOW"
