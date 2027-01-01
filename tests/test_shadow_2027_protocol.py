"""Tests for tamper-evident 2027_FORWARD_SHADOW_ONLY protocol & promotion gate."""
from __future__ import annotations

import copy
import json
from pathlib import Path

from scripts.shadow_2027_monitor import (
    DEFAULT_PROTOCOL_PATH,
    evaluate_protocol_progress,
    load_and_verify_protocol,
)


def test_shadow_2027_protocol_hash_is_valid_and_detects_tamper(tmp_path: Path) -> None:
    proto, ok, reason = load_and_verify_protocol(DEFAULT_PROTOCOL_PATH)
    assert ok is True, reason
    assert proto["protocol_tag"] == "2027_FORWARD_SHADOW_ONLY"
    assert proto["mode"] == "SHADOW"
    assert proto["allow_parameter_tuning"] is False

    # Mutate a parameter -> must fail closed!
    tampered = copy.deepcopy(proto)
    tampered["frozen_champions"]["15m"]["sl_atr_mult"] = 9.99
    bad_path = tmp_path / "tampered.json"
    bad_path.write_text(json.dumps(tampered), encoding="utf-8")
    _, ok_bad, reason_bad = load_and_verify_protocol(bad_path)
    assert ok_bad is False
    assert "PARAMS_HASH_MISMATCH" in reason_bad


def test_shadow_2027_promotion_gate_enforces_100_trades_and_metrics() -> None:
    proto, ok, _ = load_and_verify_protocol(DEFAULT_PROTOCOL_PATH)
    assert ok is True
    start = int(proto["started_at_utc"])
    after_10_weeks = start + int(10 * 7 * 86_400)

    # n=50 -> must stay blocked!
    res_low = evaluate_protocol_progress(
        proto,
        {"15m": [1.5, -0.5] * 25, "1H": [1.5, -0.5] * 25},
        now_utc=after_10_weeks,
    )
    assert res_low["eligible_for_live_promotion"] is False
    assert res_low["timeframes"]["15m"]["progress_label"] == "50/100"

    # n=100, PF>1.20, DD<=6%, 10 weeks, 0 reconcile errors -> eligible!
    rs_good = [1.8, -0.8] * 50  # PF=2.25, max DD = 0.8R * 0.5% = 0.4%
    res_ok = evaluate_protocol_progress(
        proto,
        {"15m": rs_good, "1H": rs_good},
        now_utc=after_10_weeks,
        reconcile_errors=0,
    )
    assert res_ok["eligible_for_live_promotion"] is True
    assert res_ok["timeframes"]["15m"]["progress_label"] == "100/100"
    assert res_ok["timeframes"]["1H"]["passed"] is True

    # Reconcile error -> must block promotion!
    res_err = evaluate_protocol_progress(
        proto,
        {"15m": rs_good, "1H": rs_good},
        now_utc=after_10_weeks,
        reconcile_errors=1,
    )
    assert res_err["eligible_for_live_promotion"] is False


def test_seed_shadow_2027_into_db_persists_frozen_champions(tmp_path: Path) -> None:
    from scripts.shadow_2027_monitor import seed_shadow_2027_into_db
    from storage import repositories as repo
    from storage.db import Database

    db_file = tmp_path / "shadow_seed_test.db"
    res = seed_shadow_2027_into_db(db_file, DEFAULT_PROTOCOL_PATH)
    assert res["seeded"] is True
    assert res["protocol_tag"] == "2027_FORWARD_SHADOW_ONLY"
    assert res["timeframes"] == ["15m", "1H"]

    db = Database(str(db_file))
    try:
        stored = repo.get_state(db, "iterative_training_report_2020", None)
    finally:
        db.close()
    assert isinstance(stored, dict)
    assert stored["timeframes"]["15m"]["graduation_passed"] is False
    assert stored["timeframes"]["15m"]["champion_id"] == "T35-011"
    assert stored["timeframes"]["1H"]["graduation_passed"] is False
    assert stored["timeframes"]["1H"]["champion_id"] == "T35-047"
    assert stored["timeframes"]["1H"]["best_policy"]["blocked_regimes"] == ["TRENDING"]
