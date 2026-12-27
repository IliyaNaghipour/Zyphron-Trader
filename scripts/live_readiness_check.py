"""Micro-Live Graduation Readiness Gate evaluator delegating to core.readiness_gate."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import psutil

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from brokers.ctrader_oauth import OAuthTokenManager
from config.settings import Settings
from core.readiness_gate import evaluate_live_readiness
from storage import repositories as repo
from storage.db import Database


def evaluate_readiness(
    cfg: Settings,
    db: Database,
    adapter: Any = None,
    macro_snapshot: dict[str, Any] | None = None,
    env_override: str | None = None,
) -> dict[str, Any]:
    with db.read() as c:
        orphan_cnt = int(c.execute("SELECT COUNT(*) FROM executions WHERE is_orphan = 1").fetchone()[0])
        dup_cids = int(
            c.execute(
                "SELECT COUNT(*) FROM (SELECT client_order_id FROM position_legs WHERE client_order_id IS NOT NULL GROUP BY client_order_id HAVING COUNT(*) > 1)"
            ).fetchone()[0]
        )
        closed_cnt = int(c.execute("SELECT COUNT(*) FROM executions WHERE is_closing = 1").fetchone()[0])
        backup_cnt = int(c.execute("SELECT COUNT(*) FROM nightly_reports").fetchone()[0])
        upcoming_cnt = int(c.execute("SELECT COUNT(*) FROM economic_events WHERE release_at_utc >= strftime('%s','now')").fetchone()[0])

    effective_env = (env_override or cfg.PIP_ENV).upper()
    oauth_days = OAuthTokenManager(db, effective_env).days_remaining()
    cal_rep = repo.get_state(db, "unified_calibration_report", None)
    wfe_val = float(cal_rep.get("wfe", 0.0)) if isinstance(cal_rep, dict) else 0.0
    soak_rep = repo.get_state(db, "shadow_soak_report", None)
    soak_weeks = float(soak_rep.get("weeks", 0.0)) if isinstance(soak_rep, dict) else 0.0
    soak_pf = float(soak_rep["pf"]) if isinstance(soak_rep, dict) and soak_rep.get("pf") is not None else None
    soak_exp = float(soak_rep["expectancy_r"]) if isinstance(soak_rep, dict) and soak_rep.get("expectancy_r") is not None else None

    rss_mb = round(psutil.Process().memory_info().rss / (1024.0 * 1024.0), 2)
    fred_active = bool(cfg.FRED_API_KEY) or bool((macro_snapshot or {}).get("fred_active", False))

    result = evaluate_live_readiness(
        env_name=effective_env,
        orphan_cnt=orphan_cnt,
        dup_cids=dup_cids,
        closed_demo_trades=closed_cnt,
        min_demo_trades=int(cfg.MICRO_LIVE_TRADES_GATE),
        backup_cnt=backup_cnt,
        upcoming_events=upcoming_cnt,
        oauth_days_remaining=oauth_days,
        fred_active=fred_active,
        wfe_val=wfe_val,
        calibrated=isinstance(cal_rep, dict),
        rss_mb=rss_mb,
        shadow_soak_weeks=soak_weeks,
        min_shadow_soak_weeks=int(getattr(cfg, "SHADOW_SOAK_MIN_WEEKS", 8)),
        shadow_pf=soak_pf,
        shadow_expectancy_r=soak_exp,
    )
    return result.to_dict()


def main() -> int:
    cfg = Settings()
    db = Database(cfg.DB_PATH)
    db.init_schema()
    try:
        rep = evaluate_readiness(cfg, db)
        print(json.dumps(rep, indent=2))
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
