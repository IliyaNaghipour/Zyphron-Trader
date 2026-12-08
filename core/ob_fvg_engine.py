"""Order Block & Fair Value Gap lifecycle and scoring engine (Pine lines 930-1193)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from core.market_structure import StructureUpdate
from core.models import FVGZone, OBZone, ZoneState


@dataclass(slots=True)
class OBTouch:
    zone_id: str
    top: float
    bottom: float
    score: float


@dataclass(slots=True)
class ZoneUpdate:
    ob_bull_touch: Optional[OBTouch] = None
    ob_bear_touch: Optional[OBTouch] = None
    fvg_bull_new: bool = False
    fvg_bear_new: bool = False
    best_ob_score: Optional[float] = None


def _overlap(c_low: float, c_high: float, z_bot: float, z_top: float) -> bool:
    return c_low <= z_top and c_high >= z_bot


def _last_opp(direction: int, bar_idx: int, opens: list[float], closes: list[float], lookback: int) -> Optional[int]:
    max_i = min(lookback, bar_idx)
    for i in range(1, max_i + 1):
        c = closes[bar_idx - i]
        o = opens[bar_idx - i]
        if (direction == 1 and c < o) or (direction == -1 and c > o):
            return i
    return None


def compute_ob_base_score(
    disp: float,
    htf_pts: int,
    struct_ok: bool,
    sweep_ok: bool,
    fvg_ok: bool,
    atr_val: float,
    sess_bonus: float,
) -> float:
    s = float(htf_pts)
    s += min(disp / atr_val, 3.0) / 3.0 * 20.0 if atr_val > 0 else 0.0
    s += 15.0 if struct_ok else 0.0
    s += 10.0 if sweep_ok else 0.0
    s += 15.0 if fvg_ok else 0.0
    s += sess_bonus
    return min(s, 90.0)


def compute_fresh_score(age_bars: int, max_age: int) -> float:
    return 10.0 * max(0.0, 1.0 - age_bars / max_age) if max_age > 0 else 0.0


@dataclass(slots=True)
class _OBInternal:
    zone: OBZone
    base_score: float
    touched: bool = False
    in_zone: bool = False


class OBFVGEngine:
    def __init__(
        self,
        ob_lookback: int = 20,
        ob_disp_atr: float = 1.0,
        ob_max_total: int = 6,
        ob_max_age: int = 200,
        min_ob_score: float = 55.0,
        ob_only_htf: bool = True,
        ob_first_touch_only: bool = False,
        fvg_max_total: int = 6,
        fvg_max_age: int = 200,
        legacy_allow_birth_bar_touch: bool = False,
        fvg_monotonic_fill: bool = True,
        ob_include_same_bar_fvg: bool = False,
    ) -> None:
        self.ob_lookback = ob_lookback
        self.ob_disp_atr = ob_disp_atr
        self.ob_max_total = ob_max_total
        self.ob_max_age = ob_max_age
        self.min_ob_score = min_ob_score
        self.ob_only_htf = ob_only_htf
        self.ob_first_touch_only = ob_first_touch_only
        self.fvg_max_total = fvg_max_total
        self.fvg_max_age = fvg_max_age
        self.legacy_allow_birth_bar_touch = legacy_allow_birth_bar_touch
        self.fvg_monotonic_fill = fvg_monotonic_fill
        self.ob_include_same_bar_fvg = ob_include_same_bar_fvg

        self.ob_zones: list[_OBInternal] = []
        self.fvg_zones: list[FVGZone] = []
        self._ob_next_id = 1
        self._fvg_next_id = 1

    def _eval_fvg(
        self,
        bar_idx: int,
        opens: list[float],
        highs: list[float],
        lows: list[float],
        closes: list[float],
    ) -> tuple[bool, bool]:
        fvg_bull_evt = False
        fvg_bear_evt = False
        if bar_idx >= 2:
            o, h, l, c = opens[bar_idx], highs[bar_idx], lows[bar_idx], closes[bar_idx]
            if l > highs[bar_idx - 2] and c > o:
                top = max(l, highs[bar_idx - 2])
                bot = min(l, highs[bar_idx - 2])
                self.fvg_zones.append(
                    FVGZone(f"FVG-{self._fvg_next_id}", 1, top, bot, bar_idx - 2, 0.0, ZoneState.CREATED)
                )
                self._fvg_next_id += 1
                fvg_bull_evt = True
                while len(self.fvg_zones) > self.fvg_max_total:
                    self.fvg_zones.pop(0)
            if h < lows[bar_idx - 2] and c < o:
                top = max(lows[bar_idx - 2], h)
                bot = min(lows[bar_idx - 2], h)
                self.fvg_zones.append(
                    FVGZone(f"FVG-{self._fvg_next_id}", -1, top, bot, bar_idx - 2, 0.0, ZoneState.CREATED)
                )
                self._fvg_next_id += 1
                fvg_bear_evt = True
                while len(self.fvg_zones) > self.fvg_max_total:
                    self.fvg_zones.pop(0)

        h, l, c = highs[bar_idx], lows[bar_idx], closes[bar_idx]
        for i in range(len(self.fvg_zones) - 1, -1, -1):
            z = self.fvg_zones[i]
            if bar_idx - z.created_bar > self.fvg_max_age:
                z.state = ZoneState.EXPIRED
                self.fvg_zones.pop(i)
                continue
            gap_size = z.top - z.bottom
            if z.direction == 1:
                entered = max(0.0, z.top - l)
                cur_fill = min(entered / gap_size, 1.0) if gap_size > 0 else 0.0
                z.fill_pct = max(z.fill_pct, cur_fill) if self.fvg_monotonic_fill else cur_fill
                if l < z.top and c > z.bottom:
                    z.state = ZoneState.MITIGATED
                elif z.state == ZoneState.CREATED:
                    z.state = ZoneState.ACTIVE
                if l <= z.bottom or c < z.bottom:
                    z.state = ZoneState.INVALIDATED
                    self.fvg_zones.pop(i)
                    continue
            else:
                entered = max(0.0, h - z.bottom)
                cur_fill = min(entered / gap_size, 1.0) if gap_size > 0 else 0.0
                z.fill_pct = max(z.fill_pct, cur_fill) if self.fvg_monotonic_fill else cur_fill
                if h > z.bottom and c < z.top:
                    z.state = ZoneState.MITIGATED
                elif z.state == ZoneState.CREATED:
                    z.state = ZoneState.ACTIVE
                if h >= z.top or c > z.top:
                    z.state = ZoneState.INVALIDATED
                    self.fvg_zones.pop(i)
                    continue
        return fvg_bull_evt, fvg_bear_evt

    def _eval_ob(
        self,
        bar_idx: int,
        opens: list[float],
        highs: list[float],
        lows: list[float],
        closes: list[float],
        atr_val: Optional[float],
        htf_trend: int,
        struct: StructureUpdate,
        sess_bonus: float,
    ) -> tuple[Optional[OBTouch], Optional[OBTouch], Optional[float]]:
        atr_ok = atr_val is not None and atr_val > 0
        if atr_ok and bar_idx >= 1:
            assert atr_val is not None
            o, h, l, c = opens[bar_idx], highs[bar_idx], lows[bar_idx], closes[bar_idx]
            bull_disp = c > o and (c - o) > atr_val * self.ob_disp_atr and c > highs[bar_idx - 1]
            bear_disp = c < o and (o - c) > atr_val * self.ob_disp_atr and c < lows[bar_idx - 1]
            bull_allowed = (not self.ob_only_htf) or (htf_trend == 1)
            bear_allowed = (not self.ob_only_htf) or (htf_trend == -1)

            for direction, disp_ok, allowed, disp_sz, htf_match, st_ok, sw_ok in (
                (1, bull_disp, bull_allowed, c - o, 1, struct.struct_up_recent, struct.sweep_dn_recent),
                (-1, bear_disp, bear_allowed, o - c, -1, struct.struct_dn_recent, struct.sweep_up_recent),
            ):
                if not (disp_ok and allowed):
                    continue
                bi = _last_opp(direction, bar_idx, opens, closes, self.ob_lookback)
                if bi is None:
                    continue
                target_bar = bar_idx - bi
                if any(ob.zone.created_bar == target_bar for ob in self.ob_zones):
                    continue
                top = highs[target_bar]
                bot = lows[target_bar]
                fvg_conf = any(
                    fz.direction == direction and _overlap(bot, top, fz.bottom, fz.top)
                    for fz in self.fvg_zones
                )
                htf_pts = 25 if htf_trend == htf_match else (10 if htf_trend == 0 else 0)
                base_sc = compute_ob_base_score(disp_sz, htf_pts, st_ok, sw_ok, fvg_conf, atr_val, sess_bonus)
                zone = OBZone(
                    zone_id=f"OB-{self._ob_next_id}",
                    direction=direction,
                    top=top,
                    bottom=bot,
                    created_bar=target_bar,
                    score=base_sc + compute_fresh_score(bi, self.ob_max_age),
                    state=ZoneState.ACTIVE,
                )
                self._ob_next_id += 1
                self.ob_zones.append(_OBInternal(zone=zone, base_score=base_sc))
                while len(self.ob_zones) > self.ob_max_total:
                    self.ob_zones.pop(0)

        bull_touch: Optional[OBTouch] = None
        bear_touch: Optional[OBTouch] = None
        best_score: Optional[float] = None
        h, l, c = highs[bar_idx], lows[bar_idx], closes[bar_idx]

        for i in range(len(self.ob_zones) - 1, -1, -1):
            ob = self.ob_zones[i]
            z = ob.zone
            age = bar_idx - z.created_bar
            if age > self.ob_max_age:
                z.state = ZoneState.EXPIRED
                self.ob_zones.pop(i)
                continue
            z.score = ob.base_score + compute_fresh_score(age, self.ob_max_age)
            invalid_now = c < z.bottom if z.direction == 1 else c > z.top
            if invalid_now:
                z.state = ZoneState.INVALIDATED
                self.ob_zones.pop(i)
                continue

            allow_touch = self.legacy_allow_birth_bar_touch or (bar_idx > z.created_bar)
            if allow_touch and _overlap(l, h, z.bottom, z.top):
                if not ob.in_zone and (not self.ob_first_touch_only or not ob.touched):
                    ob.in_zone = True
                    ob.touched = True
                    z.state = ZoneState.MITIGATED
                    z.retest_count += 1
                    touch = OBTouch(z.zone_id, z.top, z.bottom, z.score)
                    if z.direction == 1:
                        if bull_touch is None or z.score > bull_touch.score:
                            bull_touch = touch
                    else:
                        if bear_touch is None or z.score > bear_touch.score:
                            bear_touch = touch
            elif not _overlap(l, h, z.bottom, z.top):
                ob.in_zone = False

            if z.score >= self.min_ob_score and (best_score is None or z.score > best_score):
                best_score = z.score

        return bull_touch, bear_touch, best_score

    def update(
        self,
        bar_idx: int,
        opens: list[float],
        highs: list[float],
        lows: list[float],
        closes: list[float],
        atr_val: Optional[float],
        htf_trend: int,
        struct: StructureUpdate,
        sess_bonus: float,
    ) -> ZoneUpdate:
        if self.ob_include_same_bar_fvg:
            f_bull, f_bear = self._eval_fvg(bar_idx, opens, highs, lows, closes)
            b_touch, r_touch, best = self._eval_ob(
                bar_idx, opens, highs, lows, closes, atr_val, htf_trend, struct, sess_bonus
            )
        else:
            b_touch, r_touch, best = self._eval_ob(
                bar_idx, opens, highs, lows, closes, atr_val, htf_trend, struct, sess_bonus
            )
            f_bull, f_bear = self._eval_fvg(bar_idx, opens, highs, lows, closes)

        return ZoneUpdate(
            ob_bull_touch=b_touch,
            ob_bear_touch=r_touch,
            fvg_bull_new=f_bull,
            fvg_bear_new=f_bear,
            best_ob_score=best,
        )
