import sqlite3
import threading

from storage.db import Database
from storage import repositories as repo


def make(tmp_path):
    db = Database(tmp_path / "t_ledger.db")
    db.init_schema()
    return db


def test_wal_mode(tmp_path):
    db = make(tmp_path)
    with db.read() as c:
        assert c.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_concurrent_reader_writer_checkpoint(tmp_path):
    db = make(tmp_path)
    errors: list[Exception] = []
    stop = threading.Event()

    def reader():
        try:
            while not stop.is_set():
                with db.read() as c:
                    c.execute("SELECT COUNT(*) FROM runtime_state").fetchone()
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    t = threading.Thread(target=reader)
    t.start()
    try:
        for i in range(200):
            repo.set_state(db, f"k{i}", {"i": i})
            if i % 50 == 0:
                db.checkpoint_truncate()
        db.checkpoint_truncate()
    except sqlite3.OperationalError as e:
        errors.append(e)
    finally:
        stop.set()
        t.join()
    assert not errors
    assert repo.get_state(db, "k199") == {"i": 199}


def test_backup(tmp_path):
    db = make(tmp_path)
    for i in range(10):
        repo.set_state(db, f"k{i}", i)
    dst = tmp_path / "bk.db"
    db.backup_to(dst)
    c = sqlite3.connect(dst)
    assert c.execute("SELECT COUNT(*) FROM runtime_state").fetchone()[0] == 10
    c.close()


def test_execution_dedupe(tmp_path):
    db = make(tmp_path)
    rec = dict(broker_deal_id=1, trade_side="BUY", exec_type="ENTRY", exec_price=1.0, volume_cents=100,
               is_closing=0, exec_ts_ms=1)
    assert repo.insert_execution(db, rec) is True
    assert repo.insert_execution(db, rec) is False


def test_oauth_upsert(tmp_path):
    db = make(tmp_path)
    repo.upsert_oauth_tokens(db, "DEMO", "a1", "r1", 100)
    repo.upsert_oauth_tokens(db, "DEMO", "a2", "r2", 200)
    with db.read() as c:
        row = c.execute("SELECT * FROM oauth_tokens WHERE env='DEMO'").fetchone()
    assert row["access_token"] == "a2" and row["refresh_token"] == "r2"
