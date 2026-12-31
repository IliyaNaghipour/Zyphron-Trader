"""Unit tests for profitability audit fixes, backtest-live parity, and Adaptive Capital Engine."""
from __future__ import annotations

import ast
import math
from datetime import datetime, timezone
from pathlib import Path

import pytest

from brokers.session_manager import UserSessionManager
from config.settings import Settings
from core.adaptive_capital import compute_adaptive_capital_profile
from core.microstructure import check_weekend_guard
from core.models import Bar
from core.position_manager import PositionAutoManager
from core.quant_brain.feature_engine import QuantFeatureBar, extract_quant_features
from core.quant_brain.meta_veto_filter import MetaVetoFilter
from core.quant_brain.scalp_strategy import GoldScalpStrategy
from core.quant_brain.unified_strategy import UnifiedConfluenceStrategy
from storage import brokers_repo
from storage.crypto_vault import SecretVault
from storage.db import Database


def _make_feat(
    *,
    close: float = 3500.0,
    open_p: float = 3499.0,
    high: float = 3501.0,
    low: float = 3498.5,
    atr14: float = 4.0,
    session: str = "LONDON",
    regime: str = "TRENDING",
    range_pos: float = 0.20,
    is_mid_range: bool = False,
    sweep_dir: int = 1,
    ema_trend: int = 1,
    near_sr_dir: int = 1,
    fvg_retest_dir: int = 1,
    htf_1h_trend: int = 1,
    htf_4h_trend: int = 1,
    htf_d1_trend: int = 1,
    htf_15m_trend: int = 1,
    mtf_consensus_score: float = 75.0,
    utc_hour: int = 8,
    utc_minute: int = 30,
    safe_sl_long: float = 3496.0,
    safe_sl_short: float = 3504.0,
    structure_state: str = "BULLISH",
    bos_dir: int = 1,
    bb_pos: float = -0.3,
    rsi14: float = 48.0,
    wick_ratio_lower: float = 0.45,
) -> QuantFeatureBar:
    return QuantFeatureBar(
        idx=250,
        ts_ms=1760000000000,
        open=open_p,
        high=high,
        low=low,
        close=close,
        volume=100.0,
        utc_hour=utc_hour,
        utc_minute=utc_minute,
        day_of_week=2,
        session=session,
        is_killzone=True,
        ema20=close - 1.0,
        ema50=close - 3.0,
        ema200=close - 10.0,
        ema_trend=ema_trend,
        rsi14=rsi14,
        atr14=atr14,
        atr_pct=(atr14 / close) * 100.0,
        adx14=28.0,
        chop14=42.0,
        ker10=0.5,
        bb_pos=bb_pos,
        donchian_break=0,
        sweep_dir=sweep_dir,
        bos_dir=bos_dir,
        fvg_dir=0,
        regime=regime,
        htf_1h_trend=htf_1h_trend,
        htf_4h_trend=htf_4h_trend,
        htf_d1_trend=htf_d1_trend,
        htf_15m_trend=htf_15m_trend,
        htf_1h_warm=True,
        htf_4h_warm=True,
        htf_d1_warm=True,
        htf_15m_warm=True,
        mtf_consensus_score=mtf_consensus_score,
        range_pos=range_pos,
        range_zone="DISCOUNT",
        is_mid_range=is_mid_range,
        near_sr_dir=near_sr_dir,
        fvg_retest_dir=fvg_retest_dir,
        wick_ratio_lower=wick_ratio_lower,
        safe_sl_long=safe_sl_long,
        safe_sl_short=safe_sl_short,
        structure_state=structure_state,
        atr_avg_60=atr14,
    )


def test_be_activates_at_min_be_r_before_tp1() -> None:
    pam = PositionAutoManager()
    # Entry 3000, SL 2990 (1R = 10), TP1 = 3019 (1.9R), min_be_r = 1.3R
    # Price at 3013.5 (+1.35R) — BEFORE TP1!
    act = pam.evaluate_position_v2(
        pos_id=101,
        entry=3000.0,
        sl=2990.0,
        tp=3030.0,
        direction=1,
        current_price=3013.5,
        volume_cents=100,
        min_volume=100,
        be_buffer=0.50,
        auto_be=True,
        trailing=False,
        partial_tp1=False,
        tp1_price=3019.0,
        tp2_price=3028.0,
        min_be_r=1.30,
    )
    assert act.new_sl == pytest.approx(3000.50, abs=1e-4)
    assert act.reason == "TP1_RISK_FREE"
    assert act.close_half is False


