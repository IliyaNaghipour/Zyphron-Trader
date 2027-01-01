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
    PROP_MAX_SINGLE_TRADE_RISK_PCT: float = 2.5
    SMALL_ACCOUNT_STRICT_SKIP: bool = True
    DAILY_PROFIT_TARGET_USD: float = 0.0
    DAILY_PROFIT_TARGET_MODE: Literal["HARD_STOP", "TRAIL_LOCK"] = "HARD_STOP"
    DAILY_PROFIT_TRAIL_LOCK_PCT: float = 0.75
    MAX_CONSECUTIVE_LOSSES_SESSION: int = 3
    LOSS_STREAK_THROTTLE_AT: int = 2
    AUTO_BE_MIN_R: float = 1.0
    MIN_RR_SCALP: float = 1.6
    MIN_RR_NORMAL: float = 2.0
    MIN_RR_SWING: float = 2.5
    MAX_SPREAD_SL_RATIO_SCALP: float = 0.10
    MAX_SPREAD_SL_RATIO_NORMAL: float = 0.08
    HARD_MAX_PORTFOLIO_HEAT_PCT: float = 3.0
    HARD_MAX_SYMBOL_HEAT_PCT: float = 1.5
    HARD_MAX_USD_EXPOSURE_PCT: float = 2.0

    MICRO_LIVE_MAX_LOTS: float = 0.01
    MICRO_LIVE_TRADES_GATE: int = 30
    MICRO_LIVE_RISK_PCT: float = 0.25
    SHADOW_SOAK_MIN_WEEKS: int = 8

    AUTO_TRADE_ENABLED: bool = False
    AUTO_TRADE_MAX_RISK_PCT: float = 1.0
    AUTO_TRADE_LOT_SIZE: float = 0.01
    AUTO_TRADE_MAX_POSITIONS: int = 3
    AUTO_TRADE_SYMBOLS: tuple[str, ...] = ("XAUUSD",)
    AUTO_TRADE_TIMEFRAMES: tuple[str, ...] = ("15m", "1H")
    UNIFIED_MIN_CONFIRMATIONS: int = 3

    SCALP_TRADE_ENABLED: bool = False
    SUBMINUTE_TRADE_ENABLED: bool = False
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
    ENABLE_V5_ENTRY_ENGINE: bool = False
    ENABLE_V5_FAST_5M_TRIGGER: bool = True
    ENABLE_V5_ENTRY3_REJECTION: bool = False
    ENABLE_ORDER_LIFECYCLE_TRACKER: bool = True
    ENABLE_MODEL_GOVERNANCE_GATE: bool = True
    ENABLE_EXPERIMENT_REGISTRY: bool = True
    TF_MIN_LIVE_EQUITY_USD: dict[str, float] = {
        "5m": 500.0,
        "15m": 500.0,
        "30m": 750.0,
        "1H": 1000.0,
        "4H": 2000.0,
    }
    PREDICTIVE_MODEL_DIR: str = "storage/models"
    PREDICTIVE_SHADOW_LOG: bool = True

    LICENSE_ENFORCE: bool = True
    LICENSE_AUTHORITY_MODE: Literal["CLIENT", "AUTHORITY"] = "CLIENT"
    LICENSE_AUTHORITY_URL: str = "https://zafroon.zyphron.ir/api/v2/license/verify"
    ZYPHRON_LICENSE_KEY: str = ""
    ZYPHRON_GENESIS_PRIVATE_KEY_B64: str = ""
    LICENSE_HEARTBEAT_INTERVAL_SEC: int = 900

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
