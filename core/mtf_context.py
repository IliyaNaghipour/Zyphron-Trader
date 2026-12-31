"""Pure-Python Multi-Timeframe (1H / 4H / D1) trend, causal fractal structure & ADR telemetry."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Optional

from core.indicators import tv_atr, tv_ema
from core.market_structure import MarketStructureEngine
from core.models import Bar

PERIOD_5M_MS = 300_000
PERIOD_15M_MS = 900_000
PERIOD_1H_MS = 3_600_000
PERIOD_4H_MS = 14_400_000
PERIOD_1D_MS = 86_400_000


@dataclass(slots=True)
class MtfSnapshot:
    h1_ema_trend: int = 0
    h4_ema_trend: int = 0
    d1_ema_trend: int = 0
    h1_fractal_state: int = 0
    h4_fractal_state: int = 0
    d1_fractal_state: int = 0
    adr14: float = 0.0
    today_range: float = 0.0
    adr_usage_up: float = 0.0
    adr_usage_dn: float = 0.0
    adr_range_pct: float = 0.0
    vote_score: int = 0
    bias_label: str = "MIXED"
    d1_warm: bool = False
    h4_warm: bool = False
    h1_warm: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def aggregate_htf_bars(base_bars: list[Bar], period_ms: int, label: str = "HTF") -> list[Bar]:
    """Aggregate lower-timeframe closed bars into chronological UTC buckets."""
    buckets: list[Bar] = []
    cur_k: Optional[int] = None
    for b in base_bars:
        k = (b.ts_ms // period_ms) * period_ms
        if cur_k is None or k > cur_k:
            buckets.append(Bar(k, b.open, b.high, b.low, b.close, b.volume, label))
            cur_k = k
        else:
            cur = buckets[-1]
            cur.high = max(cur.high, b.high)
            cur.low = min(cur.low, b.low)
            cur.close = b.close
            cur.volume += b.volume
    return buckets


def _ema_trend_states(buckets: list[Bar], fast: int = 20, slow: int = 50) -> list[int]:
    if not buckets:
        return []
    closes = [b.close for b in buckets]
    ef = tv_ema(closes, fast)
    es = tv_ema(closes, slow)
    out: list[int] = []
    for i in range(len(buckets)):
        f, s, c = ef[i], es[i], closes[i]
        if f is None or s is None:
            out.append(0)
        elif c > f and f > s:
            out.append(1)
        elif c < f and f < s:
            out.append(-1)
        else:
            out.append(0)
    return out


def _fractal_states(buckets: list[Bar], fractal_len: int = 2) -> list[int]:
    if not buckets:
        return []
    ms = MarketStructureEngine(fractal_len=fractal_len, unified_lifecycle=False)
    hs = [b.high for b in buckets]
    ls = [b.low for b in buckets]
    cs = [b.close for b in buckets]
    return [ms.update(i, hs, ls, cs).struct_state for i in range(len(buckets))]


def _align_closed_bucket_indices(base_bars: list[Bar], htf_bars: list[Bar], period_ms: int) -> list[int]:
    """Two-pointer O(N+M) strict zero-lookahead mapping: pick latest HTF bar fully closed <= base bar open."""
    m = len(htf_bars)
    if m == 0:
        return [-1] * len(base_bars)
    idx_out: list[int] = []
    j = -1
    for b in base_bars:
        cutoff = b.ts_ms
        while j + 1 < m and (htf_bars[j + 1].ts_ms + period_ms) <= cutoff:
            j += 1
        idx_out.append(j)
    return idx_out


def compute_sub_htf_arrays(
    base_bars: list[Bar],
    period_ms: int,
    label: str = "HTF",
    need_fractal: bool = False,
    fractal_len: int = 2,
) -> dict[str, list[Any]]:
    """Compute strictly closed-bar-only aligned HTF EMA trend (and optional fractal) arrays for 5m/15m bridges."""
    n = len(base_bars)
    if n == 0:
        return {"ema": [], "frac": [], "warm": []}
    buckets = aggregate_htf_bars(base_bars, period_ms, label)
    idxs = _align_closed_bucket_indices(base_bars, buckets, period_ms)
    emas = _ema_trend_states(buckets)
    fracs = _fractal_states(buckets, fractal_len=fractal_len) if need_fractal else [0] * len(buckets)
    return {
        "ema": [emas[k] if k >= 0 else 0 for k in idxs],
        "frac": [fracs[k] if k >= 0 else 0 for k in idxs],
        "warm": [k >= 50 for k in idxs],
    }


def compute_mtf_arrays(
    base_bars: list[Bar],
    h1_bars: list[Bar] | None = None,
    h4_bars: list[Bar] | None = None,
    d1_bars: list[Bar] | None = None,
    fractal_len: int = 2,
) -> dict[str, list[Any]]:
    """Compute aligned causal 1H/4H/D1 EMA trends, fractal states, warm flags, and ADR telemetry arrays."""
    n = len(base_bars)
    if n == 0:
        return {
            "h1_ema": [], "h4_ema": [], "d1_ema": [],
            "h1_frac": [], "h4_frac": [], "d1_frac": [],
            "h1_warm": [], "h4_warm": [], "d1_warm": [],
            "adr14": [], "adr_up": [], "adr_dn": [], "adr_rng": [],
        }

    b_h1 = h1_bars if h1_bars and len(h1_bars) >= 52 else aggregate_htf_bars(base_bars, PERIOD_1H_MS, "1H")
    b_h4 = h4_bars if h4_bars and len(h4_bars) >= 52 else aggregate_htf_bars(base_bars, PERIOD_4H_MS, "4H")
    b_d1 = d1_bars if d1_bars and len(d1_bars) >= 52 else aggregate_htf_bars(base_bars, PERIOD_1D_MS, "1D")

    # Align strictly to closed HTF buckets
    i_h1 = _align_closed_bucket_indices(base_bars, b_h1, PERIOD_1H_MS)
    i_h4 = _align_closed_bucket_indices(base_bars, b_h4, PERIOD_4H_MS)
    i_d1 = _align_closed_bucket_indices(base_bars, b_d1, PERIOD_1D_MS)

    e_h1 = _ema_trend_states(b_h1)
    e_h4 = _ema_trend_states(b_h4)
    e_d1 = _ema_trend_states(b_d1)

    f_h1 = _fractal_states(b_h1, fractal_len=fractal_len)
    f_h4 = _fractal_states(b_h4, fractal_len=fractal_len)
    f_d1 = _fractal_states(b_d1, fractal_len=fractal_len)

    # Daily ATR(14) strictly from prior closed daily bars (informational telemetry only)
    d_atr = tv_atr(
        [b.high for b in b_d1],
        [b.low for b in b_d1],
        [b.close for b in b_d1],
        14,
    ) if len(b_d1) >= 15 else [None] * len(b_d1)

    cur_day: Optional[int] = None
    day_hi = day_lo = 0.0
    adr14_arr: list[float] = []
    adr_up_arr: list[float] = []
    adr_dn_arr: list[float] = []
    adr_rng_arr: list[float] = []

    for i, b in enumerate(base_bars):
        dk = b.ts_ms // PERIOD_1D_MS
        if cur_day != dk:
            cur_day = dk
            day_hi, day_lo = b.high, b.low
        else:
            day_hi = max(day_hi, b.high)
            day_lo = min(day_lo, b.low)
        di = i_d1[i]
        raw_adr = d_atr[di] if (0 <= di < len(d_atr)) else None
        adr_val = float(raw_adr) if (raw_adr is not None and raw_adr > 0) else 0.0
        adr14_arr.append(round(adr_val, 4))
        if adr_val > 0:
            adr_up_arr.append(round(max(0.0, (b.close - day_lo) / adr_val), 3))
            adr_dn_arr.append(round(max(0.0, (day_hi - b.close) / adr_val), 3))
            adr_rng_arr.append(round(max(0.0, (day_hi - day_lo) / adr_val), 3))
        else:
            adr_up_arr.append(0.0)
            adr_dn_arr.append(0.0)
            adr_rng_arr.append(0.0)

    return {
        "h1_ema": [e_h1[k] if k >= 0 else 0 for k in i_h1],
        "h4_ema": [e_h4[k] if k >= 0 else 0 for k in i_h4],
        "d1_ema": [e_d1[k] if k >= 0 else 0 for k in i_d1],
        "h1_frac": [f_h1[k] if k >= 0 else 0 for k in i_h1],
        "h4_frac": [f_h4[k] if k >= 0 else 0 for k in i_h4],
        "d1_frac": [f_d1[k] if k >= 0 else 0 for k in i_d1],
        "h1_warm": [k >= 50 for k in i_h1],
        "h4_warm": [k >= 50 for k in i_h4],
        "d1_warm": [k >= 50 for k in i_d1],
        "adr14": adr14_arr,
        "adr_up": adr_up_arr,
        "adr_dn": adr_dn_arr,
        "adr_rng": adr_rng_arr,
    }


def compute_mtf_vote(d1_ema: int, h4_frac: int, h1_frac: int) -> int:
    """Directional agreement score in [-3, +3] combining D1 trend + 4H/1H fractal structure."""
    score = 0
    for v in (d1_ema, h4_frac, h1_frac):
        if v > 0:
            score += 1
        elif v < 0:
            score -= 1
    return score


def compute_mtf_snapshot(
    base_bars: list[Bar],
    h1_bars: list[Bar] | None = None,
    h4_bars: list[Bar] | None = None,
    d1_bars: list[Bar] | None = None,
) -> MtfSnapshot:
    """Build the latest causal MtfSnapshot for UI telemetry & API inspection."""
    if not base_bars:
        return MtfSnapshot()
    arrs = compute_mtf_arrays(base_bars[-250:], h1_bars=h1_bars, h4_bars=h4_bars, d1_bars=d1_bars)
    h1e = int(arrs["h1_ema"][-1])
    h4e = int(arrs["h4_ema"][-1])
    d1e = int(arrs["d1_ema"][-1])
    h1f = int(arrs["h1_frac"][-1])
    h4f = int(arrs["h4_frac"][-1])
    d1f = int(arrs["d1_frac"][-1])
    adr_v = float(arrs["adr14"][-1])
    rng_pct = float(arrs["adr_rng"][-1])
    vote = compute_mtf_vote(d1e, h4f, h1f)
    bias = "BULLISH" if (d1e == 1 and h4e == 1) else ("BEARISH" if (d1e == -1 and h4e == -1) else "MIXED")
    return MtfSnapshot(
        h1_ema_trend=h1e,
        h4_ema_trend=h4e,
        d1_ema_trend=d1e,
        h1_fractal_state=h1f,
        h4_fractal_state=h4f,
        d1_fractal_state=d1f,
        adr14=adr_v,
        today_range=round(adr_v * rng_pct, 2) if adr_v > 0 else 0.0,
        adr_usage_up=float(arrs["adr_up"][-1]),
        adr_usage_dn=float(arrs["adr_dn"][-1]),
        adr_range_pct=rng_pct,
        vote_score=vote,
        bias_label=bias,
        d1_warm=bool(arrs["d1_warm"][-1]),
        h4_warm=bool(arrs["h4_warm"][-1]),
        h1_warm=bool(arrs["h1_warm"][-1]),
    )
