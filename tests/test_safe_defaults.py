"""Phase 1 TDD (RED -> GREEN): Safe defaults — auto/scalp OFF, shadow ON, PIP_UNIFIED SHADOW."""
from __future__ import annotations

from pathlib import Path

import yaml

from api.routes_v2 import _DEFAULT_CATALOG
from api.server import create_app
from config.settings import Settings


def test_settings_safe_defaults_without_env() -> None:
    cfg = Settings(_env_file=None)
    assert cfg.AUTO_TRADE_ENABLED is False
    assert cfg.SCALP_TRADE_ENABLED is False
    assert cfg.AUTO_TRADE_MAX_RISK_PCT == 1.0
    assert cfg.MICRO_LIVE_RISK_PCT == 0.25


def test_app_control_state_defaults_safe(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "demo_safe.db"),
        TELEGRAM_ADMIN_ID="999",
        TELEGRAM_WEBHOOK_SECRET="test-webhook-secret-32-bytes-min!",
        JWT_SECRET="test-jwt-secret-32-bytes-minimum!",
        BROKER_MASTER_KEY="test-broker-master-key-32-bytes!",
    )
    app = create_app(settings=cfg, enable_live_feed=False)
    with TestClient(app):
        cs = app.state.control_state
        assert cs["shadow"] is True
        assert cs["auto_trade"] is False
        assert cs["scalp_trade"] is False


def test_default_strategy_catalog_not_live() -> None:
    assert _DEFAULT_CATALOG["PIP_UNIFIED"]["mode"] == "SHADOW"
    y = yaml.safe_load(Path("config/strategies.yaml").read_text(encoding="utf-8"))
    assert y["catalog_v2"]["PIP_UNIFIED"]["mode"] != "LIVE"
