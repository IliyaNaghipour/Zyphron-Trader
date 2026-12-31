"""Wave 1 tests: session gates, learner hygiene, risk throttle, governance flag, retention, RAM cap."""
from __future__ import annotations

import ast
from pathlib import Path

from fastapi.testclient import TestClient

from api.auth_tma import create_session_jwt
from api.market_data import MAX_CACHED_BARS, MarketDataService
from api.server import create_app
from config.settings import Settings
from core.house_money import HouseMoneyManager, compute_risk_pct_lot
from core.models import Bar
from core.quant_brain.feature_engine import QuantFeatureBar
from core.quant_brain.online_learner import OnlineAdaptiveLearner
from core.quant_brain.scalp_strategy import GoldScalpStrategy
from core.quant_brain.unified_strategy import UnifiedConfluenceStrategy
from scripts.nightly_maintenance import run_nightly_maintenance
from storage import quant_repo
from storage.db import Database


def _feat(**overrides) -> QuantFeatureBar:
    base = dict(
        idx=250,
        ts_ms=1_797_000_000_000,
        open=2650.0,
        high=2655.0,
        low=2649.0,
        close=2654.0,
        volume=100.0,
        utc_hour=14,
        day_of_week=2,
        session="NEWYORK",
        is_killzone=True,
        ema20=2651.0,
        ema50=2648.0,
        ema200=2640.0,
        ema_trend=1,
        rsi14=56.0,
        atr14=4.0,
        atr_pct=0.15,
        adx14=24.0,
        chop14=45.0,
        ker10=0.4,
        bb_pos=0.35,
        donchian_break=1,
        sweep_dir=1,
        bos_dir=1,
        fvg_dir=1,
        regime="TRENDING",
        htf_1h_trend=1,
        htf_4h_trend=1,
        macro_bias=20.0,
        pdh=2660.0,
        pdl=2640.0,
        near_pdh_pdl=0,
    )
    base.update(overrides)
    return QuantFeatureBar(**base)


