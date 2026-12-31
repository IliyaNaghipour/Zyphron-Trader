"""PIP_RANGE_SWEEP: High-WR Mean-Reversion Engine for RANGING & QUIET regimes (pure Python, zero lookahead).

Complements trend engine PIP_UNIFIED:
- Active strictly in RANGING / QUIET regimes (ADX < 23, CHOP >= 48)
- Trades extreme sweeps/exhaustion at range boundaries back toward equilibrium (EMA20 / mid-range)
- High-WR asymmetric exit: closes 70% at TP1 (~0.90R), moves remainder to true positive BE, exits at TP2 (1.50R)
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from core.quant_brain.feature_engine import QuantFeatureBar

RANGE_ALLOWED_SESSIONS: tuple[str, ...] = ("ASIA", "LONDON", "NEWYORK")


@dataclass(slots=True)
class RangeSweepEvaluation:
    strategy_id: str
    symbol: str
    timeframe: str
    ts_ms: int
    direction: int
    setup_name: str
    confidence: float
    regime: str
    session: str
    htf_1h_trend: int
    htf_4h_trend: int
    macro_bias: float
    news_guard_ok: bool
    entry_price: float
    sl_price: float
    tp1_price: float
    tp2_price: float
    tp3_price: float
    rr_ratio: float
    partial_tp1_pct: float = 0.70
    min_be_r: float = 0.85
    range_zone: str = "MID_RANGE"
    struct_leg_num: int = 0
    filter_reason: str | None = None
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class RangeSweepStrategy:
    """High-WR Mean-Reversion engine targeting equilibrium reversion inside ranging regimes."""

    STRATEGY_ID = "PIP_RANGE_SWEEP"
    NAME = "PIP Core High-WR Range Sweep Mean-Reversion v1"

    def __init__(
        self,
        *,
        allowed_sessions: tuple[str, ...] = RANGE_ALLOWED_SESSIONS,
        sl_atr_mult: float = 1.25,
        tp1_r: float = 0.90,
        tp2_r: float = 1.50,
        tp3_r: float = 1.60,
        partial_tp1_pct: float = 0.70,
        min_be_r: float = 0.85,
        max_adx: float = 23.0,
        min_chop: float = 48.0,
    ) -> None:
        norm = tuple(s.strip().upper() for s in allowed_sessions if s and s.strip())
        self.allowed_sessions = norm or RANGE_ALLOWED_SESSIONS
        self.sl_atr_mult = max(0.85, min(1.6, float(sl_atr_mult)))
        self.tp1_r = max(0.70, min(1.30, float(tp1_r)))
        self.tp2_r = max(self.tp1_r + 0.30, float(tp2_r))
        self.tp3_r = max(self.tp2_r, float(tp3_r))
        self.partial_tp1_pct = max(0.0, min(0.85, float(partial_tp1_pct)))
        self.min_be_r = max(0.50, float(min_be_r))
        self.max_adx = float(max_adx)
        self.min_chop = float(min_chop)

    def evaluate(
        self,
        feat: QuantFeatureBar,
        prev: QuantFeatureBar,
        news_blocked: bool = False,
        news_reason: str | None = None,
        timeframe: str = "15m",
        symbol: str = "XAUUSD",
    ) -> RangeSweepEvaluation:
        sym_u = (symbol or "XAUUSD").upper()
        sess_u = (feat.session or "").strip().upper()
        atr_safe = max(0.30, feat.atr14) if feat.atr14 > 0 else 1.5
        cand_dir = 0
        setup_name = "NONE"
        conf = 0.0
        reasons: list[str] = []

        # Buy extreme rules
        buy_extreme = feat.range_pos <= 0.25 or feat.bb_pos <= -0.88
        buy_trigger = (
            feat.sweep_dir == 1
            or feat.wick_sweep_dir == 1
            or feat.near_pdh_pdl == -1
            or (feat.bb_pos <= -0.95 and feat.rsi14 <= 34.0)
        )
        buy_confirm = feat.close > feat.open and (feat.wick_ratio_lower >= 0.30 or feat.close > prev.open)
        buy_htf_ok = not (feat.htf_4h_trend == -1 and feat.htf_1h_trend == -1 and feat.adx14 >= 20.0)

        # Sell extreme rules (exact mirror)
        sell_extreme = feat.range_pos >= 0.75 or feat.bb_pos >= 0.88
        sell_trigger = (
            feat.sweep_dir == -1
            or feat.wick_sweep_dir == -1
            or feat.near_pdh_pdl == 1
            or (feat.bb_pos >= 0.95 and feat.rsi14 >= 66.0)
        )
        sell_confirm = feat.close < feat.open and (feat.wick_ratio_upper >= 0.30 or feat.close < prev.open)
        sell_htf_ok = not (feat.htf_4h_trend == 1 and feat.htf_1h_trend == 1 and feat.adx14 >= 20.0)

        if buy_extreme and buy_trigger and buy_confirm and buy_htf_ok:
            cand_dir = 1
            setup_name = "RANGE_SWEEP_LOW"
            conf = 80.0 + (5.0 if feat.wick_sweep_dir == 1 else 0.0) + (4.0 if feat.near_pdh_pdl == -1 else 0.0)
            reasons.append(f"Range Low Sweep/Exhaustion (pos={feat.range_pos:.2f}, BB={feat.bb_pos:+.2f}, RSI={feat.rsi14:.1f})")
        elif sell_extreme and sell_trigger and sell_confirm and sell_htf_ok:
            cand_dir = -1
            setup_name = "RANGE_SWEEP_HIGH"
            conf = 80.0 + (5.0 if feat.wick_sweep_dir == -1 else 0.0) + (4.0 if feat.near_pdh_pdl == 1 else 0.0)
            reasons.append(f"Range High Sweep/Exhaustion (pos={feat.range_pos:.2f}, BB={feat.bb_pos:+.2f}, RSI={feat.rsi14:.1f})")

        final_dir = cand_dir
        filter_reason: str | None = None
        if feat.regime not in ("RANGING", "QUIET"):
            final_dir = 0
            filter_reason = f"RANGE_REGIME_BLOCKED:{feat.regime}"
        elif feat.adx14 >= self.max_adx:
            final_dir = 0
            filter_reason = f"RANGE_ADX_TOO_HIGH:{feat.adx14:.1f}>={self.max_adx:.0f}"
        elif feat.chop14 < self.min_chop:
            final_dir = 0
            filter_reason = f"RANGE_CHOP_TOO_LOW:{feat.chop14:.1f}<{self.min_chop:.0f}"
        elif sess_u not in self.allowed_sessions:
            final_dir = 0
            filter_reason = f"RANGE_OFF_SESSION:{feat.session}"
        elif news_blocked:
            final_dir = 0
            filter_reason = news_reason or "NEWS_BLOCKED"
        elif cand_dir == 0:
            final_dir = 0
            filter_reason = "NO_RANGE_SWEEP_SETUP"
        elif cand_dir == 1 and feat.macro_bias < -45.0:
            final_dir = 0
            filter_reason = f"MACRO_VETO:{feat.macro_bias:+.1f}"
        elif cand_dir == -1 and feat.macro_bias > 45.0:
            final_dir = 0
            filter_reason = f"MACRO_VETO:{feat.macro_bias:+.1f}"

        digits = 2 if sym_u.startswith("XAU") else (3 if sym_u.startswith("XAG") or "JPY" in sym_u else 5)
        entry = round(feat.close, digits)
        min_sl = 2.4 if sym_u.startswith("XAU") else (0.15 if sym_u.startswith("XAG") or "JPY" in sym_u else 0.0012)
        max_sl = max(min_sl + 0.3, atr_safe * self.sl_atr_mult)
        sl_dir = final_dir if final_dir != 0 else (cand_dir if cand_dir != 0 else 1)

        raw_struct_sl = (
            (entry - feat.safe_sl_long) if (sl_dir == 1 and 0.0 < feat.safe_sl_long < entry)
            else ((feat.safe_sl_short - entry) if (sl_dir == -1 and feat.safe_sl_short > entry) else max_sl)
        )
        sl_dist = round(max(min_sl, min(max_sl, raw_struct_sl)), digits)
        sl = round(entry - sl_dir * sl_dist, digits)

        # TP1 targets equilibrium (EMA20) when >= 0.80R away, otherwise fixed tp1_r (0.90R)
        tp1_dist = sl_dist * self.tp1_r
        if feat.ema20 > 0:
            ema_dist = (feat.ema20 - entry) * sl_dir
            if sl_dist * 0.80 <= ema_dist <= sl_dist * 1.25:
                tp1_dist = ema_dist
        tp1 = round(entry + sl_dir * tp1_dist, digits)
        tp2 = round(entry + sl_dir * (sl_dist * self.tp2_r), digits)
        tp3 = round(entry + sl_dir * (sl_dist * self.tp3_r), digits)

        if not reasons:
            reasons = [f"Regime={feat.regime}", f"Zone={feat.range_zone}", f"ADX={feat.adx14:.1f}"]
        if filter_reason:
            reasons.append(f"Gate={filter_reason}")

        return RangeSweepEvaluation(
            strategy_id=self.STRATEGY_ID,
            symbol=sym_u,
            timeframe=timeframe,
            ts_ms=feat.ts_ms,
            direction=final_dir,
            setup_name=setup_name,
            confidence=round(min(96.0, conf), 1),
            regime=feat.regime,
            session=feat.session,
            htf_1h_trend=feat.htf_1h_trend,
            htf_4h_trend=feat.htf_4h_trend,
            macro_bias=round(feat.macro_bias, 2),
            news_guard_ok=not news_blocked,
            entry_price=entry,
            sl_price=sl,
            tp1_price=tp1,
            tp2_price=tp2,
            tp3_price=tp3,
            rr_ratio=round(self.tp2_r, 2),
            partial_tp1_pct=self.partial_tp1_pct,
            min_be_r=self.min_be_r,
            range_zone=feat.range_zone,
            struct_leg_num=feat.struct_leg_num,
            filter_reason=filter_reason,
            reasons=reasons,
        )
