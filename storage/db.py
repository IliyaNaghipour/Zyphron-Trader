"""SQLite WAL with a single-writer lock. Readers are short-lived query_only connections."""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

_SCHEMA = Path(__file__).with_name("schema.sql")

_PRAGMAS = (
    "PRAGMA journal_mode=WAL;"
    "PRAGMA synchronous=NORMAL;"
    "PRAGMA foreign_keys=ON;"
    "PRAGMA busy_timeout=5000;"
    "PRAGMA cache_size=-16000;"
)


class Database:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False)
        self._conn.executescript(_PRAGMAS)

    def init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
            mig_dir = Path(__file__).with_name("migrations")
            if mig_dir.is_dir():
                for mig in sorted(mig_dir.glob("*.sql")):
                    self._conn.executescript(mig.read_text(encoding="utf-8"))
            cols = {r[1] for r in self._conn.execute("PRAGMA table_info(trade_proposals)").fetchall()}
            if "tp3_price" not in cols:
                self._conn.execute("ALTER TABLE trade_proposals ADD COLUMN tp3_price REAL")
            if "correlation_id" not in cols:
                self._conn.execute("ALTER TABLE trade_proposals ADD COLUMN correlation_id TEXT")
            drw_cols = {r[1] for r in self._conn.execute("PRAGMA table_info(chart_drawings)").fetchall()}
            if "owner_user_id" not in drw_cols:
                self._conn.execute("ALTER TABLE chart_drawings ADD COLUMN owner_user_id TEXT NOT NULL DEFAULT 'admin'")
                self._conn.execute("CREATE INDEX IF NOT EXISTS idx_drawings_owner_sym ON chart_drawings(owner_user_id, symbol)")

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, isolation_level=None)
        try:
            conn.executescript(_PRAGMAS + "PRAGMA query_only=ON;PRAGMA wal_autocheckpoint=0;")
            conn.row_factory = sqlite3.Row
            yield conn
        finally:
            conn.close()

    def checkpoint_truncate(self) -> tuple:
        with self._lock:
            return tuple(self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone())

    def backup_to(self, dst_path: str | Path) -> None:
        dst = sqlite3.connect(str(dst_path))
        try:
            with self._lock:
                self._conn.backup(dst)
        finally:
            dst.close()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
