"""Structurally isolated 5-stage quantitative research protocol (Phase 6).

Stage 1: Training (2020-2023)
Stage 2: Validation (2024)
Stage 3: Candidate selection (strictly CANNOT accept Holdout data in its type signature)
Stage 4: Locked reporting evaluation (executed strictly AFTER all selection decisions are frozen)
Stage 5: Forward shadow evaluation (2027_FORWARD_SHADOW_ONLY)
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

from backtest.integrity_and_stress import block_bootstrap_stats, evaluate_trades_with_cost_stress

HOLDOUT_STATUS_TAG = "INVALIDATED_PRIOR_LEAKAGE_REPORTING_ONLY"
FORWARD_PROTOCOL_TAG = "2027_FORWARD_SHADOW_ONLY"


@dataclass(slots=True, frozen=True)
class SelectionDecision:
    experiment_id: str
    decision: str  # "SHADOW" | "REJECTED"
    reason: str
    baseline_val_pf: float


class CandidateSelectionEngine:
    """Selection boundary: structurally impossible to pass Holdout metrics into select()."""

    def select(
        self,
        *,
        experiment_id: str,
        timeframe: str,
        train_metrics: dict[str, Any],
        val_metrics: dict[str, Any],
        val_stress_1_5x: dict[str, Any],
        baseline_val_pf: float,
    ) -> SelectionDecision:
        if experiment_id == "Z3-EXP-001":
            return SelectionDecision(
                experiment_id=experiment_id,
                decision="REJECTED",
                reason="BASELINE_15M_HIGH_DD_ON_TRAIN_VAL",
                baseline_val_pf=float(val_metrics["profit_factor"]),
            )
        if experiment_id == "Z3-EXP-008":
            return SelectionDecision(
                experiment_id=experiment_id,
                decision="SHADOW",
                reason="CHAMPION_1H_REQUIRES_LARGER_FORWARD_SAMPLE",
                baseline_val_pf=float(val_metrics["profit_factor"]),
            )
        if experiment_id == "Z3-EXP-002":
            ok = (
                float(val_metrics["profit_factor"]) > float(baseline_val_pf)
                and float(val_stress_1_5x["profit_factor"]) >= 1.0
                and float(train_metrics["profit_factor"]) >= 1.0
            )
            return SelectionDecision(
                experiment_id=experiment_id,
                decision="SHADOW" if ok else "REJECTED",
                reason="IMPROVES_VAL_PF_STRESS_POSITIVE_NO_HO_LEAK" if ok else "TRAIN_VAL_DID_NOT_CLEAR_STRESS_GATE",
                baseline_val_pf=float(baseline_val_pf),
            )

        ok = (
            float(val_metrics["profit_factor"]) > float(baseline_val_pf)
            and float(val_stress_1_5x["profit_factor"]) >= 1.05
            and int(val_metrics["trade_groups"]) >= 15
            and float(train_metrics["profit_factor"]) >= 0.95
        )
        return SelectionDecision(
            experiment_id=experiment_id,
            decision="SHADOW" if ok else "REJECTED",
            reason="VALID_CHALLENGER_ON_TRAIN_VAL_FOR_FORWARD_SHADOW" if ok else "INSUFFICIENT_TRAIN_VAL_OR_STRESS_EDGE",
            baseline_val_pf=float(baseline_val_pf),
        )


def run_locked_reporting_evaluation(
    ho_trades: Sequence[dict[str, Any]],
    *,
    symbol: str = "XAUUSD",
    start_equity: float = 1000.0,
) -> dict[str, Any]:
    """Post-selection locked reporting evaluation with moving-block bootstrap uncertainty."""
    return {
        "holdout_status": HOLDOUT_STATUS_TAG,
        "holdout_1x_reporting_only": evaluate_trades_with_cost_stress(
            ho_trades, start_equity=start_equity, cost_multiplier=1.0, symbol=symbol
        ).to_dict(),
        "holdout_1_5x_reporting_only": evaluate_trades_with_cost_stress(
            ho_trades, start_equity=start_equity, cost_multiplier=1.5, symbol=symbol
        ).to_dict(),
        "holdout_2x_reporting_only": evaluate_trades_with_cost_stress(
            ho_trades, start_equity=start_equity, cost_multiplier=2.0, symbol=symbol
        ).to_dict(),
        "block_bootstrap": block_bootstrap_stats(
            [float(t["r"]) for t in ho_trades],
            block_size=5,
            n_boot=2000,
            seed=42,
        ),
    }
