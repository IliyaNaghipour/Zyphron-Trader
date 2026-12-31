"""Pure-Python Smart Chart Structure Analyzer (zero external deps, strictly closed-bar / zero lookahead).

Provides:
- Dealing Range & Anti-Mid-Range filter (DISCOUNT / MID_RANGE / PREMIUM / BREAKOUT_UP / BREAKOUT_DN)
- 4-Step / Four-Shoulder Structural Legs (1-2-3-4 numbering) with unmitigated liquidity pools
  (Lower-1 pools "یک‌های پایین" vs Upper-3 pools "سه‌های بالا") and magnetic target projection
- Multi-touch Support & Resistance zone clustering (with S/R Flip detection)
- Stop-Hunt / Liquidity Sweep wick detection & safe SL placement behind sweep wicks
- JSON-serializable chart overlay builder for WebApp auto-drawing
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

from core.indicators import tv_atr
from core.models import Bar
from core.patterns import FlagDetector


@dataclass(slots=True)
class SwingNode:
    bar_idx: int
    ts_ms: int
    price: float
    is_high: bool
    leg_num: int = 0
    swept: bool = False
    broken: bool = False


@dataclass(slots=True)
class SRZone:
    price: float
    low: float
    high: float
    touches: int
    kind: str  # SUPPORT | RESISTANCE | FLIP
    last_touch_idx: int
    last_touch_ts_ms: int


@dataclass(slots=True)
class LiquidityPool:
    price: float
    bar_idx: int
    ts_ms: int
    kind: str  # LOWER_1_POOL | UPPER_3_POOL
    leg_num: int


@dataclass(slots=True)
class StructureSnapshot:
    bar_idx: int
    range_high: float = 0.0
    range_low: float = 0.0
    range_pos: float = 0.5
    range_zone: str = "MID_RANGE"  # DISCOUNT | MID_RANGE | PREMIUM | BREAKOUT_UP | BREAKOUT_DN
    is_mid_range: bool = True
    struct_leg_num: int = 0  # 1, 2, 3, or 4
    struct_bias: int = 0  # +1 bullish, -1 bearish, 0 neutral
    magnetic_target_price: float = 0.0
    magnetic_target_kind: str = "NONE"  # LOWER_1_POOL | UPPER_3_POOL | NONE
    room_to_target_atr: float = 0.0
    near_sr_dir: int = 0  # +1 near support, -1 near resistance, 0 none
    near_sr_touches: int = 0
    wick_sweep_dir: int = 0  # +1 bullish sweep low, -1 bearish sweep high, 0 none
    safe_sl_long: float = 0.0
    safe_sl_short: float = 0.0
    last_ph: float = 0.0
    last_pl: float = 0.0


@dataclass(slots=True)
class _RawFlagRecord:
    direction: int
    pole_start_idx: int
    pole_end_idx: int
    channel_start_idx: int
    breakout_idx: int
    channel_top_start: float
    channel_top_end: float
    channel_bot_start: float
    channel_bot_end: float
    pole_strength: float
    retracement_pct: float


def _is_confirmed_pivot_high(bar_idx: int, highs: Sequence[float], fl: int) -> float | None:
    if bar_idx < 2 * fl:
        return None
    c = bar_idx - fl
    cand = highs[c]
    for j in range(c - fl, c):
        if cand < highs[j]:
            return None
    for j in range(c + 1, bar_idx + 1):
        if cand <= highs[j]:
            return None
    return float(cand)


def _is_confirmed_pivot_low(bar_idx: int, lows: Sequence[float], fl: int) -> float | None:
    if bar_idx < 2 * fl:
        return None
    c = bar_idx - fl
    cand = lows[c]
    for j in range(c - fl, c):
        if cand > lows[j]:
            return None
    for j in range(c + 1, bar_idx + 1):
        if cand >= lows[j]:
            return None
    return float(cand)


class StructureAnalyzer:
    """Causal bar-by-bar analyzer for Dealing Range, 1-2-3-4 legs, S/R clusters, and liquidity sweeps."""

    def __init__(
        self,
        fractal_len: int = 2,
        range_lookback: int = 48,
        mid_lo: float = 0.38,
        mid_hi: float = 0.62,
        max_swings: int = 32,
        max_pools: int = 12,
        max_zones: int = 10,
    ) -> None:
        self.fractal_len = max(1, int(fractal_len))
        self.range_lookback = max(16, int(range_lookback))
        self.mid_lo = float(mid_lo)
        self.mid_hi = float(mid_hi)
        self.max_swings = max(12, int(max_swings))
        self.max_pools = max(4, int(max_pools))
        self.max_zones = max(4, int(max_zones))

        self.swings: list[SwingNode] = []
        self.unmitigated_lows: list[LiquidityPool] = []
        self.unmitigated_highs: list[LiquidityPool] = []
        self.sr_zones: list[SRZone] = []
        self.struct_bias: int = 0
        self._last_ph: float = 0.0
        self._prev_ph: float = 0.0
        self._last_pl: float = 0.0
        self._prev_pl: float = 0.0

    def _assign_leg_numbers(self) -> None:
        """Label alternating swing sequence as 1-2-3-4 structural legs."""
        if not self.swings:
            return
        # Walk backwards up to 8 alternating swings and number 1..4 repeating per impulse cycle
        alt: list[SwingNode] = []
        for node in reversed(self.swings):
            if not alt or alt[-1].is_high != node.is_high:
                alt.append(node)
            if len(alt) >= 8:
                break
        alt.reverse()
        for i, node in enumerate(alt):
            node.leg_num = (i % 4) + 1

    def _update_sr_zones(self, price: float, is_high: bool, bar_idx: int, ts_ms: int, atr: float) -> None:
        tol = max(1e-6, atr * 0.25) if atr > 0 else max(1e-6, abs(price) * 0.001)
        matched: SRZone | None = None
        for z in self.sr_zones:
            if abs(price - z.price) <= tol:
                matched = z
                break
        if matched is not None:
            new_n = matched.touches + 1
            matched.price = (matched.price * matched.touches + price) / new_n
            matched.low = min(matched.low, price - tol * 0.5)
            matched.high = max(matched.high, price + tol * 0.5)
            matched.touches = new_n
            expected = "RESISTANCE" if is_high else "SUPPORT"
            if matched.kind != expected:
                matched.kind = "FLIP"
            matched.last_touch_idx = bar_idx
            matched.last_touch_ts_ms = ts_ms
        else:
            self.sr_zones.append(
                SRZone(
                    price=price,
                    low=price - tol * 0.5,
                    high=price + tol * 0.5,
                    touches=1,
                    kind="RESISTANCE" if is_high else "SUPPORT",
                    last_touch_idx=bar_idx,
                    last_touch_ts_ms=ts_ms,
                )
            )
        # Keep most touched / most recent zones bounded
        if len(self.sr_zones) > self.max_zones * 2:
            self.sr_zones.sort(key=lambda z: (z.touches, z.last_touch_idx), reverse=True)
            del self.sr_zones[self.max_zones :]

    def _append_swing(self, node: SwingNode, atr: float) -> None:
        if self.swings and self.swings[-1].is_high == node.is_high:
            # Replace weaker same-side pivot with more extreme one
            prev = self.swings[-1]
            if (node.is_high and node.price >= prev.price) or (not node.is_high and node.price <= prev.price):
                self.swings[-1] = node
            else:
                return
        else:
            self.swings.append(node)

        if node.is_high:
            self._prev_ph = self._last_ph
            self._last_ph = node.price
        else:
            self._prev_pl = self._last_pl
            self._last_pl = node.price

        # Update structural bias from HH/HL vs LH/LL
        if self._last_ph > 0 and self._prev_ph > 0 and self._last_pl > 0 and self._prev_pl > 0:
            if self._last_ph > self._prev_ph and self._last_pl >= self._prev_pl:
                self.struct_bias = 1
            elif self._last_ph < self._prev_ph and self._last_pl <= self._prev_pl:
                self.struct_bias = -1

        self._assign_leg_numbers()
        self._update_sr_zones(node.price, node.is_high, node.bar_idx, node.ts_ms, atr)

        # Register liquidity pools (Lower-1 lows and Upper-3 highs)
        if not node.is_high:
            self.unmitigated_lows.append(
                LiquidityPool(
                    price=node.price,
                    bar_idx=node.bar_idx,
                    ts_ms=node.ts_ms,
                    kind="LOWER_1_POOL",
                    leg_num=node.leg_num or 1,
                )
            )
            if len(self.unmitigated_lows) > self.max_pools:
                del self.unmitigated_lows[: -self.max_pools]
        else:
            self.unmitigated_highs.append(
                LiquidityPool(
                    price=node.price,
                    bar_idx=node.bar_idx,
                    ts_ms=node.ts_ms,
                    kind="UPPER_3_POOL",
                    leg_num=node.leg_num or 3,
                )
            )
            if len(self.unmitigated_highs) > self.max_pools:
                del self.unmitigated_highs[: -self.max_pools]

        if len(self.swings) > self.max_swings:
            del self.swings[: -self.max_swings]

    def update(
        self,
        bar_idx: int,
        highs: Sequence[float],
        lows: Sequence[float],
        closes: Sequence[float],
        opens: Sequence[float],
        ts_list: Sequence[int],
        atr: float,
    ) -> StructureSnapshot:
        """Process bar_idx strictly causally using only bars[0..bar_idx]."""
        hi = float(highs[bar_idx])
        lo = float(lows[bar_idx])
        cl = float(closes[bar_idx])
        op = float(opens[bar_idx])
        atr_safe = max(1e-6, float(atr)) if atr and atr > 0 else max(1e-6, hi - lo)
        fl = self.fractal_len

        ph = _is_confirmed_pivot_high(bar_idx, highs, fl)
        pl = _is_confirmed_pivot_low(bar_idx, lows, fl)
        piv_idx = max(0, bar_idx - fl)
        piv_ts = int(ts_list[piv_idx]) if piv_idx < len(ts_list) else 0

        if ph is not None:
            self._append_swing(SwingNode(piv_idx, piv_ts, ph, True), atr_safe)
        if pl is not None:
            self._append_swing(SwingNode(piv_idx, piv_ts, pl, False), atr_safe)

        # BOS override on close beyond last confirmed swing extreme
        if self._last_ph > 0 and cl > self._last_ph:
            self.struct_bias = 1
        elif self._last_pl > 0 and cl < self._last_pl:
            self.struct_bias = -1

        # Wick / stop-hunt detection against prior unmitigated pools BEFORE removing mitigated pools
        body = abs(cl - op)
        lower_wick = min(op, cl) - lo
        upper_wick = hi - max(op, cl)
        wick_sweep_dir = 0
        swept_low_ref: float | None = None
        swept_high_ref: float | None = None

        kept_lows: list[LiquidityPool] = []
        for pool in self.unmitigated_lows:
            if lo < pool.price:
                if cl > pool.price and lower_wick >= max(body * 1.35, atr_safe * 0.25):
                    wick_sweep_dir = 1
                    swept_low_ref = lo if swept_low_ref is None else min(swept_low_ref, lo)
                # Pool has been swept/mitigated
                continue
            kept_lows.append(pool)
        self.unmitigated_lows = kept_lows

        kept_highs: list[LiquidityPool] = []
        for pool in self.unmitigated_highs:
            if hi > pool.price:
                if cl < pool.price and upper_wick >= max(body * 1.35, atr_safe * 0.25):
                    if wick_sweep_dir == 0:
                        wick_sweep_dir = -1
                    swept_high_ref = hi if swept_high_ref is None else max(swept_high_ref, hi)
                continue
            kept_highs.append(pool)
        self.unmitigated_highs = kept_highs

        # Active dealing range (strictly past closed bars up to bar_idx - 1 to detect breakouts)
        win_start = max(0, bar_idx - self.range_lookback)
        if bar_idx > win_start:
            rng_hi = float(max(highs[win_start:bar_idx]))
            rng_lo = float(min(lows[win_start:bar_idx]))
        else:
            rng_hi = hi
            rng_lo = lo

        # Prefer recent swing range when wide enough (>= 2 * ATR)
        if self._last_ph > 0 and self._last_pl > 0 and (self._last_ph - self._last_pl) >= atr_safe * 2.0:
            rng_hi = max(self._last_ph, rng_hi * 0.5 + self._last_ph * 0.5)
            rng_lo = min(self._last_pl, rng_lo * 0.5 + self._last_pl * 0.5)

        span = max(1e-6, rng_hi - rng_lo)
        range_pos = (cl - rng_lo) / span
        if range_pos > 1.0:
            range_zone = "BREAKOUT_UP"
        elif range_pos < 0.0:
            range_zone = "BREAKOUT_DN"
        elif range_pos <= 0.35:
            range_zone = "DISCOUNT"
        elif range_pos >= 0.65:
            range_zone = "PREMIUM"
        else:
            range_zone = "MID_RANGE"
        is_mid_range = self.mid_lo <= range_pos <= self.mid_hi

        # Magnetic liquidity target (Lower-1 target in bearish flow, Upper-3 target in bullish flow)
        mag_price = 0.0
        mag_kind = "NONE"
        room_atr = 0.0
        if self.struct_bias == -1 and self.unmitigated_lows:
            cands = [p.price for p in self.unmitigated_lows if p.price < cl]
            if cands:
                mag_price = max(cands)  # nearest lower liquidity target
                mag_kind = "LOWER_1_POOL"
                room_atr = (cl - mag_price) / atr_safe
        elif self.struct_bias == 1 and self.unmitigated_highs:
            cands = [p.price for p in self.unmitigated_highs if p.price > cl]
            if cands:
                mag_price = min(cands)  # nearest upper liquidity target
                mag_kind = "UPPER_3_POOL"
                room_atr = (mag_price - cl) / atr_safe
        else:
            # Neutral bias: pick closer unmitigated pool on either side
            below = [p.price for p in self.unmitigated_lows if p.price < cl]
            above = [p.price for p in self.unmitigated_highs if p.price > cl]
            d_lo = (cl - max(below)) if below else float("inf")
            d_hi = (min(above) - cl) if above else float("inf")
            if d_lo < d_hi and below:
                mag_price = max(below)
                mag_kind = "LOWER_1_POOL"
                room_atr = d_lo / atr_safe
            elif above:
                mag_price = min(above)
                mag_kind = "UPPER_3_POOL"
                room_atr = d_hi / atr_safe

        # Nearest S/R zone proximity
        near_sr_dir = 0
        near_sr_touches = 0
        best_dist = atr_safe * 0.45
        for z in self.sr_zones:
            d = abs(cl - z.price)
            if d <= best_dist:
                best_dist = d
                near_sr_touches = z.touches
                if z.kind == "SUPPORT":
                    near_sr_dir = 1
                elif z.kind == "RESISTANCE":
                    near_sr_dir = -1
                else:
                    # FLIP zone reacts based on which side price is testing from
                    near_sr_dir = 1 if cl >= z.price else -1

        # Safe structural SL placement behind sweep/swing wick + 0.25 ATR buffer
        sl_buf = atr_safe * 0.25
        base_long = swept_low_ref if swept_low_ref is not None else (self._last_pl if (0 < self._last_pl < cl) else lo)
        base_short = swept_high_ref if swept_high_ref is not None else (self._last_ph if self._last_ph > cl else hi)
        safe_sl_long = min(base_long, lo) - sl_buf
        safe_sl_short = max(base_short, hi) + sl_buf

        last_leg = self.swings[-1].leg_num if self.swings else 0

        return StructureSnapshot(
            bar_idx=bar_idx,
            range_high=rng_hi,
            range_low=rng_lo,
            range_pos=round(max(-0.5, min(1.5, range_pos)), 4),
            range_zone=range_zone,
            is_mid_range=is_mid_range,
            struct_leg_num=last_leg,
            struct_bias=self.struct_bias,
            magnetic_target_price=round(mag_price, 5) if mag_price > 0 else 0.0,
            magnetic_target_kind=mag_kind,
            room_to_target_atr=round(max(0.0, room_atr), 3),
            near_sr_dir=near_sr_dir,
            near_sr_touches=near_sr_touches,
            wick_sweep_dir=wick_sweep_dir,
            safe_sl_long=round(safe_sl_long, 5),
            safe_sl_short=round(safe_sl_short, 5),
            last_ph=round(self._last_ph, 5),
            last_pl=round(self._last_pl, 5),
        )


def analyze_bars_structure(
    bars: Sequence[Bar],
    *,
    fractal_len: int = 2,
    range_lookback: int = 48,
) -> tuple[list[StructureSnapshot], StructureAnalyzer]:
    """Run strictly causal StructureAnalyzer over a sequence of closed bars."""
    n = len(bars)
    if n == 0:
        return [], StructureAnalyzer(fractal_len=fractal_len, range_lookback=range_lookback)
    highs = [b.high for b in bars]
    lows = [b.low for b in bars]
    closes = [b.close for b in bars]
    opens = [b.open for b in bars]
    ts_list = [b.ts_ms for b in bars]
    atrs = tv_atr(highs, lows, closes, 14)

    analyzer = StructureAnalyzer(fractal_len=fractal_len, range_lookback=range_lookback)
    snaps: list[StructureSnapshot] = []
    for i in range(n):
        a = atrs[i] if atrs[i] is not None else max(1e-6, highs[i] - lows[i])
        snaps.append(analyzer.update(i, highs, lows, closes, opens, ts_list, a))
    return snaps, analyzer


def build_auto_analysis_overlays(
    bars: Sequence[Bar],
    symbol: str = "XAUUSD",
    timeframe: str = "15m",
    *,
    fractal_len: int = 2,
    range_lookback: int = 96,
    armed_setup: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build real-time, JSON-serializable chart auto-analysis overlays from closed bars (zero mock data)."""
    sym_u = (symbol or "XAUUSD").strip().upper()
    if len(bars) < 20:
        return {
            "symbol": sym_u,
            "timeframe": timeframe,
            "available": False,
            "bars_analyzed": len(bars),
            "reason": f"INSUFFICIENT_BARS:{len(bars)}<20",
            "legs_1234": [],
            "flags": [],
            "sr_zones": [],
            "fvg_zones": [],
            "order_blocks": [],
            "fib_ote": None,
            "dealing_range": None,
            "liquidity_targets": [],
            "sweeps": [],
            "trendlines": [],
            "structure_breaks": [],
            "armed_setup": armed_setup,
            "summary": None,
        }

    eff_lookback = min(max(range_lookback, 120), max(48, len(bars) // 3)) if len(bars) >= 150 else min(range_lookback, max(24, len(bars) // 2))
    opens = [b.open for b in bars]
    highs = [b.high for b in bars]
    lows = [b.low for b in bars]
    closes = [b.close for b in bars]
    vols = [b.volume for b in bars]
    ts_list = [b.ts_ms for b in bars]
    atrs = tv_atr(highs, lows, closes, 14)

    analyzer = StructureAnalyzer(
        fractal_len=fractal_len,
        range_lookback=eff_lookback,
        max_swings=96,
        max_pools=30,
        max_zones=24,
    )
    snaps: list[StructureSnapshot] = []
    for i in range(len(bars)):
        a_i = atrs[i] if atrs[i] is not None else max(1e-6, highs[i] - lows[i])
        snaps.append(analyzer.update(i, highs, lows, closes, opens, ts_list, a_i))
    last = snaps[-1]
    digits = 2 if sym_u.startswith(("XAU", "BTC", "ETH")) else (3 if sym_u.startswith("XAG") or "JPY" in sym_u else 5)

    # 1. Recent 1-2-3-4 structural legs (2.6x deeper history)
    legs_out: list[dict[str, Any]] = []
    for s in analyzer.swings[-32:]:
        legs_out.append({
            "time": int(s.ts_ms // 1000),
            "price": round(s.price, digits),
            "is_high": bool(s.is_high),
            "leg_num": int(s.leg_num or 1),
            "label": f"{s.leg_num or 1}{'H' if s.is_high else 'L'}",
        })

    # 2. Single-source-of-truth V5.1 CausalStructureTracker for accurate trendlines & CHoCH/BOS
    from core.quant_brain.structure_entry_engine import CausalStructureTracker, get_v5_profile

    v5_tracker = CausalStructureTracker(
        lookback=min(650, max(300, len(bars) // 2)),
        profile=get_v5_profile(timeframe),
        record_history=True,
        compute_touches=True,
    )
    last_v5 = None
    for i in range(len(bars)):
        a_i = atrs[i] if atrs[i] is not None else max(1e-6, highs[i] - lows[i])
        last_v5 = v5_tracker.update(i, opens, highs, lows, closes, ts_list, a_i, ema20=closes[i])

    cur_ts_ms = ts_list[-1]
    cur_close = closes[-1]
    cur_atr = atrs[-1] if (atrs and atrs[-1] is not None and atrs[-1] > 0) else max(1e-6, highs[-1] - lows[-1])

    trendlines_out: list[dict[str, Any]] = []
    breaks_out: list[dict[str, Any]] = []
    if last_v5 is not None:
        trendlines_out = [tl.to_dict(cur_ts_ms=cur_ts_ms, digits=digits) for tl in last_v5.active_trendlines[:5]]
        breaks_out = [ev.to_dict(digits=digits) for ev in last_v5.recent_breaks[-10:]]

    flag_det = FlagDetector(pole_atr=1.4, max_ret=0.55, flag_trade_enabled=True)
    raw_flags: list[dict[str, Any]] = []
    scan_start = max(12, len(bars) - 300)
    for i in range(scan_start, len(bars)):
        sig = flag_det.update(i, highs, lows, closes, vols, atrs[i])
        if sig.breakout_confirm and (sig.bull_flag or sig.bear_flag):
            c_start = max(0, min(len(bars) - 1, sig.channel_start_idx))
            raw_flags.append({
                "direction": 1 if sig.bull_flag else -1,
                "label": "BULL_FLAG" if sig.bull_flag else "BEAR_FLAG",
                "t_start": int(bars[c_start].ts_ms // 1000),
                "t_end": int(bars[i].ts_ms // 1000),
                "top_start": round(sig.channel_top_start, digits),
                "top_end": round(sig.channel_top_end, digits),
                "bot_start": round(sig.channel_bot_start, digits),
                "bot_end": round(sig.channel_bot_end, digits),
                "pole_strength": round(sig.pole_strength, 2),
                "retracement_pct": round(sig.retracement_pct * 100.0, 1),
            })
    flags_out: list[dict[str, Any]] = []
    for fl in reversed(raw_flags):
        if any(not (fl["t_end"] < kept["t_start"] or fl["t_start"] > kept["t_end"]) for kept in flags_out):
            continue
        flags_out.append(fl)
        if len(flags_out) >= 3:
            break
    flags_out.reverse()

    # 3. De-duplicated & proximity-ranked S/R zones (up to 6: 3 resistances above + 3 supports/flips below)
    merge_tol = max(1e-6, 0.55 * cur_atr)
    raw_sorted = sorted(analyzer.sr_zones, key=lambda z: (z.touches, z.last_touch_idx), reverse=True)
    merged_zones: list[dict[str, Any]] = []
    for z in raw_sorted:
        if any(abs(z.price - m["price"]) < merge_tol for m in merged_zones):
            continue
        merged_zones.append({
            "price": round(z.price, digits),
            "low": round(z.low, digits),
            "high": round(z.high, digits),
            "touches": int(z.touches),
            "kind": z.kind,
            "t_start": int(z.last_touch_ts_ms // 1000),
        })
    res_above = sorted([z for z in merged_zones if z["price"] >= cur_close], key=lambda z: (z["price"] - cur_close, -z["touches"]))[:3]
    sup_below = sorted([z for z in merged_zones if z["price"] < cur_close], key=lambda z: (cur_close - z["price"], -z["touches"]))[:3]
    sr_out = res_above + sup_below
    if len(sr_out) < 6:
        used_prices = {z["price"] for z in sr_out}
        for z in merged_zones:
            if len(sr_out) >= 6:
                break
            if z["price"] not in used_prices:
                sr_out.append(z)
                used_prices.add(z["price"])

    # 3b. Unmitigated Fair Value Gaps (FVG) — strictly causal over last 300 bars
    fvg_raw: list[dict[str, Any]] = []
    fvg_start = max(2, len(bars) - 300)
    for i in range(fvg_start, len(bars)):
        a_i = atrs[i] if (atrs[i] is not None and atrs[i] > 0) else cur_atr
        min_gap = 0.25 * a_i
        # Bullish FVG: low[i] > high[i-2]
        if lows[i] > highs[i - 2] + min_gap:
            g_lo, g_hi = highs[i - 2], lows[i]
            g_mid = 0.5 * (g_lo + g_hi)
            mitigated = False
            for j in range(i + 1, len(bars)):
                if lows[j] <= g_mid:
                    mitigated = True
                    break
            if not mitigated:
                fvg_raw.append({
                    "kind": "BULL_FVG",
                    "low": round(g_lo, digits),
                    "high": round(g_hi, digits),
                    "mid": round(g_mid, digits),
                    "t_start": int(ts_list[i - 1] // 1000),
                    "mitigated": False,
                })
        # Bearish FVG: high[i] < low[i-2]
        elif highs[i] < lows[i - 2] - min_gap:
            g_lo, g_hi = highs[i], lows[i - 2]
            g_mid = 0.5 * (g_lo + g_hi)
            mitigated = False
            for j in range(i + 1, len(bars)):
                if highs[j] >= g_mid:
                    mitigated = True
                    break
            if not mitigated:
                fvg_raw.append({
                    "kind": "BEAR_FVG",
                    "low": round(g_lo, digits),
                    "high": round(g_hi, digits),
                    "mid": round(g_mid, digits),
                    "t_start": int(ts_list[i - 1] // 1000),
                    "mitigated": False,
                })
    fvg_out = sorted(fvg_raw, key=lambda z: abs(z["mid"] - cur_close))[:4]

    # 3c. Unmitigated Institutional Order Blocks (OB) — last opposing candle before >=1.35*ATR displacement
    ob_raw: list[dict[str, Any]] = []
    ob_start = max(1, len(bars) - 300)
    for i in range(ob_start, len(bars)):
        a_i = atrs[i] if (atrs[i] is not None and atrs[i] > 0) else cur_atr
        body_i = abs(closes[i] - opens[i])
        if body_i < 1.35 * a_i:
            continue
        # Bullish displacement candle preceded by bearish candle
        if closes[i] > opens[i] and closes[i - 1] < opens[i - 1]:
            ob_lo, ob_hi = lows[i - 1], highs[i - 1]
            broken = any(closes[j] < ob_lo for j in range(i + 1, len(bars)))
            if not broken:
                ob_raw.append({
                    "kind": "BULL_OB",
                    "low": round(ob_lo, digits),
                    "high": round(ob_hi, digits),
                    "t_start": int(ts_list[i - 1] // 1000),
                })
        # Bearish displacement candle preceded by bullish candle
        elif closes[i] < opens[i] and closes[i - 1] > opens[i - 1]:
            ob_lo, ob_hi = lows[i - 1], highs[i - 1]
            broken = any(closes[j] > ob_hi for j in range(i + 1, len(bars)))
            if not broken:
                ob_raw.append({
                    "kind": "BEAR_OB",
                    "low": round(ob_lo, digits),
                    "high": round(ob_hi, digits),
                    "t_start": int(ts_list[i - 1] // 1000),
                })
    ob_out = sorted(ob_raw, key=lambda z: abs(0.5 * (z["low"] + z["high"]) - cur_close))[:4]

    # 4. Dealing range + 50% equilibrium + Fib OTE (0.618 - 0.786)
    eq_50 = (last.range_high + last.range_low) * 0.5
    rng_span = max(0.0, last.range_high - last.range_low)
    dealing_range = {
        "high": round(last.range_high, digits),
        "low": round(last.range_low, digits),
        "eq_50": round(eq_50, digits),
        "range_pos": round(last.range_pos, 3),
        "zone": last.range_zone,
        "is_mid_range": bool(last.is_mid_range),
    }
    fib_ote: dict[str, Any] | None = None
    if rng_span > 1e-9:
        ote_dir = 1 if last.struct_bias >= 0 else -1
        if ote_dir == 1:
            ote_618 = last.range_high - 0.618 * rng_span
            ote_786 = last.range_high - 0.786 * rng_span
        else:
            ote_618 = last.range_low + 0.618 * rng_span
            ote_786 = last.range_low + 0.786 * rng_span
        fib_ote = {
            "direction": ote_dir,
            "swing_high": round(last.range_high, digits),
            "swing_low": round(last.range_low, digits),
            "fib_50": round(eq_50, digits),
            "ote_618": round(ote_618, digits),
            "ote_786": round(ote_786, digits),
        }

    # 5. Unmitigated liquidity targets (Lower-1 / Upper-3 pools — expanded depth)
    liq_out: list[dict[str, Any]] = []
    for p in analyzer.unmitigated_highs[-6:]:
        liq_out.append({
            "kind": "UPPER_3_POOL",
            "label": f"3H Target @ {round(p.price, digits)}",
            "price": round(p.price, digits),
            "time": int(p.ts_ms // 1000),
        })
    for p in analyzer.unmitigated_lows[-6:]:
        liq_out.append({
            "kind": "LOWER_1_POOL",
            "label": f"1L Target @ {round(p.price, digits)}",
            "price": round(p.price, digits),
            "time": int(p.ts_ms // 1000),
        })

    # 6. Recent stop-hunt / sweep candles (last 180 bars, keep 12)
    sweeps_out: list[dict[str, Any]] = []
    for i in range(max(0, len(bars) - 180), len(bars)):
        sp = snaps[i]
        if sp.wick_sweep_dir != 0:
            sweeps_out.append({
                "time": int(bars[i].ts_ms // 1000),
                "direction": sp.wick_sweep_dir,
                "price": round(bars[i].low if sp.wick_sweep_dir == 1 else bars[i].high, digits),
                "label": "SSL SWEEP" if sp.wick_sweep_dir == 1 else "BSL SWEEP",
            })
    sweeps_out = sweeps_out[-12:]

    bias_lbl = "BULLISH" if last.struct_bias == 1 else ("BEARISH" if last.struct_bias == -1 else "NEUTRAL")
    v5_state = last_v5.structure_state if last_v5 is not None else "RANGING"
    v5_tl_brk = int(last_v5.trendline_break_dir) if last_v5 is not None else 0
    v5_choch = int(last_v5.choch_dir) if last_v5 is not None else 0
    v5_imm_res = round(last_v5.zones.immediate_resistance, digits) if (last_v5 is not None and last_v5.zones.immediate_resistance > 0) else 0.0
    v5_imm_sup = round(last_v5.zones.immediate_support, digits) if (last_v5 is not None and last_v5.zones.immediate_support > 0) else 0.0

    return {
        "symbol": sym_u,
        "timeframe": timeframe,
        "available": True,
        "bars_analyzed": len(bars),
        "as_of_ts": int(bars[-1].ts_ms // 1000),
        "legs_1234": legs_out,
        "flags": flags_out,
        "sr_zones": sr_out,
        "fvg_zones": fvg_out,
        "order_blocks": ob_out,
        "fib_ote": fib_ote,
        "dealing_range": dealing_range,
        "liquidity_targets": liq_out,
        "sweeps": sweeps_out,
        "trendlines": trendlines_out,
        "structure_breaks": breaks_out,
        "armed_setup": armed_setup,
        "summary": {
            "bias": bias_lbl,
            "range_zone": last.range_zone,
            "is_mid_range": bool(last.is_mid_range),
            "range_pos": round(last.range_pos, 3),
            "struct_leg_num": int(last.struct_leg_num),
            "magnetic_target_price": round(last.magnetic_target_price, digits) if last.magnetic_target_price > 0 else 0.0,
            "magnetic_target_kind": last.magnetic_target_kind,
            "room_to_target_atr": round(last.room_to_target_atr, 2),
            "safe_sl_long": round(last.safe_sl_long, digits),
            "safe_sl_short": round(last.safe_sl_short, digits),
            "structure_state": v5_state,
            "trendline_break_dir": v5_tl_brk,
            "choch_dir": v5_choch,
            "immediate_res": v5_imm_res,
            "immediate_sup": v5_imm_sup,
            "fvg_count": len(fvg_out),
            "ob_count": len(ob_out),
        },
    }