def test_wave1_core_purity() -> None:
    forbidden = {"ctrader_open_api", "fastapi", "aiogram", "pandas", "talib"}
    for rel in (
        "core/quant_brain/unified_strategy.py",
        "core/quant_brain/scalp_strategy.py",
        "core/quant_brain/online_learner.py",
        "core/house_money.py",
    ):
        tree = ast.parse(Path(rel).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden


def test_unified_strategy_session_gates() -> None:
    strat = UnifiedConfluenceStrategy()
    prev = _feat(low=2649.5, close=2650.5)

    ev_ny = strat.evaluate(_feat(session="NEWYORK"), prev)
    assert ev_ny.direction == 1

    ev_ldn = strat.evaluate(_feat(session="LONDON"), prev)
    assert ev_ldn.direction == 1

    ev_asia = strat.evaluate(_feat(session="ASIA"), prev)
    assert ev_asia.direction == 0
    assert ev_asia.filter_reason == "SESSION_BLOCKED:ASIA"

    ev_off = strat.evaluate(_feat(session="OFF"), prev)
    assert ev_off.direction == 0
    assert ev_off.filter_reason == "OFF_SESSION:OFF"

    strat_asia_ok = UnifiedConfluenceStrategy(allowed_sessions=("ASIA", "LONDON", "NEWYORK"))
    assert strat_asia_ok.evaluate(_feat(session="ASIA"), prev).direction == 1


def test_scalp_strategy_session_regime_and_spread_gates() -> None:
    strat = GoldScalpStrategy()
    prev = _feat(low=2649.5, close=2650.5, atr14=2.5)

    # Outside peak killzone runs first in V3
    ev_hr = strat.evaluate(_feat(utc_hour=22, session="OFF", atr14=2.5), prev)
    assert ev_hr.direction == 0
    assert ev_hr.filter_reason is not None and "SCALP_OUTSIDE_KILLZONE" in ev_hr.filter_reason

    # OFF / ASIA blocked inside peak killzone hours
    ev_off = strat.evaluate(_feat(utc_hour=10, session="OFF", atr14=2.5), prev)
    assert ev_off.direction == 0
    assert ev_off.filter_reason == "SCALP_OFF_SESSION:OFF"

    ev_asia = strat.evaluate(_feat(utc_hour=10, session="ASIA", atr14=2.5), prev)
    assert ev_asia.direction == 0
    assert ev_asia.filter_reason == "SCALP_OFF_SESSION:ASIA"

    # Optional LONDON + TRENDING gate works when explicitly enabled
    ev_ldn_tr = GoldScalpStrategy(block_trending_london=True).evaluate(
        _feat(utc_hour=10, session="LONDON", regime="TRENDING", atr14=2.5, open=2650.0, close=2652.0),
        prev,
    )
    assert ev_ldn_tr.direction == 0
    assert ev_ldn_tr.filter_reason == "SCALP_GATED_LONDON_TRENDING"

    # BB MR disabled by default in V3; works when explicitly opted in
    ev_ldn_rng = GoldScalpStrategy(
        enable_bb_mr=True,
        allowed_regimes=("TRENDING", "VOLATILE", "RANGING"),
        min_mtf_consensus=0.0,
    ).evaluate(
        _feat(
            utc_hour=10,
            session="LONDON",
            regime="RANGING",
            bb_pos=-0.88,
            rsi14=30.0,
            atr14=2.5,
            htf_15m_trend=1,
            htf_1h_trend=0,
            htf_4h_trend=0,
            mtf_consensus_score=0.0,
            sweep_dir=0,
            wick_sweep_dir=0,
            range_pos=0.18,
            range_zone="DISCOUNT",
            is_mid_range=False,
        ),
        prev,
    )
    assert ev_ldn_rng.direction == 1
    assert ev_ldn_rng.setup_name == "SCALP_BB_MR"

    # Wide spread vs ATR blocked (> 0.06 * ATR); tight spread allowed at Discount
    ev_wide = strat.evaluate(
        _feat(
            utc_hour=14, session="NEWYORK", atr14=2.5, open=2650.0, close=2652.0,
            range_pos=0.22, range_zone="DISCOUNT", is_mid_range=False,
            wick_ratio_lower=0.50, htf_15m_trend=1, htf_15m_warm=True, mtf_consensus_score=80.0,
        ),
        prev,
        spread_pts=0.50,
    )
    assert ev_wide.direction == 0
    assert ev_wide.filter_reason is not None and ev_wide.filter_reason.startswith("SCALP_WIDE_SPREAD:")

    ev_tight = strat.evaluate(
        _feat(
            utc_hour=14, session="NEWYORK", atr14=2.5, open=2650.0, close=2652.0,
            range_pos=0.22, range_zone="DISCOUNT", is_mid_range=False,
            wick_ratio_lower=0.50, htf_15m_trend=1, htf_15m_warm=True, mtf_consensus_score=80.0,
        ),
        prev,
        spread_pts=0.10,
    )
    assert ev_tight.direction == 1


def test_online_learner_ignores_out_of_session_entries() -> None:
    ol = OnlineAdaptiveLearner(ph_delta=0.05, ph_threshold=2.0)
    for bad in ("OFF", "off", "NONE", "UNKNOWN", ""):
        rep = ol.record_outcome("PIP_SCALP", 21, bad, "RANGING", 0.0, -1.0)
        assert rep.trades == 0
        assert rep.drift_status == "OK"
        assert rep.worst_session is None

    # Loading polluted historical state strips OFF rows cleanly
    ol.load_state(
        {
            "outcomes": {
                "PIP_SCALP": [
                    [21, "OFF", "RANGING", 0.0, -1.0],
                    [14, "NEWYORK", "TRENDING", 0.0, 1.2],
                ]
            },
            "module_r": {},
        }
    )
    exported = ol.export_state()
    assert len(exported["outcomes"]["PIP_SCALP"]) == 1
    assert exported["outcomes"]["PIP_SCALP"][0][1] == "NEWYORK"


def test_house_money_dd_throttle_and_risk_pct_cap() -> None:
    hm = HouseMoneyManager(base_lot=0.01, step_profit_usd=40.0, max_lot=0.05, dd_throttle_pct=0.05)
    hm.ensure_baseline(1000.0)
    assert hm.evaluate_lot(1000.0, sl_dist=3.0).risk_multiplier == 1.0

    # >= 5% equity drawdown from peak throttles risk_multiplier to 0.5
    st = hm.status_dict(940.0, sl_dist=3.0)
    assert st["risk_multiplier"] == 0.5
    assert st["drawdown_from_peak_pct"] == 6.0
    assert st["peak_equity_usd"] == 1000.0
    assert st["dd_throttle_pct"] == 0.05

    # Round-trip peak_equity_usd
    hm2 = HouseMoneyManager()
    hm2.load_state(hm.export_state())
    assert hm2.peak_equity_usd == 1000.0

    # Risk-percent sizing capped at 0.50% and throttled to 0.25%
    lot_norm = compute_risk_pct_lot(equity=1000.0, sl_dist=2.0, base_risk_pct=2.0, risk_multiplier=1.0)
    lot_throt = compute_risk_pct_lot(equity=1000.0, sl_dist=2.0, base_risk_pct=2.0, risk_multiplier=0.5)
    assert lot_norm == 0.02  # floor((1000 * 0.005) / (2 * 100)) = floor(0.025) = 0.02
    assert lot_throt == 0.01  # floor((1000 * 0.0025) / (2 * 100)) = floor(0.0125) = 0.01
    assert compute_risk_pct_lot(equity=0.0, sl_dist=2.0) == 0.0


def test_governance_promotion_override_flag(tmp_path: Path) -> None:
    sec = "w" * 32
    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "demo_gov.db"),
        TELEGRAM_ADMIN_ID="805602761",
        TELEGRAM_BOT_TOKEN="",
        TELEGRAM_WEBHOOK_SECRET=sec,
    )
    tok = create_session_jwt(805602761, sec, ttl_sec=600)
    hdr = {"Authorization": f"Bearer {tok}"}
    app = create_app(cfg, csv_path=str(tmp_path / "missing.csv"), enable_live_feed=False)

    with TestClient(app) as client:
        r_patch = client.patch(
            "/api/v2/strategies/S1",
            headers=hdr,
            json={"mode": "LIVE", "force_override": True, "reason": "wave1-test"},
        )
        assert r_patch.status_code == 200
        assert r_patch.json()["promotion_override"] is True

        r_list = client.get("/api/v2/strategies", headers=hdr)
        assert r_list.status_code == 200
        by_id = {s["id"]: s for s in r_list.json()["strategies"]}
        assert by_id["PIP_UNIFIED"]["promotion_override"] is False
        assert by_id["S1"]["mode"] == "LIVE"
        assert by_id["S1"]["promotion_override"] is True


