"""PIP_UNIFIED v2: Strict Multi-Module Structural + Macro Master Strategy (pure Python, zero lookahead).

Upgrades over v1:
- Anti-Mid-Range Gate: blocks entries in MID_RANGE (0.38..0.62) unless confirmed Flag breakout
- Adds STRUCTURE_1234, FLAG_CHANNEL, and SR_ZONE confluence modules
- Opposing Liquidity Target Gate: refuses BUY into bearish Lower-1 pool / SELL into bullish Upper-3 pool
- Structural SL behind sweep/swing wick capped cleanly (1.6x ATR max) with asymmetric RR (1.5R / 2.2R / 3.2R)
- Integrates Oil/Gold intermarket bias inside MACRO_BIAS
"""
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
    range_zone: str = "MID_RANGE"
    struct_leg_num: int = 0
    magnetic_target_kind: str = "NONE"
    oil_macro_bias: float = 0.0
    mtf_mode: str = "STRICT"
    min_confirmations: int = 3
    filter_reason: str | None = None
    reasons: list[str] = field(default_factory=list)
    modules: list[UnifiedModuleVote] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["modules"] = [asdict(m) for m in self.modules]
        return d


class UnifiedConfluenceStrategy:
    """Combines SMC, Liquidity Sweep, Trend, Mean Reversion, Session, Structure 1-2-3-4, Flags, S/R & Macro/Oil."""

    STRATEGY_ID = "PIP_UNIFIED"
    NAME = "PIP Core Unified Master Ensemble v2"
    DEFAULT_WEIGHTS: dict[str, float] = {
        "LIQUIDITY_SWEEP": 28.0,
        "TREND_MOMENTUM": 24.0,
        "STRUCTURE_1234": 18.0,
        "MEAN_REVERSION": 14.0,
        "MACRO_BIAS": 14.0,
        "SESSION_BREAKOUT": 8.0,
        "SMC_STRUCTURE": 8.0,
        "V5_AUTO_STRUCTURE": 16.0,
        "SR_ZONE": 4.0,
        "FLAG_CHANNEL": 4.0,
    }

    def __init__(
        self,
        module_weights: dict[str, float] | None = None,
        min_confluence_score: float = 65.0,
        mtf_mode: str = "STRICT",
        allowed_sessions: tuple[str, ...] = DEFAULT_ALLOWED_SESSIONS,
        blocked_sessions: tuple[str, ...] | set[str] = (),
        enforce_anti_mid_range: bool = True,
        sl_atr_mult: float = 1.35,
        tp1_r: float = 1.5,
        tp2_r: float = 2.2,
        tp3_r: float = 3.0,
        blocked_hours: tuple[int, ...] | set[int] = (),
        allowed_regimes: tuple[str, ...] | set[str] = (),
        blocked_regimes: tuple[str, ...] | set[str] = (),
        max_sl_atr_cap: float = 1.40,
        partial_tp1_pct: float = 0.25,
        min_be_r: float = 1.15,
        min_confirmations: int | None = None,
    ) -> None:
        self.module_weights = dict(self.DEFAULT_WEIGHTS)
        if module_weights:
            for k, v in module_weights.items():
                if k in self.module_weights and float(v) >= 0.0:
                    self.module_weights[k] = float(v)
        self.min_confluence_score = float(min_confluence_score)
        m_u = (mtf_mode or "STRICT").upper()
        self.mtf_mode = m_u if m_u in ("STRICT", "SOFT_VOTE", "LEGACY") else "STRICT"
        norm_sessions = tuple(s.strip().upper() for s in allowed_sessions if s and s.strip())
        self.allowed_sessions = norm_sessions or DEFAULT_ALLOWED_SESSIONS
        self.blocked_sessions: frozenset[str] = frozenset(str(s).strip().upper() for s in blocked_sessions if s and str(s).strip())
        self.enforce_anti_mid_range = bool(enforce_anti_mid_range)
        self.sl_atr_mult = max(1.0, min(2.0, float(sl_atr_mult)))
        self.tp1_r = max(1.2, float(tp1_r))
        self.tp2_r = max(self.tp1_r + 0.4, float(tp2_r))
        self.tp3_r = max(self.tp2_r + 0.5, float(tp3_r))
        self.blocked_hours: frozenset[int] = frozenset(int(h) for h in blocked_hours)
        self.allowed_regimes: frozenset[str] = frozenset(str(r).strip().upper() for r in allowed_regimes if r)
        self.blocked_regimes: frozenset[str] = frozenset(str(r).strip().upper() for r in blocked_regimes if r and str(r).strip())
        self.max_sl_atr_cap = max(1.0, float(max_sl_atr_cap))
        self.partial_tp1_pct = max(0.0, min(0.85, float(partial_tp1_pct)))
        self.min_be_r = max(0.8, float(min_be_r))
        if min_confirmations is not None:
            self.min_confirmations = max(1, min(5, int(min_confirmations)))
            self._explicit_min_confirmations = True
        else:
            self.min_confirmations = 3
            self._explicit_min_confirmations = False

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

        # 1. SMC_STRUCTURE (uses TRUE fvg_retest_dir — never raw impulse gap candle)
        smc_dir = 0
        smc_detail = "Neutral"
        if feat.fvg_retest_dir == 1 and feat.ema_trend >= 0 and feat.close > feat.open and feat.bb_pos <= 0.65 and feat.rsi14 <= 64.0 and not_impulse:
            smc_dir = 1
            smc_detail = "Bullish FVG Retest"
        elif feat.fvg_retest_dir == -1 and feat.ema_trend <= 0 and feat.close < feat.open and feat.bb_pos >= -0.65 and feat.rsi14 >= 36.0 and not_impulse:
            smc_dir = -1
            smc_detail = "Bearish FVG Retest"
        elif feat.bos_dir == 1 and feat.close > feat.open and feat.htf_1h_trend == 1 and feat.bb_pos <= 0.55 and feat.rsi14 <= 64.0 and not_impulse:
            smc_dir = 1
            smc_detail = "Bullish BOS + Candle"
        elif feat.bos_dir == -1 and feat.close < feat.open and feat.htf_1h_trend == -1 and feat.bb_pos >= -0.55 and feat.rsi14 >= 36.0 and not_impulse:
            smc_dir = -1
            smc_detail = "Bearish BOS + Candle"
        w_smc = self._w("SMC_STRUCTURE")
        modules.append(UnifiedModuleVote("SMC_STRUCTURE", smc_dir, w_smc, w_smc if smc_dir != 0 else 0.0, smc_detail))

        # 2. LIQUIDITY_SWEEP
        sweep_dir = 0
        sweep_detail = "No sweep"
        if (feat.sweep_dir == 1 or feat.wick_sweep_dir == 1) and feat.close >= feat.open and feat.bb_pos <= 0.60:
            sweep_dir = 1
            sweep_detail = "Bullish Stop-Hunt Sweep"
        elif (feat.sweep_dir == -1 or feat.wick_sweep_dir == -1) and feat.close <= feat.open and feat.bb_pos >= -0.60:
            sweep_dir = -1
            sweep_detail = "Bearish Stop-Hunt Sweep"
        elif feat.near_pdh_pdl == -1 and feat.close > feat.open and feat.rsi14 < 45.0:
            sweep_dir = 1
            sweep_detail = "PDL Bounce Rejection"
        elif feat.near_pdh_pdl == 1 and feat.close < feat.open and feat.rsi14 > 55.0:
            sweep_dir = -1
            sweep_detail = "PDH Rejection"
        w_sweep = self._w("LIQUIDITY_SWEEP")
        modules.append(UnifiedModuleVote("LIQUIDITY_SWEEP", sweep_dir, w_sweep, w_sweep if sweep_dir != 0 else 0.0, sweep_detail))

        # 3. TREND_MOMENTUM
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
            trend_detail = "Bullish Trend + HTF"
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
            trend_detail = "Bearish Trend + HTF"
        w_trend = self._w("TREND_MOMENTUM")
        modules.append(UnifiedModuleVote("TREND_MOMENTUM", trend_dir, w_trend, w_trend if trend_dir != 0 else 0.0, trend_detail))

        # 4. MEAN_REVERSION (strictly at Discount/Premium range extremes)
        mr_dir = 0
        mr_detail = f"BB={feat.bb_pos:+.2f} RSI={feat.rsi14:.1f}"
        if feat.regime in ("RANGING", "QUIET"):
            if feat.bb_pos <= -0.85 and feat.rsi14 <= 38.0 and feat.close > feat.open and feat.range_pos <= 0.35:
                mr_dir = 1
                mr_detail = "Discount Lower BB + RSI"
            elif feat.bb_pos >= 0.85 and feat.rsi14 >= 62.0 and feat.close < feat.open and feat.range_pos >= 0.65:
                mr_dir = -1
                mr_detail = "Premium Upper BB + RSI"
        w_mr = self._w("MEAN_REVERSION")
        modules.append(UnifiedModuleVote("MEAN_REVERSION", mr_dir, w_mr, w_mr if mr_dir != 0 else 0.0, mr_detail))

        # 5. SESSION_BREAKOUT (fixed contradiction: breakouts naturally sit near upper/lower BB)
        sess_dir = 0
        sess_detail = f"{feat.session}{' [KZ]' if feat.is_killzone else ''}"
        if feat.session in ("LONDON", "NEWYORK") and not_impulse and feat.adx14 >= 18.0 and feat.chop14 <= 55.0:
            if feat.donchian_break == 1 and feat.htf_1h_trend == 1 and feat.htf_4h_trend == 1 and 0.20 <= feat.bb_pos <= 1.05 and feat.rsi14 <= 70.0 and feat.close > feat.open:
                sess_dir = 1
                sess_detail = f"Donchian High Break ({feat.session})"
            elif feat.donchian_break == -1 and feat.htf_1h_trend == -1 and feat.htf_4h_trend == -1 and -1.05 <= feat.bb_pos <= -0.20 and feat.rsi14 >= 30.0 and feat.close < feat.open:
                sess_dir = -1
                sess_detail = f"Donchian Low Break ({feat.session})"
        w_sess = self._w("SESSION_BREAKOUT")
        modules.append(UnifiedModuleVote("SESSION_BREAKOUT", sess_dir, w_sess, w_sess if sess_dir != 0 else 0.0, sess_detail))

        # 6. STRUCTURE_1234 (4-step legs & magnetic liquidity targeting)
        s1234_dir = 0
        s1234_detail = f"Leg={feat.struct_leg_num} Bias={feat.struct_bias:+d}"
        if feat.struct_bias == 1 and feat.magnetic_target_kind == "UPPER_3_POOL" and feat.room_to_target_atr >= 1.5 and feat.close > feat.open:
            s1234_dir = 1
            s1234_detail = f"Bull 1-2-3-4 -> 3H Pool ({feat.room_to_target_atr:.1f} ATR)"
        elif feat.struct_bias == -1 and feat.magnetic_target_kind == "LOWER_1_POOL" and feat.room_to_target_atr >= 1.5 and feat.close < feat.open:
            s1234_dir = -1
            s1234_detail = f"Bear 1-2-3-4 -> 1L Pool ({feat.room_to_target_atr:.1f} ATR)"
        w_s1234 = self._w("STRUCTURE_1234")
        modules.append(UnifiedModuleVote("STRUCTURE_1234", s1234_dir, w_s1234, w_s1234 if s1234_dir != 0 else 0.0, s1234_detail))

        # 7. FLAG_CHANNEL
        flag_dir = feat.flag_dir
        flag_detail = "Bullish Flag Breakout" if flag_dir == 1 else ("Bearish Flag Breakout" if flag_dir == -1 else "No flag")
        w_flag = self._w("FLAG_CHANNEL")
        modules.append(UnifiedModuleVote("FLAG_CHANNEL", flag_dir, w_flag, w_flag if flag_dir != 0 else 0.0, flag_detail))

        # 8. SR_ZONE
        sr_dir = 0
        sr_detail = f"Zone={feat.range_zone}"
        if feat.near_sr_dir == 1 and feat.range_pos <= 0.42 and feat.close > feat.open:
            sr_dir = 1
            sr_detail = "Support Bounce (Discount)"
        elif feat.near_sr_dir == -1 and feat.range_pos >= 0.58 and feat.close < feat.open:
            sr_dir = -1
            sr_detail = "Resistance Reject (Premium)"
        w_sr = self._w("SR_ZONE")
        modules.append(UnifiedModuleVote("SR_ZONE", sr_dir, w_sr, w_sr if sr_dir != 0 else 0.0, sr_detail))

        # 8b. V5_AUTO_STRUCTURE (fuses auto-drawn V5.1 trendline breaks, CHoCH/BOS & causal structure state)
        v5_st_dir = 0
        v5_st_state = str(getattr(feat, "structure_state", "RANGING") or "RANGING")
        v5_tl_brk = int(getattr(feat, "trendline_break_dir", 0) or 0)
        v5_choch = int(getattr(feat, "choch_dir", 0) or 0)
        v5_st_detail = f"{v5_st_state}"
        if v5_tl_brk == 1 or v5_choch == 1:
            v5_st_dir = 1
            v5_st_detail = f"V5 {'TL Break' if v5_tl_brk == 1 else 'CHoCH'} ▲"
        elif v5_tl_brk == -1 or v5_choch == -1:
            v5_st_dir = -1
            v5_st_detail = f"V5 {'TL Break' if v5_tl_brk == -1 else 'CHoCH'} ▼"
        elif "BULL" in v5_st_state and feat.close > feat.open and feat.near_sr_dir >= 0:
            v5_st_dir = 1
            v5_st_detail = f"V5 {v5_st_state} ▲"
        elif "BEAR" in v5_st_state and feat.close < feat.open and feat.near_sr_dir <= 0:
            v5_st_dir = -1
            v5_st_detail = f"V5 {v5_st_state} ▼"
        w_v5_st = self._w("V5_AUTO_STRUCTURE")
        modules.append(UnifiedModuleVote("V5_AUTO_STRUCTURE", v5_st_dir, w_v5_st, w_v5_st if v5_st_dir != 0 else 0.0, v5_st_detail))

        # Score technical votes (zero-weight modules are cleanly disabled)
        tech_modules = modules[:9]
        active_tech = [m for m in tech_modules if m.weight > 0.0]
        bull_score = sum(m.weight for m in active_tech if m.direction == 1)
        bear_score = sum(m.weight for m in active_tech if m.direction == -1)

        if bull_score > bear_score and bull_score > 0:
            cand_dir = 1
            raw_tech = bull_score
        elif bear_score > bull_score and bear_score > 0:
            cand_dir = -1
            raw_tech = bear_score
        else:
            cand_dir = 0
            raw_tech = 0.0

        agreeing_tech = sum(1 for m in active_tech if m.direction == cand_dir and cand_dir != 0)
        _group_map = {
            "LIQUIDITY_SWEEP": "STRUCTURE_SWEEP",
            "SMC_STRUCTURE": "STRUCTURE_SWEEP",
            "STRUCTURE_1234": "STRUCTURE_SWEEP",
            "V5_AUTO_STRUCTURE": "STRUCTURE_SWEEP",
            "TREND_MOMENTUM": "TREND_BREAKOUT",
            "SESSION_BREAKOUT": "TREND_BREAKOUT",
            "FLAG_CHANNEL": "TREND_BREAKOUT",
            "SR_ZONE": "LOCATION_SR_MR",
            "MEAN_REVERSION": "LOCATION_SR_MR",
        }
        distinct_groups = len(
            {_group_map[m.module] for m in active_tech if m.direction == cand_dir and cand_dir != 0 and m.module in _group_map}
        )

        # 9. MACRO_BIAS (includes Oil/Gold correlation when real oil feed available)
        macro_dir = 0
        macro_score_contrib = 0.0
        w_macro = self._w("MACRO_BIAS")
        if w_macro <= 0.0:
            macro_detail = "Disabled"
        else:
            macro_detail = f"Bias={feat.macro_bias:+.1f} Oil={feat.oil_macro_bias:+.1f}"
            if cand_dir != 0:
                aligned_val = feat.macro_bias * cand_dir
                if aligned_val >= 10.0:
                    macro_dir = cand_dir
                    macro_score_contrib = w_macro
                    macro_detail = f"Macro+Oil Aligned ({feat.macro_bias:+.1f})"
                elif aligned_val <= -35.0:
                    macro_dir = -cand_dir
                    macro_score_contrib = -round(w_macro * 1.2, 1)
                    macro_detail = f"Macro+Oil Opposing ({feat.macro_bias:+.1f})"
        modules.append(UnifiedModuleVote("MACRO_BIAS", macro_dir, w_macro, max(0.0, macro_score_contrib), macro_detail))

        htf_bonus = 0.0
        if cand_dir != 0:
            if feat.htf_1h_trend == cand_dir:
                htf_bonus += 12.0
            elif feat.htf_1h_trend == -cand_dir:
                htf_bonus -= 10.0
            if feat.htf_4h_trend == cand_dir:
                htf_bonus += 8.0
            elif feat.htf_4h_trend == -cand_dir:
                htf_bonus -= 6.0
        kz_bonus = 10.0 if (cand_dir != 0 and feat.is_killzone) else 0.0
        agree_bonus = max(0, agreeing_tech - 1) * 12.0 if cand_dir != 0 else 0.0
        confluence = round(max(0.0, min(100.0, raw_tech + agree_bonus + htf_bonus + kz_bonus + macro_score_contrib)), 1)

        # Strict High-Confluence, Anti-Mid-Range & Target Alignment Gates
        filter_reason: str | None = None
        final_dir = cand_dir
        min_modules = self.min_confirmations
        eff_min_score = self.min_confluence_score
        if min_modules == 1:
            eff_min_score = min(eff_min_score, 25.0)
        elif min_modules == 2:
            eff_min_score = min(eff_min_score, 48.0)
        has_mr = any(m.module == "MEAN_REVERSION" and m.direction == cand_dir for m in active_tech)
        has_sweep = any(m.module == "LIQUIDITY_SWEEP" and m.direction == cand_dir for m in active_tech)
        has_flag = self._w("FLAG_CHANNEL") > 0.0 and feat.flag_dir == cand_dir and cand_dir != 0
        opposing_magnet = (
            (cand_dir == 1 and feat.struct_bias == -1 and feat.magnetic_target_kind == "LOWER_1_POOL" and feat.room_to_target_atr < 2.0 and not has_sweep)
            or (cand_dir == -1 and feat.struct_bias == 1 and feat.magnetic_target_kind == "UPPER_3_POOL" and feat.room_to_target_atr < 2.0 and not has_sweep)
        )

        if feat.session not in VALID_SESSIONS:
            final_dir = 0
            filter_reason = f"OFF_SESSION:{feat.session}"
        elif feat.session not in self.allowed_sessions or feat.session.upper() in self.blocked_sessions:
            final_dir = 0
            filter_reason = f"SESSION_BLOCKED:{feat.session}"
        elif feat.utc_hour in self.blocked_hours:
            final_dir = 0
            filter_reason = f"BLOCKED_UTC_HOUR:{feat.utc_hour}"
        elif (self.allowed_regimes and feat.regime.upper() not in self.allowed_regimes) or feat.regime.upper() in self.blocked_regimes:
            final_dir = 0
            filter_reason = f"REGIME_BLOCKED:{feat.regime}"
        elif news_blocked:
            final_dir = 0
            filter_reason = news_reason or "NEWS_BLOCKED"
        elif cand_dir == 0:
            final_dir = 0
            filter_reason = "NO_TECHNICAL_TRIGGER"
        elif self.enforce_anti_mid_range and feat.is_mid_range and not has_flag and not has_sweep:
            final_dir = 0
            filter_reason = f"MID_RANGE_BLOCKED(pos={feat.range_pos:.2f})"
        elif opposing_magnet:
            final_dir = 0
            filter_reason = f"OPPOSING_LIQUIDITY_TARGET({feat.magnetic_target_kind})"
        elif agreeing_tech < min_modules:
            final_dir = 0
            filter_reason = f"LOW_CONFLUENCE_MODULES:{agreeing_tech}/{min_modules}"
        elif min_modules >= 2 and distinct_groups < 2:
            final_dir = 0
            filter_reason = f"SINGLE_FACTOR_CLUSTER:{distinct_groups}/2"
        elif not has_mr and not has_sweep and not has_flag and body > 1.15 * atr_safe:
            final_dir = 0
            filter_reason = "ANTI_CHASE_IMPULSE_CANDLE"
        elif not has_mr and not has_flag and (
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
            feat.htf_d1_trend != cand_dir
            or feat.htf_4h_trend == -cand_dir
            or (feat.htf_4h_trend == 0 and feat.htf_1h_trend != cand_dir)
        ):
            final_dir = 0
            filter_reason = f"MTF_D1_4H_MISALIGNED(d1={feat.htf_d1_trend:+d},h4={feat.htf_4h_trend:+d})"
        elif self.mtf_mode == "SOFT_VOTE" and feat.htf_d1_warm and feat.htf_4h_warm:
            vote_dir = compute_mtf_vote(feat.htf_d1_trend, feat.htf_4h_fractal, feat.htf_1h_fractal) * cand_dir
            if vote_dir < 2:
                final_dir = 0
                filter_reason = f"MTF_SOFT_VOTE_LOW({vote_dir:+d}<2)"
        elif confluence < eff_min_score:
            final_dir = 0
            filter_reason = f"SCORE_BELOW_THRESHOLD:{confluence:.1f}<{eff_min_score:.0f}"

        digits = 2 if symbol.upper().startswith("XAU") else (3 if symbol.upper().startswith("XAG") or "JPY" in symbol.upper() else 5)
        entry = round(feat.close, digits)
        min_sl = (
            max(2.4, round(feat.close * 0.00075, 2))
            if symbol.upper().startswith("XAU")
            else (0.15 if symbol.upper().startswith("XAG") else (0.15 if "JPY" in symbol.upper() else 0.0015))
        )
        max_sl = max(min_sl + 0.5, feat.atr14 * self.sl_atr_mult)
        sl_dir = final_dir if final_dir != 0 else (cand_dir if cand_dir != 0 else 1)
        raw_struct_sl = (
            (entry - feat.safe_sl_long) if (sl_dir == 1 and feat.safe_sl_long > 0 and feat.safe_sl_long < entry)
            else ((feat.safe_sl_short - entry) if (sl_dir == -1 and feat.safe_sl_short > entry) else max_sl)
        )
        sl_dist = round(max(min_sl, min(max_sl, raw_struct_sl)), digits)
        if (
            final_dir != 0
            and feat.atr14 > 0
            and sl_dist > min_sl + 1e-6
            and (sl_dist / atr_safe) > self.max_sl_atr_cap + 1e-6
        ):
            final_dir = 0
            filter_reason = f"SL_ATR_TOO_WIDE({sl_dist / atr_safe:.2f}>{self.max_sl_atr_cap:.2f})"
        sl = round(entry - sl_dir * sl_dist, digits)
        tp1 = round(entry + sl_dir * (sl_dist * self.tp1_r), digits)
        tp2 = round(entry + sl_dir * (sl_dist * self.tp2_r), digits)
        tp3 = round(entry + sl_dir * (sl_dist * self.tp3_r), digits)

        reasons = [f"{m.module}: {m.detail}" for m in modules if m.direction != 0]
        if not reasons:
            reasons = [f"Regime={feat.regime}", f"Zone={feat.range_zone}", f"Session={feat.session}"]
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
            rr_ratio=round(self.tp3_r, 2),
            htf_d1_trend=feat.htf_d1_trend,
            htf_1h_fractal=feat.htf_1h_fractal,
            htf_4h_fractal=feat.htf_4h_fractal,
            htf_d1_fractal=feat.htf_d1_fractal,
            mtf_vote=mtf_vote_val,
            adr_usage_dir=round(adr_dir_val, 3),
            adr_range_pct=round(feat.adr_range_pct, 3),
            range_zone=feat.range_zone,
            struct_leg_num=feat.struct_leg_num,
            magnetic_target_kind=feat.magnetic_target_kind,
            oil_macro_bias=round(feat.oil_macro_bias, 2),
            mtf_mode=self.mtf_mode,
            min_confirmations=min_modules,
            filter_reason=filter_reason,
            reasons=reasons,
            modules=modules,
        )
