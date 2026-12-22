"""WO-05: Demo ledger reconciliation auditor (SQLite demo_ledger.db vs cTrader statement)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from storage.db import Database


def audit_reconciliation(db_path: Path, broker_deals: list[dict[str, Any]]) -> dict[str, Any]:
    db = Database(db_path)
    try:
        with db.read() as c:
            orphan_count = int(c.execute("SELECT COUNT(*) FROM executions WHERE is_orphan = 1").fetchone()[0])
            dup_cids = int(
                c.execute(
                    "SELECT COUNT(*) FROM (SELECT client_order_id FROM position_legs GROUP BY client_order_id HAVING COUNT(*) > 1)"
                ).fetchone()[0]
            )
            exec_rows = c.execute("SELECT broker_deal_id, net_profit, commission, swap FROM executions").fetchall()
    finally:
        db.close()

    ledger_deal_ids = {int(r["broker_deal_id"]) for r in exec_rows}
    broker_deal_ids = {int(d["deal_id"]) for d in broker_deals}
    missing_in_ledger = sorted(broker_deal_ids - ledger_deal_ids)
    extra_in_ledger = sorted(ledger_deal_ids - broker_deal_ids)

    ledger_net = round(sum(float(r["net_profit"]) for r in exec_rows), 4)
    broker_net = round(sum(float(d.get("net_profit", 0.0)) for d in broker_deals), 4)
    delta = round(abs(ledger_net - broker_net), 4)

    ok = (
        orphan_count == 0
        and dup_cids == 0
        and len(missing_in_ledger) == 0
        and len(extra_in_ledger) == 0
        and delta <= 1e-4
    )
    return {
        "ok": ok,
        "orphan_count": orphan_count,
        "duplicate_client_order_ids": dup_cids,
        "missing_in_ledger": missing_in_ledger,
        "extra_in_ledger": extra_in_ledger,
        "ledger_net_pl": ledger_net,
        "broker_net_pl": broker_net,
        "delta": delta,
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Audit Demo SQLite ledger against broker deal list")
    p.add_argument("--db", default="data/demo_ledger.db")
    p.add_argument("--broker-deals", required=True, help="JSON file of broker deals")
    args = p.parse_args(argv)
    deals = json.loads(Path(args.broker_deals).read_text(encoding="utf-8"))
    report = audit_reconciliation(Path(args.db), deals)
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
