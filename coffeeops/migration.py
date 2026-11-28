"""Import an offline legacy database by SQLite backup, publishing only after validation."""
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from .database import read_snapshot
from .workspaces import WORKSPACES


def identify(db):
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"staff", "requests", "shifts", "audit", "roster_availability"} <= tables:
        raise ValueError("缺少 CoffeeOps 核心表。")
    columns = {row[1] for row in db.execute("PRAGMA table_info(shifts)")}
    if "week_start" in columns and "emergency_reviews" in tables:
        return "calendar"
    if "break_start" in columns and "manager_reviews" in tables:
        return "coverage"
    if "studio_bookings" in tables or ("archived" in columns and
            not ({"manager_reviews", "emergency_reviews"} & tables) and
            db.execute("SELECT 1 FROM staff WHERE position='机动伙伴' LIMIT 1").fetchone()):
        return "studio"
    raise ValueError("无法识别此班表的数据库版本。")


def check(db):
    if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("数据库未通过完整性检查。")


def import_database(source, directory, key):
    source = Path(source).resolve(strict=True)
    directory = Path(directory)
    target = directory / (key + ".sqlite3")
    if target.exists():
        raise ValueError(f"目标已存在，请选择新目录：{target}")
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory) as tmp:
        staged = Path(tmp) / target.name
        with read_snapshot(source) as original:
            if identify(original) != key:
                raise ValueError("来源数据库与指定班表不匹配。")
            version = original.execute("PRAGMA user_version").fetchone()[0]
            if version > {"studio": 0, "calendar": 6, "coverage": 2}[key]:
                raise ValueError("来源数据库版本高于当前支持的版本。")
            check(original)
            with closing(sqlite3.connect(staged)) as replica:
                original.backup(replica)
        WORKSPACES[key].initialize(staged)
        with read_snapshot(staged) as migrated:
            check(migrated)
        # Linking a closed file on the same volume publishes atomically and fails on collision.
        os.link(staged, target)
    return target

