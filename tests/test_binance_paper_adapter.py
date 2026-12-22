"""Tests for Binance Vision (PAXGUSDT) live fallback feed & Paper Demo BrokerAdapter."""
from __future__ import annotations

from pathlib import Path

import pytest

from api.market_data import MarketDataService
from brokers.base import OrderRequest
from brokers.binance_paper_adapter import BinancePaperAdapter
from config.settings import Settings
from core.execution_fsm import ExecutionFSM
from core.models import Bar
from storage import repositories as repo
from storage.db import Database


def _cfg(tmp_path: Path) -> Settings:
    return Settings(PIP_ENV="DEMO", DB_PATH=str(tmp_path / "demo_ledger.db"))


def test_binance_paper_ticks_klines_sl_tp_and_flatten(tmp_path: Path) -> None:
    db = Database(_cfg(tmp_path).DB_PATH)
    db.init_schema()
    fsm = ExecutionFSM()
    fsm.mark_reconciled()

    spots: list[tuple[str, float, float, int]] = []
    closed_bars: list[Bar] = []
    live_bars: list[Bar] = []

    adapter = BinancePaperAdapter(
        settings=_cfg(tmp_path),
        db=db,
        fsm=fsm,
        initial_equity=10_000.0,
        on_spot=lambda s, b, a, t: spots.append((s, b, a, t)),
        on_bar_closed=lambda _s, bar: closed_bars.append(bar),
        on_bar_live=lambda _s, bar: live_bars.append(bar),
    )

    # 1. bookTicker payload updates quotes and emits spot
    adapter.handle_ws_payload({"stream": "paxgusdt@bookTicker", "data": {"b": "3670.00", "a": "3670.20"}})
    assert adapter.connected is True
    assert len(spots) == 1 and spots[0][1] == 3670.0

    # 2. kline_15m forming vs closed
    adapter.handle_ws_payload(
        {
            "stream": "paxgusdt@kline_15m",
            "data": {"k": {"t": 1_700_000_000_000, "o": "3670", "h": "3672", "l": "3669", "c": "3671", "v": "5", "x": False}},
        }
    )
    assert len(live_bars) == 1 and len(closed_bars) == 0
    adapter.handle_ws_payload(
        {
            "stream": "paxgusdt@kline_15m",
            "data": {"k": {"t": 1_700_000_000_000, "o": "3670", "h": "3673", "l": "3669", "c": "3672.5", "v": "8", "x": True}},
        }
    )
    assert len(closed_bars) == 1 and closed_bars[0].close == 3672.5

    # 3. Paper LONG entry fills at ask (3670.20) & closes at TP on tick (3680.20)
    adapter.submit_order(OrderRequest("P53-S1-1-L1", "P53-S1-1", "S1_SMC", "XAUUSD", 1, 200, 3660.20, 3680.20, "L1_TP1"))
    assert len(adapter.get_open_positions()) == 1
    adapter.handle_ws_payload({"stream": "paxgusdt@bookTicker", "data": {"b": "3680.20", "a": "3680.40"}})
    assert len(adapter.get_open_positions()) == 0
    assert adapter.get_equity() == pytest.approx(10_020.0)

    # 4. flatten_all closes remaining open positions & halts FSM
    adapter.submit_order(OrderRequest("P53-S1-2-L1", "P53-S1-2", "S1_SMC", "XAUUSD", -1, 100, 3695.0, 3665.0, "L1_TP1"))
    assert len(adapter.get_open_positions()) == 1
    assert adapter.flatten_all() == 1
    assert fsm.trading_enabled is False
    assert len(repo.get_recent_executions(db)) == 4
    db.close()


def test_market_data_load_bars_15m() -> None:
    mds = MarketDataService(csv_path="nonexistent.csv", mode="CORE_5_3")
    bars = [
        Bar(1_700_000_000_000 + i * 900_000, 3660.0 + i * 0.1, 3661.0 + i * 0.1, 3659.5 + i * 0.1, 3660.5 + i * 0.1, 10.0, "15m")
        for i in range(60)
    ]
    mds.load_bars_15m(bars)
    assert mds.last_price() == pytest.approx(3666.4)
    assert len(mds.bars_by_tf["15m"]) == 60
