from ..database import rows, shift, transaction

from .roster import STORES, install_roster

SCHEMA = """
CREATE TABLE IF NOT EXISTS staff (id INTEGER PRIMARY KEY, name TEXT, store TEXT, skills TEXT);
CREATE TABLE IF NOT EXISTS shifts (id INTEGER PRIMARY KEY, store TEXT, role TEXT, start INTEGER, end INTEGER, staff_id INTEGER REFERENCES staff, version INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS roster_availability (staff_id INTEGER REFERENCES staff, day INTEGER, start INTEGER, end INTEGER, PRIMARY KEY(staff_id,day,start,end));
CREATE TABLE IF NOT EXISTS requests (id INTEGER PRIMARY KEY, shift_id INTEGER REFERENCES shifts, original_staff INTEGER REFERENCES staff, version INTEGER, status TEXT, replacement INTEGER REFERENCES staff, note TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(shift_id, version, original_staff));
CREATE TABLE IF NOT EXISTS manager_reviews (request_id INTEGER PRIMARY KEY REFERENCES requests, action TEXT NOT NULL, note TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, request_id INTEGER REFERENCES requests, detail TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
"""

def initialize(path):
    with transaction(path) as db:
        db.executescript(SCHEMA)
    with transaction(path) as db:
        if "position" not in {row["name"] for row in db.execute("PRAGMA table_info(staff)")}:
            db.execute("ALTER TABLE staff ADD COLUMN position TEXT NOT NULL DEFAULT ''")
            db.execute("UPDATE staff SET position=skills")
        if "day" not in {row["name"] for row in db.execute("PRAGMA table_info(shifts)")}:
            db.execute("ALTER TABLE shifts ADD COLUMN day INTEGER NOT NULL DEFAULT 0")
        if "leave_start" not in {row["name"] for row in db.execute("PRAGMA table_info(requests)")}:
            db.execute("ALTER TABLE requests ADD COLUMN leave_start INTEGER")
            db.execute("ALTER TABLE requests ADD COLUMN leave_end INTEGER")
        if "archived" not in {row["name"] for row in db.execute("PRAGMA table_info(shifts)")}:
            db.execute("ALTER TABLE shifts ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
        has_staggered_roster = "break_start" in {row["name"] for row in db.execute("PRAGMA table_info(shifts)")}
        if not has_staggered_roster:
            db.execute("ALTER TABLE staff ADD COLUMN certified INTEGER NOT NULL DEFAULT 0")
            db.execute("ALTER TABLE staff ADD COLUMN hourly_cents INTEGER NOT NULL DEFAULT 0")
            db.execute("ALTER TABLE shifts ADD COLUMN break_start INTEGER")
            db.execute("ALTER TABLE shifts ADD COLUMN break_end INTEGER")
            db.execute("UPDATE shifts SET archived=1 WHERE archived=0")

        if "excused" not in {row["name"] for row in db.execute("PRAGMA table_info(shifts)")}:
            db.execute("ALTER TABLE shifts ADD COLUMN excused INTEGER NOT NULL DEFAULT 0")
        if "tier" not in {row["name"] for row in db.execute("PRAGMA table_info(requests)")}:
            db.execute("ALTER TABLE requests ADD COLUMN tier TEXT NOT NULL DEFAULT ''")

        if "evidence" not in {row["name"] for row in db.execute("PRAGMA table_info(requests)")}:
            db.execute("ALTER TABLE requests ADD COLUMN evidence TEXT NOT NULL DEFAULT ''")
        if "team_token" not in {row["name"] for row in db.execute("PRAGMA table_info(requests)")}:
            db.execute("ALTER TABLE requests ADD COLUMN team_token TEXT")
        if db.execute("PRAGMA user_version").fetchone()[0] < 1:
            for branch, aliases in (("南山店", ("河套店", "禾岸咖啡")), ("福田店", ("口岸店", "栖桥咖啡"))):
                db.execute("UPDATE staff SET store=? WHERE store IN (?,?)", (branch, *aliases))
                db.execute("UPDATE shifts SET store=? WHERE archived=0 AND store IN (?,?)", (branch, *aliases))
            # Existing staggered shifts keep their IDs, approvals, assignments and leave history.
            install_roster(db, STORES[2:] if has_staggered_roster else STORES)
            db.execute("PRAGMA user_version = 1")
        if db.execute("PRAGMA user_version").fetchone()[0] < 2:
            from .agent import review_pending
            review_pending(db, range(7))
            db.execute("PRAGMA user_version = 2")
