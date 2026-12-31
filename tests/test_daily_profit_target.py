"""Tests for Daily Profit Target ($20/$50/custom), HARD_STOP, TRAIL_LOCK, Realism Check & Risk Controls API."""
from __future__ import annotations

from core.prop_guard import PropFirmCircuitBreaker
from core.risk_calculator import compute_trade_preview


def test_daily_profit_target_hard_stop_and_day_rollover() -> None:
    pb = PropFirmCircuitBreaker(
        max_daily_loss_pct=3.0,
        max_dd_pct=8.0,
        daily_profit_target_usd=20.0,
        daily_profit_target_mode="HARD_STOP",
    )
    st0 = pb.evaluate("2026-01-10", 500.0)
    assert st0.locked is False
    assert st0.daily_profit_target_usd == 20.0
    assert st0.profit_target_realism_warning is None  # 20/500 = 4% <= 5%

    st1 = pb.evaluate("2026-01-10", 522.0)
    assert st1.locked is True
    assert st1.daily_target_reached is True
    assert st1.breach_kind == "DAILY_PROFIT_TARGET"
    assert "DAILY_PROFIT_TARGET_REACHED" in (st1.lock_reason or "")

    # Auto-unlocks cleanly on next UTC trading day
    st2 = pb.evaluate("2026-01-11", 522.0)
    assert st2.locked is False
    assert st2.daily_target_reached is False
    assert st2.daily_profit_usd == 0.0


def test_daily_profit_target_trail_lock_and_realism_warning() -> None:
    pb = PropFirmCircuitBreaker(
        max_daily_loss_pct=3.0,
        max_dd_pct=8.0,
        daily_profit_target_usd=50.0,
        daily_profit_target_mode="TRAIL_LOCK",
        daily_profit_trail_lock_pct=0.75,
    )
    st0 = pb.evaluate("2026-02-01", 200.0)
    assert st0.profit_target_realism_warning is not None  # 50/200 = 25% > 10%

    # Hit target -> stay unlocked with 0.5x risk multiplier and lock floor at 75% of peak
    st1 = pb.evaluate("2026-02-01", 260.0)
    assert st1.locked is False
    assert st1.daily_target_reached is True
    assert st1.risk_scale_multiplier == 0.5
    assert st1.daily_trail_floor_usd == 45.0  # 60 * 0.75

    # Pull back to $44 profit <= $45 floor -> lock day preserving profit!
    st2 = pb.evaluate("2026-02-01", 244.0)
    assert st2.locked is True
    assert st2.breach_kind == "DAILY_PROFIT_TRAIL_LOCK"


def test_risk_calculator_strict_skip_small_account_and_rr_spread() -> None:
    # $100 account with $10 SL on XAUUSD @ 0.01 lot -> $10 risk = 10% > 3% cap -> MUST REJECT
    prev = compute_trade_preview(
        symbol="XAUUSD",
        direction=1,
        entry_price=2500.0,
        sl_price=2490.0,
        tp_price=2520.0,
        equity=100.0,
        sizing_mode="RISK_PCT",
        risk_pct=1.0,
        enforce_max_single_risk_pct=3.0,
        min_rr_ratio=1.6,
    )
    assert prev.valid is False
    assert "SINGLE_TRADE_RISK_EXEDS_CAP" in (prev.error or "") or "SINGLE_TRADE_RISK_EXCEEDS_CAP" in (prev.error or "")

    # Low R:R rejected when enforced
    prev_rr = compute_trade_preview(
        symbol="XAUUSD",
        direction=1,
        entry_price=2500.0,
        sl_price=2495.0,
        tp_price=2504.0,
        equity=1000.0,
        sizing_mode="RISK_PCT",
        risk_pct=1.0,
        min_rr_ratio=1.6,
    )
    assert prev_rr.valid is False
    assert "RR_BELOW_MINIMUM" in (prev_rr.error or "")

    # Wide spread rejected when enforced
    prev_sp = compute_trade_preview(
        symbol="XAUUSD",
        direction=1,
        entry_price=2500.0,
        sl_price=2498.0,
        tp_price=2506.0,
        equity=1000.0,
        bid=2499.7,
        ask=2500.0,
        max_spread_pct_of_sl=10.0,
    )
    assert prev_sp.valid is False
    assert "SPREAD_TOO_HIGH_FOR_SL" in (prev_sp.error or "")


