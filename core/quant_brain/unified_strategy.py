"""PIP_UNIFIED: Strict Multi-Module High-Confluence Master Strategy (pure Python, zero lookahead)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from core.mtf_context import compute_mtf_vote
from core.quant_brain.feature_engine import QuantFeatureBar

VALID_SESSIONS: tuple[str, ...] = ("ASIA", "LONDON", "NEWYORK")
DEFAULT_ALLOWED_SESSIONS: tuple[str, ...] = ("LONDON", "NEWYORK")


@dataclass(slots=True)
class UnifiedModuleVote:
    module: str
    direction: int
    weight: float
    score: float
    detail: str


@dataclass(slots=True)
class UnifiedEvaluation:
    strategy_id: str
    symbol: str
    timeframe: str
    ts_ms: int
    direction: int
    confluence_score: float
    agreeing_modules: int
    regime: str
    session: str
    is_killzone: bool
    htf_1h_trend: int
    htf_4h_trend: int
    macro_bias: float
    news_guard_ok: bool
    entry_price: float
    sl_price: float
    tp1_price: float
    tp2_price: float
    rr_ratio: float
    tp3_price: float = 0.0
    htf_d1_trend: int = 0
    htf_1h_fractal: int = 0
    htf_4h_fractal: int = 0
    htf_d1_fractal: int = 0
    mtf_vote: int = 0
    adr_usage_dir: float = 0.0
    adr_range_pct: float = 0.0
    mtf_mode: str = "STRICT"
    filter_reason: str | None = None
    reasons: list[str] = field(default_factory=list)
    modules: list[UnifiedModuleVote] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["modules"] = [asdict(m) for m in self.modules]
        return d


class UnifiedConfluenceStrategy:
    """Combines SMC, Liquidity Sweep, Trend/Momentum, Mean Reversion, Session Breakout & MacroBias."""

    STRATEGY_ID = "PIP_UNIFIED"
    NAME = "PIP Core Unified Master Ensemble"
    DEFAULT_WEIGHTS: dict[str, float] = {
        "SMC_STRUCTURE": 24.0,
        "LIQUIDITY_SWEEP": 20.0,
        "TREND_MOMENTUM": 22.0,
        "MEAN_REVERSION": 16.0,
        "SESSION_BREAKOUT": 18.0,
        "MACRO_BIAS": 15.0,
    }

    def __init__(
        self,
        module_weights: dict[str, float] | None = None,
        min_confluence_score: float = 70.0,
        mtf_mode: str = "STRICT",
        allowed_sessions: tuple[str, ...] = DEFAULT_ALLOWED_SESSIONS,
    ) -> None:
        self.module_weights = dict(self.DEFAULT_WEIGHTS)
        if module_weights:
            for k, v in module_weights.items():
                if k in self.module_weights and float(v) > 0:
                    self.module_weights[k] = float(v)
        self.min_confluence_score = float(min_confluence_score)
        m_u = (mtf_mode or "STRICT").upper()
        self.mtf_mode = m_u if m_u in ("STRICT", "SOFT_VOTE", "LEGACY") else "STRICT"
        norm_sessions = tuple(s.strip().upper() for s in allowed_sessions if s and s.strip())
        self.allowed_sessions = norm_sessions or DEFAULT_ALLOWED_SESSIONS

    def _w(self, module: str) -> float:
        return self.module_weights.get(module, self.DEFAULT_WEIGHTS[module])

    def evaluate(
        self,
        feat: QuantFeatureBar,
        prev: QuantFeatureBar,
        news_blocked: bool = False,
        news_reason: str | None = None,
        timeframe: str = "15m",
        symbol: str = "XAUUSD",
    ) -> UnifiedEvaluation:
        modules: list[UnifiedModuleVote] = []

        body = abs(feat.close - feat.open)
        atr_safe = max(0.25, feat.atr14) if feat.atr14 > 0 else 1.0
        not_impulse = body <= 1.15 * atr_safe

        # 1. SMC_STRUCTURE (FVG Retest preferred; BOS gated against chasing stretched tops/bottoms)
        smc_dir = 0
        smc_detail = "Neutral"
        if feat.fvg_dir == 1 and feat.ema_trend >= 0 and feat.close > feat.open and feat.bb_pos <= 0.65 and feat.rsi14 <= 64.0 and not_impulse:
            smc_dir = 1
            smc_detail = "Bullish FVG Retest"
        elif feat.fvg_dir == -1 and feat.ema_trend <= 0 and feat.close < feat.open and feat.bb_pos >= -0.65 and feat.rsi14 >= 36.0 and not_impulse:
            smc_dir = -1
            smc_detail = "Bearish FVG Retest"
        elif feat.bos_dir == 1 and feat.close > feat.open and feat.htf_1h_trend == 1 and feat.bb_pos <= 0.55 and feat.rsi14 <= 64.0 and not_impulse:
            smc_dir = 1
            smc_detail = "Bullish BOS + Candle"
        elif feat.bos_dir == -1 and feat.close < feat.open and feat.htf_1h_trend == -1 and feat.bb_pos >= -0.55 and feat.rsi14 >= 36.0 and not_impulse:
            smc_dir = -1
            smc_detail = "Bearish BOS + Candle"
        w_smc = self._w("SMC_STRUCTURE")
        modules.append(
            UnifiedModuleVote("SMC_STRUCTURE", smc_dir, w_smc, w_smc if smc_dir != 0 else 0.0, smc_detail)
        )

        # 2. LIQUIDITY_SWEEP (Sweep reversal with candle confirmation + PDH/PDL proximity)
        sweep_dir = 0
        sweep_detail = "No sweep"
        if feat.sweep_dir == 1 and feat.close >= feat.open and feat.bb_pos <= 0.60:
            sweep_dir = 1
            sweep_detail = "Bullish Liquidity Sweep"
        elif feat.sweep_dir == -1 and feat.close <= feat.open and feat.bb_pos >= -0.60:
            sweep_dir = -1
            sweep_detail = "Bearish Liquidity Sweep"
        elif feat.near_pdh_pdl == -1 and feat.close > feat.open and feat.rsi14 < 45.0:
            sweep_dir = 1
            sweep_detail = "PDL Bounce Rejection"
        elif feat.near_pdh_pdl == 1 and feat.close < feat.open and feat.rsi14 > 55.0:
            sweep_dir = -1
            sweep_detail = "PDH Rejection"
        w_sweep = self._w("LIQUIDITY_SWEEP")
        modules.append(
            UnifiedModuleVote("LIQUIDITY_SWEEP", sweep_dir, w_sweep, w_sweep if sweep_dir != 0 else 0.0, sweep_detail)
        )

        # 3. TREND_MOMENTUM (Non-chasing EMA20 pullback or ADX/CHOP + HTF alignment)
        trend_dir = 0
        trend_detail = f"EMA={feat.ema_trend:+d} ADX={feat.adx14:.1f}"
        if (
            feat.ema_trend == 1
            and prev.low <= feat.ema20
            and feat.close > feat.ema20
            and feat.close > feat.open
            and feat.bb_pos <= 0.65
            and feat.rsi14 <= 64.0
            and not_impulse
        ):
            trend_dir = 1
            trend_detail = "Bullish EMA20 Pullback"
        elif (
            feat.ema_trend == -1
            and prev.high >= feat.ema20
            and feat.close < feat.ema20
            and feat.close < feat.open
            and feat.bb_pos >= -0.65
            and feat.rsi14 >= 36.0
            and not_impulse
        ):
            trend_dir = -1
            trend_detail = "Bearish EMA20 Pullback"
        elif (
            feat.ema_trend == 1
            and feat.htf_1h_trend == 1
            and feat.htf_4h_trend == 1
            and feat.adx14 >= 20.0
            and feat.chop14 <= 56.0
            and feat.close > feat.open
            and feat.bb_pos <= 0.55
            and feat.rsi14 <= 64.0
            and not_impulse
        ):
            trend_dir = 1
            trend_detail = "Bullish Trend + HTF 1H"
        elif (
            feat.ema_trend == -1
            and feat.htf_1h_trend == -1
            and feat.htf_4h_trend == -1
            and feat.adx14 >= 20.0
            and feat.chop14 <= 56.0
            and feat.close < feat.open
            and feat.bb_pos >= -0.55
            and feat.rsi14 >= 36.0
            and not_impulse
        ):
            trend_dir = -1
            trend_detail = "Bearish Trend + HTF 1H"
        w_trend = self._w("TREND_MOMENTUM")
        modules.append(
            UnifiedModuleVote("TREND_MOMENTUM", trend_dir, w_trend, w_trend if trend_dir != 0 else 0.0, trend_detail)
        )

        # 4. MEAN_REVERSION (Bollinger extreme + RSI reversal)
        mr_dir = 0
        mr_detail = f"BB={feat.bb_pos:+.2f} RSI={feat.rsi14:.1f}"
        if feat.regime in ("RANGING", "QUIET"):
            if feat.bb_pos <= -0.85 and feat.rsi14 <= 38.0 and feat.close > feat.open:
                mr_dir = 1
                mr_detail = "Lower BB + RSI Reversal"
            elif feat.bb_pos >= 0.85 and feat.rsi14 >= 62.0 and feat.close < feat.open:
                mr_dir = -1
                mr_detail = "Upper BB + RSI Reversal"
        w_mr = self._w("MEAN_REVERSION")
        modules.append(
            UnifiedModuleVote("MEAN_REVERSION", mr_dir, w_mr, w_mr if mr_dir != 0 else 0.0, mr_detail)
        )

        # 5. SESSION_BREAKOUT (Active London/NY Donchian only when NOT chasing stretched extremes)
        sess_dir = 0
        sess_detail = f"{feat.session}{' [KZ]' if feat.is_killzone else ''}"
        if feat.session in ("LONDON", "NEWYORK") and not_impulse:
            if feat.donchian_break == 1 and feat.htf_1h_trend == 1 and feat.bb_pos <= 0.55 and feat.rsi14 <= 64.0:
                sess_dir = 1
                sess_detail = f"Donchian High Break ({feat.session})"
            elif feat.donchian_break == -1 and feat.htf_1h_trend == -1 and feat.bb_pos >= -0.55 and feat.rsi14 >= 36.0:
                sess_dir = -1
                sess_detail = f"Donchian Low Break ({feat.session})"
        w_sess = self._w("SESSION_BREAKOUT")
        modules.append(
            UnifiedModuleVote("SESSION_BREAKOUT", sess_dir, w_sess, w_sess if sess_dir != 0 else 0.0, sess_detail)
        )

        # Score technical votes
        tech_modules = modules[:5]
        bull_score = sum(m.weight for m in tech_modules if m.direction == 1)
        bear_score = sum(m.weight for m in tech_modules if m.direction == -1)

        if bull_score > bear_score and bull_score > 0:
            cand_dir = 1
            raw_tech = bull_score
        elif bear_score > bull_score and bear_score > 0:
            cand_dir = -1
            raw_tech = bear_score
        else:
            cand_dir = 0
            raw_tech = 0.0

        agreeing_tech = sum(1 for m in tech_modules if m.direction == cand_dir and cand_dir != 0)

        # 6. MACRO_BIAS
        macro_dir = 0
        macro_score_contrib = 0.0
        macro_detail = f"Bias={feat.macro_bias:+.1f}"
        w_macro = self._w("MACRO_BIAS")
        if cand_dir != 0:
            aligned_val = feat.macro_bias * cand_dir
            if aligned_val >= 10.0:
                macro_dir = cand_dir
                macro_score_contrib = w_macro
                macro_detail = f"Macro Aligned ({feat.macro_bias:+.1f})"
            elif aligned_val <= -35.0:
                macro_dir = -cand_dir
                macro_score_contrib = -round(w_macro * 1.2, 1)
                macro_detail = f"Macro Opposing ({feat.macro_bias:+.1f})"
        modules.append(
            UnifiedModuleVote("MACRO_BIAS", macro_dir, w_macro, max(0.0, macro_score_contrib), macro_detail)
        )

        # Normalize confluence score to 0..100
        # 2 strong modules (~42-46) + HTF + KZ + Macro gives >= 72
        htf_bonus = 0.0
        if cand_dir != 0:
            if feat.htf_1h_trend == cand_dir:
                htf_bonus += 14.0
            elif feat.htf_1h_trend == -cand_dir:
                htf_bonus -= 10.0
            if feat.htf_4h_trend == cand_dir:
                htf_bonus += 8.0
            elif feat.htf_4h_trend == -cand_dir:
                htf_bonus -= 6.0
        kz_bonus = 10.0 if (cand_dir != 0 and feat.is_killzone) else 0.0
        agree_bonus = max(0, agreeing_tech - 1) * 14.0 if cand_dir != 0 else 0.0

        confluence = round(max(0.0, min(100.0, raw_tech + agree_bonus + htf_bonus + kz_bonus + macro_score_contrib)), 1)

        # Strict High-Confluence & Anti-Chasing Gate
        filter_reason: str | None = None
        final_dir = cand_dir
        min_modules = 2 if (feat.is_killzone or (cand_dir != 0 and feat.htf_1h_trend == cand_dir)) else 3
        has_mr = any(m.module == "MEAN_REVERSION" and m.direction == cand_dir for m in tech_modules)
        has_sweep = any(m.module == "LIQUIDITY_SWEEP" and m.direction == cand_dir for m in tech_modules)

        if feat.session not in VALID_SESSIONS:
            final_dir = 0
            filter_reason = f"OFF_SESSION:{feat.session}"
        elif feat.session not in self.allowed_sessions:
            final_dir = 0
            filter_reason = f"SESSION_BLOCKED:{feat.session}"
        elif news_blocked:
            final_dir = 0
            filter_reason = news_reason or "NEWS_BLOCKED"
        elif cand_dir == 0:
            final_dir = 0
            filter_reason = "NO_TECHNICAL_TRIGGER"
        elif agreeing_tech < min_modules:
            final_dir = 0
            filter_reason = f"LOW_CONFLUENCE_MODULES:{agreeing_tech}/{min_modules}"
        elif not has_mr and not has_sweep and body > 1.15 * atr_safe:
            final_dir = 0
            filter_reason = "ANTI_CHASE_IMPULSE_CANDLE"
        elif not has_mr and (
            (cand_dir == 1 and (feat.bb_pos > 0.72 or feat.rsi14 > 66.0))
            or (cand_dir == -1 and (feat.bb_pos < -0.72 or feat.rsi14 < 34.0))
        ):
            final_dir = 0
            filter_reason = f"ANTI_CHASE_EXTENDED(bb={feat.bb_pos:+.2f},rsi={feat.rsi14:.1f})"
        elif feat.macro_bias * cand_dir <= -45.0:
            final_dir = 0
            filter_reason = f"MACRO_VETO:{feat.macro_bias:+.1f}"
        elif feat.regime in ("TRENDING", "VOLATILE") and feat.htf_1h_trend == -cand_dir and feat.htf_4h_trend == -cand_dir:
            final_dir = 0
            filter_reason = "HTF_COUNTER_TREND_VETO"
        elif self.mtf_mode == "STRICT" and feat.htf_d1_warm and feat.htf_4h_warm and (
            feat.htf_d1_trend != cand_dir or feat.htf_4h_trend != cand_dir
        ):
            final_dir = 0
            filter_reason = f"MTF_D1_4H_MISALIGNED(d1={feat.htf_d1_trend:+d},h4={feat.htf_4h_trend:+d})"
        elif self.mtf_mode == "SOFT_VOTE" and feat.htf_d1_warm and feat.htf_4h_warm:
            vote_dir = compute_mtf_vote(feat.htf_d1_trend, feat.htf_4h_fractal, feat.htf_1h_fractal) * cand_dir
            if vote_dir < 2:
                final_dir = 0
                filter_reason = f"MTF_SOFT_VOTE_LOW({vote_dir:+d}<2)"
        elif confluence < self.min_confluence_score:
            final_dir = 0
            filter_reason = f"SCORE_BELOW_THRESHOLD:{confluence:.1f}<{self.min_confluence_score:.0f}"

        digits = 2 if symbol.upper().startswith("XAU") else (3 if symbol.upper().startswith("XAG") or "JPY" in symbol.upper() else 5)
        entry = round(feat.close, digits)
        min_sl = 2.8 if symbol.upper().startswith("XAU") else (0.15 if symbol.upper().startswith("XAG") else (0.15 if "JPY" in symbol.upper() else 0.0015))
        sl_mult = 1.8 if symbol.upper().startswith("XAU") else 1.6
        sl_dist = max(min_sl, feat.atr14 * sl_mult)
        sl_dir = final_dir if final_dir != 0 else (cand_dir if cand_dir != 0 else 1)
        sl = round(entry - sl_dir * sl_dist, digits)
        tp1 = round(entry + sl_dir * (sl_dist * 1.2), digits)
        tp2 = round(entry + sl_dir * (sl_dist * 2.0), digits)
        tp3 = round(entry + sl_dir * (sl_dist * 3.0), digits)

        reasons = [f"{m.module}: {m.detail}" for m in modules if m.direction != 0]
        if not reasons:
            reasons = [f"Regime={feat.regime}", f"Session={feat.session}"]
        if filter_reason:
            reasons.append(f"Gate={filter_reason}")

        mtf_vote_val = compute_mtf_vote(feat.htf_d1_trend, feat.htf_4h_fractal, feat.htf_1h_fractal)
        ref_dir = final_dir if final_dir != 0 else (cand_dir if cand_dir != 0 else 1)
        adr_dir_val = feat.adr_dir_up if ref_dir == 1 else feat.adr_dir_dn
        return UnifiedEvaluation(
            strategy_id=self.STRATEGY_ID,
            symbol=symbol.upper(),
            timeframe=timeframe,
            ts_ms=feat.ts_ms,
            direction=final_dir,
            confluence_score=confluence,
            agreeing_modules=agreeing_tech,
            regime=feat.regime,
            session=feat.session,
            is_killzone=feat.is_killzone,
            htf_1h_trend=feat.htf_1h_trend,
            htf_4h_trend=feat.htf_4h_trend,
            macro_bias=round(feat.macro_bias, 2),
            news_guard_ok=not news_blocked,
            entry_price=entry,
            sl_price=sl,
            tp1_price=tp1,
            tp2_price=tp2,
            tp3_price=tp3,
            rr_ratio=3.0,
            htf_d1_trend=feat.htf_d1_trend,
            htf_1h_fractal=feat.htf_1h_fractal,
            htf_4h_fractal=feat.htf_4h_fractal,
            htf_d1_fractal=feat.htf_d1_fractal,
            mtf_vote=mtf_vote_val,
            adr_usage_dir=round(adr_dir_val, 3),
            adr_range_pct=round(feat.adr_range_pct, 3),
            mtf_mode=self.mtf_mode,
            filter_reason=filter_reason,
            reasons=reasons,
            modules=modules,
        )
