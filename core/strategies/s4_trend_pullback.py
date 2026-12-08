"""S4_TREND: Trend Pullback (EMA20 / Donchian 20) + Chandelier Trailing Stop (London/NY)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from core.indicators import chop, tv_adx, tv_atr, tv_ema
from core.models import Bar, Signal
from core.sessions import is_trading_allowed
from core.strategies.base import BaseStrategy


def chandelier_stop(
    direction: int,
    highs: list[float],
    lows: list[float],
    atr_val: float,
    lookback: int = 22,
    mult: float = 2.5,
) -> float:
    if direction == 1:
        return max(highs[-lookback:]) - mult * atr_val
    return min(lows[-lookback:]) + mult * atr_val


class S4TrendPullbackStrategy(BaseStrategy):
    strategy_id = "S4_TREND"

    def __init__(self, symbol: str = "XAUUSD", mode: str = "CORE_5_3") -> None:
        self.symbol = symbol
        self.mode = mode
        self.highs: list[float] = []
        self.lows: list[float] = []
        self.closes: list[float] = []

    def on_bar(
        self,
        bar: Bar,
        htf_trend: int = 0,
        htf4_trend: int = 0,
        macro_bias_score: float = 0.0,
    ) -> Optional[Signal]:
        self.highs.append(bar.high)
        self.lows.append(bar.low)
        self.closes.append(bar.close)

        ts = datetime.fromtimestamp(bar.ts_ms / 1000.0, tz=timezone.utc)
        if not is_trading_allowed(self.strategy_id, ts, self.mode):
            return None
        if htf_trend == 0 or htf_trend != htf4_trend:
            return None
        if len(self.closes) < 35:
            return None

        ema20 = tv_ema(self.closes, 20)[-1]
        atr14 = tv_atr(self.highs, self.lows, self.closes, 14)[-1]
        adx14 = tv_adx(self.highs, self.lows, self.closes, 14)[-1]
        chop14 = chop(self.highs, self.lows, self.closes, 14)[-1]
        if None in (ema20, atr14, adx14, chop14):
            return None
        assert ema20 is not None and atr14 is not None and adx14 is not None and chop14 is not None
        if atr14 <= 0 or adx14 <= 28.0 or chop14 >= 38.2:
            return None

        # Avoid strong counter-macro signals
        if abs(macro_bias_score) > 35.0 and (htf_trend * macro_bias_score < 0):
            return None

        don_hi = max(self.highs[-21:-1])
        don_lo = min(self.lows[-21:-1])

        if htf_trend == 1:
            pullback = bar.low <= ema20 and bar.close > ema20
            breakout = bar.close > don_hi
            if pullback or breakout:
                sl = min(bar.close - 1.5 * atr14, min(self.lows[-5:]))
                risk = bar.close - sl
                if risk > 0:
                    return Signal(
                        strategy_id=self.strategy_id,
                        symbol=self.symbol,
                        direction=1,
                        setup_source="TREND",
                        planned_entry=bar.close,
                        stop_loss=sl,
                        tp1_price=bar.close + 1.5 * risk,
                        tp2_price=None,
                        ts_ms=bar.ts_ms,
                        meta={"trail": "CHANDELIER_2.5_ATR", "tp1_pct": 0.50},
                    )
        elif htf_trend == -1:
            pullback = bar.high >= ema20 and bar.close < ema20
            breakout = bar.close < don_lo
            if pullback or breakout:
                sl = max(bar.close + 1.5 * atr14, max(self.highs[-5:]))
                risk = sl - bar.close
                if risk > 0:
                    return Signal(
                        strategy_id=self.strategy_id,
                        symbol=self.symbol,
                        direction=-1,
                        setup_source="TREND",
                        planned_entry=bar.close,
                        stop_loss=sl,
                        tp1_price=bar.close - 1.5 * risk,
                        tp2_price=None,
                        ts_ms=bar.ts_ms,
                        meta={"trail": "CHANDELIER_2.5_ATR", "tp1_pct": 0.50},
                    )
        return None
