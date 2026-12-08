import csv
from datetime import datetime, timezone

import pytest

from core.indicators import tv_atr, tv_ema
from core.models import Bar
from core.strategies.s1_pip_smc import S1Config, S1PipSmcStrategy


def test_s1_incremental_o1_matches_tv_ema_and_atr():
    t0 = int(datetime(2026, 7, 15, 8, 0, tzinfo=timezone.utc).timestamp() * 1000)
    strat = S1PipSmcStrategy(S1Config(mode="CORE_5_3"))
    bars = [
        Bar(t0 + i * 900_000, 2400.0 + i * 0.3, 2402.0 + i * 0.35, 2398.5 + i * 0.25, 2400.5 + i * 0.32, 10.0, "15m")
        for i in range(250)
    ]
    for b in bars:
        strat.on_bar(b, htf_trend=1, htf_ready=True)

    ref_ef = tv_ema([b.close for b in bars], 50)[-1]
    ref_es = tv_ema([b.close for b in bars], 200)[-1]
    ref_atr = tv_atr([b.high for b in bars], [b.low for b in bars], [b.close for b in bars], 14)[-1]
    assert strat._ef == pytest.approx(ref_ef)
    assert strat._es == pytest.approx(ref_es)
    assert strat._atr == pytest.approx(ref_atr)


def test_real_api_endpoints_and_persistent_control(tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("aiogram")
    from fastapi.testclient import TestClient

    from api.auth_tma import create_session_jwt
    from api.server import create_app
    from config.settings import Settings

    csv_path = tmp_path / "xau_15m.csv"
    t0 = int(datetime(2026, 7, 1, 8, 0, tzinfo=timezone.utc).timestamp())
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "open", "high", "low", "close", "volume"])
        px = 2400.0
        for i in range(300):
            step = 1.5 if (i % 10) < 6 else -2.0
            o, c = px, px + step
            w.writerow([t0 + i * 900, o, max(o, c) + 1.0, min(o, c) - 1.0, c, 50.0])
            px = c

    db_path = tmp_path / "demo_api.db"
    sec = "k" * 32
    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(db_path),
        TELEGRAM_ADMIN_ID="805602761",
        TELEGRAM_WEBHOOK_SECRET=sec,
    )
    tok = create_session_jwt(805602761, sec, ttl_sec=900)
    hdr = {"Authorization": f"Bearer {tok}"}

    app = create_app(cfg, csv_path=str(csv_path))
    with TestClient(app) as client:
        r_c = client.get("/api/candles?tf=15m&limit=100", headers=hdr)
        assert r_c.status_code == 200
        body = r_c.json()
        assert len(body["bars"]) == 100 and body["symbol"] == "XAUUSD" and len(body["equity_curve"]) == 100

        r_m = client.get("/api/mtf", headers=hdr)
        assert r_m.status_code == 200 and len(r_m.json()["rows"]) == 7

        r_s = client.get("/api/stats", headers=hdr)
        assert r_s.status_code == 200 and "net_profit" in r_s.json()

        r_j = client.get("/api/journal", headers=hdr)
        assert r_j.status_code == 200 and "trades" in r_j.json()

        r_p = client.post("/api/control/pause", headers=hdr)
        assert r_p.status_code == 200 and r_p.json()["paused"] is True

    # Re-create app against same DB -> paused=True must persist from SQLite runtime_state
    app2 = create_app(cfg, csv_path=str(csv_path))
    with TestClient(app2) as client2:
        st = client2.get("/api/status", headers=hdr).json()
        assert st["control"]["paused"] is True
