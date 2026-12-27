"""Nightly SQLite WAL checkpoint, online backup (14-day retention), & Telegram P&L digest."""
from __future__ import annotations

import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config.settings import Settings
from storage import auth_sessions_repo, quant_repo
from storage.db import Database


def run_nightly_maintenance(
    db_path: str | Path,
    backup_dir: str | Path = "/root/backups/pip-core",
    bot_token: str = "",
    chat_id: str = "",
    retain_days: int = 14,
) -> dict[str, Any]:
    now_dt = datetime.now(timezone.utc)
    day_utc = now_dt.strftime("%Y-%m-%d")
    stamp = now_dt.strftime("%Y%m%d")

    db = Database(db_path)
    db.init_schema()
    try:
        auth_cleanup = auth_sessions_repo.cleanup_expired_auth_rows(db)
        pruned = quant_repo.prune_old_telemetry(db)
        db.checkpoint_truncate()
        bdir = Path(backup_dir)
        bdir.mkdir(parents=True, exist_ok=True)
        dst = bdir / f"{Path(db_path).stem}_{stamp}.db"
        db.backup_to(dst)

        # Prune backups older than retain_days
        cutoff = time.time() - retain_days * 86_400
        for f in bdir.glob("*.db"):
            if f.stat().st_mtime < cutoff:
                f.unlink(missing_ok=True)

        with db.read() as c:
            row = c.execute(
                "SELECT COUNT(*) AS cnt, COALESCE(SUM(net_profit), 0.0) AS net FROM executions WHERE is_closing = 1"
            ).fetchone()
            trades = int(row["cnt"]) if row else 0
            net_pl = round(float(row["net"]), 2) if row else 0.0
            eq_rows = c.execute(
                "SELECT equity FROM account_equity_snapshots ORDER BY ts_utc ASC, id ASC"
            ).fetchall()

        peak_eq = 0.0
        max_dd_pct = 0.0
        for r in eq_rows:
            eq_val = float(r["equity"] or 0.0)
            if eq_val > peak_eq:
                peak_eq = eq_val
            if peak_eq > 0:
                dd_pct = ((peak_eq - eq_val) / peak_eq) * 100.0
                if dd_pct > max_dd_pct:
                    max_dd_pct = dd_pct
        max_dd_pct = round(max_dd_pct, 2)

        rep = {
            "day_utc": day_utc,
            "trades": trades,
            "net_pl": net_pl,
            "max_dd_pct": max_dd_pct,
            "backup_path": str(dst),
            "sent_at_utc": int(time.time()),
            "auth_cleanup": auth_cleanup,
            "pruned": pruned,
        }
        quant_repo.upsert_nightly_report(db, rep)

        if bot_token and chat_id:
            try:
                pruned_total = sum(pruned.values())
                httpx.post(
                    f"https://api.telegram.org/bot{bot_token}/sendMessage",
                    json={
                        "chat_id": int(chat_id),
                        "text": (
                            f"Nightly Maintenance ({day_utc}): trades={trades}, net_pl=${net_pl}, "
                            f"max_dd={max_dd_pct}%, pruned={pruned_total}, backup={dst.name}"
                        ),
                    },
                    timeout=10.0,
                )
            except Exception:
                pass
        return rep
    finally:
        db.close()


def main() -> int:
    os.chdir(ROOT)
    cfg = Settings()
    res = run_nightly_maintenance(
        db_path=cfg.DB_PATH,
        bot_token=cfg.TELEGRAM_BOT_TOKEN,
        chat_id=cfg.TELEGRAM_BACKUP_CHANNEL_ID or cfg.TELEGRAM_ADMIN_ID,
    )
    print(f"Nightly maintenance OK: {res}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
