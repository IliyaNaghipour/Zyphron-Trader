from datetime import datetime, timezone

import pytest

from backtest.dukascopy_loader import iter_ticks_parquet, write_ticks_parquet
from backtest.monte_carlo import block_bootstrap_mc, calibrate_page_hinkley_threshold
from backtest.walk_forward import compute_wfe, evaluate_strategy_acceptance, walk_forward_splits
from brokers.base import OrderRequest
from brokers.replay_adapter import ReplayAdapter
from core.models import Tick

UTC = timezone.utc


def _ms(*a) -> int:
    return int(datetime(*a, tzinfo=UTC).timestamp() * 1000)


def test_replay_adapter_bid_ask_sl_tp_and_wednesday_swap():
    ra = ReplayAdapter(initial_balance=10_000.0, commission_per_million=0.0, swap_long_daily=-5.0, rollover_3days_weekday=2)
    ra.connect()
    # Initial tick on Wed 2026-07-15 21:59 UTC
    ra.on_tick(Tick(_ms(2026, 7, 15, 21, 59), bid=2400.0, ask=2400.5))
    # Submit 2-leg LONG (each 10000 cents = 100 units)
    ra.submit_order(OrderRequest("P1-L1", "P1", "S1_SMC", "XAUUSD", 1, 10000, stop_loss=2390.0, take_profit=2410.0, leg_tag="L1_TP1"))
    ra.submit_order(OrderRequest("P1-L2", "P1", "S1_SMC", "XAUUSD", 1, 10000, stop_loss=2390.0, take_profit=2420.0, leg_tag="L2_TP2"))
    assert len(ra.get_open_positions()) == 2
    assert ra.get_open_positions()[0].entry_price == 2400.5  # filled on ASK

    # Trigger Wednesday 22:00 UTC 3x swap
    ra.on_tick(Tick(_ms(2026, 7, 15, 22, 0), bid=2401.0, ask=2401.5))
    # Hit TP1 at bid=2410.0
    ra.on_tick(Tick(_ms(2026, 7, 15, 22, 5), bid=2410.0, ask=2410.5))
    assert len(ra.get_open_positions()) == 1
    # Hit SL at bid=2390.0 on L2
    ra.on_tick(Tick(_ms(2026, 7, 15, 22, 10), bid=2390.0, ask=2390.5))
    assert len(ra.get_open_positions()) == 0
    closing = [f for f in ra.fills if f.is_closing]
    assert [f.exec_type for f in closing] == ["TP1", "SL"]
    assert closing[0].swap == -15.0  # 3x (-5.0)
    assert ra.is_pit_available(100, 100) is True
    assert ra.is_pit_available(101, 100) is False


def test_parquet_streaming_roundtrip(tmp_path):
    pytest.importorskip("pyarrow")
    rows = [(_ms(2026, 7, 15, 10, 0) + i * 1000, 2400.0 + i, 2400.5 + i, 1.0, 1.0) for i in range(100)]
    p = write_ticks_parquet(rows, tmp_path / "XAUUSD" / "2026_w29.parquet")
    ticks = list(iter_ticks_parquet(p, batch_size=30))
    assert len(ticks) == 100 and ticks[0].bid == 2400.0 and ticks[-1].ask == 2499.5


def test_block_bootstrap_mc_and_ph_calibration():
    rets = [0.005, -0.003, 0.008, -0.004, 0.006, -0.002] * 20
    mc = block_bootstrap_mc(rets, n_iter=2000, block_min=5, block_max=10, seed=7)
    assert mc.iterations == 2000 and 0.0 <= mc.mc_95_max_dd_pct <= 50.0

    r_mults = [1.5, -1.0, 2.0, -1.0, 1.2, -1.0, 2.5, -0.5] * 10
    lam = calibrate_page_hinkley_threshold(r_mults, n_iter=300, target_fpr=0.05)
    assert lam >= 4.0


def test_walk_forward_splits_and_acceptance():
    windows, (hs, he) = walk_forward_splits(n_bars=1000, n_windows=8, is_ratio=0.75, holdout_frac=0.15)
    assert len(windows) == 8
    assert hs == 850 and he == 1000
    for w in windows:
        assert w.oos_end <= hs
        assert w.is_end > w.is_start and w.oos_end > w.oos_start
    assert compute_wfe(0.12, 0.20) == pytest.approx(0.60)
    assert evaluate_strategy_acceptance(0.60, 500.0, 100.0, 10.0) is True
    assert evaluate_strategy_acceptance(0.45, 500.0, 100.0, 10.0) is False
    assert evaluate_strategy_acceptance(0.60, 500.0, -10.0, 10.0) is False
    assert evaluate_strategy_acceptance(0.60, 500.0, 100.0, 16.0) is False
