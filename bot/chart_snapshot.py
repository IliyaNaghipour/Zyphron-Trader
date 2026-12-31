"""Headless mplfinance (Agg) chart snapshot renderer with strict memory cleanup."""
from __future__ import annotations

from datetime import datetime, timezone
import gc
from io import BytesIO
from typing import Optional

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import mplfinance as mpf
import pandas as pd

from core.models import Bar


def render_chart_snapshot_png(
    bars: list[Bar],
    title: str = "XAUUSD 15m",
    zones: Optional[list[tuple[float, float, str]]] = None,
    trendlines: Optional[list[dict]] = None,
) -> bytes:
    """Render OHLCV bars to PNG bytes in memory and close all matplotlib figures in finally."""
    if not bars:
        raise ValueError("Cannot render empty bars")

    idx = pd.DatetimeIndex([datetime.fromtimestamp(b.ts_ms / 1000.0, tz=timezone.utc) for b in bars])
    df = pd.DataFrame(
        {
            "Open": [b.open for b in bars],
            "High": [b.high for b in bars],
            "Low": [b.low for b in bars],
            "Close": [b.close for b in bars],
            "Volume": [b.volume for b in bars],
        },
        index=idx,
    )

    hlines_vals: list[float] = []
    hlines_colors: list[str] = []
    if zones:
        for top, bot, ztype in zones[:4]:
            col = "#22c55e" if ztype.endswith("+") else "#ef4444"
            hlines_vals.extend([top, bot])
            hlines_colors.extend([col, col])

    alines_seqs: list[list[tuple[datetime, float]]] = []
    alines_colors: list[str] = []
    if trendlines:
        for tl in trendlines[:3]:
            t1 = tl.get("t1")
            t_end = tl.get("t_now") or tl.get("t2")
            p1 = tl.get("p1")
            p_end = tl.get("p_now") or tl.get("p2")
            if t1 and t_end and p1 is not None and p_end is not None:
                dt1 = datetime.fromtimestamp(float(t1), tz=timezone.utc)
                dt2 = datetime.fromtimestamp(float(t_end), tz=timezone.utc)
                alines_seqs.append([(dt1, float(p1)), (dt2, float(p_end))])
                alines_colors.append("#f43f5e" if str(tl.get("kind", "")).startswith("DOWN") else "#10b981")

    buf = BytesIO()
    try:
        kwargs: dict = {
            "type": "candle",
            "style": "nightclouds",
            "title": title,
            "volume": False,
            "figsize": (10, 5.5),
            "savefig": {"fname": buf, "format": "png", "dpi": 110, "bbox_inches": "tight"},
        }
        if hlines_vals:
            kwargs["hlines"] = {"hlines": hlines_vals, "colors": hlines_colors, "linestyle": "--", "linewidths": 0.8}
        if alines_seqs:
            kwargs["alines"] = {"alines": alines_seqs, "colors": alines_colors, "linewidths": 1.3}
        mpf.plot(df, **kwargs)
        buf.seek(0)
        return buf.getvalue()
    finally:
        plt.close("all")
        buf.close()
        gc.collect()
