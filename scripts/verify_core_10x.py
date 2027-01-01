"""10x Repeated Full-Core + Demo-Mode End-to-End Verification (real XAUUSD CSV bars, zero mocks)."""
from __future__ import annotations

import csv
import pathlib
import sys
import tempfile
import time

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from fastapi.testclient import TestClient

from api.auth_tma import create_session_jwt
from api.server import create_app
from brokers.replay_adapter import ReplayAdapter
from config.settings import Settings
from core.capital_router import route_capital_for_trade
from core.execution_coordinator import ExecutionCoordinator
from core.execution_fsm import ExecutionFSM
from core.orchestrator import MarketCycleSnapshot, UnifiedOrchestrator
from core.quant_brain.feature_engine import QuantFeatureBar
from core.risk_service import UnifiedRiskRequest, evaluate_unified_order_risk
from scripts.shadow_2027_monitor import DEFAULT_PROTOCOL_PATH, load_and_verify_protocol

EQUITIES = (10.0, 25.0, 50.0, 100.0, 250.0, 500.0, 1000.0, 10000.0, 100000.0)
LEVERAGES = (10.0, 20.0, 30.0, 50.0, 100.0, 200.0, 500.0, 1000.0)


def _extract_real_tail_csv(src: pathlib.Path, dst: pathlib.Path, n_rows: int = 240) -> None:
    lines = src.read_text(encoding="utf-8").splitlines()
    header = lines[0]
    tail = lines[-n_rows:]
    dst.write_text("\n".join([header, *tail]) + "\n", encoding="utf-8", newline="\n")


def _run_one_round(round_idx: int, real_tail_csv: pathlib.Path) -> None:
    # 1. 72-cell Equity x Leverage matrix across XAUUSD, XAUUSDC, XAUUSDM, EURUSD
    checked = 0
    for eq in EQUITIES:
        for lev in LEVERAGES:
            for sym, sl in (("XAUUSD", 6.0), ("XAUUSDC", 6.0), ("XAUUSDM", 6.0), ("EURUSD", 0.0012)):
                px = 1.10 if sym == "EURUSD" else 2600.0
                d = route_capital_for_trade(
                    equity_usd=eq, symbol=sym, sl_dist=sl, entry_price=px, leverage=lev, free_margin=eq
                )
                checked += 1
                if d.allowed:
                    assert d.post_sl_margin_level_pct >= 100.0, f"Stop-Out violation on {sym} eq={eq} lev={lev}: {d}"
                    assert d.margin_util_pct <= 40.5, f"Margin cap violation on {sym} eq={eq} lev={lev}: {d}"
                # Cent Gold must ALWAYS work at >= $25 across all leverages
                if sym == "XAUUSDC" and eq >= 25.0:
                    assert d.allowed is True, f"XAUUSDC failed at eq={eq} lev={lev}: {d}"
    assert checked == 288

    # 2. Unified Risk Service checks across leverages & stale quotes
    now_s = time.time()
    r_ok = evaluate_unified_order_risk(
        UnifiedRiskRequest(
            symbol="XAUUSD", direction=1, entry_price=2600.0, sl_price=2595.0, tp_price=2612.0,
            equity=1000.0, requested_risk_pct=1.0, quote_ts_ms=now_s * 1000.0, now_sec=now_s,
            leverage=20.0, free_margin=1000.0,
        )
    )
    assert r_ok.approved is True and r_ok.final_risk_pct <= 1.05 and r_ok.margin_util_pct <= 40.5
    r_stale = evaluate_unified_order_risk(
        UnifiedRiskRequest(
            symbol="XAUUSD", direction=1, entry_price=2600.0, sl_price=2595.0, tp_price=2612.0,
            equity=1000.0, quote_ts_ms=(now_s - 60.0) * 1000.0, now_sec=now_s, enforce_quote_age=True,
        )
    )
    assert r_stale.approved is False and r_stale.reason == "STALE_QUOTE"
    r_zero_eq = evaluate_unified_order_risk(
        UnifiedRiskRequest(
            symbol="XAUUSD", direction=1, entry_price=2600.0, sl_price=2595.0, tp_price=2612.0,
            equity=0.0, quote_ts_ms=now_s * 1000.0, now_sec=now_s,
        )
    )
    assert r_zero_eq.approved is False and r_zero_eq.reason == "EQUITY_UNAVAILABLE"

    # 3. 6-Module Orchestrator + ExecutionCoordinator + Shadow 2027 Protocol integrity
    _, ok_proto, reason_proto = load_and_verify_protocol(DEFAULT_PROTOCOL_PATH)
    assert ok_proto is True, reason_proto

    fsm = ExecutionFSM()
    coord = ExecutionCoordinator(fsm)
    assert coord.can_submit_new_entry() == (False, "NOT_RECONCILED")
    fsm.mark_reconciled()
    assert coord.can_submit_new_entry() == (True, "OK")

    # 4. Full Demo-Mode FastAPI App on REAL XAUUSD CSV tail bars
    with tempfile.TemporaryDirectory() as td:
        sec = "v" * 32
        jwt_sec = "j" * 32
        cfg = Settings(
            _env_file=None,
            PIP_ENV="DEMO",
            DB_PATH=str(pathlib.Path(td) / f"demo_r{round_idx}.db"),
            TELEGRAM_ADMIN_ID="805602761",
            TELEGRAM_WEBHOOK_SECRET=sec,
            BROKER_MASTER_KEY="m" * 32,
            JWT_SECRET=jwt_sec,
            ENABLE_ORDER_LIFECYCLE_TRACKER=True,
            ENABLE_MODEL_GOVERNANCE_GATE=True,
            ENABLE_EXPERIMENT_REGISTRY=True,
        )
        tok = create_session_jwt(805602761, jwt_sec, ttl_sec=900)
        hdr = {"Authorization": f"Bearer {tok}"}
        app = create_app(cfg, csv_path=str(real_tail_csv), enable_live_feed=False)
        with TestClient(app) as client:
            resp = client.get("/api/v2/brain/status", headers=hdr)
            assert resp.status_code == 200
            body = resp.json()
            assert body["unified_orchestrator_6m"]["enabled"] is True
            assert set(body["unified_orchestrator_6m"]["modules"].keys()) == {
                "quant_math", "news_macro", "predictive_meta", "decision_arbiter", "execution", "sync_supervisor"
            }
            assert cfg.AUTO_TRADE_TIMEFRAMES == ("15m", "1H")


def main() -> int:
    t0 = time.time()
    src_csv = REPO / "data" / "xauusd_15m_2020_now.csv"
    with tempfile.TemporaryDirectory() as td:
        tail_csv = pathlib.Path(td) / "xauusd_15m_real_tail.csv"
        _extract_real_tail_csv(src_csv, tail_csv, n_rows=240)
        for r in range(1, 11):
            rt0 = time.time()
            _run_one_round(r, tail_csv)
            print(f"[ROUND {r:02d}/10] PASS ({time.time()-rt0:.2f}s) | 288 cap×lev cells + risk_service + Demo API + 6m orchestrator + 2027 hash", flush=True)
    print(f"ALL 10/10 ROUNDS PASSED in {time.time()-t0:.2f}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