def test_e2e_risk_controls_auto_analysis_and_brain_insights_api(tmp_path) -> None:
    import math

    from fastapi.testclient import TestClient

    from api.auth_tma import create_session_jwt
    from api.server import create_app
    from config.settings import Settings
    from core.models import Bar

    cfg = Settings(
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "demo_api.db"),
        TELEGRAM_ADMIN_ID="123456",
        TELEGRAM_BOT_TOKEN="",
        TELEGRAM_WEBHOOK_SECRET="s" * 32,
        BROKER_MASTER_KEY="test-master-key-32-bytes-minimum!",
        JWT_SECRET="test-jwt-secret-32-bytes-minimum!",
    )
    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)
    tok = create_session_jwt(123456, cfg.JWT_SECRET, role="admin")
    hdr = {"Authorization": f"Bearer {tok}"}

    t0 = 1_700_000_000_000
    bars = [
        Bar(
            t0 + i * 900_000,
            2400.0 + math.sin(i * 0.4) * 10.0,
            2404.0 + math.sin(i * 0.4) * 10.0,
            2396.0 + math.sin(i * 0.4) * 10.0,
            2401.5 + math.sin(i * 0.4) * 10.0,
            100.0,
            "15m",
        )
        for i in range(80)
    ]

    with TestClient(app) as client:
        app.state.market_data.load_bars_batch("XAUUSD", "15m", bars)

        # 1. Chart Auto-Analysis overlay endpoint
        r_aa = client.get("/api/v2/chart/auto-analysis?symbol=XAUUSD&tf=15m", headers=hdr)
        assert r_aa.status_code == 200
        aa = r_aa.json()
        assert aa["available"] is True
        assert aa["symbol"] == "XAUUSD"
        assert aa["dealing_range"] is not None
        assert len(aa["legs_1234"]) >= 4

        # 2. Risk Controls GET/POST persistence
        r_post = client.post(
            "/api/v2/risk/controls",
            headers=hdr,
            json={
                "daily_profit_target_usd": 20.0,
                "daily_profit_target_mode": "TRAIL_LOCK",
                "daily_profit_trail_lock_pct": 0.75,
                "max_single_trade_risk_pct": 2.5,
                "small_account_strict_skip": True,
                "max_consecutive_losses_session": 3,
                "auto_be_min_r": 1.0,
            },
        )
        assert r_post.status_code == 200
        assert r_post.json()["ok"] is True

        r_get = client.get("/api/v2/risk/controls", headers=hdr)
        assert r_get.status_code == 200
        rc = r_get.json()
        assert rc["daily_profit_target_usd"] == 20.0
        assert rc["daily_profit_target_mode"] == "TRAIL_LOCK"
        assert rc["max_single_trade_risk_pct"] == 2.5
        assert rc["small_account_strict_skip"] is True

        # 3. Brain Insights & Mistake Memory reset endpoint
        r_bi = client.get("/api/v2/brain/insights", headers=hdr)
        assert r_bi.status_code == 200
        bi = r_bi.json()
        assert "mistake_memory" in bi
        assert bi["oil_gold_macro"]["available"] is False  # Honest: no mock oil feed!
        assert bi["oil_gold_macro"]["source"] == "UNAVAILABLE"

        r_rst = client.post("/api/v2/brain/mistakes/reset", headers=hdr, json={})
        assert r_rst.status_code == 200
        assert r_rst.json()["ok"] is True

