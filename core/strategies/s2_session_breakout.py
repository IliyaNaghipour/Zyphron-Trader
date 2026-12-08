"""S2_SESSION: Generalized Session Range Breakout (ASIA_TO_LONDON & LONDON_TO_NY) with Judas Filter."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Optional

from core.models import Bar, Signal
from core.sessions import S2_VARIANTS, entry_window, range_window
from core.strategies.base import BaseStrategy


@dataclass(slots=True)
class _VariantState:
    day: Optional[date] = None
    range_hi: Optional[float] = None
    range_lo: Optional[float] = None
    breakout_dir: int = 0       # 1 or -1 after M5 close outside
    retest_seen: bool = False
    retest_extreme: Optional[float] = None
    traded_today: bool = False
    judas_invalidated_dirs: set[int] = field(default_factory=set)

    def reset_for_day(self, d: date) -> None:
        self.day = d
        self.range_hi = None
        self.range_lo = None
        self.breakout_dir = 0
        self.retest_seen = False
        self.retest_extreme = None
        self.traded_today = False
        self.judas_invalidated_dirs.clear()


class S2SessionBreakoutStrategy(BaseStrategy):
    strategy_id = "S2_SESSION"

    def __init__(
        self,
        symbol: str = "XAUUSD",
        variants: tuple[str, ...] = ("ASIA_TO_LONDON", "LONDON_TO_NY"),
        tick_size: float = 0.01,
    ) -> None:
        self.symbol = symbol
        self.variants = variants
        self.tick_size = tick_size
        self._states: dict[str, _VariantState] = {v: _VariantState() for v in variants}

    def on_bar(
        self,
        bar: Bar,
        htf_trend: int = 0,
        spread: float = 0.20,
        median_spread: float = 0.20,
        news_blackout: bool = False,
        open_pos_dir: int = 0,
    ) -> Optional[Signal]:
        """Process a closed M5 bar. Sets meta['judas_exit']=True if an open trade must exit immediately."""
        ts = datetime.fromtimestamp(bar.ts_ms / 1000.0, tz=timezone.utc)
        d = ts.date()

        for v in self.variants:
            st = self._states[v]
            if st.day != d:
                st.reset_for_day(d)

            r_start, r_end = range_window(v, d)
            if r_start <= ts < r_end:
                st.range_hi = bar.high if st.range_hi is None else max(st.range_hi, bar.high)
                st.range_lo = bar.low if st.range_lo is None else min(st.range_lo, bar.low)
                continue

            if st.range_hi is None or st.range_lo is None:
                continue

            # Judas Swing check: M5 close back inside range invalidates that direction for the day
            if st.breakout_dir != 0 and st.range_lo <= bar.close <= st.range_hi:
                st.judas_invalidated_dirs.add(st.breakout_dir)
                bad_dir = st.breakout_dir
                st.breakout_dir = 0
                st.retest_seen = False
                st.retest_extreme = None
                if open_pos_dir == bad_dir:
                    return Signal(
                        strategy_id=self.strategy_id,
                        symbol=self.symbol,
                        direction=-bad_dir,
                        setup_source=S2_VARIANTS[v]["setup_source"],
                        planned_entry=bar.close,
                        stop_loss=bar.close,
                        tp1_price=bar.close,
                        ts_ms=bar.ts_ms,
                        meta={"judas_exit": True, "variant": v},
                    )

            e_start, e_end = entry_window(v, d)
            if not (e_start <= ts < e_end):
                continue
            if news_blackout or st.traded_today:
                continue
            rng_width = st.range_hi - st.range_lo
            if rng_width < 5.0 * max(median_spread, self.tick_size):
                continue

            margin = spread + self.tick_size
            # Step 1: Breakout close outside range
            if st.breakout_dir == 0:
                if bar.close > st.range_hi + margin and 1 not in st.judas_invalidated_dirs:
                    st.breakout_dir = 1
                elif bar.close < st.range_lo - margin and -1 not in st.judas_invalidated_dirs:
                    st.breakout_dir = -1
                continue

            # Step 2: Pullback retest to range edge + rejection close
            if st.breakout_dir == 1:
                if not st.retest_seen:
                    if bar.low <= st.range_hi + spread:
                        st.retest_seen = True
                        st.retest_extreme = bar.low
                else:
                    assert st.retest_extreme is not None
                    st.retest_extreme = min(st.retest_extreme, bar.low)
                    if bar.close > bar.open and bar.close > st.range_hi:
                        sl = st.retest_extreme - spread
                        risk = bar.close - sl
                        if risk > 0:
                            st.traded_today = True
                            return Signal(
                                strategy_id=self.strategy_id,
                                symbol=self.symbol,
                                direction=1,
                                setup_source=S2_VARIANTS[v]["setup_source"],
                                planned_entry=bar.close,
                                stop_loss=sl,
                                tp1_price=bar.close + risk,
                                tp2_price=bar.close + 2.0 * risk,
                                ts_ms=bar.ts_ms,
                                meta={"variant": v, "be_only_after_tp1": True},
                            )
            elif st.breakout_dir == -1:
                if not st.retest_seen:
                    if bar.high >= st.range_lo - spread:
                        st.retest_seen = True
                        st.retest_extreme = bar.high
                else:
                    assert st.retest_extreme is not None
                    st.retest_extreme = max(st.retest_extreme, bar.high)
                    if bar.close < bar.open and bar.close < st.range_lo:
                        sl = st.retest_extreme + spread
                        risk = sl - bar.close
                        if risk > 0:
                            st.traded_today = True
                            return Signal(
                                strategy_id=self.strategy_id,
                                symbol=self.symbol,
                                direction=-1,
                                setup_source=S2_VARIANTS[v]["setup_source"],
                                planned_entry=bar.close,
                                stop_loss=sl,
                                tp1_price=bar.close - risk,
                                tp2_price=bar.close - 2.0 * risk,
                                ts_ms=bar.ts_ms,
                                meta={"variant": v, "be_only_after_tp1": True},
                            )
        return None
