"""Pure-Python Auto-Breakeven (Risk-Free) & Trailing Stop position manager (zero external deps)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(slots=True)
class PositionAction:
    new_sl: Optional[float] = None
    close_half: bool = False
    close_ratio: float = 0.0
    reason: Optional[str] = None


def is_sl_at_risk_free(direction: int, entry: float, sl: float, min_be_buffer: float = 0.0) -> bool:
    """Shared Risk-Free check ensuring SL covers at least entry + min_be_buffer."""
    if entry <= 0 or sl <= 0 or direction not in (1, -1):
        return False
    buf = max(0.0, float(min_be_buffer))
    return (sl >= entry + buf - 1e-6) if direction == 1 else (sl <= entry - buf + 1e-6)


class PositionAutoManager:
    """Evaluates open positions on live ticks and proposes strict SL improvements (never widens SL)."""

    def __init__(self) -> None:
        self._initial_risk: dict[int, float] = {}
        self._mae_r: dict[int, float] = {}
        self._mfe_r: dict[int, float] = {}
        self._partial_done: set[int] = set()
        self._tp1_hit: set[int] = set()
        self._tp2_hit: set[int] = set()
        self._targets: dict[int, tuple[float, Optional[float], Optional[float]]] = {}

    def register_targets(
        self,
        pos_id: int,
        tp1_price: float,
        tp2_price: Optional[float] = None,
        tp3_price: Optional[float] = None,
    ) -> None:
        if tp1_price > 0:
            self._targets[pos_id] = (float(tp1_price), tp2_price, tp3_price)

    def register_or_get_risk(self, pos_id: int, entry: float, sl: float) -> float:
        if pos_id not in self._initial_risk and sl > 0 and entry > 0:
            dist = abs(entry - sl)
            if dist > 0:
                self._initial_risk[pos_id] = dist
        return self._initial_risk.get(pos_id, abs(entry - sl) if sl > 0 else 0.0)

    def clear_closed(self, active_ids: set[int]) -> None:
        for pid in list(self._initial_risk.keys()):
            if pid not in active_ids:
                del self._initial_risk[pid]
                self._partial_done.discard(pid)
                self._tp1_hit.discard(pid)
                self._tp2_hit.discard(pid)
                self._targets.pop(pid, None)

    def pop_excursion(self, pos_id: int) -> tuple[float, float]:
        mae = round(self._mae_r.pop(pos_id, 0.0), 3)
        mfe = round(self._mfe_r.pop(pos_id, 0.0), 3)
        self._initial_risk.pop(pos_id, None)
        self._partial_done.discard(pid := pos_id)
        self._tp1_hit.discard(pid)
        self._tp2_hit.discard(pid)
        self._targets.pop(pid, None)
        return (mae, mfe)

    def evaluate_position_v2(
        self,
        pos_id: int,
        entry: float,
        sl: float,
        tp: Optional[float],
        direction: int,
        current_price: float,
        volume_cents: int = 100,
        min_volume: int = 100,
        atr: float = 0.0,
        swing_level: Optional[float] = None,
        be_buffer: float = 0.0,
        auto_be: bool = True,
        trailing: bool = False,
        partial_tp1: bool = True,
        tp1_price: Optional[float] = None,
        tp2_price: Optional[float] = None,
        tp3_price: Optional[float] = None,
        min_be_r: float = 1.0,
        partial_close_ratio: float = 0.40,
        is_split_leg: bool = False,
        step_lock_trigger_r: float = 0.0,
        step_lock_sl_r: float = 0.50,
    ) -> PositionAction:
        if entry <= 0 or current_price <= 0 or direction not in (1, -1):
            return PositionAction()
        init_risk = self.register_or_get_risk(pos_id, entry, sl)
        if init_risk <= 0:
            return PositionAction()

        r_now = ((current_price - entry) * direction) / init_risk
        if r_now < self._mae_r.get(pos_id, 0.0):
            self._mae_r[pos_id] = r_now
        if r_now > self._mfe_r.get(pos_id, 0.0):
            self._mfe_r[pos_id] = r_now

        stored = self._targets.get(pos_id)
        eff_tp1 = float(tp1_price) if (tp1_price is not None and tp1_price > 0) else (stored[0] if stored else entry + direction * init_risk * 1.5)
        eff_tp2 = float(tp2_price) if (tp2_price is not None and tp2_price > 0) else (stored[1] if (stored and stored[1]) else entry + direction * init_risk * 2.5)

        if (direction == 1 and current_price >= eff_tp1) or (direction == -1 and current_price <= eff_tp1):
            self._tp1_hit.add(pos_id)
        if eff_tp2 > 0 and ((direction == 1 and current_price >= eff_tp2) or (direction == -1 and current_price <= eff_tp2)):
            self._tp2_hit.add(pos_id)

        tp1_reached = pos_id in self._tp1_hit
        tp2_reached = pos_id in self._tp2_hit
        be_r_gate = max(0.5, float(min_be_r))
        # Match backtest parity: BE activates as soon as r_now >= min_be_r OR TP1 is reached.
        be_eligible = (r_now >= be_r_gate) or tp1_reached

        close_half = False
        close_ratio = 0.0
        eff_ratio = max(0.0, min(0.85, float(partial_close_ratio)))
        if (
            partial_tp1
            and not is_split_leg
            and eff_ratio > 0.0
            and tp1_reached
            and be_eligible
            and pos_id not in self._partial_done
            and min_volume > 0
            and volume_cents >= 2 * min_volume
        ):
            max_closable_ratio = max(0.0, (volume_cents - min_volume) / float(volume_cents))
            adj_ratio = min(eff_ratio, max_closable_ratio)
            if adj_ratio > 0.0 and int(volume_cents * adj_ratio) >= min_volume:
                self._partial_done.add(pos_id)
                close_ratio = round(adj_ratio, 4)
                close_half = True

        new_sl: Optional[float] = None
        reason: Optional[str] = "PARTIAL_TP1" if close_half else None

        # Structural swing buffer prevents stop-hunt wicks during trailing
        wick_buf = max(0.0, atr * 0.25) if atr > 0 else 0.0

        # Only move SL AFTER min_be_r / TP1 is reached (prevents premature 0.14R BE wick-outs)
        if tp2_reached and r_now >= max(be_r_gate, 1.5):
            lock_floor_r = round(entry + direction * init_risk * max(1.0, be_r_gate), 5)
            lock_floor = round(eff_tp1, 5)
            if direction == 1:
                lock_floor = max(lock_floor, lock_floor_r)
            else:
                lock_floor = min(lock_floor, lock_floor_r)
            cand = lock_floor
            if trailing:
                trail_d = max(atr * 1.25, init_risk * 0.75) if atr > 0 else init_risk * 0.85
                trail_cand = round(current_price - direction * trail_d, 5)
                if swing_level is not None and swing_level > 0:
                    sw_buf = float(swing_level) - direction * wick_buf
                    if direction == 1 and sw_buf > lock_floor and sw_buf < current_price:
                        trail_cand = max(trail_cand, round(sw_buf, 5))
                    elif direction == -1 and sw_buf < lock_floor and sw_buf > current_price:
                        trail_cand = min(trail_cand, round(sw_buf, 5))
                if direction == 1:
                    cand = max(lock_floor, trail_cand)
                else:
                    cand = min(lock_floor, trail_cand)
            is_better_long = direction == 1 and cand > entry and (sl <= 0 or cand > sl + 1e-6)
            is_better_short = direction == -1 and cand < entry and (sl <= 0 or cand < sl - 1e-6)
            if is_better_long or is_better_short:
                new_sl = cand
                reason = "TP2_LOCK_TP1"

        # Single-leg step-lock: protect profit at +step_lock_sl_r once r_now >= step_lock_trigger_r
        is_single_leg_non_partial = (not partial_tp1) or is_split_leg or (min_volume > 0 and volume_cents < 2 * min_volume)
        if (
            new_sl is None
            and not tp2_reached
            and is_single_leg_non_partial
            and float(step_lock_trigger_r) > 0.0
            and r_now >= float(step_lock_trigger_r)
        ):
            step_sl = round(entry + direction * init_risk * max(0.05, float(step_lock_sl_r)), 5)
            is_better_step_long = direction == 1 and step_sl > entry and (sl <= 0 or step_sl > sl + 1e-6)
            is_better_step_short = direction == -1 and step_sl < entry and (sl <= 0 or step_sl < sl - 1e-6)
            if is_better_step_long or is_better_step_short:
                new_sl = step_sl
                reason = "STEP_LOCK_PROFIT"

        if new_sl is None and be_eligible:
            if auto_be:
                be_target = round(entry + direction * max(0.0, be_buffer), 5)
                needs_be_long = direction == 1 and (sl <= 0 or sl < be_target - 1e-6)
                needs_be_short = direction == -1 and (sl <= 0 or sl > be_target + 1e-6)
                if needs_be_long or needs_be_short:
                    new_sl = be_target
                    reason = "PARTIAL_TP1+RISK_FREE" if close_half else "TP1_RISK_FREE"
            if trailing and r_now >= max(1.35, be_r_gate + 0.35):
                trail_d = max(atr * 1.25, init_risk * 0.75) if atr > 0 else init_risk * 0.85
                cand = round(current_price - direction * trail_d, 5)
                if swing_level is not None and swing_level > 0:
                    sw_buf = float(swing_level) - direction * wick_buf
                    if direction == 1 and sw_buf > entry and sw_buf < current_price:
                        cand = max(cand, round(sw_buf, 5))
                    elif direction == -1 and sw_buf < entry and sw_buf > current_price:
                        cand = min(cand, round(sw_buf, 5))
                base_cmp = new_sl if new_sl is not None else sl
                is_better_long = direction == 1 and cand > entry and (base_cmp <= 0 or cand > base_cmp + 1e-6)
                is_better_short = direction == -1 and cand < entry and (base_cmp <= 0 or cand < base_cmp - 1e-6)
                if is_better_long or is_better_short:
                    new_sl = cand
                    reason = "PARTIAL_TP1+TRAILING" if close_half else "TRAILING_SL"
        elif new_sl is not None and trailing and r_now >= max(1.35, be_r_gate + 0.35):
            trail_d = max(atr * 1.25, init_risk * 0.75) if atr > 0 else init_risk * 0.85
            cand = round(current_price - direction * trail_d, 5)
            if swing_level is not None and swing_level > 0:
                sw_buf = float(swing_level) - direction * wick_buf
                if direction == 1 and sw_buf > entry and sw_buf < current_price:
                    cand = max(cand, round(sw_buf, 5))
                elif direction == -1 and sw_buf < entry and sw_buf > current_price:
                    cand = min(cand, round(sw_buf, 5))
            is_better_long = direction == 1 and cand > new_sl + 1e-6
            is_better_short = direction == -1 and cand < new_sl - 1e-6
            if is_better_long or is_better_short:
                new_sl = cand
                reason = "PARTIAL_TP1+TRAILING" if close_half else "TRAILING_SL"

        return PositionAction(new_sl=new_sl, close_half=close_half, close_ratio=close_ratio, reason=reason)

    def evaluate_position(
        self,
        pos_id: int,
        entry: float,
        sl: float,
        tp: Optional[float],
        direction: int,
        current_price: float,
        auto_be: bool = True,
        trailing: bool = False,
        trail_dist: float = 0.0,
    ) -> tuple[Optional[float], Optional[str]]:
        if entry <= 0 or current_price <= 0 or direction not in (1, -1):
            return (None, None)
        init_risk = self.register_or_get_risk(pos_id, entry, sl)
        if init_risk <= 0:
            return (None, None)

        r_now = ((current_price - entry) * direction) / init_risk
        prev_mae = self._mae_r.get(pos_id, 0.0)
        prev_mfe = self._mfe_r.get(pos_id, 0.0)
        if r_now < prev_mae:
            self._mae_r[pos_id] = r_now
        if r_now > prev_mfe:
            self._mfe_r[pos_id] = r_now

        # 1. Trailing Stop (>= 1.5R) — only strictly improves SL
        if trailing and r_now >= 1.5 and trail_dist > 0:
            cand = round(current_price - direction * trail_dist, 5)
            is_better_long = direction == 1 and cand > entry and (sl <= 0 or cand > sl + 1e-6)
            is_better_short = direction == -1 and cand < entry and (sl <= 0 or cand < sl - 1e-6)
            if is_better_long or is_better_short:
                return (cand, "TRAILING_SL")

        # 2. Auto-Breakeven / Risk-Free (>= 1.0R)
        if auto_be and r_now >= 1.0:
            needs_be_long = direction == 1 and (sl <= 0 or sl < entry - 1e-6)
            needs_be_short = direction == -1 and (sl <= 0 or sl > entry + 1e-6)
            if needs_be_long or needs_be_short:
                return (round(entry, 5), "AUTO_BE")

        return (None, None)
