from datetime import datetime, timezone

from core.indicators import Resampler
from core.models import Bar


def ms(*a):
    return int(datetime(*a, tzinfo=timezone.utc).timestamp() * 1000)


def feed(rs, start_ms, n):
    out = []
    for i in range(n):
        out += rs.push(Bar(start_ms + i * 60_000, 1.0 + i, 2.0 + i, 0.5, 1.5 + i, 1.0))
    return out


def test_5m_only_after_fifth_minute():
    rs = Resampler()
    t0 = ms(2026, 1, 5, 10, 0)
    out4 = feed(rs, t0, 4)
    assert not [b for b in out4 if b.tf == "5m"]
    out5 = feed(Resampler(), t0, 5)
    b = [x for x in out5 if x.tf == "5m"]
    assert len(b) == 1 and b[0].ts_ms == t0 and b[0].open == 1.0 and b[0].close == 5.5 and b[0].high == 6.0


def test_1h_boundary():
    out = feed(Resampler(), ms(2026, 1, 5, 10, 0), 60)
    assert len([b for b in out if b.tf == "1H"]) == 1
    assert len([b for b in out if b.tf == "5m"]) == 12


def test_month_boundary():
    rs = Resampler()
    last_min = ms(2026, 1, 31, 23, 59)
    out = rs.push(Bar(last_min, 1, 2, 0.5, 1.5, 1))
    assert [b.tf for b in out if b.tf == "1M"] == ["1M"]
    assert [b for b in out if b.tf == "1D"]
