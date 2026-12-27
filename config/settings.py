"""Pydantic v2 settings with hard validation. Secrets default to "" so tests load without .env."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    PIP_ENV: Literal["BACKTEST", "DEMO", "SHADOW", "LIVE"] = "DEMO"
    STRATEGY_MODE: Literal["CORE_5_3", "PARITY_5_2"] = "CORE_5_3"
    DB_PATH: str = "/root/pip-core-53/data/demo_ledger.db"
    LOG_LEVEL: str = "INFO"
    APP_DOMAIN: str = "zafroon.zyphron.ir"

    CTRADER_CLIENT_ID: str = ""
    CTRADER_CLIENT_SECRET: str = ""
    CTRADER_REDIRECT_URI: str = ""
    CTRADER_ACCOUNT_ID: str = ""
    CTRADER_ACCOUNT_MODE: Literal["HEDGING", "NETTING"] = "HEDGING"

    TELEGRAM_BOT_TOKEN: str = ""
    TELEGRAM_ADMIN_ID: str = ""
    TELEGRAM_BACKUP_CHANNEL_ID: str = ""
    TELEGRAM_WEBHOOK_SECRET: str = ""
    WEBAPP_URL: str = ""

    ALLOW_PUBLIC_USERS: bool = True
    MAX_ACTIVE_BROKER_SESSIONS: int = 25
    BROKER_MASTER_KEY: str = ""
    JWT_SECRET: str = ""
    OAUTH_STATE_SECRET: str = ""
    AUTH_PEPPER: str = ""
    CRYPTO_SYMBOLS: tuple[str, ...] = ("PAXGUSDT", "BTCUSDT", "ETHUSDT", "SOLUSDT")

    FRED_API_KEY: str = ""
    FINANCECALENDAR_API_KEY: str = ""
    SIFTING_API_KEY: str = ""

    HARD_MAX_DAILY_LOSS_PCT: float = 2.5
    HARD_MAX_DRAWDOWN_PCT: float = 8.0
    PROP_MIN_DAILY_LOSS_USD: float = 15.0
    PROP_MIN_MAX_DD_USD: float = 25.0
    PROP_SMALL_ACCOUNT_THRESHOLD_USD: float = 600.0
    PROP_MAX_SINGLE_TRADE_RISK_PCT: float = 15.0
    HARD_MAX_PORTFOLIO_HEAT_PCT: float = 3.0
    HARD_MAX_SYMBOL_HEAT_PCT: float = 1.5
    HARD_MAX_USD_EXPOSURE_PCT: float = 2.0

    MICRO_LIVE_MAX_LOTS: float = 0.01
    MICRO_LIVE_TRADES_GATE: int = 30
    MICRO_LIVE_RISK_PCT: float = 0.25
    SHADOW_SOAK_MIN_WEEKS: int = 8

    AUTO_TRADE_ENABLED: bool = False
    AUTO_TRADE_MAX_RISK_PCT: float = 0.5
    AUTO_TRADE_LOT_SIZE: float = 0.01
    AUTO_TRADE_MAX_POSITIONS: int = 3
    AUTO_TRADE_SYMBOLS: tuple[str, ...] = ("XAUUSD",)
    AUTO_TRADE_TIMEFRAMES: tuple[str, ...] = ("1m", "5m", "15m", "30m", "1H", "4H")

    SCALP_TRADE_ENABLED: bool = False
    SCALP_MAX_CONCURRENT_POSITIONS: int = 2
    SCALP_USE_LIMIT_PULLBACK: bool = True
    SCALP_LIMIT_TTL_SEC: int = 600
    HOUSE_MONEY_ENABLED: bool = True
    HOUSE_MONEY_STEP_USD: float = 40.0
    HOUSE_MONEY_MAX_LOT: float = 0.05
    HOUSE_MONEY_VAULT_PCT: float = 0.50
    HOUSE_MONEY_BRAKE_DD_PCT: float = 0.25

    ENABLE_HEATMAP_AUTOTRADE: bool = False
    ENABLE_HEATMAP_DYNAMIC_TP1: bool = False
    PREDICTIVE_MODEL_DIR: str = "storage/models"
    PREDICTIVE_SHADOW_LOG: bool = True

    @field_validator(
        "HARD_MAX_DAILY_LOSS_PCT",
        "HARD_MAX_DRAWDOWN_PCT",
        "HARD_MAX_PORTFOLIO_HEAT_PCT",
        "HARD_MAX_SYMBOL_HEAT_PCT",
        "HARD_MAX_USD_EXPOSURE_PCT",
    )
    @classmethod
    def _cap_range(cls, v: float) -> float:
        if not (0 < v <= 20):
            raise ValueError("hard cap must be in (0, 20]")
        return v

    @model_validator(mode="after")
    def _ledger_separation(self) -> "Settings":
        name = Path(self.DB_PATH).name.lower()
        if self.PIP_ENV == "LIVE" and "live" not in name:
            raise ValueError("LIVE requires DB_PATH filename containing 'live'")
        if self.PIP_ENV == "DEMO" and "demo" not in name:
            raise ValueError("DEMO requires DB_PATH filename containing 'demo'")
        return self

    def validate_production_secrets(self) -> None:
        """Fail-fast in production when mandatory cryptographic secrets are missing or weak."""
        missing: list[str] = []
        if len(self.BROKER_MASTER_KEY.strip()) < 16:
            missing.append("BROKER_MASTER_KEY (min 16 chars)")
        jwt_val = self.JWT_SECRET.strip()
        if len(jwt_val) < 16:
            missing.append("JWT_SECRET (min 16 chars)")
        if missing:
            raise ValueError(f"Missing or weak required secrets: {', '.join(missing)}")


def load_strategies_yaml(path: str | Path = "config/strategies.yaml") -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)
