"""Stage 10: Micro-Live Graduation Readiness Gate evaluator."""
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
from storage import repositories as repo
from storage.db import Database


def evaluate_readiness(
    cfg: Settings,
    db: Database,
    adapter: Any = None,
    macro_snapshot: dict[str, Any] | None = None,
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

    oauth_days = OAuthTokenManager(db, cfg.PIP_ENV).days_remaining()
    cal_rep = repo.get_state(db, "unified_calibration_report", None)
    wfe_val = float(cal_rep.get("wfe", 0.0)) if isinstance(cal_rep, dict) else 0.0
    rss_mb = round(psutil.Process().memory_info().rss / (1024.0 * 1024.0), 2)
    fred_active = bool(cfg.FRED_API_KEY) or bool((macro_snapshot or {}).get("fred_active", False))

    gates = [
        {"id": "reconciliation_clean", "label": "0 Orphans & 0 Dup CIDs", "passed": orphan_cnt == 0 and dup_cids == 0, "detail": f"orphans={orphan_cnt}, dups={dup_cids}"},
        {"id": "oauth_healthy", "label": "cTrader OAuth >= 5 days", "passed": oauth_days is not None and oauth_days >= 5.0, "detail": f"{oauth_days:.1f}d" if oauth_days is not None else "N/A"},
        {"id": "fred_and_news_active", "label": "FRED & Economic Calendar Active", "passed": fred_active and upcoming_cnt > 0, "detail": f"FRED={fred_active}, events={upcoming_cnt}"},
        {"id": "unified_calibrated", "label": "PIP_UNIFIED Calibrated (WFE >= 0.4)", "passed": isinstance(cal_rep, dict) and wfe_val >= 0.40, "detail": f"WFE={wfe_val:.2f}" if isinstance(cal_rep, dict) else "Not run"},
        {"id": "nightly_backup_verified", "label": "Nightly SQLite Backup Verified", "passed": backup_cnt >= 1, "detail": f"{backup_cnt} backups"},
        {"id": "memory_budget_ok", "label": "2GB VPS RAM < 650 MB", "passed": rss_mb < 650.0, "detail": f"{rss_mb} MB"},
        {"id": "demo_trades_gate", "label": f"Demo Trades >= {cfg.MICRO_LIVE_TRADES_GATE}", "passed": closed_cnt >= cfg.MICRO_LIVE_TRADES_GATE, "detail": f"{closed_cnt}/{cfg.MICRO_LIVE_TRADES_GATE}"},
    ]
    passed_count = sum(1 for g in gates if g["passed"])
    return {
        "env": cfg.PIP_ENV,
        "ready_for_micro_live": all(g["passed"] for g in gates),
        "passed_count": passed_count,
        "total_gates": len(gates),
        "gates": gates,
    }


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
