import pytest

from config.settings import Settings, load_strategies_yaml


def test_defaults_load():
    s = Settings(_env_file=None)
    assert s.PIP_ENV == "DEMO" and s.STRATEGY_MODE == "CORE_5_3"


def test_live_requires_live_db():
    with pytest.raises(ValueError):
        Settings(_env_file=None, PIP_ENV="LIVE", DB_PATH="/x/demo_ledger.db")
    Settings(_env_file=None, PIP_ENV="LIVE", DB_PATH="/x/live_ledger.db")


def test_cap_range():
    with pytest.raises(ValueError):
        Settings(_env_file=None, HARD_MAX_DRAWDOWN_PCT=0)


def test_yaml_budgets_sum():
    y = load_strategies_yaml("config/strategies.yaml")
    assert sum(y["budgets_pct"].values()) == 100
    assert set(y["regime_matrix"]["BLACKOUT"].values()) == {0.0}
