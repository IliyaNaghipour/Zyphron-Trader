"""Durable SQLite WAL repository for OrderLifecycleTracker, deal deduplication & compensation actions."""
from __future__ import annotations

import json
import time
from typing import Any

from core.execution_fsm import DealFillRecord, OrderLifecycleTracker
from storage.db import Database


def upsert_order_tracker(db: Database, tracker: OrderLifecycleTracker) -> None:
    rec = tracker.to_record()
    now_s = int(time.time())
    with db.write() as c:
        c.execute(
            """
            INSERT INTO order_lifecycle(
                client_order_id, correlation_id, position_group_id, broker_order_id,
                symbol, side, requested_volume, filled_volume, avg_fill_price,
                actual_commission, actual_swap, state, reconciliation_status,
                history_json, updated_at_utc
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(client_order_id) DO UPDATE SET
                correlation_id=excluded.correlation_id,
                position_group_id=excluded.position_group_id,
                broker_order_id=COALESCE(excluded.broker_order_id, order_lifecycle.broker_order_id),
                symbol=CASE WHEN excluded.symbol != '' THEN excluded.symbol ELSE order_lifecycle.symbol END,
                side=CASE WHEN excluded.side != 0 THEN excluded.side ELSE order_lifecycle.side END,
                filled_volume=excluded.filled_volume,
                avg_fill_price=excluded.avg_fill_price,
                actual_commission=excluded.actual_commission,
                actual_swap=excluded.actual_swap,
                state=excluded.state,
                reconciliation_status=excluded.reconciliation_status,
                history_json=excluded.history_json,
                updated_at_utc=excluded.updated_at_utc
            """,
            (
                rec["client_order_id"],
                rec["correlation_id"],
                rec["position_group_id"],
                rec["broker_order_id"],
                rec["symbol"],
                rec["side"],
                rec["requested_volume"],
                rec["filled_volume"],
                rec["avg_fill_price"],
                rec["actual_commission"],
                rec["actual_swap"],
                rec["state"],
                rec["reconciliation_status"],
                json.dumps(rec["history"]),
                now_s,
            ),
        )


def record_order_deal_idempotent(db: Database, client_order_id: str, deal: DealFillRecord) -> bool:
    """Persist deal once by deal_id primary key; returns False if already stored."""
    with db.write() as c:
        cur = c.execute(
            """
            INSERT OR IGNORE INTO order_lifecycle_deals(
                deal_id, client_order_id, volume, fill_price, commission, swap, ts_utc
            ) VALUES (?,?,?,?,?,?,?)
            """,
            (
                str(deal.deal_id),
                str(client_order_id),
                float(deal.volume),
                float(deal.fill_price),
                float(deal.commission),
                float(deal.swap),
                int(deal.ts_utc or time.time()),
            ),
        )
        return cur.rowcount > 0


def load_all_order_trackers(db: Database) -> dict[str, OrderLifecycleTracker]:
    with db.read() as c:
        order_rows = c.execute("SELECT * FROM order_lifecycle ORDER BY updated_at_utc ASC").fetchall()
        deal_rows = c.execute("SELECT * FROM order_lifecycle_deals ORDER BY ts_utc ASC").fetchall()

    deals_by_cid: dict[str, list[DealFillRecord]] = {}
    for dr in deal_rows:
        cid = str(dr["client_order_id"])
        deals_by_cid.setdefault(cid, []).append(
            DealFillRecord(
                deal_id=str(dr["deal_id"]),
                volume=float(dr["volume"]),
                fill_price=float(dr["fill_price"]),
                commission=float(dr["commission"]),
                swap=float(dr["swap"]),
                ts_utc=int(dr["ts_utc"]),
            )
        )

    out: dict[str, OrderLifecycleTracker] = {}
    for row in order_rows:
        d = dict(row)
        try:
            d["history"] = json.loads(d.pop("history_json", "[]") or "[]")
        except json.JSONDecodeError:
            d["history"] = []
        cid = str(d["client_order_id"])
        out[cid] = OrderLifecycleTracker.from_record(d, deals_by_cid.get(cid, []))
    return out


def load_group_trackers(db: Database, position_group_id: str) -> list[OrderLifecycleTracker]:
    all_t = load_all_order_trackers(db)
    return [t for t in all_t.values() if t.position_group_id == position_group_id]


def upsert_compensation_action(db: Database, rec: dict[str, Any]) -> None:
    now_s = int(time.time())
    with db.write() as c:
        c.execute(
            """
            INSERT INTO compensation_actions(
                compensation_id, position_group_id, action, status,
                cancelled_orders_json, flattened_volume, opposite_side,
                verified, attempts, reason, updated_at_utc
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(compensation_id) DO UPDATE SET
                action=excluded.action,
                status=excluded.status,
                cancelled_orders_json=excluded.cancelled_orders_json,
                flattened_volume=excluded.flattened_volume,
                opposite_side=excluded.opposite_side,
                verified=excluded.verified,
                attempts=excluded.attempts,
                reason=excluded.reason,
                updated_at_utc=excluded.updated_at_utc
            """,
            (
                str(rec["compensation_id"]),
                str(rec["position_group_id"]),
                str(rec["action"]),
                str(rec["status"]),
                json.dumps(list(rec.get("cancelled_orders") or [])),
                float(rec.get("flattened_volume") or 0.0),
                int(rec.get("opposite_side") or 0),
                1 if rec.get("verified") else 0,
                int(rec.get("attempts") or 0),
                str(rec.get("reason") or ""),
                now_s,
            ),
        )


def list_compensation_actions(db: Database, position_group_id: str | None = None) -> list[dict[str, Any]]:
    with db.read() as c:
        if position_group_id:
            rows = c.execute(
                "SELECT * FROM compensation_actions WHERE position_group_id = ? ORDER BY updated_at_utc DESC",
                (position_group_id,),
            ).fetchall()
        else:
            rows = c.execute("SELECT * FROM compensation_actions ORDER BY updated_at_utc DESC").fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        try:
            d["cancelled_orders"] = json.loads(d.pop("cancelled_orders_json", "[]") or "[]")
        except json.JSONDecodeError:
            d["cancelled_orders"] = []
        d["verified"] = bool(d.get("verified"))
        out.append(d)
    return out
