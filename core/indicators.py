"""TradingView-exact indicators (pure python). Reference code from runbook 1.2 kept verbatim.

DO NOT replace with pandas.ewm / TA-Lib: they differ from Pine on bar 0 / seeding / pivot equality.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Optional

from core.models import Bar


# ───────────────────────── runbook 1.2 reference (verbatim) ─────────────────────────
def tv_tr(highs: list[float], lows: list[float], closes: list[float]) -> list[float]:
    if not closes:
        return []
    tr = [highs[0] - lows[0]]  # exactly ta.tr(true) on bar 0 in TradingView
    for i in range(1, len(closes)):
        tr.append(max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        ))
    return tr


def tv_rma(src: list[float], length: int) -> list[Optional[float]]:
    out: list[Optional[float]] = [None] * len(src)
    if len(src) < length or length <= 0:
        return out
    alpha = 1.0 / length
    out[length - 1] = sum(src[:length]) / length
    for i in range(length, len(src)):
        prev = out[i - 1]
        assert prev is not None
        out[i] = alpha * src[i] + (1.0 - alpha) * prev
    return out


def tv_ema(src: list[float], length: int) -> list[Optional[float]]:
    out: list[Optional[float]] = [None] * len(src)
    if len(src) < length or length <= 0:
        return out
    alpha = 2.0 / (length + 1.0)
    out[length - 1] = sum(src[:length]) / length
    for i in range(length, len(src)):
        prev = out[i - 1]
        assert prev is not None
        out[i] = alpha * src[i] + (1.0 - alpha) * prev
    return out


def tv_pivothigh(highs: list[float], left: int, right: int) -> list[Optional[float]]:
    out: list[Optional[float]] = [None] * len(highs)
    for i in range(left + right, len(highs)):
        c = i - right
        cand = highs[c]
        if all(cand >= highs[j] for j in range(c - left, c)) and all(
            cand > highs[j] for j in range(c + 1, i + 1)
        ):
            out[i] = cand
    return out


def tv_pivotlow(lows: list[float], left: int, right: int) -> list[Optional[float]]:
    out: list[Optional[float]] = [None] * len(lows)
    for i in range(left + right, len(lows)):
        c = i - right
        cand = lows[c]
        if all(cand <= lows[j] for j in range(c - left, c)) and all(
            cand < lows[j] for j in range(c + 1, i + 1)
        ):
            out[i] = cand
    return out


# ───────────────────────── extras ─────────────────────────
def tv_sma(src: list[float], length: int) -> list[Optional[float]]:
    out: list[Optional[float]] = [None] * len(src)
    if length <= 0:
        return out
    for i in range(length - 1, len(src)):
        out[i] = sum(src[i - length + 1:i + 1]) / length
    return out


def tv_atr(highs: list[float], lows: list[float], closes: list[float], length: int = 14) -> list[Optional[float]]:
    return tv_rma(tv_tr(highs, lows, closes), length)


def tv_adx(highs: list[float], lows: list[float], closes: list[float], length: int = 14) -> list[Optional[float]]:
    n = len(closes)
    out: list[Optional[float]] = [None] * n
    if n < 2 * length:
        return out
    tr = tv_tr(highs, lows, closes)
    plus_dm = [0.0] * n
    minus_dm = [0.0] * n
    for i in range(1, n):
        up = highs[i] - highs[i - 1]
        down = lows[i - 1] - lows[i]
        plus_dm[i] = up if (up > down and up > 0) else 0.0
        minus_dm[i] = down if (down > up and down > 0) else 0.0
    # Pine ta.dmi: rma over series that starts at bar 1; bar 0 contributes 0 here (na in Pine) -> keep simple & documented
    str_ = tv_rma(tr, length)
    p_rma = tv_rma(plus_dm, length)
    m_rma = tv_rma(minus_dm, length)
    dx: list[float] = []
    dx_idx: list[int] = []
    for i in range(n):
        if str_[i] is None or str_[i] == 0:
            continue
        pdi = 100.0 * p_rma[i] / str_[i]  # type: ignore[operator]
        mdi = 100.0 * m_rma[i] / str_[i]  # type: ignore[operator]
        s = pdi + mdi
        dx.append(0.0 if s == 0 else 100.0 * abs(pdi - mdi) / s)
        dx_idx.append(i)
    adx_vals = tv_rma(dx, length)
    for k, i in enumerate(dx_idx):
        out[i] = adx_vals[k]
    return out


def chop(highs: list[float], lows: list[float], closes: list[float], length: int = 14) -> list[Optional[float]]:
    n = len(closes)
    out: list[Optional[float]] = [None] * n
    tr = tv_tr(highs, lows, closes)
    for i in range(length - 1, n):
        rng = max(highs[i - length + 1:i + 1]) - min(lows[i - length + 1:i + 1])
        s = sum(tr[i - length + 1:i + 1])
        if rng <= 0 or s <= 0:
            out[i] = 100.0
        else:
            out[i] = 100.0 * math.log10(s / rng) / math.log10(length)
    return out


def ker(closes: list[float], length: int = 10) -> list[Optional[float]]:
    n = len(closes)
    out: list[Optional[float]] = [None] * n
    for i in range(length, n):
        denom = sum(abs(closes[j] - closes[j - 1]) for j in range(i - length + 1, i + 1))
        out[i] = 0.0 if denom == 0 else abs(closes[i] - closes[i - length]) / denom
    return out


def tv_stdev(src: list[float], length: int) -> list[Optional[float]]:
    out: list[Optional[float]] = [None] * len(src)
    if length <= 0 or len(src) < length:
        return out
    for i in range(length - 1, len(src)):
        w = src[i - length + 1 : i + 1]
        m = sum(w) / length
        var = sum((x - m) ** 2 for x in w) / length
        out[i] = math.sqrt(var)
    return out


def tv_rsi(closes: list[float], length: int = 14) -> list[Optional[float]]:
    n = len(closes)
    out: list[Optional[float]] = [None] * n
    if n <= length or length <= 0:
        return out
    gains = [0.0] * n
    losses = [0.0] * n
    for i in range(1, n):
        d = closes[i] - closes[i - 1]
        gains[i] = d if d > 0 else 0.0
        losses[i] = -d if d < 0 else 0.0
    avg_g = tv_rma(gains[1:], length)
    avg_l = tv_rma(losses[1:], length)
    for k in range(len(avg_g)):
        ag, al = avg_g[k], avg_l[k]
        if ag is None or al is None:
            continue
        if al <= 1e-12:
            out[k + 1] = 100.0
        else:
            rs = ag / al
            out[k + 1] = 100.0 - (100.0 / (1.0 + rs))
    return out


def tv_macd(
    closes: list[float], fast: int = 12, slow: int = 26, signal: int = 9
) -> tuple[list[Optional[float]], list[Optional[float]], list[Optional[float]]]:
    n = len(closes)
    ef = tv_ema(closes, fast)
    es = tv_ema(closes, slow)
    macd_line: list[Optional[float]] = [None] * n
    valid_vals: list[float] = []
    valid_idx: list[int] = []
    for i in range(n):
        if ef[i] is not None and es[i] is not None:
            v = ef[i] - es[i]  # type: ignore[operator]
            macd_line[i] = v
            valid_vals.append(v)
            valid_idx.append(i)
    sig_vals = tv_ema(valid_vals, signal)
    sig_line: list[Optional[float]] = [None] * n
    hist_line: list[Optional[float]] = [None] * n
    for k, i in enumerate(valid_idx):
        sv = sig_vals[k]
        if sv is not None and macd_line[i] is not None:
            sig_line[i] = sv
            hist_line[i] = macd_line[i] - sv  # type: ignore[operator]
    return macd_line, sig_line, hist_line


def tv_bollinger(
    closes: list[float], length: int = 20, mult: float = 2.0
) -> tuple[list[Optional[float]], list[Optional[float]], list[Optional[float]]]:
    mid = tv_sma(closes, length)
    sd = tv_stdev(closes, length)
    n = len(closes)
    up: list[Optional[float]] = [None] * n
    lo: list[Optional[float]] = [None] * n
    for i in range(n):
        if mid[i] is not None and sd[i] is not None:
            up[i] = mid[i] + mult * sd[i]  # type: ignore[operator]
            lo[i] = mid[i] - mult * sd[i]  # type: ignore[operator]
    return up, mid, lo


def tv_keltner(
    highs: list[float], lows: list[float], closes: list[float], length: int = 20, mult: float = 1.5
) -> tuple[list[Optional[float]], list[Optional[float]]]:
    mid = tv_ema(closes, length)
    atr = tv_atr(highs, lows, closes, length)
    n = len(closes)
    up: list[Optional[float]] = [None] * n
    lo: list[Optional[float]] = [None] * n
    for i in range(n):
        if mid[i] is not None and atr[i] is not None:
            up[i] = mid[i] + mult * atr[i]  # type: ignore[operator]
            lo[i] = mid[i] - mult * atr[i]  # type: ignore[operator]
    return up, lo


def tv_supertrend(
    highs: list[float], lows: list[float], closes: list[float], length: int = 10, mult: float = 3.0
) -> tuple[list[Optional[float]], list[int]]:
    n = len(closes)
    atr = tv_atr(highs, lows, closes, length)
    st_val: list[Optional[float]] = [None] * n
    st_dir: list[int] = [0] * n
    upper_band = 0.0
    lower_band = 0.0
    prev_dir = 1
    for i in range(n):
        a = atr[i]
        if a is None:
            continue
        hl2 = (highs[i] + lows[i]) / 2.0
        basic_up = hl2 + mult * a
        basic_lo = hl2 - mult * a
        if i == 0 or st_val[i - 1] is None:
            upper_band = basic_up
            lower_band = basic_lo
            prev_dir = 1 if closes[i] >= hl2 else -1
        else:
            upper_band = basic_up if (basic_up < upper_band or closes[i - 1] > upper_band) else upper_band
            lower_band = basic_lo if (basic_lo > lower_band or closes[i - 1] < lower_band) else lower_band
            if prev_dir == 1 and closes[i] < lower_band:
                prev_dir = -1
            elif prev_dir == -1 and closes[i] > upper_band:
                prev_dir = 1
        st_dir[i] = prev_dir
        st_val[i] = lower_band if prev_dir == 1 else upper_band
    return st_val, st_dir


def tv_donchian(
    highs: list[float], lows: list[float], length: int = 20
) -> tuple[list[Optional[float]], list[Optional[float]]]:
    n = len(highs)
    hi: list[Optional[float]] = [None] * n
    lo: list[Optional[float]] = [None] * n
    for i in range(length - 1, n):
        hi[i] = max(highs[i - length + 1 : i + 1])
        lo[i] = min(lows[i - length + 1 : i + 1])
    return hi, lo


# ───────────────────────── Resampler (7 timeframes, closed-bar-only) ─────────────────────────
_MIN = 60_000
TF_MS = {"5m": 5 * _MIN, "15m": 15 * _MIN, "1H": 60 * _MIN, "4H": 240 * _MIN, "1D": 1440 * _MIN}
TIMEFRAMES = ("1m", "5m", "15m", "1H", "4H", "1D", "1M")


def _month_start_ms(ts_ms: int) -> int:
    d = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
    return int(datetime(d.year, d.month, 1, tzinfo=timezone.utc).timestamp() * 1000)


def _next_month_start_ms(ts_ms: int) -> int:
    d = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc)
    y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
    return int(datetime(y, m, 1, tzinfo=timezone.utc).timestamp() * 1000)


class Resampler:
    """Builds 5m,15m,1H,4H,1D,1M bars from a 1m stream. A bar is emitted only when its period is complete.

    daily_anchor_hour_utc: 1D buckets start at this UTC hour (default 0). The broker's daily close may differ
    (e.g. 21:00/22:00 UTC) -> parity risk to resolve when comparing with TradingView/cTrader.
    """

    def __init__(self, daily_anchor_hour_utc: int = 0) -> None:
        self.anchor_ms = daily_anchor_hour_utc * 3_600_000
        self._cur: dict[str, Bar] = {}

    def _bucket(self, tf: str, ts_ms: int) -> tuple[int, int]:
        if tf == "1M":
            return _month_start_ms(ts_ms), _next_month_start_ms(ts_ms)
        period = TF_MS[tf]
        start = ((ts_ms - self.anchor_ms) // period) * period + self.anchor_ms if tf == "1D" else (ts_ms // period) * period
        return start, start + period

    def push(self, bar: Bar) -> list[Bar]:
        """Feed one closed 1m bar (ts_ms = open time). Returns the higher-TF bars that closed with it."""
        emitted: list[Bar] = []
        for tf in TIMEFRAMES[1:]:
            start, end = self._bucket(tf, bar.ts_ms)
            cur = self._cur.get(tf)
            if cur is not None and cur.ts_ms != start:  # gap: previous bucket never completed -> flush it
                emitted.append(cur)
                cur = None
            if cur is None:
                cur = Bar(start, bar.open, bar.high, bar.low, bar.close, bar.volume, tf)
            else:
                cur.high = max(cur.high, bar.high)
                cur.low = min(cur.low, bar.low)
                cur.close = bar.close
                cur.volume += bar.volume
            self._cur[tf] = cur
            if bar.ts_ms + _MIN >= end:
                emitted.append(cur)
                del self._cur[tf]
        return emitted
