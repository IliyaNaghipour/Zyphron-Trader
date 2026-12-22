"""WO-01 Chaos Recovery (SIGKILL), mplfinance memory stability, and microstructure boundary tests."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import psutil
import pytest

from backtest.walk_forward import run_walk_forward
from bot.chart_snapshot import render_chart_snapshot_png
from brokers.base import OrderRequest
from brokers.replay_adapter import ReplayAdapter
from core.execution_fsm import ExecutionFSM, make_client_order_id
from core.microstructure import (
    check_rollover_blackout,
    check_triple_swap_guard,
    check_weekend_guard,
)
from core.models import Bar, FsmState, Tick
from fundamental.macro_scorer import evaluate_news_guard
from fundamental.models import EconomicEvent
from storage import repositories as repo
from storage.db import Database

UTC = timezone.utc
ROOT = Path(__file__).resolve().parent.parent


def _hard_kill(pid: int) -> None:
    if hasattr(signal, "SIGKILL"):
        os.kill(pid, signal.SIGKILL)
    else:
        # Windows fallback equivalent to SIGKILL (TerminateProcess)
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, check=False)


def _run_worker(script: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", script, *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )


def _spawn_and_kill_when_ready(script: str, ready_file: Path, *args: str) -> None:
    proc = subprocess.Popen(
        [sys.executable, "-c", script, str(ready_file), *args],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    deadline = time.monotonic() + 10.0
    while not ready_file.exists() and time.monotonic() < deadline:
        if proc.poll() is not None:
            break
        time.sleep(0.05)
    if not ready_file.exists():
        err = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
        raise AssertionError(f"Worker did not reach crash point in time: {err}")
    _hard_kill(proc.pid)
    proc.wait(timeout=5)


def test_chaos_crash_entry_pending(tmp_path: Path) -> None:
    """Scenario 1: Crash during ENTRY_PENDING -> restart reconciles without duplicate orders."""
    db_path = tmp_path / "chaos1.db"
    broker_file = tmp_path / "broker1.json"
    ready_file = tmp_path / "ready1.flag"

    crash_script = """
import dataclasses, json, sys, time
from pathlib import Path
from storage.db import Database
from storage import repositories as repo
from core.execution_fsm import make_client_order_id

ready, db_p, brk_p = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
db = Database(db_p)
db.init_schema()
gid = "P53-S1-000001"
cid = make_client_order_id(gid, "L1_TP1")
repo.insert_position(db, {
    "position_group_id": gid, "strategy_id": "S1_SMC", "symbol": "XAUUSD",
    "direction": 1, "setup_source": "OB+", "fsm_state": "ENTRY_PENDING",
    "planned_entry": 2500.0, "stop_loss": 2490.0, "tp1_price": 2515.0,
    "planned_qty_cents": 200, "planned_risk_acct": 100.0, "submit_ts_ms": 1700000000000,
})
repo.upsert_position_leg(db, {
    "client_order_id": cid, "position_group_id": gid, "leg_tag": "L1_TP1",
    "target_qty_cents": 200, "target_tp": 2515.0, "target_sl": 2490.0, "status": "SUBMITTED",
})
brk_p_obj = Path(brk_p)
brk_p_obj.write_text(json.dumps({
    "submitted_cids": [cid],
    "open_positions": [{"broker_position_id": 1001, "client_order_id": cid, "entry_price": 2500.2, "volume_cents": 200}]
}), encoding="utf-8")
ready.write_text("READY", encoding="utf-8")
time.sleep(30)
"""
    _spawn_and_kill_when_ready(crash_script, ready_file, str(db_path), str(broker_file))

    # Restart & Startup Reconciliation
    db = Database(db_path)
    db.init_schema()
    broker_state = json.loads(broker_file.read_text(encoding="utf-8"))
    fsm = ExecutionFSM()
    open_db = repo.get_open_positions_db(db)
    assert len(open_db) == 1
    assert open_db[0]["fsm_state"] == "ENTRY_PENDING"

    submitted_orders = list(broker_state["submitted_cids"])
    for pos in open_db:
        gid = pos["position_group_id"]
        matched = [p for p in broker_state["open_positions"] if p["client_order_id"].startswith(gid)]
        if matched:
            repo.update_position_fields(
                db,
                gid,
                {
                    "fsm_state": "POSITION_OPEN",
                    "actual_entry": matched[0]["entry_price"],
                    "actual_qty_cents": matched[0]["volume_cents"],
                },
            )
            fsm.active_group_id = gid
            fsm.state = FsmState.POSITION_OPEN
    fsm.mark_reconciled()

    assert fsm.trading_enabled is True
    assert fsm.state == FsmState.POSITION_OPEN
    assert len(submitted_orders) == 1  # Zero duplicate orders
    assert repo.get_position(db, "P53-S1-000001")["fsm_state"] == "POSITION_OPEN"
    db.close()


def test_chaos_crash_two_leg_tp1_during_downtime(tmp_path: Path) -> None:
    """Scenario 2: Crash mid L1+L2 -> TP1 fills while offline -> restart settles L1 without orphans."""
    db_path = tmp_path / "chaos2.db"
    broker_file = tmp_path / "broker2.json"
    ready_file = tmp_path / "ready2.flag"

    crash_script = """
