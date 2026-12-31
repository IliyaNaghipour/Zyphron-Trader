"""Safe 7th sub-module integration gate between Predictive Heatmap Engine and PIP_UNIFIED."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from core.quant_brain.unified_strategy import UnifiedEvaluation, UnifiedModuleVote


@dataclass(slots=True)
class PredictiveGateResult:
    evaluation: UnifiedEvaluation
    lot_multiplier: float
    vetoed: bool
    boosted: bool
    shadow_record: dict[str, Any]


def apply_predictive_gate(
    ev: UnifiedEvaluation,
    heatmap: dict[str, Any] | None,
    enable_autotrade: bool = False,
    enable_dynamic_tp1: bool = False,
    proposal_id: str | None = None,
) -> PredictiveGateResult:
    """Attach PREDICTIVE_HEATMAP as the 7th module vote and apply SHADOW/ACTIVE safety gates.

    In SHADOW mode (enable_autotrade=False), ev.direction, confluence_score, sl/tp, and lot_multiplier
    are strictly untouched. Never bypasses Prop Guard, News Guard, Max Positions, or Kill Switch.
    """
    orig_dir = ev.direction
    lot_mult = 1.0
    vetoed = False
    boosted = False

    if not heatmap:
        vote = UnifiedModuleVote(
            module="PREDICTIVE_HEATMAP",
            direction=0,
            weight=0.0,
            score=0.0,
            detail="Unavailable [SHADOW]",
        )
        ev.modules.append(vote)
        return PredictiveGateResult(
            evaluation=ev,
            lot_multiplier=1.0,
            vetoed=False,
            boosted=False,
            shadow_record={
                "proposal_id": proposal_id,
                "bar_ts_ms": ev.ts_ms,
                "symbol": ev.symbol,
                "timeframe": ev.timeframe,
                "unified_direction": orig_dir,
                "unified_score": ev.confluence_score,
                "pred_p_bull": 0.5,
                "pred_p_bear": 0.5,
                "path_a_dir": 0,
                "path_a_prob": 0.5,
                "oos_brier": 0.25,
                "news_damped": False,
                "autotrade_active": enable_autotrade,
                "vetoed": False,
                "boosted": False,
            },
        )

    probs = heatmap.get("probabilities") or {}
    p_bull = float(probs["bull"]) if isinstance(probs.get("bull"), (int, float)) else 0.34
    p_bear = float(probs["bear"]) if isinstance(probs.get("bear"), (int, float)) else 0.34
    path_a = heatmap.get("path_a") or {}
    path_a_dir = int(path_a["direction"]) if isinstance(path_a.get("direction"), (int, float)) else 0
    path_a_prob = float(path_a["prob"]) if isinstance(path_a.get("prob"), (int, float)) else 0.5
    path_a_lbl = str(path_a.get("label") or "NEUTRAL")
    metrics = heatmap.get("metrics") or {}
    brier = float(metrics["oos_brier"]) if isinstance(metrics.get("oos_brier"), (int, float)) else 0.25
    model_ready = bool(heatmap.get("model_ready", False))
    news_damped = bool(heatmap.get("news_damped", False))

    pred_dir = path_a_dir if (model_ready and path_a_prob >= 0.52) else 0
    mode_lbl = "ACTIVE" if (enable_autotrade and model_ready) else "SHADOW"
    w_mod = 18.0 if (enable_autotrade and model_ready) else 0.0
    detail = (
        f"P({path_a_lbl})={path_a_prob:.0%} | Brier={brier:.3f} [{mode_lbl}]"
        if model_ready
        else f"Prior P={path_a_prob:.0%} [{mode_lbl}]"
    )
    if news_damped:
        detail += " [DAMPED]"

    vote = UnifiedModuleVote(
        module="PREDICTIVE_HEATMAP",
        direction=pred_dir,
        weight=w_mod,
        score=w_mod if (enable_autotrade and model_ready and pred_dir != 0) else 0.0,
        detail=detail,
    )
    ev.modules.append(vote)

    if enable_autotrade and model_ready:
        # Infer candidate direction even when (min_confirmations - 1) confirmations fired so Heatmap can act as the final confirmation
        req_confirms = int(getattr(ev, "min_confirmations", 4) or 4)
        rescue_floor = max(2, req_confirms - 1)
        cand_dir = ev.direction
        if cand_dir == 0 and ev.filter_reason and (
            ev.filter_reason.startswith("LOW_CONFLUENCE_MODULES:")
            or ev.filter_reason.startswith("SCORE_BELOW_THRESHOLD")
        ):
            bull_v = sum(1 for m in ev.modules if m.module != "PREDICTIVE_HEATMAP" and m.direction == 1)
            bear_v = sum(1 for m in ev.modules if m.module != "PREDICTIVE_HEATMAP" and m.direction == -1)
            if bull_v >= rescue_floor and bull_v > bear_v:
                cand_dir = 1
            elif bear_v >= rescue_floor and bear_v > bull_v:
                cand_dir = -1

        p_oppose = p_bear if cand_dir == 1 else p_bull
        p_align = p_bull if cand_dir == 1 else p_bear
        st_align = str(heatmap.get("structure_alignment") or "NEUTRAL").upper()
        verdict_hm = str(heatmap.get("verdict") or "NEUTRAL").upper()
        rr_hm = heatmap.get("rr_estimate")
        rr_ok = (not isinstance(rr_hm, (int, float))) or float(rr_hm) >= 1.2

        # Rescue strong (N-1)-module setups when Heatmap + V5.1 Structure strongly agree (final confirmation)
        if (
            ev.direction == 0
            and cand_dir != 0
            and ev.agreeing_modules >= rescue_floor
            and p_align >= 0.58
            and verdict_hm == ("BULL" if cand_dir == 1 else "BEAR")
            and st_align == "ALIGNED"
            and rr_ok
            and ev.news_guard_ok
            and not news_damped
            and brier < 0.25
        ):
            boosted = True
            ev.direction = cand_dir
            ev.filter_reason = None
            ev.confluence_score = round(min(100.0, ev.confluence_score + 12.0), 1)
            ev.agreeing_modules += 1
            ev.reasons.append(f"PREDICTIVE_HEATMAP: 4th Confirmation Unlocked Entry ({p_align:.0%}, V5.1 ALIGNED)")

        elif ev.direction != 0:
            # 1. Veto / Half-Size Gate on high-confidence opposing forecast
            if p_oppose > 0.65 and brier < 0.25:
                vetoed = True
                if p_oppose >= 0.72:
                    ev.direction = 0
                    ev.filter_reason = f"HEATMAP_OPPOSING_VETO:P={p_oppose:.0%}"
                    ev.reasons.append(f"Gate={ev.filter_reason}")
                else:
                    lot_mult = 0.5
                    ev.reasons.append(f"PREDICTIVE_HEATMAP: Half-size 0.5x (P_oppose={p_oppose:.0%})")

            # 2. Confluence Boost when aligned & News Guard is clear (counts as strong confirmation)
            elif p_align >= 0.56 and st_align != "CONFLICT" and ev.news_guard_ok and not news_damped:
                boosted = True
                ev.confluence_score = round(min(100.0, ev.confluence_score + 10.0), 1)
                ev.agreeing_modules += 1
                ev.reasons.append(f"PREDICTIVE_HEATMAP: Aligned Boost ({p_align:.0%})")

        # 3. Optional Dynamic TP1 snapped to high-density node (only within safe R:R band)
        if enable_dynamic_tp1 and ev.direction != 0 and not vetoed:
            peak_px = heatmap.get("peak_density_target")
            sl_dist = abs(ev.entry_price - ev.sl_price)
            if isinstance(peak_px, (int, float)) and sl_dist > 0:
                move = (float(peak_px) - ev.entry_price) * ev.direction
                if 1.0 * sl_dist <= move <= 2.2 * sl_dist:
                    digits = 2 if ev.symbol.upper().startswith("XAU") else (3 if ev.symbol.upper().startswith("XAG") or "JPY" in ev.symbol.upper() else 5)
                    ev.tp1_price = round(float(peak_px), digits)

    shadow_rec = {
        "proposal_id": proposal_id,
        "bar_ts_ms": ev.ts_ms,
        "symbol": ev.symbol,
        "timeframe": ev.timeframe,
        "unified_direction": orig_dir,
        "unified_score": ev.confluence_score,
        "pred_p_bull": round(p_bull, 4),
        "pred_p_bear": round(p_bear, 4),
        "path_a_dir": path_a_dir,
        "path_a_prob": round(path_a_prob, 4),
        "oos_brier": round(brier, 5),
        "news_damped": news_damped,
        "autotrade_active": bool(enable_autotrade and model_ready),
        "vetoed": vetoed,
        "boosted": boosted,
    }
    return PredictiveGateResult(
        evaluation=ev,
        lot_multiplier=lot_mult,
        vetoed=vetoed,
        boosted=boosted,
        shadow_record=shadow_rec,
    )
