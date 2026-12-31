"""Regression tests for Zyphron 3.0 Independent Verification audit fixes."""
from __future__ import annotations

import ast
import csv
from datetime import datetime, timezone
from pathlib import Path

import pytest

from core.execution_fsm import (
    DealFillRecord,
    OrderLifecycleState,
    OrderLifecycleTracker,
)
from storage import quant_repo
from storage.db import Database


def test_order_lifecycle_overfill_transitions_to_reconciling():
    tracker = OrderLifecycleTracker(
        client_order_id="G1-S1",
        correlation_id="corr-overfill-1",
        requested_volume=0.03,
    )
    tracker.transition(OrderLifecycleState.SENT, "submit")
    tracker.transition(OrderLifecycleState.ACCEPTED, "ack")

    applied = tracker.apply_deal(
        DealFillRecord(deal_id="D1", volume=0.05, fill_price=2650.0, commission=0.25, ts_utc=1700000001)
    )
    assert applied is True
    assert tracker.filled_volume == pytest.approx(0.05)
    assert tracker.state == OrderLifecycleState.RECONCILING
    assert any("OVERFILL_DETECTED:D1" in r for _, _, r in tracker.history)


def test_order_lifecycle_ignores_stale_out_of_order_accepted():
    t_part = OrderLifecycleTracker(
        client_order_id="G2-S1",
        correlation_id="corr-ooo-1",
        requested_volume=0.04,
    )
    t_part.transition(OrderLifecycleState.SENT, "submit")
    t_part.apply_deal(DealFillRecord(deal_id="D1", volume=0.02, fill_price=2650.0, ts_utc=1700000002))
    assert t_part.state == OrderLifecycleState.PARTIALLY_FILLED
    t_part.transition(OrderLifecycleState.ACCEPTED, "late_ack")
    assert t_part.state == OrderLifecycleState.PARTIALLY_FILLED

    t_full = OrderLifecycleTracker(
        client_order_id="G3-S1",
        correlation_id="corr-ooo-2",
        requested_volume=0.04,
    )
    t_full.transition(OrderLifecycleState.SENT, "submit")
    t_full.apply_deal(DealFillRecord(deal_id="D2", volume=0.04, fill_price=2651.0, ts_utc=1700000003))
    assert t_full.state == OrderLifecycleState.FILLED
    t_full.transition(OrderLifecycleState.ACCEPTED, "late_ack")
    assert t_full.state == OrderLifecycleState.FILLED


def test_correlation_id_persists_on_fresh_and_legacy_db(tmp_path):
    # Fresh DB path
    fresh_db = Database(tmp_path / "fresh_demo.db")
    fresh_db.init_schema()
    quant_repo.insert_trade_proposal(
        fresh_db,
        {
            "proposal_id": "P-FRESH-1",
            "correlation_id": "CORR-FRESH-XYZ",
            "symbol": "XAUUSD",
            "timeframe": "15m",
            "strategy_id": "PIP_UNIFIED",
            "direction": 1,
            "entry_price": 2650.0,
            "sl_price": 2645.0,
            "tp1_price": 2657.5,
            "tp2_price": 2662.0,
            "tp3_price": 2666.0,
            "rr_ratio": 2.4,
            "confidence": 75.0,
            "created_at_utc": 1700000100,
            "expires_at_utc": 1700001900,
        },
    )
    rows_fresh = quant_repo.list_trade_proposals(fresh_db)
    assert rows_fresh[0]["correlation_id"] == "CORR-FRESH-XYZ"
    fresh_db.close()

    # Legacy DB missing correlation_id column (simulating pre-migration table)
    legacy_path = tmp_path / "legacy_demo.db"
    legacy_db = Database(legacy_path)
    legacy_db.init_schema()
    with legacy_db.write() as c:
        c.execute("DROP TABLE trade_proposals")
        c.execute(
            """
            CREATE TABLE trade_proposals (
                proposal_id TEXT PRIMARY KEY,
                symbol TEXT NOT NULL,
                timeframe TEXT NOT NULL,
                strategy_id TEXT NOT NULL,
                direction INTEGER NOT NULL,
                entry_price REAL NOT NULL,
                sl_price REAL NOT NULL,
                tp1_price REAL NOT NULL,
                tp2_price REAL,
                tp3_price REAL,
                rr_ratio REAL NOT NULL,
                confidence REAL NOT NULL,
                macro_bias REAL DEFAULT 0.0,
                news_guard_ok INTEGER DEFAULT 1,
                reasons_json TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at_utc INTEGER NOT NULL,
                expires_at_utc INTEGER NOT NULL
            )
            """
        )
    legacy_db.init_schema()
    quant_repo.insert_trade_proposal(
        legacy_db,
        {
            "proposal_id": "P-LEG-1",
            "correlation_id": "CORR-LEG-999",
            "symbol": "XAUUSD",
            "timeframe": "1H",
            "strategy_id": "PIP_UNIFIED",
            "direction": -1,
            "entry_price": 2660.0,
            "sl_price": 2665.0,
            "tp1_price": 2652.0,
            "rr_ratio": 1.6,
            "confidence": 72.0,
            "created_at_utc": 1700000200,
            "expires_at_utc": 1700002000,
        },
    )
    rows_leg = quant_repo.list_trade_proposals(legacy_db)
    assert rows_leg[0]["correlation_id"] == "CORR-LEG-999"
    legacy_db.close()


