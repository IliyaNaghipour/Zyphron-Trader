"""Tests for market status, multi-TF aggregation, and end-to-end auto-trading."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.server import _compute_market_status, create_app
from config.settings import Settings
from core.models import Bar
from core.quant_brain.advisor import TradeProposal
from storage import quant_repo


def test_compute_market_status_ny_schedule_and_live_tick() -> None:
    # Sunday 23:21 UTC = 18:21 NY (market open!)
    sun_open = datetime(2026, 12, 13, 23, 21, 0, tzinfo=timezone.utc)
    st_open = _compute_market_status(sun_open)
    assert st_open["is_open"] is True
    assert st_open["status"] == "OPEN"

    # Saturday 12:00 UTC without live tick -> closed
    sat_closed = datetime(2026, 12, 12, 12, 0, 0, tzinfo=timezone.utc)
    st_sat = _compute_market_status(sat_closed)
    assert st_sat["is_open"] is False
    assert st_sat["status"] == "WEEKEND_CLOSED"

    # Live tick within 60s overrides schedule
    st_tick = _compute_market_status(sat_closed, last_tick_ts_ms=int((sat_closed.timestamp() - 30) * 1000))
    assert st_tick["is_open"] is True
    assert st_tick["status"] == "OPEN"

    # Weekday 17:30 NY (22:30 UTC in December EST) without live tick -> daily rollover
    mon_rollover = datetime(2026, 12, 14, 22, 30, 0, tzinfo=timezone.utc)
    st_ro = _compute_market_status(mon_rollover)
    assert st_ro["is_open"] is False
    assert st_ro["status"] == "ROLLOVER"


def _make_15m_bars(n: int = 240, base_px: float = 3700.0) -> list[Bar]:
    t0 = (1797100000_000 // 900_000) * 900_000
    bars: list[Bar] = []
    for i in range(n):
        px = base_px + (i % 10) * 0.5
        bars.append(Bar(t0 + i * 900_000, px, px + 1.0, px - 1.0, px + 0.2, 100.0, "15m"))
    return bars


def test_auto_trade_end_to_end_live_vs_shadow_and_disabled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr("api.routes_v2.check_rollover_blackout", lambda _dt: SimpleNamespace(allowed=True, reason="OK"))
    monkeypatch.setattr("api.server.check_rollover_blackout", lambda _dt: SimpleNamespace(allowed=True, reason="OK"))
    cfg = Settings(
        PIP_ENV="DEMO",
        LICENSE_ENFORCE=False,
        DB_PATH=str(tmp_path / "demo_auto.db"),
        TELEGRAM_ADMIN_ID="805602761",
        TELEGRAM_BOT_TOKEN="",
        TELEGRAM_WEBHOOK_SECRET="sec-test-32bytes-minimum-key-123456",
        BROKER_MASTER_KEY="test-master-key-32-bytes-minimum!",
        JWT_SECRET="test-jwt-secret-32-bytes-minimum!",
        CTRADER_CLIENT_ID="",
        CTRADER_CLIENT_SECRET="",
    )
    app = create_app(settings=cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)

    submitted: list[tuple[Any, ...]] = []

    class _MockAdapter:
        connected = True
        reconciled = True
        symbol_specs = {"XAUUSD": SimpleNamespace(lot_size=10_000, step_volume=100, min_volume=100, digits=2)}

        def get_open_positions(self) -> list[Any]:
            return []

        def get_equity(self) -> float:
            return 2500.0

        def submit_two_leg_entry(self, *args: Any) -> list[str]:
            submitted.append(args)
            return ["AT-L1", "AT-L2"]

    proposal_seq = {"n": 0}

    def _fake_evaluate_uni(self: Any, cur: Any, prev: Any, **kwargs: Any) -> Any:
        from core.quant_brain.unified_strategy import UnifiedEvaluation

        proposal_seq["n"] += 1
        return UnifiedEvaluation(
            strategy_id="PIP_UNIFIED",
            symbol="XAUUSD",
            timeframe="15m",
            ts_ms=cur.ts_ms,
            direction=1,
            confluence_score=82.0,
            agreeing_modules=3,
            regime="TRENDING",
            session="NEWYORK",
            is_killzone=True,
            htf_1h_trend=1,
            htf_4h_trend=1,
            macro_bias=10.0,
            news_guard_ok=True,
            entry_price=3730.0,
            sl_price=3720.0,
            tp1_price=3745.0,
            tp2_price=3760.0,
            rr_ratio=2.5,
            filter_reason=None,
            reasons=["Test setup"],
            modules=[],
        )

    monkeypatch.setattr("core.quant_brain.unified_strategy.UnifiedConfluenceStrategy.evaluate", _fake_evaluate_uni)

    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        app.state.adapter = _MockAdapter()
        app.state.fsm.mark_reconciled()
        bars = _make_15m_bars(240)
        app.state.market_data.load_bars_15m(bars, symbol="XAUUSD")
        last_ts = bars[-1].ts_ms
        h4_bars = [Bar(last_ts - (60 - i) * 14_400_000, 3700.0 + i * 0.5, 3702.0 + i * 0.5, 3699.0 + i * 0.5, 3701.0 + i * 0.5, 500.0, "4H") for i in range(60)]
        d1_bars = [Bar(last_ts - (60 - i) * 86_400_000, 3600.0 + i * 2.0, 3605.0 + i * 2.0, 3598.0 + i * 2.0, 3602.0 + i * 2.0, 2000.0, "1D") for i in range(60)]
        app.state.market_data.load_bars_batch("XAUUSD", "4H", h4_bars)
        app.state.market_data.load_bars_batch("XAUUSD", "1D", d1_bars)

        # Seed a synthesized strategy in LIVE mode
        genome = {
            "strategy_id": "SYN_TEST_1",
            "name": "Test Live Strategy",
            "entry_trigger": "EMA_CROSS",
            "require_htf_align": False,
            "allowed_sessions": ["LONDON", "NEWYORK"],
            "allowed_regimes": ["TRENDING", "RANGING"],
            "min_adx": 0.0,
            "max_chop": 100.0,
            "rsi_long_max": 70.0,
            "rsi_short_min": 30.0,
            "macro_align_mode": "ANY",
            "sl_atr_mult": 1.5,
            "rr_ratio": 2.0,
        }
        quant_repo.upsert_synthesized_strategy(
            app.state.db,
            {
                "strategy_id": "SYN_TEST_1",
                "name": "Test Live Strategy",
                "symbol": "XAUUSD",
                "timeframe": "15m",
                "mode": "LIVE",
                "genome_json": json.dumps(genome),
                "profit_factor": 1.5,
                "win_rate_pct": 60.0,
                "oos_trades": 30,
                "promoted": 1,
                "created_at_utc": 1797200000,
            },
        )

        # 1. LIVE + auto_trade=True -> executes 0.01 lot (100 cents) and marks EXECUTED
        from storage import repositories as repo

        repo.set_state(app.state.db, "strategy_modes", {"PIP_UNIFIED": "LIVE"})
        repo.set_state(app.state.db, "user_approved_live_tfs", ["15m"])
        app.state.control_state["auto_trade"] = True
        app.state.control_state["paused"] = False
        app.state.control_state["shadow"] = False
        client.portal.call(app.state.on_bar_closed, "XAUUSD", Bar(last_ts + 900_000, 3730.0, 3731.0, 3729.0, 3730.5, 50.0, "15m"))
        for _ in range(30):
            if len(submitted) == 1:
                break
            time.sleep(0.05)
        assert len(submitted) == 1
        assert submitted[0][1] == "PIP_UNIFIED"
        assert submitted[0][4] == 100
        rows1 = quant_repo.list_trade_proposals(app.state.db, limit=10)
        assert any(r["strategy_id"] == "PIP_UNIFIED" and r["status"] == "EXECUTED" for r in rows1)

        # 2. SHADOW mode -> does NOT execute, stays PENDING
        repo.set_state(app.state.db, "strategy_modes", {"PIP_UNIFIED": "SHADOW"})
        client.portal.call(app.state.on_bar_closed, "XAUUSD", Bar(last_ts + 1_800_000, 3730.5, 3731.5, 3729.5, 3731.0, 50.0, "15m"))
        rows2 = []
        for _ in range(40):
            rows2 = quant_repo.list_trade_proposals(app.state.db, limit=10)
            if any(r["status"] == "PENDING" for r in rows2):
                break
            time.sleep(0.05)
        assert len(submitted) == 1
        assert any(r["status"] == "PENDING" for r in rows2)

        # 3. LIVE + auto_trade=False -> does NOT execute, stays PENDING
        repo.set_state(app.state.db, "strategy_modes", {"PIP_UNIFIED": "LIVE"})
        app.state.control_state["auto_trade"] = False
        client.portal.call(app.state.on_bar_closed, "XAUUSD", Bar(last_ts + 2_700_000, 3731.0, 3732.0, 3730.0, 3731.5, 50.0, "15m"))
        rows3 = []
        for _ in range(40):
            rows3 = quant_repo.list_trade_proposals(app.state.db, limit=10)
            if sum(1 for r in rows3 if r["status"] == "PENDING") >= 2:
                break
            time.sleep(0.05)
        assert len(submitted) == 1
        assert sum(1 for r in rows3 if r["status"] == "PENDING") >= 2



def test_ws_hub_closes_dead_socket_and_serializes_concurrent_sends() -> None:
    import asyncio
    from api.ws_hub import WebSocketHub

    class _GoodWS:
        def __init__(self) -> None:
            self.sent: list[dict[str, Any]] = []
            self.closed = False
            self._active = False

        async def send_json(self, payload: dict[str, Any]) -> None:
            assert not self._active, "Concurrent send_json on same WebSocket!"
            self._active = True
            await asyncio.sleep(0.01)
            self.sent.append(payload)
            self._active = False

        async def close(self, code: int = 1000) -> None:
            self.closed = True

    class _DeadWS:
        def __init__(self) -> None:
            self.closed_code: int | None = None

        async def send_json(self, payload: dict[str, Any]) -> None:
            raise RuntimeError("socket broken")

        async def close(self, code: int = 1000) -> None:
            self.closed_code = code

    async def _run() -> None:
        hub = WebSocketHub()
        good = _GoodWS()
        dead = _DeadWS()
        hub.register(good)  # type: ignore[arg-type]
        hub.register(dead)  # type: ignore[arg-type]

        await asyncio.gather(
            hub.broadcast({"type": "tick", "n": 1}),
            hub.broadcast({"type": "tick", "n": 2}),
        )
        assert dead not in hub.clients
        assert dead.closed_code == 1011
        assert good in hub.clients
        assert len(good.sent) == 2

    asyncio.run(_run())


def test_auth_refresh_issues_new_jwt(tmp_path: Path) -> None:
    from api.auth_tma import create_session_jwt

    cfg = Settings(
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "demo_refresh.db"),
        TELEGRAM_ADMIN_ID="805602761",
        TELEGRAM_BOT_TOKEN="",
        TELEGRAM_WEBHOOK_SECRET="sec-test-32bytes-minimum-key-123456",
        CTRADER_CLIENT_ID="",
        CTRADER_CLIENT_SECRET="",
    )
    app = create_app(settings=cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)
    tok = create_session_jwt(805602761, cfg.TELEGRAM_WEBHOOK_SECRET, ttl_sec=60)
    with TestClient(app) as client:
        r = client.post("/api/auth/refresh", headers={"Authorization": f"Bearer {tok}"})
        assert r.status_code == 200
        body = r.json()
        assert body["expires_in"] == 86400
        assert isinstance(body["access_token"], str) and len(body["access_token"]) > 20


def test_forming_candle_tracked_separately_and_never_jumps_back() -> None:
    from api.market_data import MarketDataService

    mds = MarketDataService(csv_path="missing.csv")
    bars = _make_15m_bars(240)
    mds.load_bars_15m(bars, symbol="XAUUSD")
    last_closed_ts = bars[-1].ts_ms
    forming_ts = last_closed_ts + 900_000

    # Live spot updates forming candle without mutating closed bars
    mds.on_live_spot("XAUUSD", 3732.0, 3732.4, forming_ts + 10_000)
    assert len(mds.bars_by_symbol_tf["XAUUSD"]["15m"]) == 240

    # Broker forming bar overrides with exact OHLC
    mds.on_live_forming_bar("XAUUSD", Bar(forming_ts, 3731.5, 3734.0, 3730.8, 3733.2, 12.0, "15m"))
    assert len(mds.bars_by_symbol_tf["XAUUSD"]["15m"]) == 240

    payload_live = mds.get_candles_payload(tf="15m", limit=10, symbol="XAUUSD")
    assert payload_live["forming_bar"] is not None
    assert payload_live["bars"][-1]["time"] == forming_ts // 1000
    assert payload_live["bars"][-1]["high"] == 3734.0

    # Historical pagination (before=<ts>) must NOT include forming bar
    payload_hist = mds.get_candles_payload(tf="15m", limit=10, symbol="XAUUSD", before=forming_ts // 1000)
    assert payload_hist["forming_bar"] is None
    assert payload_hist["bars"][-1]["time"] == last_closed_ts // 1000

    # Out-of-order older closed bar must be ignored to preserve strict ascending order
    mds.on_live_closed_bar("XAUUSD", Bar(last_closed_ts - 900_000, 3700.0, 3701.0, 3699.0, 3700.5, 50.0, "15m"))
    assert mds.bars_by_symbol_tf["XAUUSD"]["15m"][-1].ts_ms == last_closed_ts


def test_auto_trade_default_on_rpc_and_hedging_group_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr("api.routes_v2.check_rollover_blackout", lambda _dt: SimpleNamespace(allowed=True, reason="OK"))
    monkeypatch.setattr("api.server.check_rollover_blackout", lambda _dt: SimpleNamespace(allowed=True, reason="OK"))
    cfg = Settings(
        PIP_ENV="DEMO",
        LICENSE_ENFORCE=False,
        DB_PATH=str(tmp_path / "demo_rpc.db"),
        TELEGRAM_ADMIN_ID="805602761",
        TELEGRAM_BOT_TOKEN="",
        TELEGRAM_WEBHOOK_SECRET="sec-test-32bytes-minimum-key-123456",
        BROKER_MASTER_KEY="test-master-key-32-bytes-minimum!",
        JWT_SECRET="test-jwt-secret-32-bytes-minimum!",
        CTRADER_CLIENT_ID="",
        CTRADER_CLIENT_SECRET="",
    )
    app = create_app(settings=cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)
    rpc_calls: list[Any] = []
    reject_next = {"flag": False}

    class _MockRpcAdapter:
        connected = True
        reconciled = True
        symbol_specs = {"XAUUSD": SimpleNamespace(lot_size=10_000, step_volume=100, min_volume=100, digits=2)}

        def __init__(self) -> None:
            self.positions: list[Any] = []

        def get_open_positions(self) -> list[Any]:
            return list(self.positions)

        def get_equity(self) -> float:
            return 2500.0

        async def submit_market_order_rpc(self, req: Any) -> dict[str, Any]:
            rpc_calls.append(req)
            if reject_next["flag"]:
                return {"ok": False, "error_code": "INSUFFICIENT_MARGIN", "description": "Not enough margin"}
            self.positions.append(
                SimpleNamespace(
                    broker_position_id=len(self.positions) + 1,
                    client_order_id=req.client_order_id,
                    symbol=req.symbol,
                    direction=req.direction,
                    volume_cents=req.volume_cents,
                    entry_price=3730.0,
                    stop_loss=req.stop_loss,
                    take_profit=req.take_profit,
                )
            )
            return {"ok": True, "status": "FILLED"}

    def _fake_evaluate_uni(self: Any, cur: Any, prev: Any, **kwargs: Any) -> Any:
        from core.quant_brain.unified_strategy import UnifiedEvaluation

        return UnifiedEvaluation(
            strategy_id="PIP_UNIFIED",
            symbol=kwargs.get("symbol", "XAUUSD"),
            timeframe=kwargs.get("timeframe", "15m"),
            ts_ms=cur.ts_ms,
            direction=1,
            confluence_score=85.0,
            agreeing_modules=4,
            regime="TRENDING",
            session="NEWYORK",
            is_killzone=True,
            htf_1h_trend=1,
            htf_4h_trend=1,
            macro_bias=10.0,
            news_guard_ok=True,
            entry_price=3730.0,
            sl_price=3720.0,
            tp1_price=3745.0,
            tp2_price=3760.0,
            rr_ratio=2.5,
            filter_reason=None,
            reasons=["RPC Test"],
            modules=[],
        )

    monkeypatch.setattr("core.quant_brain.unified_strategy.UnifiedConfluenceStrategy.evaluate", _fake_evaluate_uni)

    with TestClient(app) as client:
        # Phase 1 safe defaults: auto_trade OFF & shadow ON until explicitly enabled
        assert app.state.control_state["auto_trade"] is False
        assert app.state.control_state["shadow"] is True
        from storage import repositories as repo

        repo.set_state(app.state.db, "strategy_modes", {"PIP_UNIFIED": "LIVE"})
        repo.set_state(app.state.db, "user_approved_live_tfs", ["15m"])
        app.state.control_state["shadow"] = False
        app.state.control_state["auto_trade"] = True
        mock_ad = _MockRpcAdapter()
        app.state.adapter = mock_ad
        app.state.fsm.mark_reconciled()
        bars = _make_15m_bars(240)
        app.state.market_data.load_bars_15m(bars, symbol="XAUUSD")
        last_ts = bars[-1].ts_ms
        h4_bars = [Bar(last_ts - (60 - i) * 14_400_000, 3700.0 + i * 0.5, 3702.0 + i * 0.5, 3699.0 + i * 0.5, 3701.0 + i * 0.5, 500.0, "4H") for i in range(60)]
        d1_bars = [Bar(last_ts - (60 - i) * 86_400_000, 3600.0 + i * 2.0, 3605.0 + i * 2.0, 3598.0 + i * 2.0, 3602.0 + i * 2.0, 2000.0, "1D") for i in range(60)]
        app.state.market_data.load_bars_batch("XAUUSD", "4H", h4_bars)
        app.state.market_data.load_bars_batch("XAUUSD", "1D", d1_bars)

        # Simulate 2-leg Hedging position already open & Risk-Free under 1 group -> counts as 1/2, so second trade is allowed!
        mock_ad.positions = [
            SimpleNamespace(broker_position_id=1, client_order_id="AT100-L1", symbol="XAUUSD", direction=1, volume_cents=100, entry_price=3725.0, stop_loss=3726.0, take_profit=3740.0),
            SimpleNamespace(broker_position_id=2, client_order_id="AT100-L2", symbol="XAUUSD", direction=1, volume_cents=100, entry_price=3725.0, stop_loss=3726.0, take_profit=3755.0),
        ]

        # Non-auto-trade monthly 1M bar close must NOT trigger evaluation (and must NOT collide with 1m)
        client.portal.call(app.state.on_bar_closed, "XAUUSD", Bar(last_ts + 3_600_000, 3730.0, 3731.0, 3729.0, 3730.5, 50.0, "1M"))
        time.sleep(0.15)
        assert len(rpc_calls) == 0

        # 15m bar close executes via RPC even with 1 two-leg Hedging trade open
        client.portal.call(app.state.on_bar_closed, "XAUUSD", Bar(last_ts + 900_000, 3730.0, 3731.0, 3729.0, 3730.5, 50.0, "15m"))
        for _ in range(30):
            if len(rpc_calls) >= 1:
                break
            time.sleep(0.05)
        assert len(rpc_calls) >= 1
        rows = quant_repo.list_trade_proposals(app.state.db, limit=5)
        assert any(r["status"] == "EXECUTED" for r in rows)

        # Broker rejection marks proposal FAILED and records skip reason
        mock_ad.positions = []
        reject_next["flag"] = True
        client.portal.call(app.state.on_bar_closed, "XAUUSD", Bar(last_ts + 1_800_000, 3730.0, 3731.0, 3729.0, 3730.5, 50.0, "15m"))
        for _ in range(30):
            if app.state.last_auto_trade_skip_reason and "BROKER_REJECTED" in app.state.last_auto_trade_skip_reason:
                break
            time.sleep(0.05)
        assert app.state.last_auto_trade_skip_reason and "INSUFFICIENT_MARGIN" in app.state.last_auto_trade_skip_reason
        rows2 = quant_repo.list_trade_proposals(app.state.db, limit=5)
        assert any(r["status"] == "FAILED" for r in rows2)


def test_pdh_pdl_sign_alignment() -> None:
    from core.quant_brain.feature_engine import QuantFeatureBar, extract_quant_features
    from core.quant_brain.unified_strategy import UnifiedConfluenceStrategy

    # Build 220 bars across 2 UTC days: Day 1 range [3690, 3710], Day 2 tests near PDH & near PDL
    day1_start = 1797033600_000  # 2026-12-12 00:00 UTC
    bars: list[Bar] = []
    for i in range(192):  # 48h -> 2 days of 15m bars before final day
        ts = day1_start + i * 900_000
        px = 3700.0 + (i % 5) * 0.2
        bars.append(Bar(ts, px, px + 1.0, px - 1.0, px + 0.1, 100.0, "15m"))
    # Set explicit Day 2 high=3720, low=3680 on last 96 bars of Day 2
    for j in range(96, 192):
        bars[j] = Bar(bars[j].ts_ms, 3700.0, 3720.0 if j == 150 else 3705.0, 3680.0 if j == 160 else 3695.0, 3700.0, 100.0, "15m")
    # Day 3 bars: one near PDH (3719.5), one near PDL (3680.5)
    day3_ts = day1_start + 192 * 900_000
    for k in range(30):
        c_px = 3719.5 if k == 28 else (3680.5 if k == 29 else 3700.0)
        bars.append(Bar(day3_ts + k * 900_000, c_px - 0.1, c_px + 0.5, c_px - 0.5, c_px, 100.0, "15m"))

    feats = extract_quant_features(bars)
    assert feats[-2].near_pdh_pdl == 1   # near PDH -> +1
    assert feats[-1].near_pdh_pdl == -1  # near PDL -> -1

    strat = UnifiedConfluenceStrategy()
    base = dict(
        idx=0, ts_ms=0, open=3680.0, high=3682.0, low=3679.5, close=3681.5, volume=100.0,
        utc_hour=14, day_of_week=1, session="NEWYORK", is_killzone=True,
        ema20=3685.0, ema50=3685.0, ema200=3685.0, ema_trend=0, rsi14=35.0,
        atr14=4.0, atr_pct=0.11, adx14=20.0, chop14=50.0, ker10=0.4, bb_pos=0.0,
        donchian_break=0, sweep_dir=0, bos_dir=0, fvg_dir=0, regime="RANGING",
        htf_1h_trend=0, htf_4h_trend=0, macro_bias=0.0, pdh=3720.0, pdl=3680.0,
    )
    ev_pdl = strat.evaluate(QuantFeatureBar(**base, near_pdh_pdl=-1), QuantFeatureBar(**base, near_pdh_pdl=0))
    sweep_pdl = next(m for m in ev_pdl.modules if m.module == "LIQUIDITY_SWEEP")
    assert sweep_pdl.direction == 1 and "PDL" in sweep_pdl.detail

    short_feat = dict(base, open=3720.5, close=3719.0, rsi14=65.0, near_pdh_pdl=1)
    ev_pdh = strat.evaluate(QuantFeatureBar(**short_feat), QuantFeatureBar(**base, near_pdh_pdl=0))
    sweep_pdh = next(m for m in ev_pdh.modules if m.module == "LIQUIDITY_SWEEP")
    assert sweep_pdh.direction == -1 and "PDH" in sweep_pdh.detail


def test_ctrader_live_equity_includes_unrealized_pnl(tmp_path: Path) -> None:
    from brokers.base import BrokerPosition
    from brokers.ctrader_adapter import CTraderAdapter, SymbolSpec
    from core.execution_fsm import ExecutionFSM
    from storage.db import Database

    db = Database(str(tmp_path / "eq_demo.db"))
    db.init_schema()
    ad = CTraderAdapter(Settings(PIP_ENV="DEMO", DB_PATH=str(tmp_path / "eq_demo.db")), db, ExecutionFSM())
    ad.balance = 1000.0
    ad.equity = 1000.0
    ad.symbol_specs["XAUUSD"] = SymbolSpec(symbol_id=1, name="XAUUSD", digits=2, lot_size=10_000)
    ad._open_positions[1] = BrokerPosition(1, "AT1-L1", "XAUUSD", 1, 100, entry_price=3700.0, stop_loss=3690.0, take_profit=None)
    ad._last_prices["XAUUSD"] = 3670.0  # -30.00 USD on 0.01 lot
    assert ad.get_equity() == 970.0


def test_usdjpy_macro_bias_inverted_and_execute_empty_body_and_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from api.auth_tma import create_session_jwt

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr("api.routes_v2.check_rollover_blackout", lambda _dt: SimpleNamespace(allowed=True, reason="OK"))
    cfg = Settings(
        PIP_ENV="LIVE",
        LICENSE_ENFORCE=False,
        DB_PATH=str(tmp_path / "live_audit.db"),
        TELEGRAM_ADMIN_ID="805602761",
        TELEGRAM_BOT_TOKEN="",
        TELEGRAM_WEBHOOK_SECRET="sec-test-32bytes-minimum-key-123456",
        BROKER_MASTER_KEY="test-master-key-32-bytes-minimum!",
        JWT_SECRET="test-jwt-secret-32-bytes-minimum!",
        CTRADER_CLIENT_ID="",
        CTRADER_CLIENT_SECRET="",
    )
    app = create_app(settings=cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)
    tok = create_session_jwt(805602761, cfg.JWT_SECRET, ttl_sec=60)

    with TestClient(app) as client:
        # 1. Multi-symbol snapshot returns requested symbol bars
        eur_bars = _make_15m_bars(40, base_px=1.085)
        app.state.market_data.load_bars_15m(eur_bars, symbol="EURUSD")
        snap_bars, snap_zones = app.state.market_data.get_snapshot_bars_and_zones(10, symbol="EURUSD")
        assert len(snap_bars) == 10
        assert abs(snap_bars[-1].close - eur_bars[-1].close) < 1e-6
        assert snap_zones == []

        # 2. execute_proposal with no JSON body in LIVE mode does not raise AttributeError
        app.state.adapter = SimpleNamespace(
            connected=True,
            reconciled=True,
            symbol_specs={"XAUUSD": SimpleNamespace(lot_size=10_000, step_volume=100, min_volume=100, max_volume=10_000_000)},
            submit_two_leg_entry=lambda *a: ["PR1-L1"],
            get_open_positions=lambda: [],
            get_equity=lambda: 1000.0,
        )
        app.state.fsm.mark_reconciled()
        app.state.control_state["shadow"] = False
        app.state.control_state["auto_trade"] = True
        quant_repo.insert_trade_proposal(
            app.state.db,
            {
                "proposal_id": "PROP-EMPTY-1",
                "symbol": "XAUUSD",
                "timeframe": "15m",
                "strategy_id": "PIP_UNIFIED",
                "direction": 1,
                "entry_price": 3700.0,
                "sl_price": 3690.0,
                "tp1_price": 3715.0,
                "tp2_price": 3730.0,
                "rr_ratio": 2.5,
                "confidence": 80.0,
                "macro_bias": 0.0,
                "news_guard_ok": True,
                "reasons": ["Test"],
                "status": "PENDING",
                "created_at_utc": int(time.time()),
                "expires_at_utc": int(time.time()) + 1800,
            },
        )
        # Blocked by Graduation Gate until all 8 gates pass
        r_blk = client.post("/api/v2/proposals/PROP-EMPTY-1/execute", headers={"Authorization": f"Bearer {tok}"})
        assert r_blk.status_code == 403
        assert "GRADUATION_GATE_LOCKED" in r_blk.text

        # Once Graduation Gate passes, empty-body execute succeeds with 0.01 lot
        monkeypatch.setattr(
            "scripts.live_readiness_check.evaluate_readiness",
            lambda **_kw: {"ready_for_micro_live": True, "failed_gate_ids": []},
        )
        r = client.post("/api/v2/proposals/PROP-EMPTY-1/execute", headers={"Authorization": f"Bearer {tok}"})
        assert r.status_code == 200
        assert r.json()["lots"] == 0.01

        # 3. USDJPY macro bias inversion
        captured_mb: list[float] = []

        def _cap_eval(self: Any, cur: Any, prev: Any, **kwargs: Any) -> Any:
            from core.quant_brain.unified_strategy import UnifiedEvaluation

            captured_mb.append(cur.macro_bias)
            return UnifiedEvaluation(
                strategy_id="PIP_UNIFIED", symbol="USDJPY", timeframe="15m", ts_ms=cur.ts_ms,
                direction=0, confluence_score=50.0, agreeing_modules=1, regime="RANGING",
                session="NEWYORK", is_killzone=False, htf_1h_trend=0, htf_4h_trend=0,
                macro_bias=cur.macro_bias, news_guard_ok=True, entry_price=150.0,
                sl_price=149.5, tp1_price=150.75, tp2_price=151.25, rr_ratio=2.5,
            )

        monkeypatch.setattr("core.quant_brain.unified_strategy.UnifiedConfluenceStrategy.evaluate", _cap_eval)
        app.state.macro_snapshot = {"macro_score": 25.0, "news_blocked": False}
        jpy_bars = _make_15m_bars(240, base_px=150.0)
        app.state.market_data.load_bars_15m(jpy_bars, symbol="USDJPY")
        client.portal.call(
            app.state.on_bar_closed,
            "USDJPY",
            Bar(jpy_bars[-1].ts_ms + 900_000, 150.0, 150.2, 149.8, 150.1, 100.0, "15m"),
        )
        for _ in range(20):
            if captured_mb:
                break
            time.sleep(0.05)
        assert captured_mb == [-25.0]


def test_all_9_timeframes_update_live_and_no_bid_mid_flicker(tmp_path: Path) -> None:
    import asyncio
    from api.market_data import MarketDataService
    from brokers.ctrader_adapter import CTraderAdapter, SymbolSpec
    from core.execution_fsm import ExecutionFSM
    from storage.db import Database

    mds = MarketDataService(csv_path="missing.csv")
    bars = _make_15m_bars(240)
    mds.load_bars_15m(bars, symbol="XAUUSD")
    # Spot tick inside the latest active HTF bucket must update ALL 9 timeframes in forming_bars
    t_live = bars[-1].ts_ms + 900_000 + 120_000  # 17m after last 15m bar (inside same 1H/4H/1D/1W/1M)
    mds.on_live_spot("XAUUSD", 3736.0, 3736.4, t_live)
    for tf in ("1m", "5m", "15m", "30m", "1H", "4H", "1D", "1W", "1M"):
        payload = mds.get_candles_payload(tf=tf, limit=10, symbol="XAUUSD")
        assert payload["forming_bar"] is not None, f"Missing live forming bar for {tf}"
        assert payload["bars"][-1]["close"] == 3736.2, f"Stale close on {tf}"

    # Non-closed BID trendbar must NOT revert live MID close back to BID (fixes 15m green/red loop)
    mds.on_live_forming_bar("XAUUSD", Bar(bars[-1].ts_ms + 900_000, 3734.0, 3737.0, 3733.5, 3734.5, 50.0, "15m"))
    p15 = mds.get_candles_payload(tf="15m", limit=5, symbol="XAUUSD")
    assert p15["bars"][-1]["close"] == 3736.2
    assert p15["bars"][-1]["high"] == 3737.0

    # CTraderAdapter partial bid/ask spot + single trendbar seed per bucket
    db = Database(str(tmp_path / "demo_spot.db"))
    db.init_schema()
    live_emits: list[Bar] = []
    spot_mids: list[float] = []
    ad = CTraderAdapter(
        Settings(_env_file=None, PIP_ENV="DEMO", DB_PATH=str(tmp_path / "demo_spot.db")),
        db,
        ExecutionFSM(),
        on_spot=lambda _s, b, a, _ts: spot_mids.append((b + a) / 2.0),
        on_bar_live=lambda _s, bar: live_emits.append(bar),
    )
    ad.symbol_specs["XAUUSD"] = SymbolSpec(symbol_id=41, name="XAUUSD", digits=2)
    ad.symbol_id_to_name[41] = "XAUUSD"

    async def _run() -> None:
        tb = SimpleNamespace(period=7, utcTimestampInMinutes=29951685, low=265_000_000, deltaOpen=10_000, deltaHigh=20_000, deltaClose=5_000, volume=10)
        # First event with bid+ask+trendbar seeds trendbar once
        await ad._handle_spot_event(SimpleNamespace(symbolId=41, bid=265_030_000, ask=265_050_000, timestamp=29951685 * 60_000 + 5000, trendbar=[tb]))
        # Second event in same bucket with partial bid-only update must reuse stored ask (not collapse spread) and NOT re-emit BID trendbar
        await ad._handle_spot_event(SimpleNamespace(symbolId=41, bid=265_040_000, ask=0, timestamp=29951685 * 60_000 + 6000, trendbar=[tb]))

    asyncio.run(_run())
    db.close()
    assert len(live_emits) == 1
    assert spot_mids[0] == 2650.40
    assert spot_mids[1] == 2650.45  # (2650.40 + 2650.50) / 2, spread preserved!
