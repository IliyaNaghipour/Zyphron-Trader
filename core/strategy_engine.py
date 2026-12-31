"""Pure-Python Dynamic Multi-Timeframe Strategy Framework (1m..1M, Zero Lookahead, No Repaint)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Literal, Protocol, Sequence

from core.indicators import tv_atr, tv_ema
from core.models import Bar
from core.risk_calculator import get_symbol_meta
from core.sessions import classify as classify_session

ALL_TIMEFRAMES: tuple[str, ...] = ("10s", "30s", "1m", "5m", "15m", "30m", "1H", "4H", "1D", "1W", "1M")

TF_SECONDS: dict[str, int] = {
    "10s": 10,
    "30s": 30,
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1H": 3600,
    "4H": 14400,
    "1D": 86400,
    "1W": 604800,
    "1M": 2592000,
}

TF_MINUTES: dict[str, int] = {
    "1m": 1,
    "5m": 5,
    "15m": 15,
    "30m": 30,
    "1H": 60,
    "4H": 240,
    "1D": 1440,
    "1W": 10080,
    "1M": 43200,
}

_DEFAULT_TIME_STOP_BY_TF: dict[str, int] = {
    "10s": 36,
    "30s": 30,
    "1m": 24,
    "5m": 20,
    "15m": 16,
    "30m": 14,
    "1H": 12,
    "4H": 10,
    "1D": 8,
    "1W": 6,
    "1M": 4,
}


def normalize_engine_tf(tf: str) -> str:
    """Strictly distinguish '1m' (1-minute) from '1M' (1-month) and support sub-minute '10s'/'30s'."""
    clean = (tf or "").strip()
    low = clean.lower()
    if clean == "1M" or low == "1mo":
        return "1M"
    if low == "10s":
        return "10s"
    if low == "30s":
        return "30s"
    if low == "1m":
        return "1m"
    if low == "5m":
        return "5m"
    if low == "15m":
        return "15m"
    if low == "30m":
        return "30m"
    if low == "1h":
        return "1H"
    if low == "4h":
        return "4H"
    if low == "1d":
        return "1D"
    if low == "1w":
        return "1W"
    return clean or "15m"


def _default_min_atr(symbol: str, norm_tf: str) -> float:
    sym_u = (symbol or "XAUUSD").upper()
    if sym_u.startswith(("XAU", "GOLD")):
        if norm_tf == "10s":
            return 0.08
        if norm_tf == "30s":
            return 0.15
        if norm_tf == "1m":
            return 0.25
        if norm_tf == "5m":
            return 0.60
        if norm_tf == "15m":
            return 1.20
        return 1.50
    meta = get_symbol_meta(sym_u)
    scale = 0.5 if norm_tf in ("10s", "30s") else (1.0 if norm_tf == "1m" else (2.0 if norm_tf == "5m" else 3.0))
    return max(meta.pip_size * scale, 1e-6)


def _sl_floor_for_symbol(symbol: str, norm_tf: str) -> float:
    sym_u = (symbol or "XAUUSD").upper()
    if sym_u.startswith(("XAU", "GOLD")):
        if norm_tf == "10s":
            return 0.50
        if norm_tf == "30s":
            return 0.65
        if norm_tf == "1m":
            return 0.80
        if norm_tf == "5m":
            return 1.40
        return 2.00
    meta = get_symbol_meta(sym_u)
    return max(meta.pip_size * (2.5 if norm_tf in ("10s", "30s") else (4.0 if norm_tf == "1m" else 6.0)), 1e-5)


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
    tf_seconds: int | None = None,
    max_hold_bars: int = 16,
) -> bool:
    """Return True when a position has been held for at least max_hold_bars."""
    period_ms = (tf_seconds * 1_000) if (tf_seconds is not None and tf_seconds > 0) else (tf_minutes * 60_000)
    if entry_ts_ms <= 0 or current_ts_ms < entry_ts_ms or period_ms <= 0 or max_hold_bars <= 0:
        return False
    bars_held = (current_ts_ms - entry_ts_ms) // period_ms
    return bars_held >= max_hold_bars


def _is_active_session(ts_ms: int, norm_tf: str) -> tuple[bool, str]:
    dt = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc)
    info = classify_session(dt)
    # Higher timeframes (1D/1W/1M) span full sessions; intraday checks London/NY (plus killzones).
    if norm_tf in ("1D", "1W", "1M"):
        return True, info.name
    in_ln_ny = info.in_london or info.in_ny or info.in_ldn_kz or info.in_ny_kz
    return in_ln_ny, info.name


class TrendPullbackLimitStrategy:
    """Dynamic multi-TF Trend Pullback Limit: EMA20/50/200 aligned + pullback into EMA20."""

    strategy_id: str = "TREND_PULLBACK_LIMIT"

    def __init__(
        self,
        *,
        sl_atr_mult: float = 1.6,
        rr_ratio: float = 2.0,
        pullback_atr_tol: float = 0.65,
        time_stop_bars: int | None = None,
        min_atr: float | None = None,
    ) -> None:
        self.sl_atr_mult = float(sl_atr_mult)
        self.rr_ratio = float(rr_ratio)
        self.pullback_atr_tol = float(pullback_atr_tol)
        self.time_stop_bars = int(time_stop_bars) if time_stop_bars is not None else None
        self.min_atr = float(min_atr) if min_atr is not None else None

    def evaluate(self, snapshot: MarketSnapshot) -> SignalIntent | None:
        sym = (snapshot.symbol or "").strip().upper()
        norm_tf = normalize_engine_tf(snapshot.timeframe)
        if not sym or norm_tf not in TF_MINUTES:
            return None
        if snapshot.news_blocked or len(snapshot.bars) < 210:
            return None

        bars = snapshot.bars
        cur = bars[-1]
        in_sess, sess_name = _is_active_session(cur.ts_ms, norm_tf)
        if not in_sess:
            return None

        closes = [b.close for b in bars]
        highs = [b.high for b in bars]
        lows = [b.low for b in bars]
        ema20 = tv_ema(closes, 20)[-1]
        ema50 = tv_ema(closes, 50)[-1]
        ema200 = tv_ema(closes, 200)[-1]
        atr = tv_atr(highs, lows, closes, 14)[-1]
        eff_min_atr = self.min_atr if self.min_atr is not None else _default_min_atr(sym, norm_tf)
        if ema20 is None or ema50 is None or ema200 is None or atr is None or atr < eff_min_atr:
            return None

        digits = get_symbol_meta(sym).digits
        tol = self.pullback_atr_tol * atr
        sl_dist = round(max(_sl_floor_for_symbol(sym, norm_tf), atr * self.sl_atr_mult), digits)
        ts_bars = self.time_stop_bars if self.time_stop_bars is not None else _DEFAULT_TIME_STOP_BY_TF.get(norm_tf, 16)

        if ema20 > ema50 > ema200 and cur.low <= ema20 + tol and cur.close >= ema20 and cur.close > cur.open:
            entry = round(ema20, digits)
            sl = round(entry - sl_dist, digits)
            tp = round(entry + sl_dist * self.rr_ratio, digits)
            return SignalIntent(
                strategy_id=self.strategy_id,
                symbol=sym,
                timeframe=norm_tf,
                direction=1,
                entry_type="LIMIT",
                entry_price=entry,
                sl_price=sl,
                tp_price=tp,
                rr_ratio=self.rr_ratio,
                time_stop_bars=ts_bars,
                bar_ts_ms=cur.ts_ms,
                reasons=("EMA_ALIGN_UP", "PULLBACK_EMA20", f"TF={norm_tf}", f"SESSION={sess_name}", f"ATR={atr:.4g}"),
            )

        if ema20 < ema50 < ema200 and cur.high >= ema20 - tol and cur.close <= ema20 and cur.close < cur.open:
            entry = round(ema20, digits)
            sl = round(entry + sl_dist, digits)
            tp = round(entry - sl_dist * self.rr_ratio, digits)
            return SignalIntent(
                strategy_id=self.strategy_id,
                symbol=sym,
                timeframe=norm_tf,
                direction=-1,
                entry_type="LIMIT",
                entry_price=entry,
                sl_price=sl,
                tp_price=tp,
                rr_ratio=self.rr_ratio,
                time_stop_bars=ts_bars,
                bar_ts_ms=cur.ts_ms,
                reasons=("EMA_ALIGN_DN", "PULLBACK_EMA20", f"TF={norm_tf}", f"SESSION={sess_name}", f"ATR={atr:.4g}"),
            )
        return None


class SessionBreakoutRetestStrategy:
    """Dynamic multi-TF Session Range Breakout-Retest (closed bars only)."""

    strategy_id: str = "SESSION_BREAKOUT_RETEST"

    def __init__(
        self,
        *,
        lookback_range_bars: int = 24,
        sl_atr_mult: float = 1.5,
        rr_ratio: float = 2.0,
        retest_atr_tol: float = 0.5,
        time_stop_bars: int | None = None,
        min_atr: float | None = None,
    ) -> None:
        self.lookback_range_bars = int(lookback_range_bars)
        self.sl_atr_mult = float(sl_atr_mult)
        self.rr_ratio = float(rr_ratio)
        self.retest_atr_tol = float(retest_atr_tol)
        self.time_stop_bars = int(time_stop_bars) if time_stop_bars is not None else None
        self.min_atr = float(min_atr) if min_atr is not None else None

    def evaluate(self, snapshot: MarketSnapshot) -> SignalIntent | None:
        sym = (snapshot.symbol or "").strip().upper()
        norm_tf = normalize_engine_tf(snapshot.timeframe)
        if not sym or norm_tf not in TF_MINUTES:
            return None
        if snapshot.news_blocked or len(snapshot.bars) < self.lookback_range_bars + 30:
            return None

        bars = snapshot.bars
        cur = bars[-1]
        prev = bars[-2]
        in_sess, sess_name = _is_active_session(cur.ts_ms, norm_tf)
        if not in_sess:
            return None

        closes = [b.close for b in bars]
        highs = [b.high for b in bars]
        lows = [b.low for b in bars]
        atr = tv_atr(highs, lows, closes, 14)[-1]
        eff_min_atr = self.min_atr if self.min_atr is not None else _default_min_atr(sym, norm_tf)
        if atr is None or atr < eff_min_atr:
            return None

        ref_slice = bars[-(self.lookback_range_bars + 2) : -2]
        rng_high = max(b.high for b in ref_slice)
        rng_low = min(b.low for b in ref_slice)
        if rng_high <= rng_low:
            return None

        digits = get_symbol_meta(sym).digits
        tol = self.retest_atr_tol * atr
        sl_dist = round(max(_sl_floor_for_symbol(sym, norm_tf), atr * self.sl_atr_mult), digits)
        ts_bars = self.time_stop_bars if self.time_stop_bars is not None else _DEFAULT_TIME_STOP_BY_TF.get(norm_tf, 12)

        if prev.close > rng_high and cur.low <= rng_high + tol and cur.close > rng_high and cur.close > cur.open:
            entry = round(rng_high, digits)
            sl = round(entry - sl_dist, digits)
            tp = round(entry + sl_dist * self.rr_ratio, digits)
            return SignalIntent(
                strategy_id=self.strategy_id,
                symbol=sym,
                timeframe=norm_tf,
                direction=1,
                entry_type="LIMIT",
                entry_price=entry,
                sl_price=sl,
                tp_price=tp,
                rr_ratio=self.rr_ratio,
                time_stop_bars=ts_bars,
                bar_ts_ms=cur.ts_ms,
                reasons=("RANGE_BREAK_RETEST_UP", f"TF={norm_tf}", f"SESSION={sess_name}", f"RNG_H={rng_high:.4g}"),
            )

        if prev.close < rng_low and cur.high >= rng_low - tol and cur.close < rng_low and cur.close < cur.open:
            entry = round(rng_low, digits)
            sl = round(entry + sl_dist, digits)
            tp = round(entry - sl_dist * self.rr_ratio, digits)
            return SignalIntent(
                strategy_id=self.strategy_id,
                symbol=sym,
                timeframe=norm_tf,
                direction=-1,
                entry_type="LIMIT",
                entry_price=entry,
                sl_price=sl,
                tp_price=tp,
                rr_ratio=self.rr_ratio,
                time_stop_bars=ts_bars,
                bar_ts_ms=cur.ts_ms,
                reasons=("RANGE_BREAK_RETEST_DN", f"TF={norm_tf}", f"SESSION={sess_name}", f"RNG_L={rng_low:.4g}"),
            )
        return None


class SingleEngineOrchestrator:
    """Runs approved pure StrategyEngine implementations dynamically across any symbol & TF (1m..1M)."""

    def __init__(self, engines: Sequence[StrategyEngine] | None = None) -> None:
        self.engines: list[StrategyEngine] = list(
            engines if engines is not None else (TrendPullbackLimitStrategy(), SessionBreakoutRetestStrategy())
        )

    def evaluate(self, snapshot: MarketSnapshot) -> list[SignalIntent]:
        sym = (snapshot.symbol or "").strip().upper()
        norm_tf = normalize_engine_tf(snapshot.timeframe)
        if not sym or norm_tf not in TF_MINUTES:
            return []
        norm_snap = MarketSnapshot(
            symbol=sym,
            timeframe=norm_tf,
            bars=snapshot.bars,
            spread_usd=snapshot.spread_usd,
            news_blocked=snapshot.news_blocked,
        )
        out: list[SignalIntent] = []
        for eng in self.engines:
            intent = eng.evaluate(norm_snap)
            if intent is not None:
                out.append(intent)
        return out
