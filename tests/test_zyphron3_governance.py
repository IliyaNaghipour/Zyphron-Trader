"""Zyphron 3.0 Phases 4-5: Experiment Registry migration 010 & Model Lifecycle Governance tests."""
from __future__ import annotations

from pathlib import Path

from core.model_governance import (
    ChampionChallengerGate,
    ModelLifecycleState,
    PromotionEvidence,
)
from storage import experiment_repo
from storage.db import Database


def test_migration_010_and_experiment_registry_roundtrip(tmp_path: Path) -> None:
    db_path = tmp_path / "demo_exp.db"
    db = Database(db_path)
    db.init_schema()
    # Re-running init_schema must be idempotent (safe on existing DBs)
    db.init_schema()

    experiment_repo.record_experiment(
        db,
        {
            "experiment_id": "EXP-001",
            "git_commit": "0a28f83",
            "dataset_hash": "sha256:abc",
            "strategy_id": "PIP_UNIFIED",
            "timeframe": "15m",
            "hypothesis": "Wider SL 1.8x ATR reduces stop-hunt whipsaws",
            "params": {"sl_atr_mult": 1.8},
            "metrics": {"pf": 1.565, "dd_r": 7.88},
            "decision": "ACCEPTED",
        },
    )
    exps = experiment_repo.list_experiments(db, timeframe="15m")
    assert len(exps) == 1
    assert exps[0]["experiment_id"] == "EXP-001"
    assert exps[0]["params"]["sl_atr_mult"] == 1.8

    experiment_repo.upsert_model_version(
        db,
        {
            "model_id": "MDL-15M-V1",
            "version": "1.0.0",
            "strategy_id": "PIP_UNIFIED",
            "timeframe": "15m",
            "state": "SHADOW",
            "experiment_id": "EXP-001",
            "dataset_hash": "sha256:abc",
            "params": {"min_confluence": 72.0},
            "metrics": {"oos_pf": 1.565},
        },
    )
    assert experiment_repo.get_champion_model(db, "PIP_UNIFIED", "15m") is None
    assert experiment_repo.transition_model_state(db, "MDL-15M-V1", "ACTIVE", authorized_by="admin") is True
    champ = experiment_repo.get_champion_model(db, "PIP_UNIFIED", "15m")
    assert champ is not None and champ["model_id"] == "MDL-15M-V1"
    db.close()


def test_champion_challenger_gate_blocks_unvalidated_live_promotion() -> None:
    gate = ChampionChallengerGate(min_oos_trades=20, min_stress_pf=1.05)

    # Inferior challenger rejected
    bad = gate.evaluate_for_shadow(
        PromotionEvidence(True, True, True, oos_profit_factor=1.10, oos_max_dd_r=12.0, oos_trades=30, stress_1_5x_pf=0.95, champion_oos_pf=1.40, champion_oos_max_dd_r=8.0)
    )
    assert bad.allowed is False
    assert "STRESS_1_5X_PF_LOW:0.95<1.05" in bad.reasons
    assert "DOES_NOT_BEAT_CHAMPION" in bad.reasons

    # Good challenger passes SHADOW, but LIVE ACTIVE requires explicit authorization
    good_no_auth = gate.evaluate_for_live_active(
        PromotionEvidence(True, True, True, oos_profit_factor=1.55, oos_max_dd_r=7.0, oos_trades=45, stress_1_5x_pf=1.25, champion_oos_pf=1.40, champion_oos_max_dd_r=8.0)
    )
    assert good_no_auth.allowed is False
    assert "EXPLICIT_AUTHORIZATION_REQUIRED" in good_no_auth.reasons

    good_auth = gate.evaluate_for_live_active(
        PromotionEvidence(True, True, True, oos_profit_factor=1.55, oos_max_dd_r=7.0, oos_trades=45, stress_1_5x_pf=1.25, champion_oos_pf=1.40, champion_oos_max_dd_r=8.0, authorized_by="admin")
    )
    assert good_auth.allowed is True
    assert good_auth.target_state == ModelLifecycleState.ACTIVE
    assert gate.can_transition(ModelLifecycleState.ACTIVE, ModelLifecycleState.ROLLED_BACK) is True
    assert gate.can_transition(ModelLifecycleState.RESEARCH, ModelLifecycleState.ACTIVE) is False
