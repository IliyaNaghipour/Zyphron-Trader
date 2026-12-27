"""Phase 1 TDD (RED -> GREEN): Vault & production secrets MUST fail-fast instead of static fallback."""
from __future__ import annotations

import pytest

from config.settings import Settings
from storage.crypto_vault import SecretVault, derive_fernet_key


def test_vault_strict_rejects_empty_or_short_key() -> None:
    with pytest.raises(ValueError):
        derive_fernet_key("", strict=True)
    with pytest.raises(ValueError):
        derive_fernet_key("short", strict=True)
    with pytest.raises(ValueError):
        SecretVault("", strict=True)


def test_settings_validate_production_secrets_failfast() -> None:
    bad = Settings(
        _env_file=None,
        PIP_ENV="LIVE",
        DB_PATH="live_test.db",
        BROKER_MASTER_KEY="",
        JWT_SECRET="",
    )
    with pytest.raises(ValueError, match="BROKER_MASTER_KEY"):
        bad.validate_production_secrets()

    bad_jwt = Settings(
        _env_file=None,
        PIP_ENV="LIVE",
        DB_PATH="live_test.db",
        BROKER_MASTER_KEY="super-strong-broker-key-32-bytes!",
        JWT_SECRET="short",
    )
    with pytest.raises(ValueError, match="JWT_SECRET"):
        bad_jwt.validate_production_secrets()

    good = Settings(
        _env_file=None,
        PIP_ENV="LIVE",
        DB_PATH="live_test.db",
        BROKER_MASTER_KEY="super-strong-broker-key-32-bytes!",
        JWT_SECRET="super-strong-jwt-secret-32-bytes!",
    )
    good.validate_production_secrets()