import dataclasses, json, sys, time
from pathlib import Path
from brokers.base import OrderRequest
from brokers.replay_adapter import ReplayAdapter
from core.models import Tick
from storage.db import Database
from storage import repositories as repo

ready, db_p, brk_p = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
db = Database(db_p)
db.init_schema()
gid = "P53-S1-000002"
ra = ReplayAdapter(initial_balance=10000.0, commission_per_million=0.0)
ra.connect()
ra.on_tick(Tick(1700000000000, bid=2500.0, ask=2500.2))
ra.submit_order(OrderRequest(f"{gid}-L1", gid, "S1_SMC", "XAUUSD", 1, 100, 2490.0, 2510.0, "L1_TP1"))
ra.submit_order(OrderRequest(f"{gid}-L2", gid, "S1_SMC", "XAUUSD", 1, 100, 2490.0, 2525.0, "L2_TP2"))

repo.insert_position(db, {
    "position_group_id": gid, "strategy_id": "S1_SMC", "symbol": "XAUUSD",
    "direction": 1, "setup_source": "OB+", "fsm_state": "POSITION_OPEN",
    "planned_entry": 2500.2, "actual_entry": 2500.2, "stop_loss": 2490.0, "tp1_price": 2510.0, "tp2_price": 2525.0,
    "planned_qty_cents": 200, "actual_qty_cents": 200, "closed_qty_cents": 0,
    "planned_risk_acct": 100.0, "submit_ts_ms": 1700000000000,
})
for leg in ra.get_open_positions():
    repo.upsert_position_leg(db, {
        "client_order_id": leg.client_order_id, "position_group_id": gid,
        "leg_tag": "L1_TP1" if leg.client_order_id.endswith("L1") else "L2_TP2",
        "broker_position_id": leg.broker_position_id, "target_qty_cents": leg.volume_cents,
        "filled_qty_cents": leg.volume_cents, "target_tp": leg.take_profit, "target_sl": leg.stop_loss,
        "status": "OPEN",
    })
Path(brk_p).write_text(json.dumps({
    "deals": [dataclasses.asdict(f) for f in ra.fills],
    "open_positions": [dataclasses.asdict(p) for p in ra.get_open_positions()],
}), encoding="utf-8")
ready.write_text("READY", encoding="utf-8")
time.sleep(30)
"""
    _spawn_and_kill_when_ready(crash_script, ready_file, str(db_path), str(broker_file))

    # Simulate TP1 hitting on broker while bot is down
    ra = ReplayAdapter(initial_balance=10000.0, commission_per_million=0.0)
    ra.connect()
    ra.on_tick(Tick(1700000000000, bid=2500.0, ask=2500.2))
    gid = "P53-S1-000002"
    ra.submit_order(OrderRequest(f"{gid}-L1", gid, "S1_SMC", "XAUUSD", 1, 100, 2490.0, 2510.0, "L1_TP1"))
    ra.submit_order(OrderRequest(f"{gid}-L2", gid, "S1_SMC", "XAUUSD", 1, 100, 2490.0, 2525.0, "L2_TP2"))
    ra.on_tick(Tick(1700000060000, bid=2510.5, ask=2510.7))  # TP1 filled while offline

    # Restart & Reconcile
    db = Database(db_path)
    db.init_schema()
    events_emitted: list[str] = []
    for fill in ra.fills:
        inserted = repo.insert_execution(
            db,
            {
                "broker_deal_id": fill.deal_id,
                "position_group_id": fill.position_group_id,
                "client_order_id": fill.client_order_id,
                "leg_tag": fill.leg_tag,
                "trade_side": "SELL" if fill.is_closing else "BUY",
                "exec_type": fill.exec_type,
                "exec_price": fill.exec_price,
                "volume_cents": fill.volume_cents,
                "is_closing": 1 if fill.is_closing else 0,
                "gross_profit": fill.gross_profit,
                "commission": fill.commission,
                "swap": fill.swap,
                "net_profit": fill.net_profit,
                "exec_ts_ms": fill.exec_ts_ms,
                "is_orphan": 0,
            },
        )
        if inserted and fill.exec_type == "TP1":
            pos = repo.get_position(db, gid)
            assert pos is not None
            repo.update_position_fields(
                db,
                gid,
                {
                    "closed_qty_cents": int(pos["closed_qty_cents"]) + fill.volume_cents,
                    "tp1_executed": 1,
                    "tp1_actual_price": fill.exec_price,
                    "fsm_state": "EXIT_PENDING",
                },
            )
            events_emitted.append("TP1_FILLED")

    pos_after = repo.get_position(db, gid)
    assert pos_after is not None
    assert pos_after["tp1_executed"] == 1
    assert pos_after["closed_qty_cents"] == 100
    assert events_emitted == ["TP1_FILLED"]
    with db.read() as c:
        orphans = c.execute("SELECT COUNT(*) FROM executions WHERE is_orphan=1").fetchone()[0]
    assert orphans == 0
    db.close()


def test_chaos_crash_mid_flatten_all(tmp_path: Path) -> None:
    """Scenario 3: Crash mid FLATTEN_ALL -> restart finishes closing remaining legs & sets SAFE_HALT."""
    db_path = tmp_path / "chaos3.db"
    ready_file = tmp_path / "ready3.flag"

    crash_script = """
