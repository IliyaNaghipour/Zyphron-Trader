"""Repository for Zyphron 3.0 Experiment Registry & Model Lifecycle Governance (single-writer WAL)."""
from __future__ import annotations

import json
import time
from typing import Any

from storage.db import Database


def record_experiment(db: Database, rec: dict[str, Any]) -> None:
    """Idempotently persist an experiment record through Database's single-writer lock."""
    now_s = int(time.time())
    with db.write() as c:
        c.execute(
            "INSERT OR REPLACE INTO experiment_registry("
            "experiment_id, git_commit, dataset_hash, strategy_id, strategy_version, "
            "timeframe, symbol, hypothesis, params_json, train_period, val_period, "
            "oos_period, metrics_json, decision, rejection_reason, created_at_utc"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                str(rec["experiment_id"]),
                str(rec.get("git_commit", "unknown")),
                str(rec.get("dataset_hash", "")),
                str(rec.get("strategy_id", "PIP_UNIFIED")),
                str(rec.get("strategy_version", "5.3.0")),
                str(rec.get("timeframe", "15m")),
                str(rec.get("symbol", "XAUUSD")).upper(),
                str(rec.get("hypothesis", "")),
                json.dumps(rec.get("params") or {}, sort_keys=True),
                str(rec.get("train_period", "2020-2023")),
                str(rec.get("val_period", "2024")),
                str(rec.get("oos_period", "2025-2026")),
                json.dumps(rec.get("metrics") or {}, sort_keys=True),
                str(rec.get("decision", "PENDING")).upper(),
                rec.get("rejection_reason"),
                int(rec.get("created_at_utc", now_s)),
            ),
        )


def list_experiments(db: Database, limit: int = 50, timeframe: str | None = None) -> list[dict[str, Any]]:
    with db.read() as c:
        if timeframe:
            rows = c.execute(
                "SELECT * FROM experiment_registry WHERE timeframe = ? ORDER BY created_at_utc DESC LIMIT ?",
                (timeframe, int(limit)),
            ).fetchall()
        else:
            rows = c.execute(
                "SELECT * FROM experiment_registry ORDER BY created_at_utc DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        d["params"] = json.loads(d.pop("params_json", "{}") or "{}")
        d["metrics"] = json.loads(d.pop("metrics_json", "{}") or "{}")
        out.append(d)
    return out


def upsert_model_version(db: Database, rec: dict[str, Any]) -> None:
    now_s = int(time.time())
    with db.write() as c:
        c.execute(
            "INSERT INTO model_lifecycle_registry("
            "model_id, version, strategy_id, timeframe, state, experiment_id, "
            "dataset_hash, feature_schema, params_json, metrics_json, rollback_ref, "
            "authorized_by, updated_at_utc"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(model_id) DO UPDATE SET "
            "state=excluded.state, metrics_json=excluded.metrics_json, "
            "rollback_ref=excluded.rollback_ref, authorized_by=excluded.authorized_by, "
            "updated_at_utc=excluded.updated_at_utc",
            (
                str(rec["model_id"]),
                str(rec.get("version", "1.0.0")),
                str(rec.get("strategy_id", "PIP_UNIFIED")),
                str(rec.get("timeframe", "15m")),
                str(rec.get("state", "RESEARCH")).upper(),
                rec.get("experiment_id"),
                str(rec.get("dataset_hash", "")),
                str(rec.get("feature_schema", "quant_v5_3")),
                json.dumps(rec.get("params") or {}, sort_keys=True),
                json.dumps(rec.get("metrics") or {}, sort_keys=True),
                rec.get("rollback_ref"),
                rec.get("authorized_by"),
                int(rec.get("updated_at_utc", now_s)),
            ),
        )


def get_champion_model(db: Database, strategy_id: str, timeframe: str) -> dict[str, Any] | None:
    with db.read() as c:
        row = c.execute(
            "SELECT * FROM model_lifecycle_registry "
            "WHERE strategy_id = ? AND timeframe = ? AND state = 'ACTIVE' "
            "ORDER BY updated_at_utc DESC LIMIT 1",
            (strategy_id, timeframe),
        ).fetchone()
    if not row:
        return None
    d = dict(row)
    d["params"] = json.loads(d.pop("params_json", "{}") or "{}")
    d["metrics"] = json.loads(d.pop("metrics_json", "{}") or "{}")
    return d


def transition_model_state(
    db: Database,
    model_id: str,
    new_state: str,
    *,
    authorized_by: str | None = None,
    rollback_ref: str | None = None,
) -> bool:
    """Persist a validated lifecycle state transition."""
    with db.write() as c:
        cur = c.execute(
            "UPDATE model_lifecycle_registry SET state = ?, authorized_by = COALESCE(?, authorized_by), "
            "rollback_ref = COALESCE(?, rollback_ref), updated_at_utc = ? WHERE model_id = ?",
            (new_state.upper(), authorized_by, rollback_ref, int(time.time()), model_id),
        )
        return cur.rowcount == 1