def test_prune_old_telemetry_and_nightly_real_max_dd(tmp_path: Path) -> None:
    db_path = tmp_path / "maint.db"
    db = Database(db_path)
    db.init_schema()
    now = 1_800_000_000
    old_macro = now - 40 * 86_400
    old_shadow = now - 100 * 86_400
    old_eq = now - 100 * 86_400

    with db.write() as c:
        c.execute(
            "INSERT INTO macro_snapshots(ts_utc, symbol, macro_score) VALUES (?,?,?), (?,?,?)",
            (old_macro, "XAUUSD", 5.0, now - 60, "XAUUSD", 10.0),
        )
        c.execute(
            "INSERT INTO predictive_shadow_logs(bar_ts_ms, symbol, timeframe, created_at_utc) VALUES (?,?,?,?), (?,?,?,?)",
            (1, "XAUUSD", "15m", old_shadow, 2, "XAUUSD", "15m", now - 60),
        )
        c.execute(
            "INSERT INTO account_equity_snapshots(ts_utc, env, balance, equity) VALUES (?,?,?,?), (?,?,?,?), (?,?,?,?), (?,?,?,?)",
            (old_eq, "DEMO", 500.0, 500.0, now - 300, "DEMO", 1000.0, 1000.0, now - 200, "DEMO", 850.0, 850.0, now - 100, "DEMO", 920.0, 920.0),
        )

    pruned = quant_repo.prune_old_telemetry(db, now=now)
    assert pruned == {
        "macro_snapshots": 1,
        "predictive_shadow_logs": 1,
        "account_equity_snapshots": 1,
    }
    db.close()

    # Re-insert fresh equity points with known 15% drawdown and run nightly maintenance
    rep = run_nightly_maintenance(db_path=db_path, backup_dir=tmp_path / "backups")
    assert rep["max_dd_pct"] == 15.0
    assert "pruned" in rep
    assert Path(rep["backup_path"]).exists()


def test_market_data_max_cached_bars_cap(tmp_path: Path) -> None:
    assert MAX_CACHED_BARS == 15_000
    mds = MarketDataService(csv_path=tmp_path / "missing.csv")
    t0 = 1_700_000_000_000
    count = MAX_CACHED_BARS + 500
    bars_5m = [Bar(t0 + i * 300_000, 2600.0, 2601.0, 2599.0, 2600.5, 10.0, "5m") for i in range(count)]
    mds.load_bars_batch("XAUUSD", "5m", bars_5m)
    assert len(mds.bars_by_symbol_tf["XAUUSD"]["5m"]) == MAX_CACHED_BARS

    # Live bar append keeps cache capped at MAX_CACHED_BARS
    last_ts = bars_5m[-1].ts_ms
    mds.on_live_closed_bar("XAUUSD", Bar(last_ts + 300_000, 2600.5, 2602.0, 2600.0, 2601.5, 12.0, "5m"))
    assert len(mds.bars_by_symbol_tf["XAUUSD"]["5m"]) == MAX_CACHED_BARS