def test_single_leg_step_lock_profit_at_trigger_r() -> None:
    pam = PositionAutoManager()
    # Single-leg 0.01 lot (volume_cents == min_volume): 1R = 10
    # At +1.40R (3014.0), step_lock_trigger_r=1.35 should lock SL to +0.50R (3005.0)
    act = pam.evaluate_position_v2(
        pos_id=102,
        entry=3000.0,
        sl=2990.0,
        tp=3022.0,
        direction=1,
        current_price=3014.0,
        volume_cents=100,
        min_volume=100,
        be_buffer=0.50,
        auto_be=True,
        trailing=False,
        partial_tp1=False,
        tp1_price=3016.0,
        tp2_price=3024.0,
        min_be_r=0.90,
        step_lock_trigger_r=1.35,
        step_lock_sl_r=0.50,
    )
    assert act.new_sl == pytest.approx(3005.0, abs=1e-4)
    assert act.reason == "STEP_LOCK_PROFIT"


def test_adaptive_capital_micro_55_and_100_caps_sl_and_uses_tp2() -> None:
    # $55 micro account on XAUUSD: cap is min(4.50, max(3.60, 55 * 0.055)) = $3.60
    p55_wide = compute_adaptive_capital_profile(equity=55.0, symbol="XAUUSD", sl_dist=6.0)
    assert p55_wide.tier == "MICRO"
    assert p55_wide.lot_size == 0.01
    assert p55_wide.max_concurrent_positions == 1
    assert p55_wide.single_leg_tp_mode == "TP2"
    assert p55_wide.max_cost_r == pytest.approx(0.18)
    assert p55_wide.allowed is False
    assert p55_wide.reject_reason is not None and "MICRO_SL_EXCEEDS_CAPITAL_CAP" in p55_wide.reject_reason

    p55_tight = compute_adaptive_capital_profile(equity=55.0, symbol="XAUUSD", sl_dist=3.0)
    assert p55_tight.allowed is True
    assert p55_tight.max_single_trade_risk_usd == pytest.approx(3.60)
    assert p55_tight.min_be_r == pytest.approx(0.90)
    assert p55_tight.min_confluence_override == pytest.approx(74.0)

    # $100 micro account: cap is $4.50
    p100_ok = compute_adaptive_capital_profile(equity=100.0, symbol="XAUUSD", sl_dist=4.0)
    assert p100_ok.tier == "MICRO"
    assert p100_ok.allowed is True
    assert p100_ok.max_single_trade_risk_usd == pytest.approx(4.50)

    p100_bad = compute_adaptive_capital_profile(equity=100.0, symbol="XAUUSD", sl_dist=5.5)
    assert p100_bad.allowed is False

    # $500 small account
    p500 = compute_adaptive_capital_profile(equity=500.0, symbol="XAUUSD", sl_dist=4.0)
    assert p500.tier == "SMALL"
    assert p500.allowed is True
    assert p500.max_concurrent_positions == 2

    # $2,000 standard account: 1% risk = $20, SL = $4 -> 0.05 lot
    p2000 = compute_adaptive_capital_profile(equity=2000.0, symbol="XAUUSD", sl_dist=4.0, base_risk_pct=1.0)
    assert p2000.tier == "STANDARD"
    assert p2000.allowed is True
    assert p2000.lot_size == pytest.approx(0.05)
    assert p2000.single_leg_tp_mode == "TP3"
    assert p2000.max_concurrent_positions == 3


