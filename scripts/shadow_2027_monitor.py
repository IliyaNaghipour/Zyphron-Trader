"""Tamper-evident 2027_FORWARD_SHADOW_ONLY protocol monitor & promotion gate checker."""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from core.shadow_soak import evaluate_shadow_soak

DEFAULT_PROTOCOL_PATH = REPO / "config" / "shadow_2027_protocol.json"


def compute_params_sha256(champions: dict[str, Any]) -> str:
    canonical = json.dumps(champions, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_and_verify_protocol(path: Path = DEFAULT_PROTOCOL_PATH) -> tuple[dict[str, Any], bool, str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    expected = str(data.get("params_sha256") or "")
    actual = compute_params_sha256(data.get("frozen_champions") or {})
    if not expected or expected != actual:
        return data, False, f"PARAMS_HASH_MISMATCH:expected={expected[:12]},actual={actual[:12]}"
    if bool(data.get("allow_parameter_tuning", True)):
        return data, False, "PARAMETER_TUNING_MUST_BE_FALSE"
    if str(data.get("mode") or "").upper() != "SHADOW":
        return data, False, "PROTOCOL_MODE_MUST_BE_SHADOW"
    return data, True, "OK"


def evaluate_protocol_progress(
    protocol: dict[str, Any],
    trades_by_tf: dict[str, list[float]],
    *,
    now_utc: int | None = None,
    reconcile_errors: int = 0,
) -> dict[str, Any]:
    now = int(now_utc if now_utc is not None else time.time())
    started = int(protocol.get("started_at_utc") or now)
    gate = protocol.get("promotion_gate") or {}
    min_trades = int(gate.get("min_closed_trade_groups_per_tf", 100))
    min_weeks = float(gate.get("min_weeks", 8.0))
    min_pf = float(gate.get("min_pf", 1.20))
    max_dd_pct = float(gate.get("max_dd_pct", 6.0))
    risk_pct = float(gate.get("risk_pct_per_trade", 0.5))

    tf_results: dict[str, Any] = {}
    all_passed = True
    for tf_key in sorted((protocol.get("frozen_champions") or {}).keys()):
        rs = list(trades_by_tf.get(tf_key) or [])
        ev = evaluate_shadow_soak(
            started_at_utc=started,
            now_utc=now,
            trade_rs=rs,
            risk_pct_per_trade=risk_pct,
            reconcile_errors=reconcile_errors,
            min_weeks=min_weeks,
            min_trades=min_trades,
            min_pf=min_pf,
            max_dd_pct=max_dd_pct,
        )
        ev["progress_label"] = f"{ev['closed_trades']}/{min_trades}"
        tf_results[tf_key] = ev
        if not ev["passed"]:
            all_passed = False

    return {
        "protocol_tag": protocol.get("protocol_tag"),
        "mode": protocol.get("mode"),
        "eligible_for_live_promotion": all_passed and len(tf_results) > 0,
        "reconcile_errors": int(reconcile_errors),
        "timeframes": tf_results,
    }


def _read_shadow_trades_from_sqlite(db_path: Path, started_at_utc: int) -> dict[str, list[float]]:
    out: dict[str, list[float]] = {"15m": [], "1H": []}
    if not db_path.exists() or db_path.stat().st_size == 0:
        return out
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "shadow_trades" in tables:
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(shadow_trades)").fetchall()}
            if {"timeframe", "r_multiple"}.issubset(cols):
                ts_col = "closed_at_utc" if "closed_at_utc" in cols else ("created_at_utc" if "created_at_utc" in cols else None)
                sql = "SELECT timeframe, r_multiple FROM shadow_trades WHERE r_multiple IS NOT NULL"
                params: tuple[Any, ...] = ()
                if ts_col:
                    sql += f" AND {ts_col} >= ?"
                    params = (started_at_utc,)
                for row in conn.execute(sql, params).fetchall():
                    tf = str(row["timeframe"] or "").strip()
                    if tf in out:
                        out[tf].append(float(row["r_multiple"]))
    finally:
        conn.close()
    return out


def build_policy_payload_from_protocol(protocol: dict[str, Any]) -> dict[str, Any]:
    """Convert frozen 2027_FORWARD_SHADOW_ONLY champions into authoritative SQLite policy format."""
    tfs: dict[str, Any] = {}
    for tf_key, ch in (protocol.get("frozen_champions") or {}).items():
        if not isinstance(ch, dict):
            continue
        best_policy = {
            "strategy_id": str(ch.get("strategy_id") or "PIP_UNIFIED"),
            "champion_id": str(ch.get("champion_id") or ""),
            "tp_mode": str(ch.get("tp_mode") or "TP2"),
            "module_weights": dict(ch.get("module_weights") or {}),
            "min_confluence": float(ch.get("min_confluence_score", 70.0)),
            "min_confirmations": int(ch.get("min_confirmations", 3)),
            "sl_atr_mult": float(ch.get("sl_atr_mult", 1.25)),
            "max_sl_atr_cap": float(ch.get("max_sl_atr_cap", 1.40)),
            "tp1_r": float(ch.get("tp1_r", 1.5)),
            "tp2_r": float(ch.get("tp2_r", 2.4)),
            "tp3_r": float(ch.get("tp3_r", 3.2)),
            "min_be_r": float(ch.get("min_be_r", 1.15)),
            "blocked_hours": list(ch.get("blocked_hours") or []),
            "blocked_sessions": list(ch.get("blocked_sessions") or []),
            "blocked_regimes": list(ch.get("blocked_regimes") or []),
            "allowed_regimes": [],
            "enforce_anti_mid_range": True,
        }
        tfs[tf_key] = {
            "strategy_id": best_policy["strategy_id"],
            "timeframe": tf_key,
            "status": "LOCKED_SHADOW_2027",
            "mode_recommendation": "SHADOW",
            "graduation_passed": False,
            "champion_id": best_policy["champion_id"],
            "best_policy": best_policy,
        }
    return {
        "schema_version": "zyphron_3_5_shadow_2027",
        "protocol_tag": str(protocol.get("protocol_tag") or "2027_FORWARD_SHADOW_ONLY"),
        "params_sha256": str(protocol.get("params_sha256") or ""),
        "seeded_utc": int(time.time()),
        "live_graduated_tfs": [],
        "timeframes": tfs,
    }


def seed_shadow_2027_into_db(db_path: Path, protocol_path: Path = DEFAULT_PROTOCOL_PATH) -> dict[str, Any]:
    """Verify protocol SHA-256 and seed locked SHADOW_2027 policy into SQLite via single-writer lock."""
    from storage import repositories as repo
    from storage.db import Database

    protocol, ok, reason = load_and_verify_protocol(protocol_path)
    if not ok:
        raise ValueError(f"Refusing to seed tampered protocol: {reason}")
    payload = build_policy_payload_from_protocol(protocol)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = Database(str(db_path))
    db.init_schema()
    try:
        repo.set_state(db, "iterative_training_report_2020", payload)
        readback = repo.get_state(db, "iterative_training_report_2020", None)
    finally:
        db.close()
    if not isinstance(readback, dict) or readback.get("params_sha256") != payload["params_sha256"]:
        raise RuntimeError("SQLite round-trip verification failed for shadow_2027_protocol")
    return {
        "seeded": True,
        "db_path": str(db_path),
        "protocol_tag": payload["protocol_tag"],
        "params_sha256": payload["params_sha256"],
        "timeframes": sorted(payload["timeframes"].keys()),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify & monitor 2027_FORWARD_SHADOW_ONLY protocol")
    ap.add_argument("--protocol", default=str(DEFAULT_PROTOCOL_PATH))
    ap.add_argument("--db", default=str(REPO / "data" / "demo_ledger.db"))
    ap.add_argument("--seed", action="store_true", help="Seed verified 2027_FORWARD_SHADOW_ONLY policy into SQLite")
    ap.add_argument("--check", action="store_true", help="Verify tamper-evident hash & print status")
    args = ap.parse_args()

    proto_path = Path(args.protocol)
    protocol, ok, reason = load_and_verify_protocol(proto_path)
    if not ok:
        print(json.dumps({"ok": False, "error": reason}, indent=2))
        return 2

    db_path = Path(args.db)
    seed_info = seed_shadow_2027_into_db(db_path, proto_path) if args.seed else None
    trades_by_tf = _read_shadow_trades_from_sqlite(db_path, int(protocol.get("started_at_utc") or 0))
    status = evaluate_protocol_progress(protocol, trades_by_tf)
    status["ok"] = True
    status["integrity"] = "VERIFIED"
    status["db_exists"] = db_path.exists()
    if seed_info is not None:
        status["seed"] = seed_info
    print(json.dumps(status, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
