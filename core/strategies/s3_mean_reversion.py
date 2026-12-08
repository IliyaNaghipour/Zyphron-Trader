"""S3_MR: Mean Reversion in RANGING regime (Bollinger 20,2 + RSI 14 + Time Stop)."""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Optional

from core.indicators import tv_atr, tv_ema, tv_rma, tv_sma
from core.models import Bar, Signal
from core.regime_engine import Regime
from core.sessions import is_trading_allowed
from core.strategies.base import BaseStrategy


def _bollinger(closes: list[float], length: int = 20, mult: float = 2.0) -> tuple[Optional[float], Optional[float], Optional[float]]:
    mid = tv_sma(closes, length)[-1]
    if mid is None:
        return None, None, None
    win = closes[-length:]
    var = sum((x - mid) ** 2 for x in win) / length
    std = math.sqrt(var)
    return mid, mid + mult * std, mid - mult * std


def _rsi(closes: list[float], length: int = 14) -> Optional[float]:
    if len(closes) <= length:
        return None
    gains = [0.0]
    losses = [0.0]
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    ag = tv_rma(gains, length)[-1]
    al = tv_rma(losses, length)[-1]
    if ag is None or al is None:
        return None
    if al == 0:
        return 100.0
    rs = ag / al
    return 100.0 - (100.0 / (1.0 + rs))


class S3MeanReversionStrategy(BaseStrategy):
    strategy_id = "S3_MR"

    def __init__(self, symbol: str = "XAUUSD", mode: str = "CORE_5_3") -> None:
        self.symbol = symbol
        self.mode = mode
        self.opens: list[float] = []
        self.highs: list[float] = []
        self.lows: list[float] = []
        self.closes: list[float] = []

    @staticmethod
    def should_time_stop(bars_held: int, regime: Regime) -> bool:
        return bars_held >= 16 or regime != Regime.RANGING

    def on_bar(
        self,
        bar: Bar,
        htf_trend: int = 0,
        regime: Regime = Regime.RANGING,
        swept_high: bool = False,
        swept_low: bool = False,
    ) -> Optional[Signal]:
        self.opens.append(bar.open)
        self.highs.append(bar.high)
        self.lows.append(bar.low)
        self.closes.append(bar.close)

        if regime != Regime.RANGING:
            return None
        ts = datetime.fromtimestamp(bar.ts_ms / 1000.0, tz=timezone.utc)
        if not is_trading_allowed(self.strategy_id, ts, self.mode):
            return None

        mid, upper, lower = _bollinger(self.closes, 20, 2.0)
        ema20 = tv_ema(self.closes, 20)[-1]
        atr14 = tv_atr(self.highs, self.lows, self.closes, 14)[-1]
        rsi14 = _rsi(self.closes, 14)
        if None in (mid, upper, lower, ema20, atr14, rsi14):
            return None
        assert upper is not None and lower is not None and ema20 is not None and atr14 is not None and rsi14 is not None
        if atr14 <= 0:
            return None

        if bar.low <= lower and (swept_low or rsi14 < 30.0) and bar.close > bar.open:
            sl = bar.low - atr14
            if ema20 > bar.close > sl:
                return Signal(
                    strategy_id=self.strategy_id,
                    symbol=self.symbol,
                    direction=1,
                    setup_source="MR",
                    planned_entry=bar.close,
                    stop_loss=sl,
                    tp1_price=ema20,
                    tp2_price=upper,
                    ts_ms=bar.ts_ms,
                    meta={"tp1_pct": 0.60, "tp2_pct": 0.40},
                )
        if bar.high >= upper and (swept_high or rsi14 > 70.0) and bar.close < bar.open:
            sl = bar.high + atr14
            if ema20 < bar.close < sl:
                return Signal(
                    strategy_id=self.strategy_id,
                    symbol=self.symbol,
                    direction=-1,
                    setup_source="MR",
                    planned_entry=bar.close,
                    stop_loss=sl,
                    tp1_price=ema20,
                    tp2_price=lower,
                    ts_ms=bar.ts_ms,
                    meta={"tp1_pct": 0.60, "tp2_pct": 0.40},
                )
        return None
