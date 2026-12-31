"""PIP_SCALP v2: Dedicated M5 XAUUSD Asymmetric-Payoff Structural Scalper (pure Python, zero lookahead).

Key fixes over v1 (which had 0.33 payoff ratio from 2.2x ATR SL vs 0.65R TP1 & 0.14R BE choke):
- Hard Anti-Mid-Range gate: refuses entries in MID_RANGE unless confirmed Flag breakout
- Structural SL behind sweep/swing wick capped strictly to 1.1..1.5 x ATR
- Positive payoff targets: TP1=1.6R, TP2=2.4R, TP3=3.2R; BE lock ONLY after +1.0R (never 0.14R)
- Adds SCALP_SWEEP_SR (stop-hunt wick rejection at Discount/Support or Premium/Resistance)
  and SCALP_FLAG_CONTINUATION (aligned Flag breakout)
- Tight spread guard (<= 0.10 x ATR and <= 0.10 x SL)
"""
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
    htf_15m_trend: int = 0
    htf_5m_trend: int = 0
    mtf_consensus_score: float = 0.0
    adr_range_pct: float = 0.0
    range_zone: str = "MID_RANGE"
    struct_leg_num: int = 0
    filter_reason: str | None = None
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class GoldScalpStrategy:
    """Asymmetric-Payoff M5 XAUUSD scalper: Discount/Premium Sweeps, Flags & HTF Pullbacks."""

    STRATEGY_ID = "PIP_SCALP"
    NAME = "XAUUSD M5 Structural Scalper v4"

    def __init__(
        self,
        allowed_sessions: tuple[str, ...] = SCALP_ACTIVE_SESSIONS,
        blocked_sessions: tuple[str, ...] | set[str] = (),
        max_spread_atr_ratio: float | None = None,
        block_trending_london: bool = False,
        sl_atr_mult: float = 1.55,
        tp1_r: float = 1.75,
        tp2_r: float = 2.70,
        tp3_r: float = 3.80,
        min_be_r: float = 1.30,
        partial_tp1_pct: float = 0.15,
        enforce_anti_mid_range: bool = True,
        min_adx_trend: float = 16.0,
        min_mtf_consensus: float = 35.0,
        enable_bb_mr: bool = False,
        blocked_hours: tuple[int, ...] | set[int] = (),
        allowed_regimes: tuple[str, ...] | set[str] = ("TRENDING", "VOLATILE"),
        blocked_regimes: tuple[str, ...] | set[str] = (),
    ) -> None:
        norm_sessions = tuple(s.strip().upper() for s in allowed_sessions if s and s.strip())
        self.allowed_sessions = norm_sessions or SCALP_ACTIVE_SESSIONS
        self.blocked_sessions: frozenset[str] = frozenset(str(s).strip().upper() for s in blocked_sessions if s and str(s).strip())
        self.max_spread_atr_ratio = None if max_spread_atr_ratio is None else max(0.0, float(max_spread_atr_ratio))
        self.block_trending_london = bool(block_trending_london)
        self.sl_atr_mult = max(0.9, min(3.2, float(sl_atr_mult)))
        self.tp1_r = max(1.2, float(tp1_r))
        self.tp2_r = max(self.tp1_r + 0.4, float(tp2_r))
        self.tp3_r = max(self.tp2_r + 0.4, float(tp3_r))
        self.min_be_r = max(0.8, float(min_be_r))
        self.partial_tp1_pct = max(0.0, min(0.85, float(partial_tp1_pct)))
        self.enforce_anti_mid_range = bool(enforce_anti_mid_range)
        self.min_adx_trend = float(min_adx_trend)
        self.min_mtf_consensus = max(0.0, float(min_mtf_consensus))
        self.enable_bb_mr = bool(enable_bb_mr)
        self.blocked_hours: frozenset[int] = frozenset(int(h) for h in blocked_hours)
        self.allowed_regimes: frozenset[str] = frozenset(str(r).strip().upper() for r in allowed_regimes if r)
        self.blocked_regimes: frozenset[str] = frozenset(str(r).strip().upper() for r in blocked_regimes if r and str(r).strip())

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

        at_discount = feat.range_zone in ("DISCOUNT", "BREAKOUT_DN") or feat.range_pos <= 0.36
        at_premium = feat.range_zone in ("PREMIUM", "BREAKOUT_UP") or feat.range_pos >= 0.64

        # 1. Trend-Aligned Stop-Hunt Sweep + Wick Rejection (15m bridge + weighted MTF consensus)
        if (
            (feat.wick_sweep_dir == 1 or feat.sweep_dir == 1)
            and feat.close > feat.open
            and feat.wick_ratio_lower >= 0.35
            and feat.htf_15m_trend == 1
            and feat.mtf_consensus_score >= self.min_mtf_consensus
            and not (feat.htf_d1_warm and feat.htf_d1_trend == -1)
        ):
            cand_dir = 1
            setup_name = "SCALP_SWEEP_SR"
            conf = 84.0 + (4.0 if feat.is_killzone else 0.0) + (3.0 if feat.near_sr_dir == 1 else 0.0)
            reasons.append(f"SSL Trend-Aligned Sweep (pos={feat.range_pos:.2f}, mtf={feat.mtf_consensus_score:+.0f})")
        elif (
            (feat.wick_sweep_dir == -1 or feat.sweep_dir == -1)
            and feat.close < feat.open
            and feat.wick_ratio_upper >= 0.35
            and feat.htf_15m_trend == -1
            and feat.mtf_consensus_score <= -self.min_mtf_consensus
            and not (feat.htf_d1_warm and feat.htf_d1_trend == 1)
        ):
            cand_dir = -1
            setup_name = "SCALP_SWEEP_SR"
            conf = 84.0 + (4.0 if feat.is_killzone else 0.0) + (3.0 if feat.near_sr_dir == -1 else 0.0)
            reasons.append(f"BSL Trend-Aligned Sweep (pos={feat.range_pos:.2f}, mtf={feat.mtf_consensus_score:+.0f})")

        # 2. Confirmed Flag Continuation aligned with 15m bridge + weighted MTF consensus
        elif (
            feat.flag_dir == 1
            and feat.htf_15m_trend == 1
            and feat.mtf_consensus_score >= self.min_mtf_consensus
            and not (feat.htf_d1_warm and feat.htf_d1_trend == -1)
            and feat.close > feat.open
        ):
            cand_dir = 1
            setup_name = "SCALP_FLAG_CONTINUATION"
            conf = 82.0 + (4.0 if feat.is_killzone else 0.0)
            reasons.append(f"Bullish Flag Breakout + MTF (leg={feat.struct_leg_num})")
        elif (
            feat.flag_dir == -1
            and feat.htf_15m_trend == -1
            and feat.mtf_consensus_score <= -self.min_mtf_consensus
            and not (feat.htf_d1_warm and feat.htf_d1_trend == 1)
            and feat.close < feat.open
        ):
            cand_dir = -1
            setup_name = "SCALP_FLAG_CONTINUATION"
            conf = 82.0 + (4.0 if feat.is_killzone else 0.0)
            reasons.append(f"Bearish Flag Breakout + MTF (leg={feat.struct_leg_num})")

        # 3. BB Mean Reversion Exhaustion (disabled by default in V3/V4)
        elif (
            self.enable_bb_mr
            and feat.regime in ("RANGING", "QUIET")
            and feat.bb_pos <= -0.82
            and feat.rsi14 <= 36.0
            and feat.close > feat.open
            and feat.htf_1h_trend != -1
            and feat.htf_4h_trend != -1
        ):
            cand_dir = 1
            setup_name = "SCALP_BB_MR"
            conf = 79.0 + (4.0 if feat.is_killzone else 0.0)
            reasons.append(f"Lower BB Snapback (BB={feat.bb_pos:+.2f}, pos={feat.range_pos:.2f})")
        elif (
            self.enable_bb_mr
            and feat.regime in ("RANGING", "QUIET")
            and feat.bb_pos >= 0.82
            and feat.rsi14 >= 64.0
            and feat.close < feat.open
            and feat.htf_1h_trend != 1
            and feat.htf_4h_trend != 1
        ):
            cand_dir = -1
            setup_name = "SCALP_BB_MR"
            conf = 79.0 + (4.0 if feat.is_killzone else 0.0)
            reasons.append(f"Upper BB Snapback (BB={feat.bb_pos:+.2f}, pos={feat.range_pos:.2f})")

        # 4. Non-chasing EMA20 Pullback aligned with 15m bridge + weighted MTF consensus
        elif body <= 1.15 * atr_safe and feat.adx14 >= self.min_adx_trend:
            if (
                feat.ema_trend == 1
                and feat.htf_15m_trend == 1
                and feat.mtf_consensus_score >= self.min_mtf_consensus
                and not (feat.htf_d1_warm and feat.htf_d1_trend == -1)
                and abs(feat.dist_ema20_atr) <= 1.10
                and prev.low <= feat.ema20
                and feat.close > feat.ema20
                and feat.close > feat.open
                and feat.bb_pos <= 0.55
                and feat.rsi14 <= 62.0
            ):
                cand_dir = 1
                setup_name = "SCALP_EMA20_PULLBACK"
                conf = 78.0 + (4.0 if feat.is_killzone else 0.0)
                reasons.append("Bullish EMA20 Pullback + 15m MTF Consensus")
            elif (
                feat.ema_trend == -1
                and feat.htf_15m_trend == -1
                and feat.mtf_consensus_score <= -self.min_mtf_consensus
                and not (feat.htf_d1_warm and feat.htf_d1_trend == 1)
                and abs(feat.dist_ema20_atr) <= 1.10
                and prev.high >= feat.ema20
                and feat.close < feat.ema20
                and feat.close < feat.open
                and feat.bb_pos >= -0.55
                and feat.rsi14 >= 38.0
            ):
                cand_dir = -1
                setup_name = "SCALP_EMA20_PULLBACK"
                conf = 78.0 + (4.0 if feat.is_killzone else 0.0)
                reasons.append("Bearish EMA20 Pullback + 15m MTF Consensus")

        # Peak Killzones (07:00-10:30 & 12:30-16:30 UTC) + Price-relative ATR & SL floors (regime-independent)
        tf_raw = (timeframe or "5m").strip()
        tf_norm = "1M" if tf_raw == "1M" else tf_raw.lower()
        utc_min = feat.utc_hour * 60 + getattr(feat, "utc_minute", 0)
        in_killzone_window = (420 <= utc_min <= 630) or (750 <= utc_min <= 990)
        ref_price = feat.close if feat.close > 0 else 2500.0
        if sym_u.startswith("XAU"):
            # Friction-safe price-relative floors:
            # at $2,000 -> 1m: ATR>=0.44, SL>=1.90 | 5m: ATR>=0.80, SL>=1.50
            # at $3,800 -> 1m: ATR>=0.84, SL>=3.61 | 5m: ATR>=1.52, SL>=2.85
            xau_min_atr = ref_price * (0.00022 if tf_norm == "1m" else 0.00040)
            min_sl = ref_price * (0.00095 if tf_norm == "1m" else 0.00075)
        else:
            xau_min_atr = 0.0
            min_sl = 0.0010
        low_atr = sym_u.startswith("XAU") and 0.0 < feat.atr14 < xau_min_atr

        # Structural SL calculation (friction-safe floor prevents noise stop-outs & spread tax)
        digits = 2 if sym_u.startswith("XAU") else (3 if sym_u.startswith("XAG") or "JPY" in sym_u else 5)
        entry = round(feat.close, digits)
        max_sl = max(min_sl + 0.5, atr_safe * self.sl_atr_mult)
        sl_dir = cand_dir if cand_dir != 0 else 1
        raw_struct_sl = (
            (entry - feat.safe_sl_long) if (sl_dir == 1 and feat.safe_sl_long > 0 and feat.safe_sl_long < entry)
            else ((feat.safe_sl_short - entry) if (sl_dir == -1 and feat.safe_sl_short > entry) else max_sl)
        )
        sl_dist = round(max(min_sl, min(max_sl, raw_struct_sl)), digits)

        filter_reason: str | None = None
        final_dir = cand_dir
        sess_u = (feat.session or "").strip().upper()
        eff_spread_atr_ratio = (
            self.max_spread_atr_ratio
            if self.max_spread_atr_ratio is not None
            else (0.45 if tf_norm == "1m" else 0.18)
        )
        eff_spread_sl_ratio = 0.16 if tf_norm == "1m" else 0.14
        max_spread_atr = eff_spread_atr_ratio * feat.atr14
        wide_spread = (
            spread_pts is not None
            and spread_pts > 0
            and eff_spread_atr_ratio > 0
            and (
                (feat.atr14 > 0 and spread_pts > max_spread_atr)
                or (sl_dist > 0 and spread_pts > eff_spread_sl_ratio * sl_dist)
            )
        )

        # Opposing magnetic target block (don't BUY directly into bearish Lower-1 dump)
        opposing_magnet = (
            (cand_dir == 1 and feat.struct_bias == -1 and feat.magnetic_target_kind == "LOWER_1_POOL" and setup_name != "SCALP_SWEEP_SR")
            or (cand_dir == -1 and feat.struct_bias == 1 and feat.magnetic_target_kind == "UPPER_3_POOL" and setup_name != "SCALP_SWEEP_SR")
        )

        if not in_killzone_window:
            final_dir = 0
            filter_reason = f"SCALP_OUTSIDE_KILLZONE:{feat.utc_hour:02d}:{getattr(feat, 'utc_minute', 0):02d}UTC"
        elif feat.utc_hour in self.blocked_hours:
            final_dir = 0
            filter_reason = f"SCALP_BLOCKED_HOUR:{feat.utc_hour:02d}UTC"
        elif (self.allowed_regimes and feat.regime.upper() not in self.allowed_regimes) or feat.regime.upper() in self.blocked_regimes:
            final_dir = 0
            filter_reason = f"SCALP_REGIME_FILTER:{feat.regime}"
        elif sess_u not in self.allowed_sessions or sess_u in self.blocked_sessions:
            final_dir = 0
            filter_reason = f"SCALP_OFF_SESSION:{feat.session}"
        elif low_atr:
            final_dir = 0
            filter_reason = f"SCALP_LOW_ATR:{feat.atr14:.2f}"
        elif wide_spread:
            final_dir = 0
            filter_reason = f"SCALP_WIDE_SPREAD:{spread_pts:.2f}"
        elif news_blocked:
            final_dir = 0
            filter_reason = news_reason or "NEWS_BLOCKED"
        elif self.block_trending_london and sess_u == "LONDON" and feat.regime == "TRENDING":
            final_dir = 0
            filter_reason = "SCALP_GATED_LONDON_TRENDING"
        elif cand_dir == 0:
            final_dir = 0
            filter_reason = "NO_SCALP_SETUP"
        elif tf_norm == "1m" and feat.htf_5m_warm and feat.htf_5m_trend != cand_dir:
            final_dir = 0
            filter_reason = f"MTF_5M_MISALIGNED(m5={feat.htf_5m_trend:+d})"
        elif feat.htf_15m_warm and feat.htf_15m_trend != cand_dir:
            final_dir = 0
            filter_reason = f"MTF_15M_MISALIGNED(m15={feat.htf_15m_trend:+d})"
        elif feat.mtf_consensus_score * cand_dir < self.min_mtf_consensus:
            final_dir = 0
            filter_reason = f"MTF_CONSENSUS_WEAK({feat.mtf_consensus_score:+.1f})"
        elif self.enforce_anti_mid_range and feat.is_mid_range and setup_name != "SCALP_FLAG_CONTINUATION":
            final_dir = 0
            filter_reason = f"MID_RANGE_BLOCKED(pos={feat.range_pos:.2f})"
        elif self.enforce_anti_mid_range and setup_name == "SCALP_BB_MR" and ((cand_dir == 1 and not at_discount) or (cand_dir == -1 and not at_premium)):
            final_dir = 0
            filter_reason = f"MID_RANGE_BLOCKED(pos={feat.range_pos:.2f})"
        elif opposing_magnet:
            final_dir = 0
            filter_reason = f"OPPOSING_LIQUIDITY_TARGET({feat.magnetic_target_kind})"
        elif feat.macro_bias * cand_dir <= -50.0:
            final_dir = 0
            filter_reason = f"MACRO_VETO:{feat.macro_bias:+.1f}"
        elif feat.htf_d1_warm and setup_name in ("SCALP_EMA20_PULLBACK", "SCALP_FLAG_CONTINUATION") and feat.htf_d1_trend != cand_dir:
            final_dir = 0
            filter_reason = f"MTF_D1_MISALIGNED(d1={feat.htf_d1_trend:+d})"
        elif feat.htf_d1_warm and setup_name == "SCALP_BB_MR" and feat.htf_d1_trend == -cand_dir:
            final_dir = 0
            filter_reason = f"MTF_D1_COUNTER_TREND(d1={feat.htf_d1_trend:+d})"

        sl_dir_out = final_dir if final_dir != 0 else sl_dir
        sl = round(entry - sl_dir_out * sl_dist, digits)
        tp1 = round(entry + sl_dir_out * (sl_dist * self.tp1_r), digits)
        tp2 = round(entry + sl_dir_out * (sl_dist * self.tp2_r), digits)
        tp3 = round(entry + sl_dir_out * (sl_dist * self.tp3_r), digits)
        # BE lock price set to +0.08R (covers fees) — ONLY activated by PositionAutoManager after min_be_r!
        be_lock = round(entry + sl_dir_out * (sl_dist * 0.08), digits)

        # V3: Eliminate adverse selection from deep LIMIT pullbacks — always MARKET execution
        order_type = "MARKET"
        limit_price = 0.0

        if not reasons:
            reasons = [f"Regime={feat.regime}", f"Zone={feat.range_zone}", f"Session={feat.session}"]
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
            rr_ratio=round(self.tp3_r, 2),
            order_type=order_type,
            limit_price=limit_price,
            htf_4h_trend=feat.htf_4h_trend,
            htf_d1_trend=feat.htf_d1_trend,
            htf_1h_fractal=feat.htf_1h_fractal,
            htf_4h_fractal=feat.htf_4h_fractal,
            htf_15m_trend=feat.htf_15m_trend,
            htf_5m_trend=feat.htf_5m_trend,
            mtf_consensus_score=round(feat.mtf_consensus_score, 1),
            adr_range_pct=round(feat.adr_range_pct, 3),
            range_zone=feat.range_zone,
            struct_leg_num=feat.struct_leg_num,
            filter_reason=filter_reason,
            reasons=reasons,
        )
