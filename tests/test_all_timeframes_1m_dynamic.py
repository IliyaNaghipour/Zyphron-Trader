"""TDD (RED -> GREEN): Dynamic multi-timeframe support (especially 1m vs 1M), user backfill, MTF rows & scalper 1m/5m."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.auth_tma import create_session_jwt
from api.market_data import MarketDataService
from api.server import create_app
from config.settings import Settings
from core.models import Bar
from core.quant_brain.feature_engine import QuantFeatureBar
from core.quant_brain.scalp_strategy import GoldScalpStrategy
from core.strategy_engine import (
    ALL_TIMEFRAMES,
    MarketSnapshot,
    SessionBreakoutRetestStrategy,
    SingleEngineOrchestrator,
    TrendPullbackLimitStrategy,
    normalize_engine_tf,
)


def _make_tf_bars(tf: str, step_ms: int, n: int = 240, base_px: float = 2650.0, slope: float = 0.08) -> list[Bar]:
    # Start Monday 2026-01-05 08:00 UTC (active London session)
    t0 = 1_767_600_000_000
    bars: list[Bar] = []
    px = base_px
    for i in range(n):
        wave = -0.35 if (i % 7 == 0) else slope
        o = px
        c = px + wave
        h = max(o, c) + 0.35
        lo = min(o, c) - 0.35
        bars.append(Bar(t0 + i * step_ms, o, h, lo, c, 50.0, tf))
        px = c
    return bars


def _scalp_feat_1m(**overrides) -> QuantFeatureBar:
    base = dict(
        idx=250,
        ts_ms=1_797_000_000_000,
        open=3700.0,
        high=3700.8,
        low=3699.7,
        close=3700.5,
        volume=50.0,
        utc_hour=14,
        day_of_week=2,
        session="NEWYORK",
        is_killzone=True,
        ema20=3700.2,
        ema50=3699.5,
        ema200=3698.0,
        ema_trend=1,
        rsi14=55.0,
        atr14=0.55,
        atr_pct=0.015,
        adx14=24.0,
        chop14=45.0,
        ker10=0.4,
        bb_pos=0.20,
        donchian_break=0,
        sweep_dir=0,
        bos_dir=0,
        fvg_dir=0,
        regime="TRENDING",
        htf_1h_trend=1,
        htf_4h_trend=1,
        macro_bias=5.0,
        pdh=3720.0,
        pdl=3680.0,
        near_pdh_pdl=0,
    )
    base.update(overrides)
    return QuantFeatureBar(**base)


def test_settings_auto_trade_timeframes_include_1m_and_safe_defaults() -> None:
    cfg = Settings(_env_file=None)
    assert "15m" in cfg.AUTO_TRADE_TIMEFRAMES
    assert "30m" not in cfg.AUTO_TRADE_TIMEFRAMES  # Removed after Zyphron 3.5 tournament (TV PF=0.98)
    assert "1H" in cfg.AUTO_TRADE_TIMEFRAMES
    assert "1m" not in cfg.AUTO_TRADE_TIMEFRAMES
    assert cfg.AUTO_TRADE_ENABLED is False
    assert cfg.SCALP_TRADE_ENABLED is False


def test_strategy_engine_supports_all_9_timeframes_and_dynamic_symbols() -> None:
    assert normalize_engine_tf("1m") == "1m"
    assert normalize_engine_tf("1M") == "1M"
    assert normalize_engine_tf("1mo") == "1M"
    assert normalize_engine_tf("1h") == "1H"
    assert "1m" in ALL_TIMEFRAMES and "1M" in ALL_TIMEFRAMES

    orch = SingleEngineOrchestrator([TrendPullbackLimitStrategy(), SessionBreakoutRetestStrategy()])
    bars_1m = _make_tf_bars("1m", 60_000, n=260, base_px=2650.0, slope=0.08)
    bars_eur = _make_tf_bars("1m", 60_000, n=260, base_px=1.0850, slope=0.0001)

    # Zero-lookahead & no exception across 1m and non-XAUUSD symbol
    for k in (220, 240, 255):
        a = orch.evaluate(MarketSnapshot(symbol="XAUUSD", timeframe="1m", bars=bars_1m[:k]))
        b = orch.evaluate(MarketSnapshot(symbol="XAUUSD", timeframe="1m", bars=tuple(bars_1m[:k])))
        assert a == b
        assert isinstance(orch.evaluate(MarketSnapshot(symbol="EURUSD", timeframe="1m", bars=bars_eur[:k])), list)


def test_scalp_strategy_allows_1m_with_scaled_atr() -> None:
    strat = GoldScalpStrategy()
    prev = _scalp_feat_1m(low=3699.9, close=3700.1)
    cur = _scalp_feat_1m(
        atr14=0.95,
        htf_5m_trend=1,
        htf_5m_warm=True,
        htf_15m_trend=1,
        htf_15m_warm=True,
        mtf_consensus_score=80.0,
        range_pos=0.25,
        range_zone="DISCOUNT",
        is_mid_range=False,
        dist_ema20_atr=0.4,
    )
    ev_1m = strat.evaluate(cur, prev, timeframe="1m", symbol="XAUUSD")
    assert ev_1m.direction == 1, f"1m scalp blocked: {ev_1m.filter_reason}"
    # 5m still blocks low ATR=0.55
    ev_5m = strat.evaluate(cur, prev, timeframe="5m", symbol="XAUUSD")
    assert ev_5m.direction == 0


def test_market_data_computes_real_1m_5m_mtf_and_distinct_available_tfs() -> None:
    mds = MarketDataService(csv_path="missing.csv")
    bars_1m = _make_tf_bars("1m", 60_000, n=220)
    bars_5m = _make_tf_bars("5m", 300_000, n=220)
    mds.load_bars_batch("XAUUSD", "1m", bars_1m)
    mds.load_bars_batch("XAUUSD", "5m", bars_5m)
    mds.mtf_rows = mds._compute_mtf_rows()
    by_tf = {r["tf"]: r for r in mds.mtf_rows}
    assert by_tf["1m"]["status"] != "LTF"
    assert by_tf["1m"]["atr"] is not None
    assert by_tf["5m"]["status"] != "LTF"
    assert by_tf["5m"]["atr"] is not None

    payload = mds.get_candles_payload(tf="1m", limit=50, symbol="XAUUSD", can_backfill=True)
    assert "1m" in payload["available_tfs"]
    assert "1M" in payload["available_tfs"]
    assert payload["tf"] == "1m"
