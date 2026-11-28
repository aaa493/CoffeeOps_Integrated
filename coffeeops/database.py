import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path


@contextmanager
def transaction(path):
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

def rows(db, sql, args=()):
    return [dict(row) for row in db.execute(sql, args)]

def shift(db, shift_id):
    return db.execute("SELECT * FROM shifts WHERE id=?", (shift_id,)).fetchone()

@contextmanager
def read_snapshot(path):
    """Read a consistent view within one workspace without reserving its writer."""
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        yield db
