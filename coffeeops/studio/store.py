from ..database import rows, shift, transaction

from ..counter_schema import COUNTER_SCHEMA
from .roster import install_roster
from .catalog import MENU, SPECIALISTS, SPECIAL_ROLE

SCHEMA = """
CREATE TABLE IF NOT EXISTS staff (id INTEGER PRIMARY KEY, name TEXT, store TEXT, skills TEXT);
CREATE TABLE IF NOT EXISTS shifts (id INTEGER PRIMARY KEY, store TEXT, role TEXT, start INTEGER, end INTEGER, staff_id INTEGER REFERENCES staff, version INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS roster_availability (staff_id INTEGER REFERENCES staff, day INTEGER, start INTEGER, end INTEGER, PRIMARY KEY(staff_id,day,start,end));
CREATE TABLE IF NOT EXISTS requests (id INTEGER PRIMARY KEY, shift_id INTEGER REFERENCES shifts, original_staff INTEGER REFERENCES staff, version INTEGER, status TEXT, replacement INTEGER REFERENCES staff, note TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(shift_id, version, original_staff));
CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, request_id INTEGER REFERENCES requests, detail TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS declines (
    request_id INTEGER NOT NULL REFERENCES requests, staff_id INTEGER NOT NULL REFERENCES staff,
    reason TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (request_id, staff_id)
);
CREATE TABLE IF NOT EXISTS relay (
    request_id INTEGER NOT NULL REFERENCES requests, staff_id INTEGER NOT NULL REFERENCES staff,
    start INTEGER NOT NULL, end INTEGER NOT NULL, booked INTEGER NOT NULL DEFAULT 0,
    cents INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(request_id,staff_id)
);
"""

def initialize(path):
    with transaction(path) as db:
        db.executescript(SCHEMA + COUNTER_SCHEMA)
        db.execute("INSERT OR IGNORE INTO studio_clock VALUES(1,0,510)")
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
            install_roster(db)
        if "invited_staff" not in {row["name"] for row in db.execute("PRAGMA table_info(requests)")}:
            db.execute("ALTER TABLE requests ADD COLUMN invited_staff INTEGER REFERENCES staff")
            db.execute("ALTER TABLE requests ADD COLUMN reward_yuan INTEGER NOT NULL DEFAULT 0")
            db.execute("ALTER TABLE requests ADD COLUMN manager_note TEXT")
        if "window_start" not in {row["name"] for row in db.execute("PRAGMA table_info(requests)")}:
            db.execute("ALTER TABLE requests ADD COLUMN window_start INTEGER")
            db.execute("ALTER TABLE requests ADD COLUMN window_end INTEGER")
            db.execute("ALTER TABLE requests ADD COLUMN offer_start INTEGER")
            db.execute("ALTER TABLE requests ADD COLUMN offer_end INTEGER")
            db.execute("""UPDATE requests SET window_start=(SELECT start FROM shifts WHERE id=shift_id),
                window_end=(SELECT end FROM shifts WHERE id=shift_id)""")
        # Retire former service tasks without deleting their history or ordinary leave records.
        # archived=0 is live; 1 is a previous roster; 2 is a retired service task.
        if "event_id" in {row["name"] for row in db.execute("PRAGMA table_info(shifts)")}:
            db.execute("UPDATE shifts SET archived=2 WHERE event_id IS NOT NULL AND archived<>2")
        for store, name, days, start, end in SPECIALISTS:
            db.execute("INSERT OR IGNORE INTO studio_store(store) VALUES(?)", (store,))
            if not db.execute("SELECT 1 FROM studio_staff WHERE store=?", (store,)).fetchone():
                skills = ",".join([SPECIAL_ROLE] + [c.name for c in MENU if c.minutes])
                pid = db.execute("INSERT INTO staff(name,store,position,skills) VALUES(?,?,?,?)",
                                 (name, store, SPECIAL_ROLE, skills)).lastrowid
                db.execute("INSERT INTO studio_staff VALUES(?,?)", (store, pid))
                for day in days:
                    db.execute("INSERT INTO shifts(store,role,day,start,end,staff_id) VALUES(?,?,?,?,?,?)",
                               (store,SPECIAL_ROLE,day,start,end,pid))
                    db.execute("INSERT INTO roster_availability VALUES(?,?,480,1200)", (pid,day))
        db.execute("INSERT OR IGNORE INTO studio_preferences(staff_id) SELECT id FROM staff")
        waiting = rows(db, """SELECT r.id FROM requests r JOIN shifts s ON s.id=r.shift_id
            WHERE s.archived=0 AND r.version=s.version AND r.status='待白天联系'""")
        if waiting:
            from .relay import negotiation
            for request in waiting:
                negotiation(db, request["id"])
