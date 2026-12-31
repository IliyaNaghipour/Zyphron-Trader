"""PIP Core 5.3 V5 Causal Structural Trend & Dual-Path Entry Engine.

Pure Python, zero external dependencies (zero broker/API/pandas/sklearn/pickle/TA-Lib deps).
Strictly causal (zero lookahead / zero repaint):
- Confirmed pivots require R=2 closed right bars: confirmed_at_idx = pivot_idx + 2.
- Trendlines, CHoCH/BOS events, and KeyZoneMap are derived solely from confirmed pivots.
- DualPathEntryEngine implements:
  * Immediate S/R Clearance Guard (arms ArmedSetup instead of chasing into a wall)
  * ENTRY_1_PULLBACK (MARKET confirmation on retest zone)
  * ENTRY_2_BREAKOUT (MARKET confirmation on strong breakout close)
  * ENTRY_3_REJECTION (locked off by default; opt-in A/B only)
  * Idempotent setup consumption shared safely between Fast 5m trigger & 15m/30m bars
  * Structural TP snapping with strict R:R >= min_rr protection
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any, Sequence


@dataclass(frozen=True, slots=True)
class V5TimeframeProfile:
    timeframe: str
    pivot_left: int
    pivot_right: int
    min_zone_touches: int
    clearance_atr_mult: float
    mode: str  # "ADDITIVE" | "GUARDED"
    min_breakout_adx: float
    max_breakout_body_atr: float
    use_htf_sr_wall: bool
    htf_sources: tuple[str, ...] = ()


V5_TF_PROFILES: dict[str, V5TimeframeProfile] = {
    "1m": V5TimeframeProfile("1m", 5, 3, 2, 0.40, "ADDITIVE", 22.0, 0.90, True, ("1H", "4H")),
    "5m": V5TimeframeProfile("5m", 5, 3, 2, 0.40, "ADDITIVE", 20.0, 1.00, True, ("1H", "4H")),
    "15m": V5TimeframeProfile("15m", 5, 3, 2, 0.40, "ADDITIVE", 18.0, 1.15, True, ("1H", "4H")),
    "30m": V5TimeframeProfile("30m", 4, 2, 1, 0.50, "ADDITIVE", 16.0, 1.25, True, ("4H",)),
    "1H": V5TimeframeProfile("1H", 4, 2, 2, 0.45, "ADDITIVE", 16.0, 1.25, True, ("4H", "1D")),
    "4H": V5TimeframeProfile("4H", 3, 2, 1, 0.60, "GUARDED", 0.0, 1.35, False, ()),
}


def get_v5_profile(timeframe: str) -> V5TimeframeProfile:
    """Resolve V5.1 profile by timeframe (4H profile locked to V5 winning baseline)."""
    tf_raw = (timeframe or "15m").strip()
    if tf_raw == "1M":
        return V5_TF_PROFILES["4H"]
    low = tf_raw.lower()
    norm_map = {
        "1m": "1m",
        "5m": "5m",
        "15m": "15m",
        "30m": "30m",
        "1h": "1H",
        "4h": "4H",
    }
    key = norm_map.get(low, "4H")
    return V5_TF_PROFILES[key]


@dataclass(slots=True)
class ConfirmedZone:
    level: float
    touches: int
    last_idx: int
    is_htf: bool = False


@dataclass(slots=True)
class SwingPoint:
    idx: int
    ts_ms: int
    price: float
    is_high: bool
    confirmed_at_idx: int


@dataclass(slots=True)
class TrendlineSegment:
    kind: str  # "DOWN_RES" | "UP_SUP"
    p1_idx: int
    p1_ts_ms: int
    p1_price: float
    p2_idx: int
    p2_ts_ms: int
    p2_price: float
    slope: float
    cur_price: float
    broken: bool = False
    break_idx: int | None = None
    break_ts_ms: int | None = None
    touches: int = 2

    def to_dict(self, *, cur_ts_ms: int, digits: int = 2) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "t1": int(self.p1_ts_ms // 1000),
            "p1": round(self.p1_price, digits),
            "t2": int(self.p2_ts_ms // 1000),
            "p2": round(self.p2_price, digits),
            "t_now": int(cur_ts_ms // 1000),
            "p_now": round(self.cur_price, digits),
            "slope": round(self.slope, 6),
            "broken": bool(self.broken),
            "break_time": int(self.break_ts_ms // 1000) if self.break_ts_ms is not None else None,
            "break_price": round(self.cur_price, digits) if self.broken else None,
            "touches": int(self.touches),
        }


@dataclass(slots=True)
class StructureBreakEvent:
    idx: int
    ts_ms: int
    from_ts_ms: int
    price: float
    kind: str  # "BULL_CHOCH" | "BEAR_CHOCH" | "BULL_BOS" | "BEAR_BOS"

    def to_dict(self, digits: int = 2) -> dict[str, Any]:
        return {
            "t_start": int(self.from_ts_ms // 1000),
            "t_end": int(self.ts_ms // 1000),
            "price": round(self.price, digits),
            "kind": self.kind,
        }


@dataclass(slots=True)
class KeyZoneMap:
    immediate_resistance: float = 0.0
    immediate_support: float = 0.0
    retest_zone_buy: float = 0.0
    retest_zone_sell: float = 0.0
    next_supply_tp1: float = 0.0
    major_resistance_tp2: float = 0.0
    next_demand_tp1: float = 0.0
    major_support_tp2: float = 0.0
    major_immediate_res: float = 0.0
    major_res_touches: int = 0
    major_res_is_htf: bool = False
    major_immediate_sup: float = 0.0
    major_sup_touches: int = 0
    major_sup_is_htf: bool = False


@dataclass(slots=True)
class StructureBarSnapshot:
    structure_state: str = "RANGING"  # BULLISH | BEARISH | BULLISH_CHOCH | BEARISH_CHOCH | RANGING
    trendline_break_dir: int = 0
    broken_tl_level: float = 0.0
    choch_dir: int = 0
    zones: KeyZoneMap = field(default_factory=KeyZoneMap)
    active_trendlines: list[TrendlineSegment] = field(default_factory=list)
    recent_breaks: list[StructureBreakEvent] = field(default_factory=list)


@dataclass(slots=True)
class ArmedSetup:
    setup_id: str
    symbol: str
    timeframe: str
    direction: int  # +1 Long | -1 Short
    created_bar_idx: int
    created_ts_ms: int
    expires_bar_idx: int
    retest_zone: float
    breakout_level: float
    invalidation_price: float
    tp1_structural: float
    tp2_structural: float
    confluence_score: float
    status: str = "ARMED"  # ARMED | CONSUMED | EXPIRED | INVALIDATED
    is_blocking_wall: bool = True

    def to_dict(self, *, cur_bar_idx: int | None = None, digits: int = 2) -> dict[str, Any]:
        ttl_rem = (
            max(0, self.expires_bar_idx - cur_bar_idx)
            if cur_bar_idx is not None
            else max(0, self.expires_bar_idx - self.created_bar_idx)
        )
        return {
            "setup_id": self.setup_id,
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "direction": int(self.direction),
            "created_time": int(self.created_ts_ms // 1000),
            "ttl_bars": int(ttl_rem),
            "retest_zone": round(self.retest_zone, digits),
            "breakout_level": round(self.breakout_level, digits),
            "invalidation_price": round(self.invalidation_price, digits),
            "tp1_structural": round(self.tp1_structural, digits),
            "tp2_structural": round(self.tp2_structural, digits),
            "confluence_score": round(self.confluence_score, 1),
            "status": self.status,
        }


@dataclass(slots=True)
class DualPathDecision:
    action: str  # "NONE" | "ARMED" | "TRIGGER"
    entry_path: str  # "NONE" | "V4_DIRECT" | "ENTRY_1_PULLBACK" | "ENTRY_2_BREAKOUT" | "ENTRY_3_REJECTION"
    direction: int = 0
    entry_price: float = 0.0
    sl_price: float = 0.0
    tp1_price: float = 0.0
    tp2_price: float = 0.0
    tp3_price: float = 0.0
    setup_id: str = ""
    armed_setup: ArmedSetup | None = None
    reason: str = ""


def _count_tl_touches(
    p1_idx: int,
    p1_price: float,
    slope: float,
    end_idx: int,
    highs: Sequence[float],
    lows: Sequence[float],
    is_high: bool,
    atr_safe: float,
) -> int:
    tol = max(1e-6, 0.25 * atr_safe)
    touches = 2
    stop = min(len(highs), end_idx + 1)
    arr = highs if is_high else lows
    for k in range(p1_idx + 1, stop):
        if k == p1_idx:
            continue
        tl_k = p1_price + slope * (k - p1_idx)
        if abs(float(arr[k]) - tl_k) <= tol:
            touches += 1
    return touches


def compute_dynamic_trendline_break(
    cur_idx: int,
    prev_close: float,
    cur_open: float,
    cur_close: float,
    atr14: float,
    swing_highs: Sequence[SwingPoint],
    swing_lows: Sequence[SwingPoint],
    *,
    min_gap: int = 6,
    max_gap: int = 80,
    highs: Sequence[float] | None = None,
    lows: Sequence[float] | None = None,
    ts_list: Sequence[int] | None = None,
    compute_touches: bool = False,
) -> tuple[int, float, list[TrendlineSegment]]:
    """Compute causal dynamic trendline break from confirmed swings only.

    Returns (trendline_break_dir, broken_tl_level, trendline_segments).
    """
    atr_safe = max(1e-6, float(atr14)) if atr14 and atr14 > 0 else 1.0
    segments: list[TrendlineSegment] = []
    break_dir = 0
    broken_level = 0.0
    cur_ts = int(ts_list[cur_idx]) if (ts_list is not None and 0 <= cur_idx < len(ts_list)) else 0

    # 1. Downtrend resistance line from confirmed SwingHighs (H2 < H1, 6 <= gap <= 80)
    down_pair: tuple[SwingPoint, SwingPoint] | None = None
    if len(swing_highs) >= 2:
        # Search most recent valid descending pair within max_gap
        h_n = len(swing_highs)
        for j in range(h_n - 1, 0, -1):
            h2 = swing_highs[j]
            if (cur_idx - h2.idx) > max_gap * 2:
                break
            for i in range(j - 1, -1, -1):
                h1 = swing_highs[i]
                gap = h2.idx - h1.idx
                if gap < min_gap:
                    continue
                if gap > max_gap:
                    break
                if h2.price < h1.price:
                    down_pair = (h1, h2)
                    break
            if down_pair is not None:
                break

    if down_pair is not None:
        h1, h2 = down_pair
        span = max(1, h2.idx - h1.idx)
        slope = (h2.price - h1.price) / span
        tl_now = h2.price + slope * (cur_idx - h2.idx)
        tl_prev = h2.price + slope * ((cur_idx - 1) - h2.idx)
        is_break_up = (
            prev_close <= tl_prev
            and cur_close > tl_now + 0.10 * atr_safe
            and cur_close > cur_open
        )
        touches = 2
        if compute_touches and highs is not None and lows is not None:
            touches = _count_tl_touches(h1.idx, h1.price, slope, cur_idx, highs, lows, True, atr_safe)
        seg = TrendlineSegment(
            kind="DOWN_RES",
            p1_idx=h1.idx,
            p1_ts_ms=h1.ts_ms,
            p1_price=h1.price,
            p2_idx=h2.idx,
            p2_ts_ms=h2.ts_ms,
            p2_price=h2.price,
            slope=slope,
            cur_price=tl_now,
            broken=is_break_up,
            break_idx=cur_idx if is_break_up else None,
            break_ts_ms=cur_ts if is_break_up else None,
            touches=touches,
        )
        segments.append(seg)
        if is_break_up:
            break_dir = 1
            broken_level = tl_now

    # 2. Uptrend support line from confirmed SwingLows (L2 > L1, 6 <= gap <= 80)
    up_pair: tuple[SwingPoint, SwingPoint] | None = None
    if len(swing_lows) >= 2:
        l_n = len(swing_lows)
        for j in range(l_n - 1, 0, -1):
            l2 = swing_lows[j]
            if (cur_idx - l2.idx) > max_gap * 2:
                break
            for i in range(j - 1, -1, -1):
                l1 = swing_lows[i]
                gap = l2.idx - l1.idx
                if gap < min_gap:
                    continue
                if gap > max_gap:
                    break
                if l2.price > l1.price:
                    up_pair = (l1, l2)
                    break
            if up_pair is not None:
                break

    if up_pair is not None:
        l1, l2 = up_pair
        span = max(1, l2.idx - l1.idx)
        slope = (l2.price - l1.price) / span
        tl_now = l2.price + slope * (cur_idx - l2.idx)
        tl_prev = l2.price + slope * ((cur_idx - 1) - l2.idx)
        is_break_dn = (
            prev_close >= tl_prev
            and cur_close < tl_now - 0.10 * atr_safe
            and cur_close < cur_open
        )
        touches = 2
        if compute_touches and highs is not None and lows is not None:
            touches = _count_tl_touches(l1.idx, l1.price, slope, cur_idx, highs, lows, False, atr_safe)
        seg = TrendlineSegment(
            kind="UP_SUP",
            p1_idx=l1.idx,
            p1_ts_ms=l1.ts_ms,
            p1_price=l1.price,
            p2_idx=l2.idx,
            p2_ts_ms=l2.ts_ms,
            p2_price=l2.price,
            slope=slope,
            cur_price=tl_now,
            broken=is_break_dn,
            break_idx=cur_idx if is_break_dn else None,
            break_ts_ms=cur_ts if is_break_dn else None,
            touches=touches,
        )
        segments.append(seg)
        if is_break_dn and break_dir == 0:
            break_dir = -1
            broken_level = tl_now

    return break_dir, broken_level, segments


class CausalStructureTracker:
    """Tracks confirmed causal pivots, market structure state, trendlines & clustered KeyZoneMap."""

    def __init__(
        self,
        lookback: int = 120,
        left: int = 3,
        right: int = 2,
        *,
        profile: V5TimeframeProfile | None = None,
        record_history: bool = False,
        compute_touches: bool = False,
    ) -> None:
        self.profile = profile
        if profile is not None:
            eff_left = profile.pivot_left
            eff_right = profile.pivot_right
            eff_lookback = 120 if profile.timeframe == "4H" else max(160, int(lookback))
        else:
            eff_left = int(left)
            eff_right = int(right)
            eff_lookback = int(lookback)
        self.lookback = max(20, eff_lookback)
        self.left = max(1, eff_left)
        self.right = max(1, eff_right)
        self.record_history = bool(record_history)
        self.compute_touches = bool(compute_touches)

        self.swing_highs: list[SwingPoint] = []
        self.swing_lows: list[SwingPoint] = []
        self._last_trend_dir: int = 0  # +1 bullish, -1 bearish, 0 ranging
        self._last_broken_tl_dir: int = 0
        self._last_broken_tl_level: float = 0.0
        self._last_broken_tl_idx: int = -999
        self._last_broken_tl_seg: TrendlineSegment | None = None
        self.break_events: deque[StructureBreakEvent] = deque(maxlen=12)
        self._seen_break_keys: set[tuple[str, int]] = set()

    def _cluster_swings(
        self,
        swings: Sequence[SwingPoint],
        atr_safe: float,
        htf_levels: Sequence[float] | None,
        bar_idx: int,
    ) -> list[ConfirmedZone]:
        tol = max(1e-6, 0.25 * atr_safe)
        zones: list[ConfirmedZone] = []
        for s in swings:
            matched: ConfirmedZone | None = None
            for z in zones:
                if abs(s.price - z.level) <= tol:
                    matched = z
                    break
            if matched is not None:
                n_t = matched.touches + 1
                matched.level = (matched.level * matched.touches + s.price) / n_t
                matched.touches = n_t
                if s.idx > matched.last_idx:
                    matched.last_idx = s.idx
            else:
                zones.append(ConfirmedZone(level=s.price, touches=1, last_idx=s.idx, is_htf=False))

        if htf_levels and (self.profile is None or self.profile.use_htf_sr_wall):
            for lvl in htf_levels:
                if lvl <= 0.0:
                    continue
                matched = None
                for z in zones:
                    if abs(lvl - z.level) <= tol:
                        matched = z
                        break
                if matched is not None:
                    matched.is_htf = True
                    matched.touches = max(matched.touches, 2)
                else:
                    zones.append(ConfirmedZone(level=float(lvl), touches=2, last_idx=bar_idx, is_htf=True))
        return zones

    def _prune(self, bar_idx: int) -> None:
        cutoff = bar_idx - self.lookback
        if self.swing_highs and self.swing_highs[0].idx < cutoff:
            self.swing_highs = [s for s in self.swing_highs if s.idx >= cutoff]
        if self.swing_lows and self.swing_lows[0].idx < cutoff:
            self.swing_lows = [s for s in self.swing_lows if s.idx >= cutoff]

    def _record_break(self, evt: StructureBreakEvent, key_idx: int) -> None:
        key = (evt.kind, key_idx)
        if key in self._seen_break_keys:
            return
        self._seen_break_keys.add(key)
        self.break_events.append(evt)
        if len(self._seen_break_keys) > 256:
            self._seen_break_keys = {(e.kind, e.idx) for e in self.break_events}

    def update(
        self,
        bar_idx: int,
        opens: Sequence[float],
        highs: Sequence[float],
        lows: Sequence[float],
        closes: Sequence[float],
        ts_list: Sequence[int],
        atr14: float,
        ema20: float = 0.0,
        htf_levels: Sequence[float] | None = None,
    ) -> StructureBarSnapshot:
        """Process bar_idx strictly causally using only bars[0..bar_idx]."""
        atr_safe = max(1e-6, float(atr14)) if atr14 and atr14 > 0 else max(1e-6, float(highs[bar_idx]) - float(lows[bar_idx]))
        op = float(opens[bar_idx])
        cl = float(closes[bar_idx])
        prev_cl = float(closes[bar_idx - 1]) if bar_idx > 0 else op
        cur_ts = int(ts_list[bar_idx])

        # 1. Confirm new pivot strictly at p = bar_idx - right (right=2)
        p = bar_idx - self.right
        if p >= self.left:
            hp = float(highs[p])
            is_sh = True
            for j in range(p - self.left, p):
                if hp < float(highs[j]):
                    is_sh = False
                    break
            if is_sh:
                for j in range(p + 1, bar_idx + 1):
                    if hp <= float(highs[j]):
                        is_sh = False
                        break
            if is_sh:
                self.swing_highs.append(SwingPoint(p, int(ts_list[p]), hp, True, bar_idx))

            lp = float(lows[p])
            is_sl = True
            for j in range(p - self.left, p):
                if lp > float(lows[j]):
                    is_sl = False
                    break
            if is_sl:
                for j in range(p + 1, bar_idx + 1):
                    if lp >= float(lows[j]):
                        is_sl = False
                        break
            if is_sl:
                self.swing_lows.append(SwingPoint(p, int(ts_list[p]), lp, False, bar_idx))

        self._prune(bar_idx)

        # 2. Dynamic causal trendline break
        tl_break_dir, broken_tl_lvl, active_tls = compute_dynamic_trendline_break(
            bar_idx,
            prev_cl,
            op,
            cl,
            atr_safe,
            self.swing_highs,
            self.swing_lows,
            highs=highs if self.compute_touches else None,
            lows=lows if self.compute_touches else None,
            ts_list=ts_list,
            compute_touches=self.compute_touches,
        )
        if tl_break_dir != 0:
            self._last_broken_tl_dir = tl_break_dir
            self._last_broken_tl_level = broken_tl_lvl
            self._last_broken_tl_idx = bar_idx
            for s in active_tls:
                if s.broken:
                    self._last_broken_tl_seg = s
                    break

        # 3. Classify market structure state from last 2 highs (H1, H2) and last 2 lows (L1, L2)
        state = "RANGING"
        choch_dir = 0
        if len(self.swing_highs) >= 2 and len(self.swing_lows) >= 2:
            h1, h2 = self.swing_highs[-2], self.swing_highs[-1]
            l1, l2 = self.swing_lows[-2], self.swing_lows[-1]
            if self._last_trend_dir == -1 and l2.price >= (l1.price - 0.15 * atr_safe) and (cl > h2.price or tl_break_dir == 1):
                state = "BULLISH_CHOCH"
                choch_dir = 1
                if self.record_history:
                    self._record_break(
                        StructureBreakEvent(bar_idx, cur_ts, h2.ts_ms, h2.price, "BULL_CHOCH"),
                        h2.idx,
                    )
                self._last_trend_dir = 1
            elif self._last_trend_dir == 1 and h2.price <= (h1.price + 0.15 * atr_safe) and (cl < l2.price or tl_break_dir == -1):
                state = "BEARISH_CHOCH"
                choch_dir = -1
                if self.record_history:
                    self._record_break(
                        StructureBreakEvent(bar_idx, cur_ts, l2.ts_ms, l2.price, "BEAR_CHOCH"),
                        l2.idx,
                    )
                self._last_trend_dir = -1
            elif h2.price > h1.price and l2.price > l1.price:
                state = "BULLISH"
                self._last_trend_dir = 1
                if self.record_history and prev_cl <= h2.price and cl > h2.price:
                    self._record_break(
                        StructureBreakEvent(bar_idx, cur_ts, h2.ts_ms, h2.price, "BULL_BOS"),
                        h2.idx,
                    )
            elif h2.price < h1.price and l2.price < l1.price:
                state = "BEARISH"
                self._last_trend_dir = -1
                if self.record_history and prev_cl >= l2.price and cl < l2.price:
                    self._record_break(
                        StructureBreakEvent(bar_idx, cur_ts, l2.ts_ms, l2.price, "BEAR_BOS"),
                        l2.idx,
                    )
            else:
                state = "RANGING"

        # 4. Extract KeyZoneMap strictly from confirmed swings (no hardcoded levels)
        above_highs = sorted({s.price for s in self.swing_highs if s.price > cl})
        below_lows = sorted({s.price for s in self.swing_lows if s.price < cl}, reverse=True)

        imm_res = above_highs[0] if above_highs else 0.0
        next_sup_tp1 = above_highs[1] if len(above_highs) >= 2 else 0.0
        maj_res_tp2 = above_highs[2] if len(above_highs) >= 3 else (next_sup_tp1 if next_sup_tp1 > 0 else 0.0)

        imm_sup = below_lows[0] if below_lows else 0.0
        next_dem_tp1 = below_lows[1] if len(below_lows) >= 2 else 0.0
        maj_sup_tp2 = below_lows[2] if len(below_lows) >= 3 else (next_dem_tp1 if next_dem_tp1 > 0 else 0.0)

        # V5.1 ConfirmedZone clustering for blocking-wall detection
        min_touches = self.profile.min_zone_touches if self.profile is not None else 1
        use_htf = self.profile.use_htf_sr_wall if self.profile is not None else False
        eff_htf = htf_levels if use_htf else None
        res_zones = self._cluster_swings(self.swing_highs, atr_safe, eff_htf, bar_idx)
        sup_zones = self._cluster_swings(self.swing_lows, atr_safe, eff_htf, bar_idx)

        blocking_res = [z for z in res_zones if z.level > cl and (z.touches >= min_touches or z.is_htf)]
        blocking_res.sort(key=lambda z: z.level)
        if blocking_res:
            maj_imm_res = blocking_res[0].level
            maj_res_t = blocking_res[0].touches
            maj_res_htf = blocking_res[0].is_htf
        else:
            maj_imm_res = 0.0
            maj_res_t = 0
            maj_res_htf = False

        blocking_sup = [z for z in sup_zones if z.level < cl and (z.touches >= min_touches or z.is_htf)]
        blocking_sup.sort(key=lambda z: z.level, reverse=True)
        if blocking_sup:
            maj_imm_sup = blocking_sup[0].level
            maj_sup_t = blocking_sup[0].touches
            maj_sup_htf = blocking_sup[0].is_htf
        else:
            maj_imm_sup = 0.0
            maj_sup_t = 0
            maj_sup_htf = False

        # Retest zones: broken trendline level -> flipped prior swing -> EMA20
        tl_recent = (bar_idx - self._last_broken_tl_idx) <= 16
        if tl_recent and self._last_broken_tl_dir == 1 and self._last_broken_tl_level > 0:
            retest_buy = self._last_broken_tl_level
        elif below_lows:
            retest_buy = below_lows[0]
        elif ema20 > 0:
            retest_buy = ema20
        else:
            retest_buy = cl

        if tl_recent and self._last_broken_tl_dir == -1 and self._last_broken_tl_level > 0:
            retest_sell = self._last_broken_tl_level
        elif above_highs:
            retest_sell = above_highs[0]
        elif ema20 > 0:
            retest_sell = ema20
        else:
            retest_sell = cl

        zones = KeyZoneMap(
            immediate_resistance=round(imm_res, 5),
            immediate_support=round(imm_sup, 5),
            retest_zone_buy=round(retest_buy, 5),
            retest_zone_sell=round(retest_sell, 5),
            next_supply_tp1=round(next_sup_tp1, 5),
            major_resistance_tp2=round(maj_res_tp2, 5),
            next_demand_tp1=round(next_dem_tp1, 5),
            major_support_tp2=round(maj_sup_tp2, 5),
            major_immediate_res=round(maj_imm_res, 5),
            major_res_touches=int(maj_res_t),
            major_res_is_htf=bool(maj_res_htf),
            major_immediate_sup=round(maj_imm_sup, 5),
            major_sup_touches=int(maj_sup_t),
            major_sup_is_htf=bool(maj_sup_htf),
        )

        # For chart output, include up to 2 primary active + at most 1 recently broken TL (<= 25 bars)
        out_tls: list[TrendlineSegment] = []
        if self.record_history:
            out_tls.extend(active_tls)
            if (
                self._last_broken_tl_seg is not None
                and not any(t.broken for t in out_tls)
                and self._last_broken_tl_seg.break_idx is not None
                and (bar_idx - self._last_broken_tl_seg.break_idx) <= 25
            ):
                out_tls.append(self._last_broken_tl_seg)
        else:
            out_tls = active_tls

        return StructureBarSnapshot(
            structure_state=state,
            trendline_break_dir=tl_break_dir,
            broken_tl_level=round(broken_tl_lvl, 5),
            choch_dir=choch_dir,
            zones=zones,
            active_trendlines=out_tls,
            recent_breaks=list(self.break_events)[-2:] if self.record_history else [],
        )


def snap_structural_tp(
    direction: int,
    entry: float,
    sl_dist: float,
    tp1_r: float,
    tp2_r: float,
    tp3_r: float,
    atr_safe: float,
    next_zone_tp1: float,
    major_zone_tp2: float,
    *,
    min_rr: float = 2.0,
    digits: int = 2,
) -> tuple[float, float, float]:
    """Snap TP1/TP2 slightly ahead of structural supply/demand while enforcing R:R >= min_rr."""
    if sl_dist <= 1e-9 or direction not in (1, -1):
        return (
            round(entry + direction * max(0.0, sl_dist * tp1_r), digits),
            round(entry + direction * max(0.0, sl_dist * tp2_r), digits),
            round(entry + direction * max(0.0, sl_dist * tp3_r), digits),
        )

    eff_tp1_r = max(1.0, float(tp1_r))
    eff_tp2_r = max(min_rr, float(tp2_r), eff_tp1_r + 0.3)
    eff_tp3_r = max(eff_tp2_r + 0.5, float(tp3_r))

    tp1 = entry + direction * (sl_dist * eff_tp1_r)
    tp2 = entry + direction * (sl_dist * eff_tp2_r)
    tp3 = entry + direction * (sl_dist * eff_tp3_r)

    buf = 0.15 * max(0.25, atr_safe)
    if next_zone_tp1 > 0:
        snapped_1 = (next_zone_tp1 - buf) if direction == 1 else (next_zone_tp1 + buf)
        dist_1_r = ((snapped_1 - entry) * direction) / sl_dist
        if 1.50 <= dist_1_r <= eff_tp1_r:
            tp1 = snapped_1

    if major_zone_tp2 > 0:
        snapped_2 = (major_zone_tp2 - buf) if direction == 1 else (major_zone_tp2 + buf)
        dist_2_r = ((snapped_2 - entry) * direction) / sl_dist
        if dist_2_r >= max(min_rr, 2.0) and (0.80 * eff_tp2_r) <= dist_2_r <= (1.15 * eff_tp2_r):
            tp2 = snapped_2

    # Hard floor guarantee on primary target R:R
    if ((tp2 - entry) * direction) / sl_dist < min_rr - 1e-6:
        tp2 = entry + direction * (sl_dist * max(min_rr, eff_tp2_r))
    if ((tp3 - entry) * direction) / sl_dist < ((tp2 - entry) * direction) / sl_dist + 0.4:
        tp3 = entry + direction * (sl_dist * max(eff_tp3_r, ((tp2 - entry) * direction) / sl_dist + 0.5))

    return round(tp1, digits), round(tp2, digits), round(tp3, digits)


class DualPathEntryEngine:
    """Immediate S/R Clearance Guard + Dual-Path (Pullback + Breakout) MARKET Entry State Machine."""

    def __init__(
        self,
        ttl_bars: int = 8,
        *,
        enable_entry3_rejection: bool = False,
        min_clearance_atr: float = 0.60,
        max_consumed_history: int = 2048,
        profile: V5TimeframeProfile | None = None,
    ) -> None:
        self.ttl_bars = max(2, int(ttl_bars))
        self.enable_entry3_rejection = bool(enable_entry3_rejection)
        self.profile = profile
        self.min_clearance_atr = float(profile.clearance_atr_mult) if profile is not None else float(min_clearance_atr)
        self.max_consumed_history = int(max_consumed_history)
        self.armed_setups: dict[str, ArmedSetup] = {}
        self.consumed_setup_ids: set[str] = set()
        self._consumed_order: deque[str] = deque(maxlen=self.max_consumed_history)

    def _resolve_profile(self, timeframe: str) -> V5TimeframeProfile:
        return self.profile if self.profile is not None else get_v5_profile(timeframe)

    def consume_setup(self, setup_id: str) -> bool:
        """Atomically mark setup_id consumed. Returns False if already consumed."""
        if not setup_id or setup_id in self.consumed_setup_ids:
            return False
        self.consumed_setup_ids.add(setup_id)
        self._consumed_order.append(setup_id)
        if len(self.consumed_setup_ids) > self.max_consumed_history:
            self.consumed_setup_ids = set(self._consumed_order)
        st = self.armed_setups.get(setup_id)
        if st is not None:
            st.status = "CONSUMED"
        self.armed_setups.pop(setup_id, None)
        return True

    def is_consumed(self, setup_id: str) -> bool:
        return setup_id in self.consumed_setup_ids

    def get_active_setup(self, symbol: str | None = None, timeframe: str | None = None) -> ArmedSetup | None:
        sym_u = symbol.upper() if symbol else None
        for st in reversed(list(self.armed_setups.values())):
            if st.status != "ARMED" or st.setup_id in self.consumed_setup_ids:
                continue
            if sym_u and st.symbol.upper() != sym_u:
                continue
            if timeframe and st.timeframe != timeframe:
                continue
            return st
        return None

    def list_active_setups(self, symbol: str | None = None) -> list[ArmedSetup]:
        sym_u = symbol.upper() if symbol else None
        out: list[ArmedSetup] = []
        for st in self.armed_setups.values():
            if st.status != "ARMED" or st.setup_id in self.consumed_setup_ids:
                continue
            if sym_u and st.symbol.upper() != sym_u:
                continue
            out.append(st)
        return out

    def check_clearance_and_arm(
        self,
        feat: Any,
        prev: Any,
        direction: int,
        confluence_score: float,
        *,
        symbol: str = "XAUUSD",
        timeframe: str = "15m",
        sl_dist: float,
        tp1_r: float = 1.7,
        tp2_r: float = 2.6,
        tp3_r: float = 3.6,
        max_sl_atr_cap: float = 1.40,
        digits: int = 2,
    ) -> DualPathDecision:
        """Apply Immediate S/R Clearance Guard; arm ArmedSetup if too close to opposing wall."""
        if direction not in (1, -1):
            return DualPathDecision(action="NONE", entry_path="NONE", reason="NO_DIRECTION")

        atr_safe = max(0.25, float(feat.atr14)) if feat.atr14 > 0 else 1.0
        entry = round(float(feat.close), digits)
        prof = self._resolve_profile(timeframe)
        clearance_mult = prof.clearance_atr_mult if self.profile is not None else self.min_clearance_atr

        imm_res = float(getattr(feat, "immediate_res", 0.0) or 0.0)
        imm_sup = float(getattr(feat, "immediate_sup", 0.0) or 0.0)
        maj_res = float(getattr(feat, "major_immediate_res", 0.0) or 0.0)
        maj_res_t = int(getattr(feat, "major_res_touches", 0) or 0)
        maj_res_htf = bool(getattr(feat, "major_res_is_htf", False))
        maj_sup = float(getattr(feat, "major_immediate_sup", 0.0) or 0.0)
        maj_sup_t = int(getattr(feat, "major_sup_touches", 0) or 0)
        maj_sup_htf = bool(getattr(feat, "major_sup_is_htf", False))

        # V5.1: On ADDITIVE (5m/15m/30m/1H) with profile set, ONLY a confirmed blocking wall (touches >= min or HTF) can block V4_DIRECT.
        if self.profile is not None and prof.mode == "ADDITIVE":
            wall_res = maj_res if (maj_res > 0 and (maj_res_t >= prof.min_zone_touches or maj_res_htf)) else 0.0
            wall_sup = maj_sup if (maj_sup > 0 and (maj_sup_t >= prof.min_zone_touches or maj_sup_htf)) else 0.0
        else:
            wall_res = maj_res if maj_res > 0 else imm_res
            wall_sup = maj_sup if maj_sup > 0 else imm_sup

        next_sup_tp1 = float(getattr(feat, "next_supply_tp1", 0.0) or 0.0)
        next_dem_tp1 = float(getattr(feat, "next_demand_tp1", 0.0) or 0.0)

        trapped_long = direction == 1 and wall_res > 0 and 0.0 <= (wall_res - entry) < clearance_mult * atr_safe
        trapped_short = direction == -1 and wall_sup > 0 and 0.0 <= (entry - wall_sup) < clearance_mult * atr_safe

        if trapped_long or trapped_short:
            setup_id = f"V5-{symbol.upper()}-{timeframe}-{direction:+d}-{int(feat.ts_ms)}"
            if setup_id in self.consumed_setup_ids:
                return DualPathDecision(action="NONE", entry_path="NONE", setup_id=setup_id, reason="ALREADY_CONSUMED")
            if direction == 1:
                rz_raw = float(getattr(feat, "retest_zone_buy", 0.0) or 0.0)
                retest_z = rz_raw if (0.0 < rz_raw <= entry) else float(feat.ema20 or entry - 0.5 * atr_safe)
                brk_lvl = wall_res
                inval = min(float(feat.low), float(prev.low), retest_z) - 0.35 * atr_safe
                tp1_s = next_sup_tp1 if next_sup_tp1 > brk_lvl else 0.0
                tp2_s = 0.0
            else:
                rz_raw = float(getattr(feat, "retest_zone_sell", 0.0) or 0.0)
                retest_z = rz_raw if rz_raw >= entry else float(feat.ema20 or entry + 0.5 * atr_safe)
                brk_lvl = wall_sup
                inval = max(float(feat.high), float(prev.high), retest_z) + 0.35 * atr_safe
                tp1_s = next_dem_tp1 if (0.0 < next_dem_tp1 < brk_lvl) else 0.0
                tp2_s = 0.0

            setup = ArmedSetup(
                setup_id=setup_id,
                symbol=symbol.upper(),
                timeframe=timeframe,
                direction=direction,
                created_bar_idx=int(feat.idx),
                created_ts_ms=int(feat.ts_ms),
                expires_bar_idx=int(feat.idx) + self.ttl_bars,
                retest_zone=round(retest_z, digits),
                breakout_level=round(brk_lvl, digits),
                invalidation_price=round(inval, digits),
                tp1_structural=round(tp1_s, digits),
                tp2_structural=round(tp2_s, digits),
                confluence_score=round(float(confluence_score), 1),
                status="ARMED",
                is_blocking_wall=True,
            )
            self.armed_setups[setup_id] = setup
            return DualPathDecision(
                action="ARMED",
                entry_path="NONE",
                direction=direction,
                entry_price=entry,
                setup_id=setup_id,
                armed_setup=setup,
                reason=f"SR_CLEARANCE_GUARD(wall={round(brk_lvl, digits)},ttl={self.ttl_bars})",
            )

        # Branch A: Clean clearance -> allow V4_DIRECT immediately
        next_z = next_sup_tp1 if direction == 1 else next_dem_tp1
        eff_sl_dist = max(0.01, min(float(sl_dist), max_sl_atr_cap * atr_safe))
        sl = round(entry - direction * eff_sl_dist, digits)
        tp1, tp2, tp3 = snap_structural_tp(
            direction, entry, eff_sl_dist, tp1_r, tp2_r, tp3_r, atr_safe, next_z, 0.0, min_rr=2.0, digits=digits
        )
        return DualPathDecision(
            action="TRIGGER",
            entry_path="V4_DIRECT",
            direction=direction,
            entry_price=entry,
            sl_price=sl,
            tp1_price=tp1,
            tp2_price=tp2,
            tp3_price=tp3,
            reason="CLEARANCE_OK_V4_DIRECT",
        )

    def try_arm_additive_recovery(
        self,
        feat: Any,
        prev: Any,
        cand_dir: int,
        confluence_score: float,
        min_confluence: float,
        *,
        symbol: str = "XAUUSD",
        timeframe: str = "15m",
        digits: int = 2,
    ) -> DualPathDecision:
        """Branch C (Additive Mode): Recover near-threshold CHoCH/Trendline setups aligned with MTF."""
        prof = self._resolve_profile(timeframe)
        if prof.mode != "ADDITIVE" or cand_dir not in (1, -1):
            return DualPathDecision(action="NONE", entry_path="NONE", reason="ADDITIVE_NOT_APPLICABLE")
        if self.get_active_setup(symbol, timeframe) is not None:
            return DualPathDecision(action="NONE", entry_path="NONE", reason="SETUP_ALREADY_ACTIVE")
        if not ((min_confluence - 8.0) <= confluence_score < min_confluence):
            return DualPathDecision(action="NONE", entry_path="NONE", reason="CONFLUENCE_OUT_OF_RECOVERY_BAND")

        struct_state = str(getattr(feat, "structure_state", "RANGING"))
        tl_brk = int(getattr(feat, "trendline_break_dir", 0) or 0)
        has_struct_trigger = (
            (cand_dir == 1 and (struct_state == "BULLISH_CHOCH" or tl_brk == 1))
            or (cand_dir == -1 and (struct_state == "BEARISH_CHOCH" or tl_brk == -1))
        )
        if not has_struct_trigger:
            return DualPathDecision(action="NONE", entry_path="NONE", reason="NO_CHOCH_OR_TL_BREAK")

        mtf_bias = int(getattr(feat, "mtf_bias_dir", 0) or 0)
        mtf_score = float(getattr(feat, "mtf_consensus_score", 0.0) or 0.0)
        if mtf_bias != cand_dir or (mtf_score * cand_dir) <= 0.0:
            return DualPathDecision(action="NONE", entry_path="NONE", reason="MTF_NOT_ALIGNED")

        setup_id = f"V5R-{symbol.upper()}-{timeframe}-{cand_dir:+d}-{int(feat.ts_ms)}"
        if setup_id in self.consumed_setup_ids:
            return DualPathDecision(action="NONE", entry_path="NONE", setup_id=setup_id, reason="ALREADY_CONSUMED")

        atr_safe = max(0.25, float(feat.atr14)) if feat.atr14 > 0 else 1.0
        entry = round(float(feat.close), digits)
        if cand_dir == 1:
            rz_raw = float(getattr(feat, "retest_zone_buy", 0.0) or 0.0)
            retest_z = rz_raw if (0.0 < rz_raw <= entry) else float(feat.ema20 or entry - 0.5 * atr_safe)
            maj_r = float(getattr(feat, "major_immediate_res", 0.0) or 0.0)
            brk_lvl = maj_r if maj_r > entry else float(feat.high)
            is_wall = maj_r > entry
            inval = min(float(feat.low), float(prev.low), retest_z) - 0.35 * atr_safe
            tp1_s = float(getattr(feat, "next_supply_tp1", 0.0) or 0.0)
        else:
            rz_raw = float(getattr(feat, "retest_zone_sell", 0.0) or 0.0)
            retest_z = rz_raw if rz_raw >= entry else float(feat.ema20 or entry + 0.5 * atr_safe)
            maj_s = float(getattr(feat, "major_immediate_sup", 0.0) or 0.0)
            brk_lvl = maj_s if (0.0 < maj_s < entry) else float(feat.low)
            is_wall = 0.0 < maj_s < entry
            inval = max(float(feat.high), float(prev.high), retest_z) + 0.35 * atr_safe
            tp1_s = float(getattr(feat, "next_demand_tp1", 0.0) or 0.0)

        setup = ArmedSetup(
            setup_id=setup_id,
            symbol=symbol.upper(),
            timeframe=timeframe,
            direction=cand_dir,
            created_bar_idx=int(feat.idx),
            created_ts_ms=int(feat.ts_ms),
            expires_bar_idx=int(feat.idx) + 6,
            retest_zone=round(retest_z, digits),
            breakout_level=round(brk_lvl, digits),
            invalidation_price=round(inval, digits),
            tp1_structural=round(tp1_s, digits),
            tp2_structural=0.0,
            confluence_score=round(float(confluence_score), 1),
            status="ARMED",
            is_blocking_wall=is_wall,
        )
        self.armed_setups[setup_id] = setup
        return DualPathDecision(
            action="ARMED",
            entry_path="NONE",
            direction=cand_dir,
            entry_price=entry,
            setup_id=setup_id,
            armed_setup=setup,
            reason=f"ADDITIVE_RECOVERY({struct_state},tl={tl_brk:+d},ttl=6)",
        )

    def evaluate_armed_on_bar(
        self,
        setup: ArmedSetup,
        feat: Any,
        prev: Any,
        *,
        sl_atr_mult: float = 1.35,
        tp1_r: float = 1.7,
        tp2_r: float = 2.6,
        tp3_r: float = 3.6,
        max_sl_atr_cap: float = 1.40,
        min_sl: float = 2.4,
        digits: int = 2,
        current_bar_idx: int | None = None,
        consume: bool = True,
    ) -> DualPathDecision:
        """Evaluate an ArmedSetup against a closed bar (same TF or faster 5m trigger)."""
        if setup.status != "ARMED" or setup.setup_id in self.consumed_setup_ids:
            return DualPathDecision(action="NONE", entry_path="NONE", setup_id=setup.setup_id, reason="SETUP_NOT_ARMED")

        bar_idx = int(feat.idx) if current_bar_idx is None else int(current_bar_idx)
        if bar_idx > setup.expires_bar_idx:
            setup.status = "EXPIRED"
            self.armed_setups.pop(setup.setup_id, None)
            return DualPathDecision(action="NONE", entry_path="NONE", setup_id=setup.setup_id, reason="SETUP_EXPIRED")

        d = setup.direction
        cl = float(feat.close)
        op = float(feat.open)
        hi = float(feat.high)
        lo = float(feat.low)
        prev_cl = float(prev.close)
        prev_op = float(prev.open)
        prev_hi = float(prev.high)
        prev_lo = float(prev.low)
        atr_safe = max(0.25, float(feat.atr14)) if feat.atr14 > 0 else 1.0
        bar_rng = max(1e-9, hi - lo)
        body = abs(cl - op)
        wick_lo = float(getattr(feat, "wick_ratio_lower", (min(op, cl) - lo) / bar_rng))
        wick_hi = float(getattr(feat, "wick_ratio_upper", (hi - max(op, cl)) / bar_rng))

        # Full structural invalidation
        if (d == 1 and cl < setup.invalidation_price) or (d == -1 and cl > setup.invalidation_price):
            setup.status = "INVALIDATED"
            self.armed_setups.pop(setup.setup_id, None)
            return DualPathDecision(action="NONE", entry_path="NONE", setup_id=setup.setup_id, reason="SETUP_INVALIDATED")

        max_sl = max(min_sl + 0.5, atr_safe * min(sl_atr_mult, max_sl_atr_cap))
        entry = round(cl, digits)
        entry_path = "NONE"
        out_dir = d
        sl_dist = max_sl
        reason = ""

        # V5.1 stricter ENTRY_2_BREAKOUT guards on lower TFs (4H has min_breakout_adx == 0.0 -> untouched)
        prof = self._resolve_profile(setup.timeframe)
        if self.profile is not None and prof.min_breakout_adx > 0.0:
            bo_adx_ok = float(getattr(feat, "adx14", 0.0) or 0.0) >= prof.min_breakout_adx
            bo_body_cap = prof.max_breakout_body_atr * atr_safe
            bo_mtf_ok = (float(getattr(feat, "mtf_consensus_score", 0.0) or 0.0) * d) > 0.0
            bo_wall_ok = bool(setup.is_blocking_wall)
            bo_extra_ok = bo_adx_ok and bo_mtf_ok and bo_wall_ok
        else:
            bo_body_cap = 1.35 * atr_safe
            bo_extra_ok = True

        if d == 1:
            # Path 1: Pullback confirmation into retest_zone
            touched_pb = (lo <= setup.retest_zone + 0.25 * atr_safe) or (prev_lo <= setup.retest_zone + 0.25 * atr_safe)
            bull_engulf = cl > prev_op and prev_cl < prev_op
            if touched_pb and cl >= setup.invalidation_price and cl > op and (wick_lo >= 0.35 or bull_engulf):
                entry_path = "ENTRY_1_PULLBACK"
                raw_sl = max(entry - min(lo, prev_lo, setup.invalidation_price), min_sl)
                sl_dist = round(max(min_sl, min(max_sl, raw_sl)), digits)
                reason = f"PULLBACK_CONFIRMED(rz={setup.retest_zone})"
            # Path 2: Strong breakout close above breakout_level
            elif (
                bo_extra_ok
                and cl > setup.breakout_level + 0.10 * atr_safe
                and body >= 0.45 * bar_rng
                and wick_hi <= 0.25
                and body <= bo_body_cap
            ):
                entry_path = "ENTRY_2_BREAKOUT"
                sl_ref = min(setup.breakout_level - 0.50 * atr_safe, lo)
                sl_dist = round(max(min_sl, min(max_sl, entry - sl_ref)), digits)
                reason = f"BREAKOUT_CONFIRMED(lvl={setup.breakout_level})"
            # Path 3: Optional locked counter-rejection
            elif (
                self.enable_entry3_rejection
                and float(getattr(feat, "mtf_consensus_score", 0.0)) * (-d) >= 0.0
                and hi >= setup.breakout_level - 0.10 * atr_safe
                and cl < op
                and wick_hi >= 0.50
            ):
                entry_path = "ENTRY_3_REJECTION"
                out_dir = -1
                sl_dist = round(max(min_sl, min(max_sl, (hi + 0.25 * atr_safe) - entry)), digits)
                reason = f"REJECTION_SHORT(lvl={setup.breakout_level})"
        else:
            # Mirror for Short
            touched_pb = (hi >= setup.retest_zone - 0.25 * atr_safe) or (prev_hi >= setup.retest_zone - 0.25 * atr_safe)
            bear_engulf = cl < prev_op and prev_cl > prev_op
            if touched_pb and cl <= setup.invalidation_price and cl < op and (wick_hi >= 0.35 or bear_engulf):
                entry_path = "ENTRY_1_PULLBACK"
                raw_sl = max(max(hi, prev_hi, setup.invalidation_price) - entry, min_sl)
                sl_dist = round(max(min_sl, min(max_sl, raw_sl)), digits)
                reason = f"PULLBACK_CONFIRMED(rz={setup.retest_zone})"
            elif (
                bo_extra_ok
                and cl < setup.breakout_level - 0.10 * atr_safe
                and body >= 0.45 * bar_rng
                and wick_lo <= 0.25
                and body <= bo_body_cap
            ):
                entry_path = "ENTRY_2_BREAKOUT"
                sl_ref = max(setup.breakout_level + 0.50 * atr_safe, hi)
                sl_dist = round(max(min_sl, min(max_sl, sl_ref - entry)), digits)
                reason = f"BREAKOUT_CONFIRMED(lvl={setup.breakout_level})"
            elif (
                self.enable_entry3_rejection
                and float(getattr(feat, "mtf_consensus_score", 0.0)) * (-d) >= 0.0
                and lo <= setup.breakout_level + 0.10 * atr_safe
                and cl > op
                and wick_lo >= 0.50
            ):
                entry_path = "ENTRY_3_REJECTION"
                out_dir = 1
                sl_dist = round(max(min_sl, min(max_sl, entry - (lo - 0.25 * atr_safe))), digits)
                reason = f"REJECTION_LONG(lvl={setup.breakout_level})"

        if entry_path == "NONE":
            return DualPathDecision(action="NONE", entry_path="NONE", setup_id=setup.setup_id, reason="WAITING_TRIGGER")

        sl = round(entry - out_dir * sl_dist, digits)
        next_z = setup.tp1_structural if out_dir == d else 0.0
        maj_z = setup.tp2_structural if out_dir == d else 0.0
        tp1, tp2, tp3 = snap_structural_tp(
            out_dir, entry, sl_dist, tp1_r, tp2_r, tp3_r, atr_safe, next_z, maj_z, min_rr=2.0, digits=digits
        )

        if consume:
            if not self.consume_setup(setup.setup_id):
                return DualPathDecision(action="NONE", entry_path="NONE", setup_id=setup.setup_id, reason="IDEMPOTENCY_DUPLICATE")

        return DualPathDecision(
            action="TRIGGER",
            entry_path=entry_path,
            direction=out_dir,
            entry_price=entry,
            sl_price=sl,
            tp1_price=tp1,
            tp2_price=tp2,
            tp3_price=tp3,
            setup_id=setup.setup_id,
            armed_setup=setup,
            reason=reason,
        )
