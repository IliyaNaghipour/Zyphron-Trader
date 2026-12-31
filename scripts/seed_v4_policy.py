"""Export compact V4 calibrated policies and seed them atomically into SQLite (single-writer WAL lock).

Usage:
  # 1. Export compact policy JSON from full V4 benchmark report
  python scripts/seed_v4_policy.py --export-from logs/training_report_upgraded_v4_2020_2026.json

  # 2. Seed compact policy JSON into active DB (from Settings().DB_PATH or --db)
  python scripts/seed_v4_policy.py [--db /root/pip-core-53/data/demo_ledger.db]
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from config.settings import Settings
from storage import repositories as repo
from storage.db import Database

DEFAULT_POLICY_PATH = Path("config/calibrated_v4_policy.json")
DEFAULT_V51_POLICY_PATH = Path("config/calibrated_v5_1_policy.json")
STATE_KEY = "iterative_training_report_2020"


def export_compact_policy(src_report: str | Path, dst_policy: str | Path = DEFAULT_POLICY_PATH) -> dict[str, Any]:
    """Strip bulky iteration logs while preserving all calibrated policies, MetaVeto weights & gate telemetry."""
    src = Path(src_report)
    raw = json.loads(src.read_text(encoding="utf-8"))
    compact_tfs: dict[str, Any] = {}
    live_tfs: list[str] = []
    meta_active = 0
    has_v51 = False

    for tf, entry in (raw.get("timeframes") or {}).items():
        if not isinstance(entry, dict):
            continue
        slim: dict[str, Any] = {
            "strategy_id": entry.get("strategy_id"),
            "timeframe": entry.get("timeframe", tf),
            "status": entry.get("status"),
            "mode_recommendation": entry.get("mode_recommendation"),
            "graduation_passed": bool(entry.get("graduation_passed", False)),
            "failed_gates": list(entry.get("failed_gates") or []),
            "total_bars": entry.get("total_bars", entry.get("bars_used", 0)),
            "coverage_days": entry.get("coverage_days", 0),
            "date_from": entry.get("date_from"),
            "date_to": entry.get("date_to"),
            "best_policy": entry.get("best_policy") or {},
            "meta_veto": entry.get("meta_veto") or {},
            "best_train": entry.get("best_train") or {},
            "best_val": entry.get("best_val") or {},
            "locked_holdout": entry.get("locked_holdout") or {},
            "cost_scenarios": entry.get("cost_scenarios") or {},
            "monte_carlo_1000": entry.get("monte_carlo_1000") or {},
        }
        if entry.get("selected_version") is not None or entry.get("selected_engine") is not None:
            has_v51 = True
            slim["selected_version"] = entry.get("selected_version") or entry.get("selected_engine")
            slim["selection_reason"] = entry.get("selection_reason")
            slim["v4_oos_score"] = entry.get("v4_oos_score")
            slim["v5_oos_score"] = entry.get("v5_oos_score")
            slim["entry_path_breakdown"] = entry.get("entry_path_breakdown") or {}
        compact_tfs[tf] = slim
        if slim["graduation_passed"]:
            live_tfs.append(tf)
        if bool((slim["meta_veto"] or {}).get("enabled", False)):
            meta_active += 1

    payload: dict[str, Any] = {
        "schema_version": "pip_core_53_v5_1" if has_v51 else "pip_core_53_v4",
        "exported_utc": int(time.time()),
        "generated_utc": raw.get("generated_utc"),
        "start_date": raw.get("start_date"),
        "runs_per_tf": raw.get("runs_per_tf"),
        "max_iterations": raw.get("max_iterations"),
        "oil_bars_used": raw.get("oil_bars_used", 0),
        "live_graduated_tfs": live_tfs,
        "meta_veto_active_count": meta_active,
        "timeframes": compact_tfs,
    }
    dst = Path(dst_policy)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8", newline="\n")
    return payload


def _backup_sqlite(db_path: Path) -> Path | None:
    if not db_path.exists() or db_path.stat().st_size == 0:
        return None
    bdir = db_path.parent / "backups"
    bdir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
    bpath = bdir / f"{db_path.stem}_pre_v4_{stamp}.db"
    src = sqlite3.connect(str(db_path), timeout=15.0)
    dst = sqlite3.connect(str(bpath), timeout=15.0)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return bpath


def seed_policy_into_db(
    db_path: str | Path,
    policy_path: str | Path = DEFAULT_POLICY_PATH,
    *,
    create_backup: bool = True,
) -> dict[str, Any]:
    """Load compact V4 policy JSON and persist into SQLite via Database single-writer lock."""
    p_file = Path(policy_path)
    if not p_file.exists():
        raise FileNotFoundError(f"Policy file not found: {p_file}")
    payload = json.loads(p_file.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("timeframes"), dict):
        raise ValueError("Invalid calibrated policy JSON structure")

    d_path = Path(db_path)
    d_path.parent.mkdir(parents=True, exist_ok=True)
    backup_path = _backup_sqlite(d_path) if create_backup else None

    db = Database(str(d_path))
    db.init_schema()
    try:
        repo.set_state(db, STATE_KEY, payload)
        readback = repo.get_state(db, STATE_KEY, None)
    finally:
        db.close()

    if not isinstance(readback, dict) or "timeframes" not in readback:
        raise RuntimeError("SQLite round-trip verification failed for V4 policy")

    tfs = readback["timeframes"]
    live_tfs = [k for k, v in tfs.items() if isinstance(v, dict) and v.get("graduation_passed") is True]
    shadow_tfs = [k for k, v in tfs.items() if isinstance(v, dict) and not v.get("graduation_passed")]
    meta_active = [
        k for k, v in tfs.items()
        if isinstance(v, dict) and bool((v.get("meta_veto") or {}).get("enabled", False))
    ]
    return {
        "ok": True,
        "db_path": str(d_path),
        "backup_path": str(backup_path) if backup_path else None,
        "live_tfs": live_tfs,
        "shadow_tfs": shadow_tfs,
        "meta_veto_active": meta_active,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Export and seed PIP Core 5.3 V4 calibrated policy into SQLite")
    ap.add_argument("--export-from", default="", help="Full training_report JSON path to export compact policy from")
    ap.add_argument("--policy", default=str(DEFAULT_POLICY_PATH), help="Compact policy JSON path")
    ap.add_argument("--db", default="", help="Target SQLite DB path (defaults to Settings().DB_PATH)")
    ap.add_argument("--no-backup", action="store_true", help="Skip pre-seed SQLite backup")
    args = ap.parse_args()

    if args.export_from:
        exported = export_compact_policy(args.export_from, args.policy)
        print(
            f"Exported compact V4 policy -> {args.policy} "
            f"(LIVE={exported['live_graduated_tfs']}, MetaVeto={exported['meta_veto_active_count']})"
        )
        if not args.db:
            return 0

    target_db = args.db or Settings().DB_PATH
    summary = seed_policy_into_db(target_db, args.policy, create_backup=not args.no_backup)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
