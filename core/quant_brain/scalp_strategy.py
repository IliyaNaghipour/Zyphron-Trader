"""PIP_SCALP: Dedicated M5 Gold (XAUUSD) High-Win-Rate Early-Risk-Free Scalp Engine (pure Python)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from core.quant_brain.feature_engine import QuantFeatureBar

SCALP_ACTIVE_SESSIONS: tuple[str, ...] = ("LONDON", "NEWYORK")


@dataclass(slots=True)
class ScalpEvaluation:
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
    macro_bias: float
    news_guard_ok: bool
    entry_price: float
    sl_price: float
    tp1_price: float
    tp2_price: float
    tp3_price: float
    be_lock_price: float
    rr_ratio: float
    order_type: str = "MARKET"
    limit_price: float = 0.0
    htf_4h_trend: int = 0
    htf_d1_trend: int = 0
    htf_1h_fractal: int = 0
    htf_4h_fractal: int = 0
    adr_range_pct: float = 0.0
    filter_reason: str | None = None
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class GoldScalpStrategy:
    """High-win-rate M5 XAUUSD scalper using EMA20 Pullback + BB Mean-Reversion with Early Positive RF."""

    STRATEGY_ID = "PIP_SCALP"
    NAME = "XAUUSD M5 Early-RF Scalper"

    def __init__(
        self,
        allowed_sessions: tuple[str, ...] = SCALP_ACTIVE_SESSIONS,
        max_spread_atr_ratio: float = 0.12,
        block_trending_london: bool = True,
    ) -> None:
        norm_sessions = tuple(s.strip().upper() for s in allowed_sessions if s and s.strip())
        self.allowed_sessions = norm_sessions or SCALP_ACTIVE_SESSIONS
        self.max_spread_atr_ratio = max(0.0, float(max_spread_atr_ratio))
        self.block_trending_london = bool(block_trending_london)

    def evaluate(
        self,
        feat: QuantFeatureBar,
        prev: QuantFeatureBar,
        news_blocked: bool = False,
        news_reason: str | None = None,
        timeframe: str = "5m",
        symbol: str = "XAUUSD",
        spread_pts: float | None = None,
    ) -> ScalpEvaluation:
        sym_u = symbol.upper()
        atr_safe = max(0.30, feat.atr14) if feat.atr14 > 0 else 1.5
        body = abs(feat.close - feat.open)
        cand_dir = 0
        setup_name = "NONE"
        conf = 0.0
        reasons: list[str] = []

        # 1. BB Mean Reversion Exhaustion (only in non-trending regimes & non-opposing 1H/4H HTF)
        in_mr_regime = feat.regime in ("RANGING", "QUIET")
        if (
            in_mr_regime
            and feat.bb_pos <= -0.82
            and feat.rsi14 <= 36.0
            and feat.close > feat.open
            and feat.htf_1h_trend != -1
            and feat.htf_4h_trend != -1
        ):
            cand_dir = 1
            setup_name = "SCALP_BB_MR"
            conf = 78.0 + (4.0 if feat.is_killzone else 0.0)
            reasons.append(f"Lower BB Snapback (BB={feat.bb_pos:+.2f}, RSI={feat.rsi14:.1f})")
        elif (
            in_mr_regime
            and feat.bb_pos >= 0.82
            and feat.rsi14 >= 64.0
            and feat.close < feat.open
            and feat.htf_1h_trend != 1
            and feat.htf_4h_trend != 1
        ):
            cand_dir = -1
            setup_name = "SCALP_BB_MR"
            conf = 78.0 + (4.0 if feat.is_killzone else 0.0)
            reasons.append(f"Upper BB Snapback (BB={feat.bb_pos:+.2f}, RSI={feat.rsi14:.1f})")

        # 2. Non-chasing EMA20 Pullback strictly aligned with HTF 1H + 4H
        elif body <= 1.15 * atr_safe:
            if (
                feat.ema_trend == 1
                and feat.htf_1h_trend == 1
                and feat.htf_4h_trend == 1
                and prev.low <= feat.ema20
                and feat.close > feat.ema20
                and feat.close > feat.open
                and feat.bb_pos <= 0.55
                and feat.rsi14 <= 62.0
            ):
                cand_dir = 1
                setup_name = "SCALP_EMA20_PULLBACK"
                conf = 78.0 + (4.0 if feat.is_killzone else 0.0)
                reasons.append("Bullish M5 EMA20 Pullback + 1H/4H HTF")
            elif (
                feat.ema_trend == -1
                and feat.htf_1h_trend == -1
                and feat.htf_4h_trend == -1
                and prev.high >= feat.ema20
                and feat.close < feat.ema20
                and feat.close < feat.open
                and feat.bb_pos >= -0.55
                and feat.rsi14 >= 38.0
            ):
                cand_dir = -1
                setup_name = "SCALP_EMA20_PULLBACK"
                conf = 78.0 + (4.0 if feat.is_killzone else 0.0)
                reasons.append("Bearish M5 EMA20 Pullback + 1H/4H HTF")

        # Liquid window + TF-scaled minimum ATR volatility check (1m & 5m supported!)
        tf_raw = (timeframe or "5m").strip()
        tf_norm = "1M" if tf_raw == "1M" else tf_raw.lower()
        in_liquid_window = 7 <= feat.utc_hour <= 20
        xau_min_atr = 0.30 if tf_norm == "1m" else 1.5
        low_atr = sym_u.startswith("XAU") and 0.0 < feat.atr14 < xau_min_atr
        filter_reason: str | None = None
        final_dir = cand_dir

        sess_u = (feat.session or "").strip().upper()
        max_spread = self.max_spread_atr_ratio * feat.atr14
        wide_spread = (
            spread_pts is not None
            and spread_pts > 0
            and self.max_spread_atr_ratio > 0
            and feat.atr14 > 0
            and spread_pts > max_spread
        )

        if not in_liquid_window:
            final_dir = 0
            filter_reason = f"SCALP_ILLIQUID_HOUR:{feat.utc_hour:02d}UTC"
        elif sess_u not in self.allowed_sessions:
            final_dir = 0
            filter_reason = f"SCALP_OFF_SESSION:{feat.session}"
        elif low_atr:
            final_dir = 0
            filter_reason = f"SCALP_LOW_ATR:{feat.atr14:.2f}"
        elif wide_spread:
            final_dir = 0
            filter_reason = f"SCALP_WIDE_SPREAD:{spread_pts:.2f}>{max_spread:.2f}"
        elif news_blocked:
            final_dir = 0
            filter_reason = news_reason or "NEWS_BLOCKED"
        elif cand_dir == 0:
            final_dir = 0
            filter_reason = "NO_SCALP_SETUP"
        elif feat.macro_bias * cand_dir <= -55.0:
            final_dir = 0
            filter_reason = f"MACRO_VETO:{feat.macro_bias:+.1f}"
        elif feat.htf_d1_warm and setup_name == "SCALP_EMA20_PULLBACK" and feat.htf_d1_trend != cand_dir:
            final_dir = 0
            filter_reason = f"MTF_D1_MISALIGNED(d1={feat.htf_d1_trend:+d})"
        elif feat.htf_d1_warm and setup_name == "SCALP_BB_MR" and feat.htf_d1_trend == -cand_dir:
            final_dir = 0
            filter_reason = f"MTF_D1_COUNTER_TREND(d1={feat.htf_d1_trend:+d})"
        elif self.block_trending_london and sess_u == "LONDON" and feat.regime == "TRENDING":
            final_dir = 0
            filter_reason = "SCALP_GATED_LONDON_TRENDING"

        digits = 2 if sym_u.startswith("XAU") else (3 if sym_u.startswith("XAG") or "JPY" in sym_u else 5)
        entry = round(feat.close, digits)
        min_sl = (0.80 if tf_norm == "1m" else 2.0) if sym_u.startswith("XAU") else 0.0010
        sl_dist = max(min_sl, atr_safe * 2.2) if sym_u.startswith("XAU") else max(min_sl, atr_safe * 2.0)
        sl_dir = final_dir if final_dir != 0 else (cand_dir if cand_dir != 0 else 1)

        sl = round(entry - sl_dir * sl_dist, digits)
        tp1 = round(entry + sl_dir * (sl_dist * 0.65), digits)
        tp2 = round(entry + sl_dir * (sl_dist * 1.30), digits)
        tp3 = round(entry + sl_dir * (sl_dist * 2.20), digits)
        be_lock = round(entry + sl_dir * (sl_dist * 0.14), digits)
        order_type = "MARKET"
        limit_price = 0.0
        if final_dir != 0 and setup_name == "SCALP_EMA20_PULLBACK":
            pull_off = min(0.28 * atr_safe, 0.45 if sym_u.startswith("XAU") else 0.0004)
            order_type = "LIMIT"
            limit_price = round(entry - sl_dir * pull_off, digits)

        if not reasons:
            reasons = [f"Regime={feat.regime}", f"Session={feat.session}"]
        if filter_reason:
            reasons.append(f"Gate={filter_reason}")

        return ScalpEvaluation(
            strategy_id=self.STRATEGY_ID,
            symbol=sym_u,
            timeframe=timeframe,
            ts_ms=feat.ts_ms,
            direction=final_dir,
            setup_name=setup_name,
            confidence=round(min(98.0, conf), 1),
            regime=feat.regime,
            session=feat.session,
            htf_1h_trend=feat.htf_1h_trend,
            macro_bias=round(feat.macro_bias, 2),
            news_guard_ok=not news_blocked,
            entry_price=entry,
            sl_price=sl,
            tp1_price=tp1,
            tp2_price=tp2,
            tp3_price=tp3,
            be_lock_price=be_lock,
            rr_ratio=2.2,
            order_type=order_type,
            limit_price=limit_price,
            htf_4h_trend=feat.htf_4h_trend,
            htf_d1_trend=feat.htf_d1_trend,
            htf_1h_fractal=feat.htf_1h_fractal,
            htf_4h_fractal=feat.htf_4h_fractal,
            adr_range_pct=round(feat.adr_range_pct, 3),
            filter_reason=filter_reason,
            reasons=reasons,
        )