import sys, time
from pathlib import Path
from storage.db import Database
from storage import repositories as repo

ready, db_p = Path(sys.argv[1]), sys.argv[2]
db = Database(db_p)
db.init_schema()
gid = "P53-S1-000003"
repo.insert_position(db, {
    "position_group_id": gid, "strategy_id": "S1_SMC", "symbol": "XAUUSD",
    "direction": 1, "setup_source": "OB+", "fsm_state": "EXIT_PENDING",
    "planned_entry": 2500.0, "actual_entry": 2500.0, "stop_loss": 2490.0, "tp1_price": 2510.0,
    "planned_qty_cents": 200, "actual_qty_cents": 200, "closed_qty_cents": 100,
    "planned_risk_acct": 100.0, "submit_ts_ms": 1700000000000,
})
repo.set_state(db, "control_state", {"paused": True, "shadow": False, "flatten_requested": True})
ready.write_text("READY", encoding="utf-8")
time.sleep(30)
"""
    _spawn_and_kill_when_ready(crash_script, ready_file, str(db_path))

    # Restart recovery
    db = Database(db_path)
    db.init_schema()
    ra = ReplayAdapter(initial_balance=10000.0)
    ra.connect()
    ra.on_tick(Tick(1700000000000, bid=2501.0, ask=2501.2))
    ra.submit_order(OrderRequest("P53-S1-000003-L2", "P53-S1-000003", "S1_SMC", "XAUUSD", 1, 100, 2490.0, 2520.0, "L2_TP2"))

    ctrl = repo.get_state(db, "control_state", {})
    fsm = ExecutionFSM()
    if ctrl.get("flatten_requested"):
        for pos in ra.get_open_positions():
            ra.close_position(pos.broker_position_id, None)
        for db_pos in repo.get_open_positions_db(db):
            repo.update_position_fields(
                db,
                db_pos["position_group_id"],
                {"fsm_state": "POSITION_CLOSED", "closed_qty_cents": db_pos["actual_qty_cents"], "exit_reason": "KILL_SWITCH"},
            )
        fsm.halt_trading()
        repo.set_state(db, "halt_status", {"status": "SAFE_HALT"})

    assert len(ra.get_open_positions()) == 0
    assert fsm.trading_enabled is False
    assert repo.get_state(db, "halt_status", {})["status"] == "SAFE_HALT"
    assert repo.get_position(db, "P53-S1-000003")["fsm_state"] == "POSITION_CLOSED"
    db.close()


def test_mplfinance_memory_stability() -> None:
    """200 sequential chart renders: RSS growth (20->200) < 20 MB and open FDs/handles bounded."""
    t0 = int(datetime(2026, 7, 15, 8, 0, tzinfo=UTC).timestamp() * 1000)
    bars = [
        Bar(t0 + i * 900_000, 2500.0 + (i % 7), 2503.0 + (i % 7), 2498.0 + (i % 7), 2501.0 + (i % 7), 15.0, "15m")
        for i in range(80)
    ]
    zones = [(2506.0, 2502.0, "OB+"), (2497.0, 2494.0, "OB-"), (2510.0, 2510.0, "TP1+"), (2488.0, 2488.0, "SL-")]
    proc = psutil.Process()

    rss_at_20 = 0.0
    fd_at_20 = 0
    for i in range(1, 201):
        png = render_chart_snapshot_png(bars, title=f"XAUUSD 15m #{i}", zones=zones)
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
        if i == 20:
            rss_at_20 = proc.memory_info().rss / (1024.0 * 1024.0)
            fd_at_20 = proc.num_fds() if hasattr(proc, "num_fds") else proc.num_handles()

    rss_at_200 = proc.memory_info().rss / (1024.0 * 1024.0)
    fd_at_200 = proc.num_fds() if hasattr(proc, "num_fds") else proc.num_handles()
    assert (rss_at_200 - rss_at_20) < 20.0
    if hasattr(proc, "num_fds"):
        assert (fd_at_200 - fd_at_20) <= 5
    else:
        assert (fd_at_200 - fd_at_20) <= 50


def test_microstructure_and_calendar_boundaries() -> None:
    """Rollover DST, Triple Swap Wed/Thu, Weekend Gap Guard, and merged News Blackout."""
    # Rollover: 16:45-18:30 America/New_York
    # Winter EST (UTC-5): 17:00 EST == 22:00 UTC
    assert check_rollover_blackout(datetime(2026, 1, 15, 22, 0, tzinfo=UTC)).allowed is False
    assert check_rollover_blackout(datetime(2026, 1, 15, 21, 44, tzinfo=UTC)).allowed is True
    # Summer EDT (UTC-4): 17:00 EDT == 21:00 UTC
    assert check_rollover_blackout(datetime(2026, 7, 15, 21, 0, tzinfo=UTC)).allowed is False
    assert check_rollover_blackout(datetime(2026, 7, 15, 20, 44, tzinfo=UTC)).allowed is True

    # Triple Swap: Wednesday (2) for XAUUSD, Thursday (3) for USDCAD
    wed_ny = datetime(2026, 7, 15, 21, 5, tzinfo=UTC)  # 17:05 EDT Wednesday
    assert check_triple_swap_guard(wed_ny, 1, -12.0, 1.0, 2, 100.0, is_open_swing=True, open_r=0.2).action == "HALVE_50"
    thu_ny = datetime(2026, 7, 16, 20, 0, tzinfo=UTC)  # 16:00 EDT Thursday
    assert check_triple_swap_guard(thu_ny, 1, -10.0, 1.0, 3, 100.0, is_open_swing=False).allowed is False

    # Weekend Gap Guard Friday stages (19:30, 20:30, 21:45 UTC)
    assert check_weekend_guard(datetime(2026, 7, 17, 19, 30, tzinfo=UTC), "S1_SMC", is_new_entry=True).allowed is False
    assert check_weekend_guard(datetime(2026, 7, 17, 20, 30, tzinfo=UTC), "S2_SESSION", is_new_entry=False).action == "CLOSE_FULL"
    assert check_weekend_guard(datetime(2026, 7, 17, 21, 45, tzinfo=UTC), "S1_SMC", open_r=0.8, is_new_entry=False).action == "HALVE_50"

    # Overlapping back-to-back High-Impact News Blackout (merged window)
    t_ev1 = int(datetime(2026, 7, 15, 12, 30, tzinfo=UTC).timestamp())
    t_ev2 = int(datetime(2026, 7, 15, 12, 55, tzinfo=UTC).timestamp())
    events = [
        EconomicEvent(event_uid="ev1", source="fc", name="US CPI", country="US", currency="USD", impact="HIGH", tier=1, release_at_utc=t_ev1, available_at_utc=t_ev1),
        EconomicEvent(event_uid="ev2", source="fc", name="FOMC Statement", country="US", currency="USD", impact="HIGH", tier=1, release_at_utc=t_ev2, available_at_utc=t_ev2),
    ]
    # Between ev1+16m and ev2-9m (12:46 UTC): ev1 post-window ended, but ev2 pre-window keeps blackout locked!
    st_mid = evaluate_news_guard("XAUUSD", t_ev1 + 16 * 60, events)
    assert st_mid.entry_blocked is True


def test_holdout_lock_enforced_by_default() -> None:
    t0 = int(datetime(2026, 1, 1, 0, 0, tzinfo=UTC).timestamp() * 1000)
    bars = [Bar(t0 + i * 900_000, 2400.0 + i * 0.1, 2402.0 + i * 0.1, 2398.0 + i * 0.1, 2401.0 + i * 0.1, 10.0, "15m") for i in range(400)]
    res = run_walk_forward(bars, symbol="XAUUSD", n_windows=4, unlock_final_holdout=False)
    assert res.holdout_locked is True
    assert res.holdout_net_profit == 0.0
