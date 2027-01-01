"""Pure-Python Model Lifecycle Governance & Champion/Challenger Promotion Gate."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class ModelLifecycleState(str, Enum):
    RESEARCH = "RESEARCH"
    TRAINING = "TRAINING"
    VALIDATION = "VALIDATION"
    CHALLENGER = "CHALLENGER"
    SHADOW = "SHADOW"
    APPROVED = "APPROVED"
    ACTIVE = "ACTIVE"
    DEPRECATED = "DEPRECATED"
    ROLLED_BACK = "ROLLED_BACK"


ALLOWED_MODEL_TRANSITIONS: dict[ModelLifecycleState, frozenset[ModelLifecycleState]] = {
    ModelLifecycleState.RESEARCH: frozenset({ModelLifecycleState.TRAINING, ModelLifecycleState.DEPRECATED}),
    ModelLifecycleState.TRAINING: frozenset({ModelLifecycleState.VALIDATION, ModelLifecycleState.DEPRECATED}),
    ModelLifecycleState.VALIDATION: frozenset({ModelLifecycleState.CHALLENGER, ModelLifecycleState.DEPRECATED}),
    ModelLifecycleState.CHALLENGER: frozenset({ModelLifecycleState.SHADOW, ModelLifecycleState.DEPRECATED}),
    ModelLifecycleState.SHADOW: frozenset({ModelLifecycleState.APPROVED, ModelLifecycleState.DEPRECATED, ModelLifecycleState.ROLLED_BACK}),
    ModelLifecycleState.APPROVED: frozenset({ModelLifecycleState.ACTIVE, ModelLifecycleState.ROLLED_BACK, ModelLifecycleState.DEPRECATED}),
    ModelLifecycleState.ACTIVE: frozenset({ModelLifecycleState.DEPRECATED, ModelLifecycleState.ROLLED_BACK}),
    ModelLifecycleState.DEPRECATED: frozenset(),
    ModelLifecycleState.ROLLED_BACK: frozenset({ModelLifecycleState.SHADOW, ModelLifecycleState.DEPRECATED}),
}


@dataclass(slots=True, frozen=True)
class PromotionEvidence:
    unit_tests_passed: bool
    integration_tests_passed: bool
    regression_tests_passed: bool
    oos_profit_factor: float
    oos_max_dd_r: float
    oos_trades: int
    stress_1_5x_pf: float
    champion_oos_pf: float = 0.0
    champion_oos_max_dd_r: float = 999.0
    authorized_by: str | None = None


@dataclass(slots=True, frozen=True)
class PromotionDecision:
    allowed: bool
    target_state: ModelLifecycleState
    reasons: tuple[str, ...]


class ChampionChallengerGate:
    """Prevents unvalidated online learning or inferior challengers from overwriting ACTIVE models."""

    def __init__(self, min_oos_trades: int = 20, min_stress_pf: float = 1.0) -> None:
        self.min_oos_trades = int(min_oos_trades)
        self.min_stress_pf = float(min_stress_pf)

    def can_transition(self, current: ModelLifecycleState, target: ModelLifecycleState) -> bool:
        return target in ALLOWED_MODEL_TRANSITIONS.get(current, frozenset())

    def evaluate_for_shadow(self, ev: PromotionEvidence) -> PromotionDecision:
        reasons: list[str] = []
        if not ev.unit_tests_passed:
            reasons.append("UNIT_TESTS_FAILED")
        if not ev.integration_tests_passed:
            reasons.append("INTEGRATION_TESTS_FAILED")
        if not ev.regression_tests_passed:
            reasons.append("REGRESSION_TESTS_FAILED")
        if ev.oos_trades < self.min_oos_trades:
            reasons.append(f"INSUFFICIENT_OOS_TRADES:{ev.oos_trades}<{self.min_oos_trades}")
        if ev.stress_1_5x_pf < self.min_stress_pf:
            reasons.append(f"STRESS_1_5X_PF_LOW:{ev.stress_1_5x_pf:.2f}<{self.min_stress_pf:.2f}")
        beats_pf = ev.oos_profit_factor > ev.champion_oos_pf
        cuts_dd = ev.oos_max_dd_r < ev.champion_oos_max_dd_r and ev.oos_profit_factor >= ev.champion_oos_pf * 0.95
        if not (beats_pf or cuts_dd):
            reasons.append("DOES_NOT_BEAT_CHAMPION")
        return PromotionDecision(
            allowed=(len(reasons) == 0),
            target_state=ModelLifecycleState.SHADOW if not reasons else ModelLifecycleState.DEPRECATED,
            reasons=tuple(reasons) if reasons else ("PROMOTED_TO_SHADOW",),
        )

    def evaluate_for_live_active(self, ev: PromotionEvidence) -> PromotionDecision:
        base = self.evaluate_for_shadow(ev)
        reasons = list(base.reasons) if not base.allowed else []
        if not ev.authorized_by or not str(ev.authorized_by).strip():
            reasons.append("EXPLICIT_AUTHORIZATION_REQUIRED")
        return PromotionDecision(
            allowed=(len(reasons) == 0),
            target_state=ModelLifecycleState.ACTIVE if not reasons else ModelLifecycleState.SHADOW,
            reasons=tuple(reasons) if reasons else ("PROMOTED_TO_ACTIVE",),
        )
