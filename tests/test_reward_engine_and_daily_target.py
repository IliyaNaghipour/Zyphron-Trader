"""Unit & integration tests for RewardSelfCorrectionEngine, Daily Target ($20/day), and zero-deadlock Micro Gold."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from api.auth_tma import create_session_jwt
from api.server import create_app
from brokers.session_manager import UserSessionManager
from config.settings import Settings
from core.adaptive_capital import compute_adaptive_capital_profile
from core.reward_engine import RewardSelfCorrectionEngine
from core.risk_engine import RiskEngine
from storage import brokers_repo, repositories as repo
from storage.crypto_vault import SecretVault
from storage.db import Database


def test_reward_engine_win_streak_peak_and_anti_revenge_defense() -> None:
    rw = RewardSelfCorrectionEngine()
    assert rw.get_adjustments().mode == "NEUTRAL"
    assert rw.get_adjustments().risk_multiplier == pytest.approx(1.0)

    # 3 clean wins should reach PEAK_CONFIDENCE (score >= 50)
    for _ in range(3):
        ev = rw.record_trade(strategy_id="PIP_UNIFIED", r_multiple=1.8, mae_r=-0.25, mfe_r=2.0, entry_utc_hour=8)
        assert ev.delta > 0
    adj_hi = rw.get_adjustments()
    assert adj_hi.score >= 50.0
    assert adj_hi.mode == "PEAK_CONFIDENCE"
    assert adj_hi.risk_multiplier == pytest.approx(1.15)
    assert adj_hi.confluence_offset <= 0.0

    # Consecutive losses MUST penalize score & trigger DEFENSIVE_RECOVERY (never increase risk!)
    for _ in range(6):
        ev = rw.record_trade(strategy_id="PIP_UNIFIED", r_multiple=-1.0, mae_r=-1.0, mfe_r=0.10, entry_utc_hour=15)
        assert ev.delta < 0
    adj_lo = rw.get_adjustments()
    assert adj_lo.score <= -45.0
    assert adj_lo.mode == "DEFENSIVE_RECOVERY"
    assert adj_lo.risk_multiplier == pytest.approx(0.50)
    assert adj_lo.confluence_offset > 0.0


def test_reward_engine_auto_corrections_and_roundtrip() -> None:
    rw = RewardSelfCorrectionEngine()

    # 1. MFE giveback tightens be_r_offset
    e1 = rw.record_trade(strategy_id="PIP_UNIFIED", r_multiple=-0.8, mae_r=-0.8, mfe_r=1.10, entry_utc_hour=10)
    assert e1.diagnosis == "MFE_GIVEBACK"
    assert rw.be_r_offset == pytest.approx(-0.08)

    # 2. Wide spread loss tightens max_cost_r_offset
    e2 = rw.record_trade(strategy_id="PIP_UNIFIED", r_multiple=-0.9, mae_r=-0.9, mfe_r=0.10, spread_bucket="HIGH", entry_utc_hour=11)
    assert e2.diagnosis == "WIDE_SPREAD_LOSS"
    assert rw.max_cost_r_offset == pytest.approx(-0.01)

    # 3. Immediate stopout raises confluence_offset
    e3 = rw.record_trade(strategy_id="PIP_UNIFIED", r_multiple=-1.0, mae_r=-1.0, mfe_r=0.05, entry_utc_hour=12)
    assert e3.diagnosis == "IMMEDIATE_STOPOUT"
    assert rw.confluence_offset == pytest.approx(2.0)

    # 4. Repeat hour loss (3 losses in UTC hour 14) quarantines hour 14
    for _ in range(3):
        rw.record_trade(strategy_id="PIP_UNIFIED", r_multiple=-0.9, mae_r=-0.9, mfe_r=0.40, entry_utc_hour=14)
    assert 14 in rw.quarantined_hours

    # 5. State round-trip persistence
    snap = rw.export_state()
    rw2 = RewardSelfCorrectionEngine()
    rw2.load_state(snap)
    assert rw2.score == pytest.approx(rw.score)
    assert rw2.be_r_offset == pytest.approx(rw.be_r_offset)
    assert rw2.confluence_offset == pytest.approx(rw.confluence_offset)
    assert rw2.max_cost_r_offset == pytest.approx(rw.max_cost_r_offset)
    assert rw2.quarantined_hours == rw.quarantined_hours

    # 6. Clean win recovery relaxes offsets back toward baseline
    rw2.score = 10.0
    rw2.win_streak = 1
    rw2.record_trade(strategy_id="PIP_UNIFIED", r_multiple=2.0, mae_r=-0.2, mfe_r=2.1, entry_utc_hour=8)
    assert rw2.confluence_offset < 2.0
    assert rw2.be_r_offset > -0.08


def test_micro_55_gold_zero_deadlock_with_adaptive_cap_and_risk_engine() -> None:
    # At $4,000 Gold, min_sl = max(2.4, 4000 * 0.00075) = $3.00
    acp = compute_adaptive_capital_profile(equity=55.0, symbol="XAUUSD", sl_dist=3.0)
    assert acp.tier == "MICRO"
    assert acp.allowed is True
    assert acp.est_risk_usd == pytest.approx(3.0)
    assert acp.max_single_trade_risk_usd == pytest.approx(3.60)
    assert acp.max_cost_r == pytest.approx(0.18)

    rk = RiskEngine(max_auto_risk_pct=acp.max_single_trade_risk_pct, max_cost_r=acp.max_cost_r, max_quote_age_sec=10.0).evaluate(
        symbol="XAUUSD",
        direction=1,
        entry_price=4000.0,
        sl_price=3997.0,
        equity=55.0,
        requested_risk_pct=acp.est_risk_pct,
        spread_usd=0.30,
        commission_per_lot_usd=7.0,
        slippage_usd=0.10,
        enforce_quote_age=False,
    )
    assert rk.approved is True, f"Deadlocked! reason={rk.reason} cost_r={rk.cost_r}"
    assert rk.cost_r <= 0.18


@pytest.mark.asyncio
async def test_session_manager_sync_daily_target_and_api_reward_status(tmp_path: Path) -> None:
    db_path = tmp_path / "demo_rw_target.db"
    sec = "z" * 32
    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(db_path),
        TELEGRAM_ADMIN_ID="805602761",
        TELEGRAM_WEBHOOK_SECRET=sec,
        BROKER_MASTER_KEY="0123456789abcdef0123456789abcdef",
        JWT_SECRET=sec,
    )
    tok = create_session_jwt(805602761, sec, ttl_sec=900)
    hdr = {"Authorization": f"Bearer {tok}"}

    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)
    with TestClient(app) as client:
        # 1. Seed a reward event and verify /api/v2/brain/status exposes reward_engine + entry_gate_diagnostics
        app.state.reward_engine.record_trade(strategy_id="PIP_UNIFIED", r_multiple=2.0, mae_r=-0.2, mfe_r=2.1, entry_utc_hour=8)
        r_st = client.get("/api/v2/brain/status", headers=hdr)
        assert r_st.status_code == 200
        body = r_st.json()
        assert body["reward_engine"]["score"] > 0.0
        assert "entry_gate_diagnostics" in body
        assert "auto_trade" in body["entry_gate_diagnostics"]

        # 2. Update daily profit target to $20 TRAIL_LOCK and verify prop_breaker updated
        r_rc = client.post(
            "/api/v2/risk/controls",
            headers=hdr,
            json={"daily_profit_target_usd": 20.0, "daily_profit_target_mode": "TRAIL_LOCK", "daily_profit_trail_lock_pct": 0.75},
        )
        assert r_rc.status_code == 200
        assert app.state.prop_breaker.daily_profit_target_usd == pytest.approx(20.0)
        assert app.state.prop_breaker.daily_profit_target_mode == "TRAIL_LOCK"

        # 3. Verify reset endpoint clears reward engine cleanly
        r_rst = client.post("/api/v2/brain/reward/reset", headers=hdr)
        assert r_rst.status_code == 200
        assert r_rst.json()["reward_engine"]["score"] == pytest.approx(0.0)

        # 4. Verify sync_daily_profit_target propagates to multi-user session
        uid = 9901
        brokers_repo.upsert_user(app.state.db, uid, username="multi")
        conn = brokers_repo.create_connection(
            app.state.db,
            app.state.vault,
            user_id=uid,
            broker_type="BINANCE",
            env="DEMO",
            account_mode="HEDGING",
            market_type="SPOT",
            label="Multi",
            creds={"api_key": "k", "api_secret": "s"},
        )
        import brokers.session_manager as sm_mod

        class _FakeAd:
            def __init__(self, *args, **kwargs):
                self.reconciled = False

            async def start_async(self, loop):
                return None

            async def stop_async(self):
                return None

            def disconnect(self):
                return None

        orig = sm_mod.CryptoExchangeAdapter
        sm_mod.CryptoExchangeAdapter = _FakeAd  # type: ignore[assignment]
        try:
            sess = await app.state.session_manager.activate_connection(uid, conn["id"], skip_market_bootstrap=True)
            assert sess.prop_breaker.daily_profit_target_usd == pytest.approx(20.0)
            assert sess.prop_breaker.daily_profit_target_mode == "TRAIL_LOCK"
            n = app.state.session_manager.sync_daily_profit_target(35.0, "HARD_STOP", 0.80)
            assert n >= 1
            assert sess.prop_breaker.daily_profit_target_usd == pytest.approx(35.0)
            assert sess.prop_breaker.daily_profit_target_mode == "HARD_STOP"
            await app.state.session_manager.disconnect_user(uid)
        finally:
            sm_mod.CryptoExchangeAdapter = orig  # type: ignore[assignment]


def test_prop_guard_adaptive_micro_floor_55_usd_vs_strict() -> None:
    from core.prop_guard import PropFirmCircuitBreaker

    # adaptive_micro_floor=True on $55.11 allows a valid -$3.50 Gold drawdown without false lock
    cb_micro = PropFirmCircuitBreaker(max_daily_loss_pct=2.5, max_dd_pct=8.0, adaptive_micro_floor=True)
    st0 = cb_micro.evaluate("2026-12-31", 55.11)
    assert st0.effective_daily_limit_usd == pytest.approx(4.86)
    assert st0.effective_dd_limit_usd == pytest.approx(8.64)
    st_mid = cb_micro.evaluate("2026-12-31", 51.61)  # -$3.50
    assert st_mid.locked is False
    st_hit = cb_micro.evaluate("2026-12-31", 50.11)  # -$5.00 >= $4.86
    assert st_hit.locked is True
    assert st_hit.breach_kind == "DAILY_LOSS"

    # Above $300 threshold, strict percentage applies even when adaptive_micro_floor=True
    cb_std = PropFirmCircuitBreaker(max_daily_loss_pct=2.5, max_dd_pct=8.0, adaptive_micro_floor=True)
    st_std = cb_std.evaluate("2026-12-31", 400.0)
    assert st_std.effective_daily_limit_usd == pytest.approx(10.0)
    assert st_std.effective_dd_limit_usd == pytest.approx(32.0)


def test_meta_veto_from_dict_disables_under_sampled_models() -> None:
    from core.quant_brain.meta_veto_filter import MetaVetoFilter

    low_n = MetaVetoFilter.from_dict(
        {"enabled": True, "threshold": 0.45, "report": {"train": {"base": {"trades": 66.0}}}}
    )
    assert low_n.enabled is False

    high_n = MetaVetoFilter.from_dict(
        {"enabled": True, "threshold": 0.45, "report": {"train": {"base": {"trades": 220.0}}}}
    )
    assert high_n.enabled is True


@pytest.mark.asyncio
async def test_telegram_dailytarget_confirm_syncs_session_manager(tmp_path: Path) -> None:
    from bot.handlers import TwoStepConfirmManager, build_dispatcher

    db = Database(tmp_path / "demo_tg_sync.db")
    db.init_schema()
    synced: list[tuple[float, str, float]] = []

    class _FakeSM:
        def get_session(self, _uid: int):
            return None

        def get_control_state(self, _uid: int):
            return {}

        def sync_daily_profit_target(self, target_usd: float, mode: str, trail_lock_pct: float = 0.75) -> int:
            synced.append((target_usd, mode, trail_lock_pct))
            return 1

    mgr = TwoStepConfirmManager()
    # Confirm token helper accepts registered actions; simulate SET_DAILY_TARGET directly
    dp = build_dispatcher(
        admin_id=805602761,
        webapp_url="https://example.com",
        confirm_mgr=mgr,
        db=db,
        session_manager=_FakeSM(),
    )
    # Locate registered callback handler for cfm:
    cb_handler = None
    for obs in dp.sub_routers[0].callback_query.handlers:
        if getattr(obs.callback, "__name__", "") == "on_confirm":
            cb_handler = obs.callback
            break
    assert cb_handler is not None
    orig_confirm = mgr.confirm
    mgr.confirm = lambda tok, user_id=None: "SET_DAILY_TARGET:25.00:TRAIL_LOCK"  # type: ignore[method-assign]
    try:
        answered: list[str] = []

        class _FakeCB:
            from_user = SimpleNamespace(id=805602761)
            data = "cfm:deadbeef"

            async def answer(self, text: str = "", show_alert: bool = False):
                answered.append(text)

        await cb_handler(_FakeCB())
        assert synced == [(25.0, "TRAIL_LOCK", 0.75)]
        assert repo.get_state(db, "risk_controls", {})["daily_profit_target_usd"] == 25.0
        assert any("25.00" in a for a in answered)
    finally:
        mgr.confirm = orig_confirm  # type: ignore[method-assign]
        db.close()
