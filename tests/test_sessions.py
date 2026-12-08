from datetime import date, datetime, timezone

from core.sessions import (classify, entry_window, in_rollover_blackout, is_trading_allowed, range_window,
                           weekend_guard_stage)

U = timezone.utc


def dt(*a):
    return datetime(*a, tzinfo=U)


def test_london_kz_summer_and_winter():
    for ts in (dt(2026, 7, 15, 6, 30), dt(2026, 1, 15, 7, 30)):
        s = classify(ts)
        assert s.name == "LONDON_KZ" and s.score_bonus == 5.0


def test_newyork_only():
    s = classify(dt(2026, 7, 15, 16, 0))
    assert s.name == "NEWYORK" and s.score_bonus == 2.0 and not s.in_london


def test_overlap():
    assert classify(dt(2026, 7, 15, 14, 0)).overlap is True


def test_asia_tokyo_and_none():
    s = classify(dt(2026, 7, 15, 20, 0))
    assert s.name == "ASIA" and s.in_asia and s.score_bonus == 2.0
    n = classify(dt(2026, 7, 15, 22, 30))
    assert n.name == "NONE" and n.score_bonus == 0.0


def test_modes():
    asia = dt(2026, 7, 15, 20, 0)
    assert is_trading_allowed("S4_TREND", asia, "PARITY_5_2")
    assert not is_trading_allowed("S4_TREND", asia, "CORE_5_3")
    assert is_trading_allowed("S1_SMC", asia, "CORE_5_3")
    assert is_trading_allowed("S4_TREND", dt(2026, 7, 15, 14, 0), "CORE_5_3")


def test_s2_entry_windows():
    assert is_trading_allowed("S2_SESSION", dt(2026, 7, 15, 7, 30))  # 08:30 London, ASIA_TO_LONDON
    assert is_trading_allowed("S2_SESSION", dt(2026, 7, 15, 12, 30))  # 08:30 NY, LONDON_TO_NY
    assert not is_trading_allowed("S2_SESSION", dt(2026, 7, 15, 3, 0))


def test_dst_mismatch_week_windows_do_not_overlap():
    d = date(2026, 3, 10)  # US already on DST, UK not
    _, rend = range_window("LONDON_TO_NY", d)
    estart, _ = entry_window("LONDON_TO_NY", d)
    assert rend <= estart
    _, r2 = range_window("ASIA_TO_LONDON", d)
    e2, _ = entry_window("ASIA_TO_LONDON", d)
    assert r2 <= e2


def test_rollover_and_weekend():
    assert in_rollover_blackout(dt(2026, 1, 15, 22, 0))  # 17:00 EST
    assert not in_rollover_blackout(dt(2026, 1, 15, 15, 0))
    assert weekend_guard_stage(dt(2026, 7, 17, 19, 29)) == 0  # Friday
    assert weekend_guard_stage(dt(2026, 7, 17, 19, 30)) == 1
    assert weekend_guard_stage(dt(2026, 7, 17, 20, 30)) == 2
    assert weekend_guard_stage(dt(2026, 7, 17, 21, 45)) == 3