def test_blocked_sessions_and_regimes_enforced_in_unified_and_scalp() -> None:
    f_ny = _make_feat(session="NEWYORK", regime="TRENDING")
    p_ny = _make_feat(session="NEWYORK", regime="TRENDING", low=f_ny.ema20 - 1.0)

    uni = UnifiedConfluenceStrategy(blocked_sessions=("NEWYORK",), min_confirmations=2, min_confluence_score=40.0)
    ev_s = uni.evaluate(f_ny, p_ny, timeframe="1H", symbol="XAUUSD")
    assert ev_s.direction == 0
    assert ev_s.filter_reason == "SESSION_BLOCKED:NEWYORK"

    uni_r = UnifiedConfluenceStrategy(blocked_regimes=("VOLATILE",), min_confirmations=2, min_confluence_score=40.0)
    ev_r = uni_r.evaluate(_make_feat(session="LONDON", regime="VOLATILE"), p_ny, timeframe="15m", symbol="XAUUSD")
    assert ev_r.direction == 0
    assert ev_r.filter_reason == "REGIME_BLOCKED:VOLATILE"

    sc = GoldScalpStrategy(blocked_sessions=("LONDON",), allowed_regimes=("TRENDING", "VOLATILE"))
    ev_sc = sc.evaluate(_make_feat(session="LONDON", regime="TRENDING"), p_ny, timeframe="5m", symbol="XAUUSD")
    assert ev_sc.direction == 0
    assert ev_sc.filter_reason == "SCALP_OFF_SESSION:LONDON"

    sc_r = GoldScalpStrategy(blocked_regimes=("VOLATILE",), allowed_regimes=("TRENDING", "VOLATILE"))
    ev_scr = sc_r.evaluate(_make_feat(session="LONDON", regime="VOLATILE"), p_ny, timeframe="5m", symbol="XAUUSD")
    assert ev_scr.direction == 0
    assert ev_scr.filter_reason == "SCALP_REGIME_FILTER:VOLATILE"


def test_regime_atr_ratio_is_timeframe_and_price_invariant() -> None:
    # Build 260 synthetic 5m bars at $4,000 with constant tiny ~0.04% ranges (would have been QUIET under old atr_pct<=0.08)
    bars: list[Bar] = []
    px = 4000.0
    ts0 = 1760000000000
    for i in range(260):
        step = 0.8 if (i % 2 == 0) else -0.8
        op = px
        cl = px + step
        hi = max(op, cl) + 0.4
        lo = min(op, cl) - 0.4
        bars.append(Bar(ts0 + i * 300_000, op, hi, lo, cl, 100.0, "5m"))
        px = cl
    feats = extract_quant_features(bars)
    assert feats
    # Steady 1.0x atr_ratio in non-trending chop should classify as RANGING, NOT QUIET
    assert feats[-1].atr_pct < 0.08
    assert feats[-1].regime == "RANGING"


def test_unified_price_relative_min_sl_and_deduplicated_groups() -> None:
    # At $4,200 Gold, price-relative min_sl = max(2.4, round(4200 * 0.00075, 2)) = 3.15
    f_hi = _make_feat(
        close=4200.0,
        open_p=4199.0,
        high=4201.0,
        low=4198.5,
        atr14=2.0,
        safe_sl_long=4199.0,  # tiny 1.0 SL -> must widen to 3.15
        near_sr_dir=0,
        sweep_dir=1,
        fvg_retest_dir=1,
        bos_dir=1,
        structure_state="BULLISH",
        ema_trend=0,
    )
    p_hi = _make_feat(close=4199.0, open_p=4198.0, low=4198.0)
    uni = UnifiedConfluenceStrategy(min_confirmations=2, min_confluence_score=40.0)
    ev = uni.evaluate(f_hi, p_hi, timeframe="15m", symbol="XAUUSD")
    # All agreeing modules (SMC_STRUCTURE, LIQUIDITY_SWEEP, V5_AUTO_STRUCTURE) belong to STRUCTURE_SWEEP only -> SINGLE_FACTOR_CLUSTER
    assert ev.direction == 0
    assert ev.filter_reason is not None and ev.filter_reason.startswith("SINGLE_FACTOR_CLUSTER:")
    assert abs(ev.entry_price - ev.sl_price) == pytest.approx(3.15, abs=0.02)


