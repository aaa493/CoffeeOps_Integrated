from ..database import rows, shift, transaction

from .dates import monday, shanghai_today
from ..counter_schema import COUNTER_SCHEMA
from .roster import install_specialists, specialist_week
from .roster import PART_TIME, PEAK_BLOCKS, SENIOR_BARISTA, SKILLS, STORES, add_shift, install_roster, populate_week

SCHEMA = """
CREATE TABLE IF NOT EXISTS staff (id INTEGER PRIMARY KEY, name TEXT, store TEXT, skills TEXT, position TEXT NOT NULL DEFAULT '', hourly_cents INTEGER);
CREATE TABLE IF NOT EXISTS shifts (id INTEGER PRIMARY KEY, store TEXT, role TEXT, start INTEGER, end INTEGER, staff_id INTEGER REFERENCES staff, version INTEGER DEFAULT 0, day INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0, week_start TEXT, created_by_request INTEGER REFERENCES requests);
CREATE TABLE IF NOT EXISTS roster_availability (staff_id INTEGER REFERENCES staff, day INTEGER, start INTEGER, end INTEGER, PRIMARY KEY(staff_id,day,start,end));
CREATE TABLE IF NOT EXISTS requests (id INTEGER PRIMARY KEY, shift_id INTEGER REFERENCES shifts, original_staff INTEGER REFERENCES staff, version INTEGER, status TEXT, replacement INTEGER REFERENCES staff, note TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP, leave_start INTEGER, leave_end INTEGER, change_details TEXT, analysis_details TEXT, UNIQUE(shift_id, version, original_staff));
CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, request_id INTEGER REFERENCES requests, detail TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS relay_parts (
    request_id INTEGER NOT NULL REFERENCES requests, staff_id INTEGER NOT NULL REFERENCES staff,
    start INTEGER NOT NULL, end INTEGER NOT NULL, reward_cents INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(request_id,staff_id), CHECK(start < end)
);
CREATE TABLE IF NOT EXISTS relay_declines (
    request_id INTEGER NOT NULL REFERENCES requests, staff_id INTEGER NOT NULL REFERENCES staff,
    reason TEXT NOT NULL, PRIMARY KEY(request_id,staff_id)
);
CREATE TABLE IF NOT EXISTS emergency_reviews (
    request_id INTEGER PRIMARY KEY REFERENCES requests,
    status TEXT NOT NULL,
    plan TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    decided_at TEXT,
    cross_denied INTEGER NOT NULL DEFAULT 0
);
"""

def initialize(path, today=None):
    week_start = monday(today or shanghai_today()).isoformat()
    with transaction(path) as db:
        db.executescript(SCHEMA + COUNTER_SCHEMA)
    with transaction(path) as db:
        staff_columns = {row["name"] for row in db.execute("PRAGMA table_info(staff)")}
        if "position" not in staff_columns:
            db.execute("ALTER TABLE staff ADD COLUMN position TEXT NOT NULL DEFAULT ''")
            db.execute("UPDATE staff SET position=skills")
        if "hourly_cents" not in staff_columns:
            db.execute("ALTER TABLE staff ADD COLUMN hourly_cents INTEGER")
        shift_columns = {row["name"] for row in db.execute("PRAGMA table_info(shifts)")}
        if "day" not in shift_columns:
            db.execute("ALTER TABLE shifts ADD COLUMN day INTEGER NOT NULL DEFAULT 0")
        request_columns = {row["name"] for row in db.execute("PRAGMA table_info(requests)")}
        if "leave_start" not in request_columns:
            db.execute("ALTER TABLE requests ADD COLUMN leave_start INTEGER")
            db.execute("ALTER TABLE requests ADD COLUMN leave_end INTEGER")
        if "archived" not in shift_columns:
            db.execute("ALTER TABLE shifts ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
        if "week_start" not in shift_columns:
            db.execute("ALTER TABLE shifts ADD COLUMN week_start TEXT")
        if "created_by_request" not in shift_columns:
            db.execute("ALTER TABLE shifts ADD COLUMN created_by_request INTEGER REFERENCES requests")
        if "change_details" not in request_columns:
            db.execute("ALTER TABLE requests ADD COLUMN change_details TEXT")
        if "analysis_details" not in request_columns:
            db.execute("ALTER TABLE requests ADD COLUMN analysis_details TEXT")
        if "cross_denied" not in {row["name"] for row in db.execute("PRAGMA table_info(emergency_reviews)")}:
            db.execute("ALTER TABLE emergency_reviews ADD COLUMN cross_denied INTEGER NOT NULL DEFAULT 0")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version < 3:
            for previous, category, rate in (
                ("咖啡师", SENIOR_BARISTA, 4000), ("收银", PART_TIME, 2500),
                ("机动伙伴", PART_TIME, 2800), ("店长", "店长", 4500),
            ):
                db.execute("""UPDATE staff SET position=?,skills=?,hourly_cents=COALESCE(hourly_cents,?)
                    WHERE position=?""", (category, SKILLS[category], rate, previous))
        if version < 2:
            install_roster(db)
        if version < 3:
            db.execute("UPDATE shifts SET role=? WHERE archived=0 AND role='咖啡师'", (SENIOR_BARISTA,))
            db.execute("UPDATE shifts SET role=? WHERE archived=0 AND role IN ('收银','门店支援')", (PART_TIME,))
        if 2 <= version < 4:
            complete_weekend_peaks(db)
        if version < 5:
            db.execute("""UPDATE shifts SET week_start=? WHERE archived=0 OR id IN
                (SELECT shift_id FROM requests WHERE status IN ('已降级','已歇店'))""", (week_start,))
            db.execute("PRAGMA user_version = 5")
        db.execute("CREATE INDEX IF NOT EXISTS shifts_week ON shifts(week_start, archived, day)")
        install_specialists(db)
        db.execute("INSERT OR IGNORE INTO studio_clock VALUES(1,?,510)", ((today or shanghai_today()).toordinal(),))
        if version < 6:
            for row in db.execute("SELECT DISTINCT week_start FROM shifts WHERE week_start IS NOT NULL AND archived=0").fetchall():
                specialist_week(db, row["week_start"])
            db.execute("PRAGMA user_version = 6")
        ensure_week(db, week_start)


def ensure_week(db, week_start):
    if not db.execute("SELECT 1 FROM shifts WHERE week_start=? LIMIT 1", (week_start,)).fetchone():
        populate_week(db, week_start)


def complete_weekend_peaks(db):
    from .rules import evaluate

    for store, *_ in STORES:
        for day in (5, 6):
            for start, end in PEAK_BLOCKS:
                count = db.execute("""SELECT COUNT(*) FROM shifts WHERE archived=0 AND store=?
                    AND day=? AND role=? AND start<=? AND end>=?""", (store, day, PART_TIME, start, end)).fetchone()[0]
                for _ in range(count, 2):
                    target = {"store": store, "day": day, "role": PART_TIME, "start": start, "end": end, "staff_id": -1}
                    candidate = next((person for person in evaluate(db, target)
                                      if person["eligible"] and not person["cross_store"]), None)
                    if candidate is None:
                        break
                    add_shift(db, store, day, (start, end), PART_TIME, candidate["id"])
