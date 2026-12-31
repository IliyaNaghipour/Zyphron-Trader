"""Unit tests for 10s and 30s sub-minute timeframes (strictly causal, zero mock bars)."""
from __future__ import annotations

from api.market_data import MarketDataService, _align_bucket_ms, normalize_tf
from config.settings import Settings
from core.models import Bar
from core.quant_brain.feature_engine import _infer_tf_label, _infer_tf_ms, extract_quant_features
from core.strategy_engine import ALL_TIMEFRAMES, TF_SECONDS, normalize_engine_tf, should_time_stop


def test_subminute_constants_normalization_and_time_stop() -> None:
    assert "10s" in ALL_TIMEFRAMES
    assert "30s" in ALL_TIMEFRAMES
    assert TF_SECONDS["10s"] == 10
    assert TF_SECONDS["30s"] == 30
    assert normalize_engine_tf("10S") == "10s"
    assert normalize_engine_tf("30s") == "30s"
    assert normalize_tf("10s") == "10s"
    assert normalize_tf("30S") == "30s"

    t0 = 1_798_000_000_000
    assert should_time_stop(t0, t0 + 9 * 10_000, tf_seconds=10, max_hold_bars=10) is False
    assert should_time_stop(t0, t0 + 10 * 10_000, tf_seconds=10, max_hold_bars=10) is True
    assert should_time_stop(t0, t0 + 4 * 30_000, tf_seconds=30, max_hold_bars=5) is False
    assert should_time_stop(t0, t0 + 5 * 30_000, tf_seconds=30, max_hold_bars=5) is True

    # Safe default: subminute live trading OFF
    cfg = Settings(_env_file=None)
    assert cfg.SUBMINUTE_TRADE_ENABLED is False


def test_subminute_bucket_alignment_and_causal_tick_rollover() -> None:
    mds = MarketDataService(csv_path="data/nonexistent.csv")
    closed_events: list[tuple[str, str, int, float, float, float, float]] = []

    def _on_closed(sym: str, bar: Bar) -> None:
        closed_events.append((sym, bar.tf, bar.ts_ms, bar.open, bar.high, bar.low, bar.close))

    mds.on_subminute_bar_closed = _on_closed
    base = 1_798_000_020_000  # divisible by 10s & 30s? Check via align
    b10 = _align_bucket_ms(base, "10s")
    b30 = _align_bucket_ms(base, "30s")

    # Initially zero fabricated historical bars (and never silently fall back to 15m!)
    assert mds.bars_by_symbol_tf["XAUUSD"]["10s"] == []
    assert mds.bars_by_symbol_tf["XAUUSD"]["30s"] == []
    mds.bars_by_symbol_tf["XAUUSD"]["15m"] = [Bar(b30 - 900_000, 3500.0, 3505.0, 3495.0, 3502.0, 100.0, "15m")]
    p10_empty = mds.get_candles_payload(tf="10s", symbol="XAUUSD")
    assert p10_empty["tf"] == "10s" and p10_empty["bars"] == []
    p30_empty = mds.get_candles_payload(tf="30s", symbol="XAUUSD")
    assert p30_empty["tf"] == "30s" and p30_empty["bars"] == []

    # Feed real ticks spanning 35 seconds
    mds.on_live_spot("XAUUSD", 3500.0, 3500.2, b30 + 1_000)   # mid 3500.1
    assert mds.forming_bars["XAUUSD"]["10s"].close == 3500.1
    assert mds.forming_bars["XAUUSD"]["30s"].close == 3500.1
    mds.on_live_spot("XAUUSD", 3500.8, 3501.0, b30 + 5_000)   # mid 3500.9
    mds.on_live_spot("XAUUSD", 3499.4, 3499.6, b30 + 9_000)   # mid 3499.5
    # Roll into next 10s bucket (same 30s bucket)
    mds.on_live_spot("XAUUSD", 3500.3, 3500.5, b30 + 12_000)  # closes first 10s bar!
    assert len(mds.bars_by_symbol_tf["XAUUSD"]["10s"]) == 1
    assert len(mds.bars_by_symbol_tf["XAUUSD"]["30s"]) == 0
    bar10 = mds.bars_by_symbol_tf["XAUUSD"]["10s"][0]
    assert (bar10.open, bar10.high, bar10.low, bar10.close) == (3500.1, 3500.9, 3499.5, 3499.5)
    assert bar10.tf == "10s"

    # Roll into next 30s bucket -> closes both 10s & 30s bars
    mds.on_live_spot("XAUUSD", 3501.1, 3501.3, b30 + 31_000)
    assert len(mds.bars_by_symbol_tf["XAUUSD"]["10s"]) == 2
    assert len(mds.bars_by_symbol_tf["XAUUSD"]["30s"]) == 1
    bar30 = mds.bars_by_symbol_tf["XAUUSD"]["30s"][0]
    assert (bar30.open, bar30.high, bar30.low, bar30.close) == (3500.1, 3500.9, 3499.5, 3500.4)
    assert any(e[1] == "10s" for e in closed_events)
    assert any(e[1] == "30s" for e in closed_events)

    # Persistence round-trip preserves real closed 10s/30s bars across restarts
    snap = mds.export_subminute_cache()
    mds2 = MarketDataService(csv_path="data/nonexistent.csv")
    restored = mds2.import_subminute_cache(snap)
    assert restored == 3
    assert len(mds2.bars_by_symbol_tf["XAUUSD"]["10s"]) == 2
    assert len(mds2.bars_by_symbol_tf["XAUUSD"]["30s"]) == 1

    # Feature engine recognizes 10s & 30s cleanly
    bars_10s = [Bar(b10 + i * 10_000, 3500.0 + (i % 5) * 0.1, 3500.8, 3499.5, 3500.1 + (i % 5) * 0.1, 5.0, "10s") for i in range(240)]
    assert _infer_tf_ms(bars_10s) == 10_000
    assert _infer_tf_label(bars_10s, 10_000) == "10s"
    feats = extract_quant_features(bars_10s)
    assert len(feats) > 0
