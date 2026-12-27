"""Wave 2 tests: multi-window purged walk-forward, dynamic cost model, and Fed RSS fallback/backoff."""
from __future__ import annotations

import ast
import math
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from backtest.unified_calibrator import calibrate_unified_strategy, estimate_trade_cost_pts
from core.models import Bar
from fundamental.shock_feeds import FedPressRssClient


def _make_bars(count: int = 1500) -> list[Bar]:
    t0 = 1_640_995_200_000
    bars: list[Bar] = []
    for i in range(count):
        base = 2000.0 + 10.0 * math.sin(i / 15.0) + 0.05 * i
        c = base
        o = c - 0.8 * math.cos(i / 6.0)
        h = max(o, c) + 2.0
        l = min(o, c) - 2.0
        bars.append(Bar(t0 + i * 900_000, round(o, 2), round(h, 2), round(l, 2), round(c, 2), 100.0, "15m"))
    return bars


def test_wave2_fundamental_purity() -> None:
    forbidden = {"ctrader_open_api", "fastapi", "aiogram", "pandas", "talib"}
    tree = ast.parse(Path("fundamental/shock_feeds.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden


def test_dynamic_session_and_volatility_cost_model() -> None:
    c_ny = estimate_trade_cost_pts(0.36, session="NEWYORK", atr14=3.0)
    c_asia = estimate_trade_cost_pts(0.36, session="ASIA", atr14=3.0)
    c_off = estimate_trade_cost_pts(0.36, session="OFF", atr14=3.0)
    c_vol = estimate_trade_cost_pts(0.36, session="LONDON", atr14=10.0)
    assert c_ny == 0.36
    assert c_asia > c_ny
    assert c_off > c_asia
    assert c_vol > c_ny
    assert c_vol == pytest.approx(0.76, abs=1e-4)


def test_multi_window_purged_walk_forward_report() -> None:
    bars = _make_bars(1500)
    rep = calibrate_unified_strategy(bars, db=None, max_bars=2000)
    assert rep["status"] == "COMPLETED"
    assert rep["dynamic_cost_model"] is True
    assert rep["wf_window_count"] == 4
    assert isinstance(rep["wf_windows"], list) and len(rep["wf_windows"]) == 4
    assert 0 <= rep["positive_windows"] <= 4
    for w in rep["wf_windows"]:
        assert {"window", "is_trades", "oos_trades", "oos_pf", "oos_wr", "oos_net_r"} <= set(w.keys())


def test_fed_rss_fallback_urls_and_exponential_backoff() -> None:
    calls: list[str] = []

    class _MockClientFallback:
        def get(self, url: str, headers=None):
            calls.append(url)
            if url.endswith("press_all.xml"):
                req = httpx.Request("GET", url)
                return httpx.Response(404, request=req)
            xml = "<rss><channel><item><title>Fed holds policy rate steady</title></item></channel></rss>"
            return httpx.Response(200, text=xml, headers={"ETag": '"etag-2"'}, request=httpx.Request("GET", url))

    rss = FedPressRssClient(
        client=_MockClientFallback(),  # type: ignore[arg-type]
        urls=("https://example.test/press_all.xml", "https://example.test/press_monetary.xml"),
    )
    res = rss.poll()
    assert res.not_modified is False
    assert res.last_source_url == "https://example.test/press_monetary.xml"
    assert res.titles == ["Fed holds policy rate steady"]
    assert rss.consecutive_failures == 0
    assert len(calls) == 2

    # Failure triggers exponential backoff and avoids hammering on next poll
    fail_calls: list[str] = []

    class _MockClientFail:
        def get(self, url: str, headers=None):
            fail_calls.append(url)
            return httpx.Response(404, request=httpx.Request("GET", url))

    rss_fail = FedPressRssClient(
        client=_MockClientFail(),  # type: ignore[arg-type]
        urls=("https://example.test/a.xml",),
        base_backoff_sec=60.0,
    )
    with pytest.raises(httpx.HTTPStatusError):
        rss_fail.poll()
    assert rss_fail.consecutive_failures == 1
    assert rss_fail.backoff_seconds_remaining > 30.0
    assert len(fail_calls) == 1

    # Immediate subsequent poll returns in_backoff without making HTTP call
    res_bo = rss_fail.poll()
    assert res_bo.in_backoff is True
    assert res_bo.not_modified is True
    assert len(fail_calls) == 1
