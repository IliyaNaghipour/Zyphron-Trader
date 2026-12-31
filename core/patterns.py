"""1-2-3 Pattern detector and isolated Flag detector (Pine lines 1195-1321)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(slots=True)
class Pattern123Update:
    bull_123: bool = False
    bear_123: bool = False
    bp3: Optional[float] = None
    sp3: Optional[float] = None


class Pattern123Detector:
    """Ports Pine 1-2-3 state machine.

    PARITY_5_2: resets stage 4/5 on the next bar, p1_bar = confirm bar_idx.
    CORE_5_3: separates pivot_bar = bar_idx - fractal_len from confirm_bar = bar_idx,
    and resets stage 4/5 immediately without losing 1 bar.
    """

    def __init__(self, fractal_len: int = 2, max_age: int = 30, mode: str = "CORE_5_3") -> None:
        self.fractal_len = fractal_len
        self.max_age = max_age
        self.mode = mode

        self.b_p1: Optional[float] = None
        self.b_p2: Optional[float] = None
        self.b_p3: Optional[float] = None
        self.b_stage: int = 0
        self.b_p1_bar: Optional[int] = None

        self.s_p1: Optional[float] = None
        self.s_p2: Optional[float] = None
        self.s_p3: Optional[float] = None
        self.s_stage: int = 0
        self.s_p1_bar: Optional[int] = None

    def _reset_bull(self) -> None:
        self.b_stage = 0
        self.b_p1 = self.b_p2 = self.b_p3 = None
        self.b_p1_bar = None

    def _reset_bear(self) -> None:
        self.s_stage = 0
        self.s_p1 = self.s_p2 = self.s_p3 = None
        self.s_p1_bar = None

    def update(self, bar_idx: int, ph: Optional[float], pl: Optional[float], close: float) -> Pattern123Update:
        p1_ref = bar_idx if self.mode == "PARITY_5_2" else max(0, bar_idx - self.fractal_len)
        bull_evt = False
        bear_evt = False

        # Bullish 1-2-3
        if self.b_stage != 0 and self.b_p1_bar is not None and (bar_idx - self.b_p1_bar) > self.max_age:
            self.b_stage = 5
        if self.b_stage == 0:
            if pl is not None:
                self.b_p1 = pl
                self.b_p1_bar = p1_ref
                self.b_stage = 1
        elif self.b_stage == 1:
            assert self.b_p1 is not None
            if ph is not None and ph > self.b_p1:
                self.b_p2 = ph
                self.b_stage = 2
            elif pl is not None and pl < self.b_p1:
                self.b_p1 = pl
                self.b_p1_bar = p1_ref
        elif self.b_stage == 2:
            assert self.b_p1 is not None and self.b_p2 is not None
            if pl is not None and pl > self.b_p1 and pl < self.b_p2:
                self.b_p3 = pl
                self.b_stage = 3
            elif ph is not None and ph > self.b_p2:
                self.b_p2 = ph
            elif (pl is not None and pl <= self.b_p1) or close < self.b_p1:
                self.b_stage = 5
        elif self.b_stage == 3:
            assert self.b_p1 is not None and self.b_p2 is not None
            if close > self.b_p2:
                bull_evt = True
                self.b_stage = 4
            elif (pl is not None and pl < self.b_p1) or close < self.b_p1:
                self.b_stage = 5
        elif self.b_stage in (4, 5):
            self._reset_bull()

        bp3_out = self.b_p3
        if self.mode == "CORE_5_3" and self.b_stage in (4, 5):
            self._reset_bull()

        # Bearish 1-2-3
        if self.s_stage != 0 and self.s_p1_bar is not None and (bar_idx - self.s_p1_bar) > self.max_age:
            self.s_stage = 5
        if self.s_stage == 0:
            if ph is not None:
                self.s_p1 = ph
                self.s_p1_bar = p1_ref
                self.s_stage = 1
        elif self.s_stage == 1:
            assert self.s_p1 is not None
            if pl is not None and pl < self.s_p1:
                self.s_p2 = pl
                self.s_stage = 2
            elif ph is not None and ph > self.s_p1:
                self.s_p1 = ph
                self.s_p1_bar = p1_ref
        elif self.s_stage == 2:
            assert self.s_p1 is not None and self.s_p2 is not None
            if ph is not None and ph < self.s_p1 and ph > self.s_p2:
                self.s_p3 = ph
                self.s_stage = 3
            elif pl is not None and pl < self.s_p2:
                self.s_p2 = pl
            elif (ph is not None and ph >= self.s_p1) or close > self.s_p1:
                self.s_stage = 5
        elif self.s_stage == 3:
            assert self.s_p1 is not None and self.s_p2 is not None
            if close < self.s_p2:
                bear_evt = True
                self.s_stage = 4
            elif (ph is not None and ph > self.s_p1) or close > self.s_p1:
                self.s_stage = 5
        elif self.s_stage in (4, 5):
            self._reset_bear()

        sp3_out = self.s_p3
        if self.mode == "CORE_5_3" and self.s_stage in (4, 5):
            self._reset_bear()

        return Pattern123Update(
            bull_123=bull_evt,
            bear_123=bear_evt,
            bp3=bp3_out,
            sp3=sp3_out,
        )


@dataclass(slots=True)
class FlagSignal:
    bull_flag: bool = False
    bear_flag: bool = False
    pole_strength: float = 0.0
    retracement_pct: float = 0.0
    consolidation_bars: int = 0
    channel_top: float = 0.0
    channel_bottom: float = 0.0
    breakout_confirm: bool = False
    volume_confirm: bool = False
    pole_start_idx: int = 0
    pole_end_idx: int = 0
    channel_start_idx: int = 0
    channel_top_start: float = 0.0
    channel_top_end: float = 0.0
    channel_bot_start: float = 0.0
    channel_bot_end: float = 0.0
    channel_slope: float = 0.0


class FlagDetector:
    """Rewritten isolated Flag detector; trading stays locked until Phase 4 A/B approval."""

    def __init__(
        self,
        pole_atr: float = 1.5,
        max_ret: float = 0.5,
        min_cons_bars: int = 4,
        max_cons_bars: int = 12,
        flag_trade_enabled: bool = False,
    ) -> None:
        self.pole_atr = pole_atr
        self.max_ret = max_ret
        self.min_cons_bars = min_cons_bars
        self.max_cons_bars = max_cons_bars
        self.flag_trade_enabled = flag_trade_enabled

    def update(
        self,
        bar_idx: int,
        highs: list[float],
        lows: list[float],
        closes: list[float],
        volumes: list[float],
        atr_val: Optional[float],
    ) -> FlagSignal:
        if atr_val is None or atr_val <= 0 or bar_idx < self.min_cons_bars + 6:
            return FlagSignal()
        cons_bars = min(5, self.max_cons_bars)
        c_start = bar_idx - cons_bars
        pole_end = c_start - 1
        pole_start = max(0, pole_end - 5)
        pole_up = closes[pole_end] - closes[pole_start]
        pole_dn = closes[pole_start] - closes[pole_end]

        seg_hi = highs[c_start:bar_idx]
        seg_lo = lows[c_start:bar_idx]
        cons_hi = max(seg_hi)
        cons_lo = min(seg_lo)
        cons_rng = cons_hi - cons_lo

        # Sloped channel endpoints for chart auto-drawing (first half vs second half of consolidation)
        half = max(1, len(seg_hi) // 2)
        top_start = max(seg_hi[:half])
        top_end = max(seg_hi[half:]) if seg_hi[half:] else top_start
        bot_start = min(seg_lo[:half])
        bot_end = min(seg_lo[half:]) if seg_lo[half:] else bot_start
        slope = ((top_end + bot_end) * 0.5 - (top_start + bot_start) * 0.5) / max(1, cons_bars - 1)

        avg_vol = sum(volumes[max(0, bar_idx - 20):bar_idx]) / max(1, min(20, bar_idx))
        vol_ok = volumes[bar_idx] >= avg_vol if avg_vol > 0 else True

        if pole_up > atr_val * self.pole_atr and pole_up > 0:
            ret_pct = cons_rng / pole_up
            if ret_pct <= self.max_ret and closes[bar_idx] > cons_hi and closes[bar_idx - 1] <= cons_hi:
                return FlagSignal(
                    bull_flag=self.flag_trade_enabled,
                    pole_strength=pole_up / atr_val,
                    retracement_pct=ret_pct,
                    consolidation_bars=cons_bars,
                    channel_top=cons_hi,
                    channel_bottom=cons_lo,
                    breakout_confirm=True,
                    volume_confirm=vol_ok,
                    pole_start_idx=pole_start,
                    pole_end_idx=pole_end,
                    channel_start_idx=c_start,
                    channel_top_start=top_start,
                    channel_top_end=top_end,
                    channel_bot_start=bot_start,
                    channel_bot_end=bot_end,
                    channel_slope=slope,
                )

        if pole_dn > atr_val * self.pole_atr and pole_dn > 0:
            ret_pct = cons_rng / pole_dn
            if ret_pct <= self.max_ret and closes[bar_idx] < cons_lo and closes[bar_idx - 1] >= cons_lo:
                return FlagSignal(
                    bear_flag=self.flag_trade_enabled,
                    pole_strength=pole_dn / atr_val,
                    retracement_pct=ret_pct,
                    consolidation_bars=cons_bars,
                    channel_top=cons_hi,
                    channel_bottom=cons_lo,
                    breakout_confirm=True,
                    volume_confirm=vol_ok,
                    pole_start_idx=pole_start,
                    pole_end_idx=pole_end,
                    channel_start_idx=c_start,
                    channel_top_start=top_start,
                    channel_top_end=top_end,
                    channel_bot_start=bot_start,
                    channel_bot_end=bot_end,
                    channel_slope=slope,
                )

        return FlagSignal()
