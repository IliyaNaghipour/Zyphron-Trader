"""WO-05 unit tests: symbol contract audit & Demo ledger reconciliation."""
from __future__ import annotations

from pathlib import Path

from scripts.audit_demo_reconciliation import audit_reconciliation
from scripts.verify_ctrader_symbols import _default_dry_run_specs, audit_symbol_specs
from storage import repositories as repo
from storage.db import Database


def test_verify_ctrader_symbols_dry_run() -> None:
    report = audit_symbol_specs(_default_dry_run_specs(), account_mode="HEDGING")
    assert report["ok"] is True
    assert report["symbols_audited"] == 5
    for row in report["results"]:
        assert row["test_vol_cents"] >= row["minVolume"]
        assert row["test_vol_cents"] % row["stepVolume"] == 0


def test_audit_demo_reconciliation_zero_delta(tmp_path: Path) -> None:
    db_path = tmp_path / "demo_ledger.db"
    db = Database(db_path)
    db.init_schema()
    repo.insert_position(db, {
        "position_group_id": "P53-S1-000010", "strategy_id": "S1_SMC", "symbol": "XAUUSD",
        "direction": 1, "setup_source": "OB+", "fsm_state": "POSITION_CLOSED",
        "planned_entry": 2600.0, "actual_entry": 2600.0, "stop_loss": 2590.0, "tp1_price": 2615.0,
        "planned_qty_cents": 200, "actual_qty_cents": 200, "closed_qty_cents": 200,
        "planned_risk_acct": 100.0, "submit_ts_ms": 1700000000000,
    })
    repo.insert_execution(db, {
        "broker_deal_id": 5001, "position_group_id": "P53-S1-000010", "client_order_id": "P53-S1-000010-L1",
        "leg_tag": "L1_TP1", "trade_side": "BUY", "exec_type": "ENTRY", "exec_price": 2600.0,
        "volume_cents": 200, "is_closing": 0, "gross_profit": 0.0, "commission": 1.5, "swap": 0.0,
        "net_profit": -1.5, "exec_ts_ms": 1700000000000, "is_orphan": 0,
    })
    repo.insert_execution(db, {
        "broker_deal_id": 5002, "position_group_id": "P53-S1-000010", "client_order_id": "P53-S1-000010-L1",
        "leg_tag": "L1_TP1", "trade_side": "SELL", "exec_type": "TP1", "exec_price": 2615.0,
        "volume_cents": 200, "is_closing": 1, "gross_profit": 30.0, "commission": 1.5, "swap": -0.5,
        "net_profit": 28.0, "exec_ts_ms": 1700000060000, "is_orphan": 0,
    })
    db.close()

    broker_deals = [
        {"deal_id": 5001, "net_profit": -1.5},
        {"deal_id": 5002, "net_profit": 28.0},
    ]
    res = audit_reconciliation(db_path, broker_deals)
    assert res["ok"] is True
    assert res["orphan_count"] == 0
    assert res["delta"] == 0.0
