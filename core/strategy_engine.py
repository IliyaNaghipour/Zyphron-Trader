"""Pure-Python Single-Engine Strategy Framework for XAUUSD 15m (Zero Lookahead, No Repaint)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Literal, Protocol, Sequence

from core.indicators import tv_atr, tv_ema
from core.models import Bar
from core.sessions import classify as classify_session

ALLOWED_SYMBOL = "XAUUSD"
ALLOWED_TIMEFRAME = "15m"


@dataclass(slots=True, frozen=True)
class MarketSnapshot:
    """Closed-bar snapshot passed to every StrategyEngine implementation."""

    symbol: str
    timeframe: str
    bars: Sequence[Bar]
    spread_usd: float = 0.0
    news_blocked: bool = False


@dataclass(slots=True, frozen=True)
class SignalIntent:
    """Causal trading intent emitted from closed bars only."""

    strategy_id: str
    symbol: str
    timeframe: str
    direction: int  # +1 BUY, -1 SELL
    entry_type: Literal["LIMIT", "MARKET"]
    entry_price: float
    sl_price: float
    tp_price: float
    rr_ratio: float
    time_stop_bars: int
    bar_ts_ms: int
    reasons: tuple[str, ...] = field(default_factory=tuple)


class StrategyEngine(Protocol):
    strategy_id: str

    def evaluate(self, snapshot: MarketSnapshot) -> SignalIntent | None: ...


def should_time_stop(
    entry_ts_ms: int,
    current_ts_ms: int,
    *,
    tf_minutes: int = 15,
    max_hold_bars: int = 16,
) -> bool:
    """Return True when a position has been held for at least max_hold_bars."""
    if entry_ts_ms <= 0 or current_ts_ms < entry_ts_ms or tf_minutes <= 0 or max_hold_bars <= 0:
        return False
    bars_held = (current_ts_ms - entry_ts_ms) // (tf_minutes * 60_000)
    return bars_held >= max_hold_bars


def _is_active_london_or_ny(ts_ms: int) -> tuple[bool, str]:
    dt = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc)
    info = classify_session(dt)
    in_ln_ny = info.in_london or info.in_ny or info.in_ldn_kz or info.in_ny_kz
    return in_ln_ny, info.name


class TrendPullbackLimitStrategy:
    """XAUUSD 15m Trend Pullback Limit: EMA20/50/200 aligned + pullback into EMA20 during London/NY."""

    strategy_id: str = "TREND_PULLBACK_LIMIT"

    def __init__(
        self,
        *,
        sl_atr_mult: float = 1.6,
        rr_ratio: float = 2.0,
        pullback_atr_tol: float = 0.65,
        time_stop_bars: int = 16,
        min_atr: float = 1.5,
    ) -> None:
        self.sl_atr_mult = float(sl_atr_mult)
        self.rr_ratio = float(rr_ratio)
        self.pullback_atr_tol = float(pullback_atr_tol)
        self.time_stop_bars = int(time_stop_bars)
        self.min_atr = float(min_atr)

    def evaluate(self, snapshot: MarketSnapshot) -> SignalIntent | None:
        if snapshot.symbol.upper() != ALLOWED_SYMBOL or snapshot.timeframe != ALLOWED_TIMEFRAME:
            return None
        if snapshot.news_blocked or len(snapshot.bars) < 210:
            return None

        bars = snapshot.bars
        cur = bars[-1]
        in_sess, sess_name = _is_active_london_or_ny(cur.ts_ms)
        if not in_sess:
            return None

        closes = [b.close for b in bars]
        highs = [b.high for b in bars]
        lows = [b.low for b in bars]
        ema20 = tv_ema(closes, 20)[-1]
        ema50 = tv_ema(closes, 50)[-1]
        ema200 = tv_ema(closes, 200)[-1]
        atr = tv_atr(highs, lows, closes, 14)[-1]
        if ema20 is None or ema50 is None or ema200 is None or atr is None or atr < self.min_atr:
            return None

        tol = self.pullback_atr_tol * atr
        sl_dist = round(max(2.0, atr * self.sl_atr_mult), 2)

        # Uptrend pullback: EMA20 > EMA50 > EMA200, bar dips into EMA20 zone and closes bullish
        if ema20 > ema50 > ema200 and cur.low <= ema20 + tol and cur.close >= ema20 and cur.close > cur.open:
            entry = round(ema20, 2)
            sl = round(entry - sl_dist, 2)
            tp = round(entry + sl_dist * self.rr_ratio, 2)
            return SignalIntent(
                strategy_id=self.strategy_id,
                symbol=ALLOWED_SYMBOL,
                timeframe=ALLOWED_TIMEFRAME,
                direction=1,
                entry_type="LIMIT",
                entry_price=entry,
                sl_price=sl,
                tp_price=tp,
                rr_ratio=self.rr_ratio,
                time_stop_bars=self.time_stop_bars,
                bar_ts_ms=cur.ts_ms,
                reasons=(f"EMA_ALIGN_UP", f"PULLBACK_EMA20", f"SESSION={sess_name}", f"ATR={atr:.2f}"),
            )

        # Downtrend pullback: EMA20 < EMA50 < EMA200, bar rallies into EMA20 zone and closes bearish
        if ema20 < ema50 < ema200 and cur.high >= ema20 - tol and cur.close <= ema20 and cur.close < cur.open:
            entry = round(ema20, 2)
            sl = round(entry + sl_dist, 2)
            tp = round(entry - sl_dist * self.rr_ratio, 2)
            return SignalIntent(
                strategy_id=self.strategy_id,
                symbol=ALLOWED_SYMBOL,
                timeframe=ALLOWED_TIMEFRAME,
                direction=-1,
                entry_type="LIMIT",
                entry_price=entry,
                sl_price=sl,
                tp_price=tp,
                rr_ratio=self.rr_ratio,
                time_stop_bars=self.time_stop_bars,
                bar_ts_ms=cur.ts_ms,
                reasons=(f"EMA_ALIGN_DN", f"PULLBACK_EMA20", f"SESSION={sess_name}", f"ATR={atr:.2f}"),
            )
        return None


class SessionBreakoutRetestStrategy:
    """XAUUSD 15m Session Range Breakout-Retest: breaks Asia range and retests boundary in London/NY."""

    strategy_id: str = "SESSION_BREAKOUT_RETEST"

    def __init__(
        self,
        *,
        lookback_range_bars: int = 24,
        sl_atr_mult: float = 1.5,
        rr_ratio: float = 2.0,
        retest_atr_tol: float = 0.5,
        time_stop_bars: int = 12,
        min_atr: float = 1.5,
    ) -> None:
        self.lookback_range_bars = int(lookback_range_bars)
        self.sl_atr_mult = float(sl_atr_mult)
        self.rr_ratio = float(rr_ratio)
        self.retest_atr_tol = float(retest_atr_tol)
        self.time_stop_bars = int(time_stop_bars)
        self.min_atr = float(min_atr)

    def evaluate(self, snapshot: MarketSnapshot) -> SignalIntent | None:
        if snapshot.symbol.upper() != ALLOWED_SYMBOL or snapshot.timeframe != ALLOWED_TIMEFRAME:
            return None
        if snapshot.news_blocked or len(snapshot.bars) < self.lookback_range_bars + 30:
            return None

        bars = snapshot.bars
        cur = bars[-1]
        prev = bars[-2]
        in_sess, sess_name = _is_active_london_or_ny(cur.ts_ms)
        if not in_sess:
            return None

        closes = [b.close for b in bars]
        highs = [b.high for b in bars]
        lows = [b.low for b in bars]
        atr = tv_atr(highs, lows, closes, 14)[-1]
        if atr is None or atr < self.min_atr:
            return None

        # Prior closed session range excludes the last 2 bars (no lookahead!)
        ref_slice = bars[-(self.lookback_range_bars + 2) : -2]
        rng_high = max(b.high for b in ref_slice)
        rng_low = min(b.low for b in ref_slice)
        if rng_high <= rng_low:
            return None

        tol = self.retest_atr_tol * atr
        sl_dist = round(max(2.0, atr * self.sl_atr_mult), 2)

        # Bullish breakout on prev bar, retest & hold above rng_high on cur bar
        if prev.close > rng_high and cur.low <= rng_high + tol and cur.close > rng_high and cur.close > cur.open:
            entry = round(cur.close, 2)
            sl = round(entry - sl_dist, 2)
            tp = round(entry + sl_dist * self.rr_ratio, 2)
            return SignalIntent(
                strategy_id=self.strategy_id,
                symbol=ALLOWED_SYMBOL,
                timeframe=ALLOWED_TIMEFRAME,
                direction=1,
                entry_type="LIMIT",
                entry_price=round(rng_high, 2),
                sl_price=sl,
                tp_price=tp,
                rr_ratio=self.rr_ratio,
                time_stop_bars=self.time_stop_bars,
                bar_ts_ms=cur.ts_ms,
                reasons=("RANGE_BREAK_RETEST_UP", f"SESSION={sess_name}", f"RNG_H={rng_high:.2f}"),
            )

        # Bearish breakout on prev bar, retest & reject below rng_low on cur bar
        if prev.close < rng_low and cur.high >= rng_low - tol and cur.close < rng_low and cur.close < cur.open:
            entry = round(cur.close, 2)
            sl = round(entry + sl_dist, 2)
            tp = round(entry - sl_dist * self.rr_ratio, 2)
            return SignalIntent(
                strategy_id=self.strategy_id,
                symbol=ALLOWED_SYMBOL,
                timeframe=ALLOWED_TIMEFRAME,
                direction=-1,
                entry_type="LIMIT",
                entry_price=round(rng_low, 2),
                sl_price=sl,
                tp_price=tp,
                rr_ratio=self.rr_ratio,
                time_stop_bars=self.time_stop_bars,
                bar_ts_ms=cur.ts_ms,
                reasons=("RANGE_BREAK_RETEST_DN", f"SESSION={sess_name}", f"RNG_L={rng_low:.2f}"),
            )
        return None


class SingleEngineOrchestrator:
    """Runs the approved XAUUSD 15m strategies strictly on closed bars."""

    def __init__(self, engines: Sequence[StrategyEngine] | None = None) -> None:
        self.engines: list[StrategyEngine] = list(
            engines if engines is not None else (TrendPullbackLimitStrategy(), SessionBreakoutRetestStrategy())
        )

    def evaluate(self, snapshot: MarketSnapshot) -> list[SignalIntent]:
        if snapshot.symbol.upper() != ALLOWED_SYMBOL or snapshot.timeframe != ALLOWED_TIMEFRAME:
            return []
        out: list[SignalIntent] = []
        for eng in self.engines:
            intent = eng.evaluate(snapshot)
            if intent is not None:
                out.append(intent)
        return out