def test_meta_veto_rejects_underdetermined_sample_size() -> None:
    mv = MetaVetoFilter()
    X_tr = [[float(i % 5)] * 16 for i in range(66)]
    r_tr = [1.5 if i % 2 == 0 else -1.0 for i in range(66)]
    X_va = [[float(i % 5)] * 16 for i in range(20)]
    r_va = [1.0 if i % 2 == 0 else -1.0 for i in range(20)]
    rep = mv.fit_and_validate(X_tr, r_tr, X_va, r_va, [], [])
    assert mv.enabled is False
    assert rep["enabled"] is False
    assert rep["status"] in ("INSUFFICIENT_SAMPLES", "INSUFFICIENT_SAMPLES_PER_FEATURE")


def test_weekend_guard_covers_pip_scalp_and_unified() -> None:
    fri_2045 = datetime(2026, 12, 25, 20, 45, tzinfo=timezone.utc)
    fri_2200 = datetime(2026, 12, 25, 22, 0, tzinfo=timezone.utc)
    assert check_weekend_guard(fri_2045, "PIP_SCALP", is_new_entry=False).action == "CLOSE_FULL"
    assert check_weekend_guard(fri_2200, "PIP_UNIFIED", open_r=0.2, is_new_entry=False).action == "HALVE_50"


@pytest.mark.asyncio
async def test_prop_guard_persists_across_session_manager_restart(tmp_path: Path) -> None:
    db_path = tmp_path / "demo_pg_persist.db"
    db = Database(str(db_path))
    db.init_schema()
    try:
        key = SecretVault.generate_key() if hasattr(SecretVault, "generate_key") else "0123456789abcdef0123456789abcdef"
        vault = SecretVault(key)
        cfg = Settings(
            PIP_ENV="DEMO",
            DB_PATH=str(db_path),
            BROKER_MASTER_KEY="0123456789abcdef0123456789abcdef",
            JWT_SECRET="abcdef0123456789abcdef0123456789",
        )
        uid = 4242
        brokers_repo.upsert_user(db, uid, username="testuser")
        brokers_repo.set_user_state(
            db,
            uid,
            "prop_guard_state",
            {
                "day_utc": "2026-12-31",
                "start_equity": 100.0,
                "peak_equity": 100.0,
                "locked": True,
                "lock_reason": "MAX_DD_BREACH:test",
            },
        )
        conn = brokers_repo.create_connection(
            db,
            vault,
            user_id=uid,
            broker_type="BINANCE",
            env="DEMO",
            account_mode="HEDGING",
            market_type="SPOT",
            label="Test Binance",
            creds={"api_key": "k", "api_secret": "s"},
        )
        sm = UserSessionManager(settings=cfg, db=db, vault=vault)
        # Monkeypatch adapter start_async so no network call occurs
        import brokers.session_manager as sm_mod

        class _FakeCryptoAdapter:
            def __init__(self, *args, **kwargs):
                self.reconciled = False

            async def start_async(self, loop):
                return None

            async def stop_async(self):
                return None

            def disconnect(self):
                return None

        orig_cls = sm_mod.CryptoExchangeAdapter
        sm_mod.CryptoExchangeAdapter = _FakeCryptoAdapter  # type: ignore[assignment]
        try:
            sess = await sm.activate_connection(uid, conn["id"], skip_market_bootstrap=True)
            assert sess.prop_breaker.peak_equity == pytest.approx(100.0)
            assert sess.prop_breaker.locked is True
            assert sess.prop_breaker.lock_reason == "MAX_DD_BREACH:test"
            assert sess.control_state.get("trailing_sl") is True
            await sm.disconnect_user(uid)
        finally:
            sm_mod.CryptoExchangeAdapter = orig_cls  # type: ignore[assignment]
    finally:
        db.close()


def test_core_and_fundamental_purity() -> None:
    root = Path(__file__).resolve().parent.parent
    forbidden = {"ctrader_open_api", "fastapi", "aiogram", "pandas", "talib"}
    for sub in ("core", "fundamental"):
        for py in (root / sub).rglob("*.py"):
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        assert alias.name.split(".")[0] not in forbidden, f"{py}: forbidden import {alias.name}"
                elif isinstance(node, ast.ImportFrom) and node.module:
                    assert node.module.split(".")[0] not in forbidden, f"{py}: forbidden import {node.module}"
