"""Phase A+B tests: Quant Brain purity, zero-lookahead features, synthesizer, online learner, all-TF, & API."""
from __future__ import annotations

import time

import ast
import math
from pathlib import Path

from fastapi.testclient import TestClient

from api.auth_tma import create_session_jwt
from api.market_data import MarketDataService
from api.server import create_app
from config.settings import Settings
from core.models import Bar
from core.quant_brain import (
    MarketAdvisor,
    OnlineAdaptiveLearner,
    StrategyGenome,
    extract_quant_features,
    synthesize_strategies,
)
from storage import quant_repo
from storage.db import Database


def _make_gold_bars(count: int = 800) -> list[Bar]:
    bars: list[Bar] = []
    t0 = 1_640_995_200_000  # 2022-01-01 00:00 UTC
    px = 1800.0
    for i in range(count):
        wave = 6.0 * math.sin(i / 18.0) + 0.08 * i
        c = px + wave
        o = c - 1.2 * math.cos(i / 7.0)
        h = max(o, c) + 2.5
        l = min(o, c) - 2.5
        bars.append(Bar(t0 + i * 900_000, round(o, 2), round(h, 2), round(l, 2), round(c, 2), 100.0, "15m"))
    return bars


def test_quant_brain_single_brain_purity() -> None:
    forbidden = {"ctrader_open_api", "fastapi", "aiogram", "pandas", "talib"}
    qdir = Path(__file__).resolve().parent.parent / "core" / "quant_brain"
    for py in qdir.glob("*.py"):
        tree = ast.parse(py.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top not in forbidden, f"{py.name} imports forbidden module {top}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                assert top not in forbidden, f"{py.name} imports forbidden module {top}"


def test_quant_features_synthesizer_and_advisor() -> None:
    bars = _make_gold_bars(1500)
    feats = extract_quant_features(bars)
    assert len(feats) == 1500 - 205
    assert all(f.atr14 > 0 for f in feats)
    assert all(f.session in ("ASIA", "LONDON", "NEWYORK", "OFF") for f in feats)

    synths = synthesize_strategies(feats, bars, population_size=24, generations=4, top_k=3, seed=42)
    assert len(synths) >= 1
    for res in synths:
        assert res.genome.strategy_id.startswith("SYN_")
        assert len(res.rules_learned) >= 4
        # Round-trip JSON genome
        g2 = StrategyGenome.from_dict(res.genome.to_dict())
        assert g2.entry_trigger == res.genome.entry_trigger

    advisor = MarketAdvisor()
    props = advisor.evaluate_bar(feats[-1], feats[-2], [synths[0].genome], news_blocked=False)
    assert isinstance(props, list)


def test_online_adaptive_learner_drift_and_lessons() -> None:
    learner = OnlineAdaptiveLearner(ph_delta=0.05, ph_threshold=2.0)
    rep = None
    for _ in range(20):
        rep = learner.record_outcome("SYN_01", 2, "ASIA", "RANGING", 0.0, -1.0)
    assert rep is not None
    assert rep.drift_status in ("WARNING", "DEMOTE_TO_SHADOW")
    assert rep.worst_session == "ASIA"
    assert any("ASIA" in l for l in rep.lessons)


def test_all_timeframes_in_market_data_service(tmp_path: Path) -> None:
    mds = MarketDataService(csv_path=tmp_path / "missing.csv")
    bars = _make_gold_bars(1000)
    mds.load_bars_15m(bars, symbol="XAUUSD")
    # Also push 1m and 5m live bars
    mds.on_live_closed_bar("XAUUSD", Bar(bars[-1].ts_ms, 2650.0, 2651.0, 2649.0, 2650.5, 10.0, "1m"))
    mds.on_live_closed_bar("XAUUSD", Bar(bars[-1].ts_ms, 2650.0, 2652.0, 2648.0, 2651.0, 25.0, "5m"))

    for tf in ("1m", "5m", "15m", "30m", "1H", "4H", "1D", "1W", "1M"):
        payload = mds.get_candles_payload(tf=tf, limit=10, symbol="XAUUSD")
        assert payload["tf"] == tf
        assert len(payload["bars"]) >= 1


def test_quant_repo_and_v2_macro_synthesized_endpoints(tmp_path: Path) -> None:
    db_path = tmp_path / "demo_qb.db"
    sec = "q" * 32
    cfg = Settings(_env_file=None, PIP_ENV="DEMO", DB_PATH=str(db_path), TELEGRAM_ADMIN_ID="805602761", TELEGRAM_WEBHOOK_SECRET=sec)
    tok = create_session_jwt(805602761, sec, ttl_sec=900)
    hdr = {"Authorization": f"Bearer {tok}"}

    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"))
    with TestClient(app) as client:
        db: Database = app.state.db
        quant_repo.upsert_synthesized_strategy(
            db,
            {
                "strategy_id": "SYN_01",
                "name": "Quant Ema Pullback #1",
                "symbol": "XAUUSD",
                "timeframe": "15m",
                "genome_json": {"entry_trigger": "EMA_PULLBACK", "rules": ["Trigger: EMA_PULLBACK"]},
                "wfe": 0.62,
                "profit_factor": 1.48,
                "win_rate_pct": 44.0,
                "mc95_dd_pct": 8.2,
                "survival_rate_pct": 96.0,
                "oos_trades": 45,
                "oos_return_pct": 38.5,
                "mode": "SHADOW",
                "promoted": True,
            },
        )
        quant_repo.insert_macro_snapshot(
            db,
            {"ts_utc": 1700000000, "symbol": "XAUUSD", "macro_score": 24.5, "mins_to_tier1": 45, "news_blocked": False, "fed_headlines": ["Fed holds rates"]},
        )

        r_mac = client.get("/api/v2/macro", headers=hdr)
        assert r_mac.status_code == 200
        assert r_mac.json()["snapshot"]["macro_score"] == 24.5

        r_syn = client.get("/api/v2/quant/synthesized", headers=hdr)
        assert r_syn.status_code == 200
        assert r_syn.json()["count"] == 1
        assert r_syn.json()["strategies"][0]["strategy_id"] == "SYN_01"

        r_str = client.get("/api/v2/strategies", headers=hdr)
        assert r_str.status_code == 200
        assert any(s["id"] == "SYN_01" and s.get("synthesized") for s in r_str.json()["strategies"])


def test_learning_status_market_status_and_phase_c_proposals(tmp_path: Path, monkeypatch: Any) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr("api.routes_v2.check_rollover_blackout", lambda _dt: SimpleNamespace(allowed=True, reason="OK"))
    db_path = tmp_path / "demo_pc.db"
    sec = "p" * 32
    cfg = Settings(_env_file=None, PIP_ENV="DEMO", DB_PATH=str(db_path), TELEGRAM_ADMIN_ID="805602761", TELEGRAM_WEBHOOK_SECRET=sec)
    tok = create_session_jwt(805602761, sec, ttl_sec=900)
    hdr = {"Authorization": f"Bearer {tok}"}

    submitted: list[tuple[Any, ...]] = []
    closed_ids: list[int] = []

    class _MockAdapter:
        connected = True
        reconciled = True

        def get_open_positions(self):
            return [SimpleNamespace(broker_position_id=77, client_order_id="c1", symbol="XAUUSD", direction=1, volume_cents=100, entry_price=2650.0, stop_loss=2651.0, take_profit=2670.0)]

        def get_equity(self) -> float:
            # $2,500 equity keeps 0.01 lot XAUUSD with $10 SL at 0.40% risk (inside unified risk cap).
            return 2500.0

        def submit_two_leg_entry(self, *args: Any) -> list[str]:
            submitted.append(args)
            return ["PR-L1", "PR-L2"]

        def close_position(self, pos_id: int, _vol: Any = None) -> None:
            closed_ids.append(pos_id)

    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"))
    with TestClient(app) as client:
        app.state.adapter = _MockAdapter()
        app.state.fsm.mark_reconciled()

        st = client.get("/api/status", headers=hdr)
        assert st.status_code == 200
        assert "market_status" in st.json()
        assert "is_open" in st.json()["market_status"]

        ls = client.get("/api/v2/learning/status", headers=hdr)
        assert ls.status_code == 200
        assert ls.json()["stage"] == "IDLE"

        r_cls = client.post("/api/v2/positions/77/close", headers=hdr)
        assert r_cls.status_code == 200
        assert closed_ids == [77]

        quant_repo.insert_trade_proposal(
            app.state.db,
            {
                "proposal_id": "PROP-TEST-1",
                "symbol": "XAUUSD",
                "timeframe": "15m",
                "strategy_id": "SYN_01",
                "direction": 1,
                "entry_price": 2650.0,
                "sl_price": 2640.0,
                "tp1_price": 2665.0,
                "tp2_price": 2675.0,
                "rr_ratio": 2.5,
                "confidence": 82.0,
                "macro_bias": 12.0,
                "news_guard_ok": True,
                "reasons": ["Trigger=BB_MEAN_REVERSION"],
                "status": "PENDING",
                "created_at_utc": int(time.time()),
                "expires_at_utc": int(time.time()) + 1800,
            },
        )
        r_list = client.get("/api/v2/proposals?status=PENDING", headers=hdr)
        assert r_list.status_code == 200
        assert len(r_list.json()["proposals"]) == 1

        r_exec = client.post("/api/v2/proposals/PROP-TEST-1/execute", headers=hdr, json={"lots": 0.01})
        assert r_exec.status_code == 200
        assert r_exec.json()["status"] == "EXECUTED"
        assert r_exec.json()["lots"] == 0.01
        assert len(submitted) == 1

        quant_repo.insert_trade_proposal(
            app.state.db,
            {
                "proposal_id": "PROP-TEST-2",
                "symbol": "XAUUSD",
                "timeframe": "15m",
                "strategy_id": "SYN_01",
                "direction": -1,
                "entry_price": 2650.0,
                "sl_price": 2660.0,
                "tp1_price": 2635.0,
                "tp2_price": 2625.0,
                "rr_ratio": 2.5,
                "confidence": 75.0,
                "macro_bias": -10.0,
                "news_guard_ok": True,
                "reasons": ["Test"],
                "status": "PENDING",
                "created_at_utc": 1700000000,
                "expires_at_utc": 1700001800,
            },
        )
        r_dis = client.post("/api/v2/proposals/PROP-TEST-2/dismiss", headers=hdr)
        assert r_dis.status_code == 200
        assert r_dis.json()["status"] == "DISMISSED"


def test_candles_before_pagination_returns_older_history(tmp_path: Path) -> None:
    app = create_app(
        Settings(_env_file=None, PIP_ENV="DEMO", DB_PATH=str(tmp_path / "demo_pg.db"), TELEGRAM_ADMIN_ID="805602761", TELEGRAM_WEBHOOK_SECRET="s" * 32),
        csv_path=str(tmp_path / "missing.csv"),
    )
    tok = create_session_jwt(805602761, "s" * 32, ttl_sec=900)
    hdr = {"Authorization": f"Bearer {tok}"}
    bars = _make_gold_bars(120)
    with TestClient(app) as client:
        app.state.market_data.load_bars_batch("XAUUSD", "15m", bars)
        r1 = client.get("/api/candles?symbol=XAUUSD&tf=15m&limit=50", headers=hdr)
        assert r1.status_code == 200
        j1 = r1.json()
        assert len(j1["bars"]) == 50
        assert j1["has_more"] is True
        assert j1["total_bars"] == 120

        oldest = j1["bars"][0]["time"]
        r2 = client.get(f"/api/candles?symbol=XAUUSD&tf=15m&limit=50&before={oldest}", headers=hdr)
        assert r2.status_code == 200
        j2 = r2.json()
        assert len(j2["bars"]) == 50
        assert j2["bars"][-1]["time"] < oldest
        assert j2["has_more"] is True