def test_telegram_handler_fails_closed_when_equity_unavailable():
    src = Path(__file__).resolve().parents[1].joinpath("bot", "handlers.py").read_text(encoding="utf-8")
    assert "if eq_tg <= 0:" in src
    assert "EQUITY_UNAVAILABLE" in src
    assert "eff_lot = min_lot" not in src


def _make_dummy_csv(path: Path) -> None:
    t0 = int(datetime(2026, 7, 1, 8, 0, tzinfo=timezone.utc).timestamp())
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "open", "high", "low", "close", "volume"])
        px = 2400.0
        for i in range(120):
            o, c = px, px + (1.0 if i % 2 == 0 else -0.8)
            w.writerow([t0 + i * 900, o, max(o, c) + 0.5, min(o, c) - 0.5, c, 25.0])
            px = c


@pytest.mark.parametrize("enabled", [True, False])
def test_zyphron3_feature_flags_toggle_runtime_and_brain_status(tmp_path, enabled: bool):
    pytest.importorskip("fastapi")
    pytest.importorskip("aiogram")
    from fastapi.testclient import TestClient

    from api.auth_tma import create_session_jwt
    from api.server import create_app
    from config.settings import Settings

    csv_path = tmp_path / f"xau_{enabled}.csv"
    _make_dummy_csv(csv_path)
    sec = "z" * 32
    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / f"demo_flags_{enabled}.db"),
        TELEGRAM_ADMIN_ID="805602761",
        TELEGRAM_WEBHOOK_SECRET=sec,
        ENABLE_ORDER_LIFECYCLE_TRACKER=enabled,
        ENABLE_MODEL_GOVERNANCE_GATE=enabled,
        ENABLE_EXPERIMENT_REGISTRY=enabled,
    )
    tok = create_session_jwt(805602761, sec, ttl_sec=900)
    hdr = {"Authorization": f"Bearer {tok}"}

    app = create_app(cfg, csv_path=str(csv_path), enable_live_feed=False)
    with TestClient(app) as client:
        assert (app.state.order_trackers is not None) is enabled
        assert (app.state.model_governance_gate is not None) is enabled
        assert app.state.experiment_registry_enabled is enabled

        resp = client.get("/api/v2/brain/status", headers=hdr)
        assert resp.status_code == 200
        gov = resp.json()["zyphron3_governance"]
        assert gov["order_lifecycle_tracker_enabled"] is enabled
        assert gov["model_governance_gate_enabled"] is enabled
        assert gov["experiment_registry_enabled"] is enabled
        assert gov["tracked_orders_count"] == 0
        assert gov["recent_experiments_count"] == 0


def test_research_script_has_zero_holdout_leakage_in_decision_rules():
    script_path = Path(__file__).resolve().parents[1].joinpath("scripts", "run_zyphron3_research_cycles.py")
    src = script_path.read_text(encoding="utf-8")
    tree = ast.parse(src)

    def _has_m_ho_name(node: ast.AST) -> bool:
        return any(isinstance(n, ast.Name) and n.id.startswith("m_ho_") for n in ast.walk(node))

    for node in ast.walk(tree):
        if isinstance(node, ast.If):
            assert not _has_m_ho_name(node.test), f"Holdout variable leaked into if condition at line {node.lineno}"
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if "decision" in targets or "reason" in targets:
                assert not _has_m_ho_name(node.value), f"Holdout variable leaked into decision/reason at line {node.lineno}"
