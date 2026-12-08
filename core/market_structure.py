"""Market Structure engine: Swing lifecycle, BOS/CHoCH, Liquidity Sweep, EQH/EQL."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from core.models import SwingPoint, SwingState


@dataclass(slots=True)
class StructureUpdate:
    ph: Optional[float] = None
    pl: Optional[float] = None
    bos_up: bool = False
    bos_dn: bool = False
    choch_up: bool = False
    choch_dn: bool = False
    sweep_up: bool = False
    sweep_dn: bool = False
    struct_state: int = 0
    last_ph: Optional[float] = None
    last_pl: Optional[float] = None
    struct_up_recent: bool = False
    struct_dn_recent: bool = False
    sweep_up_recent: bool = False
    sweep_dn_recent: bool = False
    eqh_detected: bool = False
    eql_detected: bool = False


class MarketStructureEngine:
    """Ports Pine lines 817-929 with optional unified SwingPoint lifecycle and EQH/EQL."""

    def __init__(
        self,
        fractal_len: int = 2,
        struct_lookback: int = 5,
        sweep_lookback: int = 5,
        unified_lifecycle: bool = True,
        eq_tol_ticks: float = 2.0,
        tick_size: float = 0.01,
        max_swing_age: int = 200,
    ) -> None:
        self.fractal_len = fractal_len
        self.struct_lookback = struct_lookback
        self.sweep_lookback = sweep_lookback
        self.unified_lifecycle = unified_lifecycle
        self.eq_tol = eq_tol_ticks * tick_size
        self.max_swing_age = max_swing_age

        self.last_ph: Optional[float] = None
        self.prev_ph: Optional[float] = None
        self.last_pl: Optional[float] = None
        self.prev_pl: Optional[float] = None
        self.struct_state: int = 0
        self.swing_hi_broken: bool = False
        self.swing_lo_broken: bool = False
        self.swing_hi_swept: bool = False
        self.swing_lo_swept: bool = False

        self.last_struct_up_bar: Optional[int] = None
        self.last_struct_dn_bar: Optional[int] = None
        self.last_sweep_up_bar: Optional[int] = None
        self.last_sweep_dn_bar: Optional[int] = None

        self.swings: list[SwingPoint] = []

    def _pivot_high_at(self, bar_idx: int, highs: list[float]) -> Optional[float]:
        fl = self.fractal_len
        if bar_idx < 2 * fl:
            return None
        c = bar_idx - fl
        cand = highs[c]
        if all(cand >= highs[j] for j in range(c - fl, c)) and all(
            cand > highs[j] for j in range(c + 1, bar_idx + 1)
        ):
            return cand
        return None

    def _pivot_low_at(self, bar_idx: int, lows: list[float]) -> Optional[float]:
        fl = self.fractal_len
        if bar_idx < 2 * fl:
            return None
        c = bar_idx - fl
        cand = lows[c]
        if all(cand <= lows[j] for j in range(c - fl, c)) and all(
            cand < lows[j] for j in range(c + 1, bar_idx + 1)
        ):
            return cand
        return None

    def update(self, bar_idx: int, highs: list[float], lows: list[float], closes: list[float]) -> StructureUpdate:
        high = highs[bar_idx]
        low = lows[bar_idx]
        close = closes[bar_idx]

        ph = self._pivot_high_at(bar_idx, highs)
        pl = self._pivot_low_at(bar_idx, lows)

        eqh = False
        eql = False

        if ph is not None:
            self.prev_ph = self.last_ph
            self.last_ph = ph
            self.swing_hi_broken = False
            self.swing_hi_swept = False
            if self.unified_lifecycle:
                if self.prev_ph is not None and abs(ph - self.prev_ph) <= self.eq_tol:
                    eqh = True
                self.swings.append(SwingPoint(bar_idx - self.fractal_len, ph, True, SwingState.ACTIVE))

        if pl is not None:
            self.prev_pl = self.last_pl
            self.last_pl = pl
            self.swing_lo_broken = False
            self.swing_lo_swept = False
            if self.unified_lifecycle:
                if self.prev_pl is not None and abs(pl - self.prev_pl) <= self.eq_tol:
                    eql = True
                self.swings.append(SwingPoint(bar_idx - self.fractal_len, pl, False, SwingState.ACTIVE))

        bos_up = bos_dn = choch_up = choch_dn = sweep_up = sweep_dn = False

        if self.last_ph is not None and not self.swing_hi_broken and close > self.last_ph:
            self.swing_hi_broken = True
            if self.struct_state == -1:
                choch_up = True
            else:
                bos_up = True
            self.struct_state = 1

        if self.last_pl is not None and not self.swing_lo_broken and close < self.last_pl:
            self.swing_lo_broken = True
            if self.struct_state == 1:
                choch_dn = True
            else:
                bos_dn = True
            self.struct_state = -1

        if self.last_ph is not None and not self.swing_hi_swept and high > self.last_ph and close < self.last_ph:
            self.swing_hi_swept = True
            sweep_up = True

        if self.last_pl is not None and not self.swing_lo_swept and low < self.last_pl and close > self.last_pl:
            self.swing_lo_swept = True
            sweep_dn = True

        if self.unified_lifecycle and self.swings:
            kept: list[SwingPoint] = []
            for sp in self.swings:
                if bar_idx - sp.bar_idx > self.max_swing_age:
                    sp.state = SwingState.EXPIRED
                    continue
                if sp.is_high:
                    if close > sp.price:
                        sp.state = SwingState.BROKEN
                    elif high > sp.price and close < sp.price and sp.state == SwingState.ACTIVE:
                        sp.state = SwingState.SWEPT
                else:
                    if close < sp.price:
                        sp.state = SwingState.BROKEN
                    elif low < sp.price and close > sp.price and sp.state == SwingState.ACTIVE:
                        sp.state = SwingState.SWEPT
                if sp.state in (SwingState.ACTIVE, SwingState.SWEPT):
                    kept.append(sp)
            self.swings = kept

        if bos_up or choch_up:
            self.last_struct_up_bar = bar_idx
        if bos_dn or choch_dn:
            self.last_struct_dn_bar = bar_idx
        if sweep_up:
            self.last_sweep_up_bar = bar_idx
        if sweep_dn:
            self.last_sweep_dn_bar = bar_idx

        return StructureUpdate(
            ph=ph,
            pl=pl,
            bos_up=bos_up,
            bos_dn=bos_dn,
            choch_up=choch_up,
            choch_dn=choch_dn,
            sweep_up=sweep_up,
            sweep_dn=sweep_dn,
            struct_state=self.struct_state,
            last_ph=self.last_ph,
            last_pl=self.last_pl,
            struct_up_recent=self.last_struct_up_bar is not None and (bar_idx - self.last_struct_up_bar) <= self.struct_lookback,
            struct_dn_recent=self.last_struct_dn_bar is not None and (bar_idx - self.last_struct_dn_bar) <= self.struct_lookback,
            sweep_up_recent=self.last_sweep_up_bar is not None and (bar_idx - self.last_sweep_up_bar) <= self.sweep_lookback,
            sweep_dn_recent=self.last_sweep_dn_bar is not None and (bar_idx - self.last_sweep_dn_bar) <= self.sweep_lookback,
            eqh_detected=eqh,
            eql_detected=eql,
        )
