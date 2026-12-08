import ast
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from fundamental.calendar_client import (
    FinanceCalendarClient,
    ForexFactoryFallbackClient,
    parse_numeric_value,
)
from fundamental.fred_alfred import FredAlfredClient, query_observations_pit
from fundamental.macro_proxies import compute_synthetic_dxy
from fundamental.macro_scorer import compute_macro_bias, compute_surprise_z, evaluate_news_guard
from fundamental.models import EconomicEvent, MacroObservation
from fundamental.shock_feeds import FedPressRssClient, GdeltClient


def test_fundamental_no_forbidden_imports():
    forbidden = {"ctrader_open_api", "fastapi", "aiogram", "pandas", "talib"}
    for py_file in Path("fundamental").rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden


def test_fred_dot_to_none_and_pit_lock():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["params"] = dict(request.url.params)
        return httpx.Response(
            200,
            json={
                "observations": [
                    {"date": "2026-06-01", "realtime_start": "2026-06-01", "value": "2.15"},
                    {"date": "2026-06-02", "realtime_start": "2026-06-02", "value": "."},
                    {"date": "2026-06-03", "realtime_start": "2026-06-03", "value": "2.25"},
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    fred = FredAlfredClient("test-key", client=client)
    obs = fred.fetch_initial_releases("DFII10")

    assert captured["params"]["output_type"] == "4"
    assert captured["params"]["realtime_start"] == "1776-07-04"
    assert obs[1].value is None  # "." must map to None, never 0.0

    # Before 2026-06-03 22:00 UTC, 2026-06-03 observation must NOT leak
    t_before = int(datetime(2026, 6, 3, 21, 59, tzinfo=timezone.utc).timestamp())
    pit_before = query_observations_pit(obs, "DFII10", t_before)
    assert [o.observation_date for o in pit_before] == ["2026-06-01"]

    t_after = int(datetime(2026, 6, 3, 22, 0, tzinfo=timezone.utc).timestamp())
    pit_after = query_observations_pit(obs, "DFII10", t_after)
    assert [o.observation_date for o in pit_after] == ["2026-06-01", "2026-06-03"]


def test_finance_calendar_header_409_and_regex():
    assert parse_numeric_value("3.7 % y/y") == 3.7
    assert parse_numeric_value("-0.2%") == -0.2
    assert parse_numeric_value("215K") == 215000.0
    assert parse_numeric_value(None) is None

    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((dict(request.url.params), dict(request.headers)))
        if len(calls) == 1:
            return httpx.Response(409)
        return httpx.Response(
            200,
            json=[
                {
                    "id": "ev1",
                    "name": "US CPI y/y",
                    "country": "US",
                    "currency": "USD",
                    "impact": "HIGH",
                    "release_at_utc": "2026-07-15T12:30:00Z",
                    "consensus": "3.1 %",
                    "actual": "3.4 %",
                }
            ],
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    fc = FinanceCalendarClient("secret-fc-key", client=client)
    events = fc.fetch_range(
        datetime(2026, 1, 1, tzinfo=timezone.utc),
        datetime(2026, 4, 15, tzinfo=timezone.utc),  # 104 days -> chunked into 2 windows (92 + 12)
    )
    assert len(calls) >= 3  # 1st window: 409 + 200; 2nd window: 200
    assert all("api_key" not in c[0] for c in calls)
    assert all(c[1]["x-api-key"] == "secret-fc-key" for c in calls)
    assert events[0].tier == 1 and events[0].actual == 3.4


def test_forexfactory_html_rejected_and_cache():
    def html_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<!DOCTYPE html><html>Request Denied</html>", headers={"Content-Type": "text/html"})

    ff_bad = ForexFactoryFallbackClient(client=httpx.Client(transport=httpx.MockTransport(html_handler)))
    with pytest.raises(ValueError):
        ff_bad.fetch_week(now_monotonic=1000.0)

    hits = 0

    def ok_handler(request: httpx.Request) -> httpx.Response:
        nonlocal hits
        hits += 1
        return httpx.Response(
            200,
            json=[{"title": "NFP", "country": "USD", "date": "2026-07-03T12:30:00Z", "impact": "High", "forecast": "200K"}],
            headers={"Content-Type": "application/json"},
        )

    ff = ForexFactoryFallbackClient(client=httpx.Client(transport=httpx.MockTransport(ok_handler)))
    r1 = ff.fetch_week(now_monotonic=1000.0)
    r2 = ff.fetch_week(now_monotonic=5000.0)  # < 10800s -> served from cache
    assert hits == 1 and len(r1) == 1 and r2[0].actual is None


def test_gdelt_http200_non_json_fail_open_and_fed_etag():
    def gdelt_bad(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="Your query was invalid or rate limited.")

    g = GdeltClient(client=httpx.Client(transport=httpx.MockTransport(gdelt_bad)))
    assert g.fetch_timeline_tone() is None

    step = 0

    def fed_handler(request: httpx.Request) -> httpx.Response:
        nonlocal step
        step += 1
        if step == 1:
            return httpx.Response(
                200,
                text="<rss><channel><item><title>FOMC Statement</title></item></channel></rss>",
                headers={"ETag": '"v1"'},
            )
        assert request.headers.get("If-None-Match") == '"v1"'
        return httpx.Response(304)

    rss = FedPressRssClient(client=httpx.Client(transport=httpx.MockTransport(fed_handler)))
    res1 = rss.poll()
    res2 = rss.poll()
    assert not res1.not_modified and res1.titles == ["FOMC Statement"]
    assert res2.not_modified is True and res2.titles == []


def test_synthetic_dxy_and_news_guard_and_macro_bias():
    dxy = compute_synthetic_dxy(1.08, 150.0, 1.27, 1.36, 10.5, 0.88)
    assert 95.0 < dxy < 115.0

    z = compute_surprise_z(3.5, 3.0, [0.1, -0.1, 0.2, -0.2, 0.15, -0.15, 0.05, -0.05])
    assert z is not None and z > 1.5

    t_rel = int(datetime(2026, 7, 15, 12, 30, tzinfo=timezone.utc).timestamp())
    ev = EconomicEvent("e1", "financecalendar", "US CPI", "US", "USD", "HIGH", 1, t_rel, t_rel, surprise_z=z)

    # T - 3m -> blocked AND should_reduce_open_positions=True
    ng_pre = evaluate_news_guard("XAUUSD", t_rel - 180, [ev])
    assert ng_pre.entry_blocked and ng_pre.should_reduce_open_positions

    # T + 20m with high spread -> still blocked
    ng_wide = evaluate_news_guard("XAUUSD", t_rel + 1200, [ev], spread_ratio=2.5, first_m15_closed=True)
    assert ng_wide.entry_blocked

    # T + 20m with normal spread & M15 closed -> reopened, but post_news_shock blocks LONG (+1)
    ng_post = evaluate_news_guard("XAUUSD", t_rel + 1200, [ev], spread_ratio=1.2, first_m15_closed=True)
    assert not ng_post.entry_blocked and ng_post.post_news_shock and ng_post.shock_blocked_dir == 1

    # MacroBias speed-brake: strong bearish Gold macro (-80) + LONG signal (+1) -> 0.5x & OB floor 70
    mb_counter = compute_macro_bias(dfii10_chg_5d=0.30, dxy_intraday_pct=1.0, dgs2_chg_5d=0.25, signal_dir=1)
    assert mb_counter.score < -35.0 and mb_counter.risk_multiplier == 0.5 and mb_counter.min_ob_score_override == 70.0
    mb_aligned = compute_macro_bias(dfii10_chg_5d=0.30, dxy_intraday_pct=1.0, dgs2_chg_5d=0.25, signal_dir=-1)
    assert mb_aligned.risk_multiplier == 1.0 and mb_aligned.min_ob_score_override is None
