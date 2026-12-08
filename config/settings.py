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
    APP_DOMAIN: str = "app.YOUR_DOMAIN.com"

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

    FRED_API_KEY: str = ""
    FINANCECALENDAR_API_KEY: str = ""
    SIFTING_API_KEY: str = ""

    HARD_MAX_DAILY_LOSS_PCT: float = 2.5
    HARD_MAX_DRAWDOWN_PCT: float = 8.0
    HARD_MAX_PORTFOLIO_HEAT_PCT: float = 3.0
    HARD_MAX_SYMBOL_HEAT_PCT: float = 1.5
    HARD_MAX_USD_EXPOSURE_PCT: float = 2.0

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


def load_strategies_yaml(path: str | Path = "config/strategies.yaml") -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)
