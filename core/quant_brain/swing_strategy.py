"""PIP_SWING: Higher-Timeframe (4H / D1) Structural Swing Strategy (pure Python, zero lookahead).

Captures multi-day 1-2-3-4 trends, HTF Flag breakouts, and Discount/Premium S/R sweeps
aligned with real macro/oil bias. Enforces asymmetric swing payoff (RR 2.5..4.0).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from core.quant_brain.feature_engine import QuantFeatureBar


@dataclass(slots=True)
class SwingEvaluation:
    strategy_id: str
    symbol: str
    timeframe: str
    ts_ms: int
    direction: int
    setup_name: str
    confidence: float
    regime: str
    macro_bias: float
    oil_macro_bias: float
    news_guard_ok: bool
    entry_price: float
    sl_price: float
    tp1_price: float
    tp2_price: float
    tp3_price: float
    rr_ratio: float
    range_zone: str
    struct_leg_num: int
    magnetic_target_kind: str
    filter_reason: str | None = None
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class StructuralSwingStrategy:
    """4H/D1 structural swing engine with anti-mid-range & Oil/Gold macro alignment."""

    STRATEGY_ID = "PIP_SWING"
    NAME = "XAUUSD 4H/D1 Structural Swing"

    def __init__(
        self,
        sl_atr_mult: float = 1.6,
        tp1_r: float = 1.8,
        tp2_r: float = 2.8,
        tp3_r: float = 4.0,
        min_adx: float = 0.0,
    ) -> None:
        self.sl_atr_mult = max(1.1, min(2.2, float(sl_atr_mult)))
        self.tp1_r = max(1.5, float(tp1_r))
        self.tp2_r = max(self.tp1_r + 0.5, float(tp2_r))
        self.tp3_r = max(self.tp2_r + 0.6, float(tp3_r))
        self.min_adx = max(0.0, float(min_adx))

    def evaluate(
        self,
        feat: QuantFeatureBar,
        prev: QuantFeatureBar,
        news_blocked: bool = False,
        news_reason: str | None = None,
        timeframe: str = "4H",
        symbol: str = "XAUUSD",
    ) -> SwingEvaluation:
        sym_u = symbol.upper()
        atr_safe = max(0.50, feat.atr14) if feat.atr14 > 0 else 4.0
        cand_dir = 0
        setup_name = "NONE"
        conf = 0.0
        reasons: list[str] = []

        # 1. HTF Flag continuation aligned with structure & EMA trend
        if feat.flag_dir == 1 and feat.ema_trend >= 0 and feat.struct_bias >= 0 and feat.close > feat.open:
            cand_dir = 1
            setup_name = "SWING_FLAG_BREAKOUT"
            conf = 84.0
            reasons.append(f"HTF Bullish Flag + Structure Leg {feat.struct_leg_num}")
        elif feat.flag_dir == -1 and feat.ema_trend <= 0 and feat.struct_bias <= 0 and feat.close < feat.open:
            cand_dir = -1
            setup_name = "SWING_FLAG_BREAKOUT"
            conf = 84.0
            reasons.append(f"HTF Bearish Flag + Structure Leg {feat.struct_leg_num}")

        # 2. Discount/Premium Sweep + S/R rejection
        elif (
            (feat.wick_sweep_dir == 1 or feat.sweep_dir == 1)
            and (feat.range_pos <= 0.35 or feat.near_sr_dir == 1)
            and feat.close > feat.open
            and (feat.wick_ratio_lower >= 0.35 or feat.wick_ratio_lower == 0.0)
        ):
            cand_dir = 1
            setup_name = "SWING_DISCOUNT_SWEEP"
            conf = 82.0
            reasons.append(f"HTF SSL Sweep at Discount (pos={feat.range_pos:.2f})")
        elif (
            (feat.wick_sweep_dir == -1 or feat.sweep_dir == -1)
            and (feat.range_pos >= 0.65 or feat.near_sr_dir == -1)
            and feat.close < feat.open
            and (feat.wick_ratio_upper >= 0.35 or feat.wick_ratio_upper == 0.0)
        ):
            cand_dir = -1
            setup_name = "SWING_PREMIUM_SWEEP"
            conf = 82.0
            reasons.append(f"HTF BSL Sweep at Premium (pos={feat.range_pos:.2f})")

        # 3. 1-2-3-4 Trend Pullback into EMA20/50 (fixed contradiction for trending markets)
        elif not feat.is_mid_range and feat.adx14 >= 18.0:
            if (
                feat.ema_trend == 1
                and feat.struct_bias == 1
                and prev.low <= feat.ema20
                and feat.close > feat.ema20
                and feat.close > feat.open
                and feat.range_pos <= 0.72
                and feat.bb_pos <= 0.65
            ):
                cand_dir = 1
                setup_name = "SWING_1234_PULLBACK"
                conf = 78.0
                reasons.append(f"HTF Bullish 1-2-3-4 Pullback -> {feat.magnetic_target_kind}")
            elif (
                feat.ema_trend == -1
                and feat.struct_bias == -1
                and prev.high >= feat.ema20
                and feat.close < feat.ema20
                and feat.close < feat.open
                and feat.range_pos >= 0.28
                and feat.bb_pos >= -0.65
            ):
                cand_dir = -1
                setup_name = "SWING_1234_PULLBACK"
                conf = 78.0
                reasons.append(f"HTF Bearish 1-2-3-4 Pullback -> {feat.magnetic_target_kind}")

        final_dir = cand_dir
        filter_reason: str | None = None
        if news_blocked:
            final_dir = 0
            filter_reason = news_reason or "NEWS_BLOCKED"
        elif cand_dir == 0:
            final_dir = 0
            filter_reason = "NO_SWING_SETUP"
        elif feat.is_mid_range and setup_name != "SWING_FLAG_BREAKOUT":
            final_dir = 0
            filter_reason = f"MID_RANGE_BLOCKED(pos={feat.range_pos:.2f})"
        elif feat.macro_bias * cand_dir <= -45.0:
            final_dir = 0
            filter_reason = f"MACRO_OIL_VETO:{feat.macro_bias:+.1f}"
        elif feat.oil_macro_bias * cand_dir <= -60.0 and sym_u.startswith("XAU"):
            final_dir = 0
            filter_reason = f"OIL_CORRELATION_VETO:{feat.oil_macro_bias:+.1f}"
        elif (
            (timeframe or "4H").strip().upper() not in ("1D", "1W", "1M")
            and feat.htf_d1_warm
            and feat.htf_d1_trend != 0
            and feat.htf_d1_trend != cand_dir
        ):
            final_dir = 0
            filter_reason = f"SWING_D1_MISALIGNED(d1={feat.htf_d1_trend:+d})"
        elif (
            (timeframe or "4H").strip().upper() not in ("1D", "1W", "1M")
            and self.min_adx > 0.0
            and feat.adx14 < self.min_adx
        ):
            final_dir = 0
            filter_reason = f"SWING_LOW_ADX:{feat.adx14:.1f}<{self.min_adx:.1f}"

        digits = 2 if sym_u.startswith("XAU") else (3 if sym_u.startswith("XAG") or "JPY" in sym_u else 5)
        entry = round(feat.close, digits)
        min_sl = 6.0 if sym_u.startswith("XAU") else 0.0040
        max_sl = max(min_sl + 1.0, atr_safe * self.sl_atr_mult)
        sl_dir = final_dir if final_dir != 0 else (cand_dir if cand_dir != 0 else 1)
        raw_struct_sl = (
            (entry - feat.safe_sl_long) if (sl_dir == 1 and feat.safe_sl_long > 0 and feat.safe_sl_long < entry)
            else ((feat.safe_sl_short - entry) if (sl_dir == -1 and feat.safe_sl_short > entry) else max_sl)
        )
        sl_dist = round(max(min_sl, min(max_sl, raw_struct_sl)), digits)
        sl = round(entry - sl_dir * sl_dist, digits)
        tp1 = round(entry + sl_dir * (sl_dist * self.tp1_r), digits)
        tp2 = round(entry + sl_dir * (sl_dist * self.tp2_r), digits)
        tp3 = round(entry + sl_dir * (sl_dist * self.tp3_r), digits)

        if not reasons:
            reasons = [f"Regime={feat.regime}", f"Zone={feat.range_zone}"]
        if filter_reason:
            reasons.append(f"Gate={filter_reason}")

        return SwingEvaluation(
            strategy_id=self.STRATEGY_ID,
            symbol=sym_u,
            timeframe=timeframe,
            ts_ms=feat.ts_ms,
            direction=final_dir,
            setup_name=setup_name,
            confidence=round(min(98.0, conf), 1),
            regime=feat.regime,
            macro_bias=round(feat.macro_bias, 2),
            oil_macro_bias=round(feat.oil_macro_bias, 2),
            news_guard_ok=not news_blocked,
            entry_price=entry,
            sl_price=sl,
            tp1_price=tp1,
            tp2_price=tp2,
            tp3_price=tp3,
            rr_ratio=round(self.tp3_r, 2),
            range_zone=feat.range_zone,
            struct_leg_num=feat.struct_leg_num,
            magnetic_target_kind=feat.magnetic_target_kind,
            filter_reason=filter_reason,
            reasons=reasons,
        )


GoldSwingStrategy = StructuralSwingStrategy
