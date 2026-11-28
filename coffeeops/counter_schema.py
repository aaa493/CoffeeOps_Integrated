"""Storage shared by both reservation workflows, in their respective roster database."""

COUNTER_SCHEMA = """
CREATE TABLE IF NOT EXISTS studio_staff (
    store TEXT PRIMARY KEY, staff_id INTEGER NOT NULL UNIQUE REFERENCES staff
);
CREATE TABLE IF NOT EXISTS studio_store (
    store TEXT PRIMARY KEY, machine_ok INTEGER NOT NULL DEFAULT 1, quick INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS studio_clock (
    id INTEGER PRIMARY KEY CHECK(id=1), day INTEGER NOT NULL, minute INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS studio_preferences (
    staff_id INTEGER PRIMARY KEY REFERENCES staff, rest INTEGER NOT NULL DEFAULT -1,
    cross_ok INTEGER NOT NULL DEFAULT 1, night_ok INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS studio_contacts (
    staff_id INTEGER NOT NULL REFERENCES staff, request_id INTEGER REFERENCES requests,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS studio_bookings (
    id INTEGER PRIMARY KEY, ticket TEXT NOT NULL UNIQUE, nonce TEXT NOT NULL UNIQUE,
    store TEXT NOT NULL REFERENCES studio_store, coffee TEXT NOT NULL, price INTEGER NOT NULL,
    day INTEGER NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL, status TEXT NOT NULL,
    checked_by INTEGER REFERENCES staff, remote_shift INTEGER REFERENCES shifts, support_cents INTEGER NOT NULL DEFAULT 0,
    maker INTEGER REFERENCES staff
);
CREATE INDEX IF NOT EXISTS studio_booking_window ON studio_bookings(store,day,start,end);
CREATE TABLE IF NOT EXISTS studio_history (
    id INTEGER PRIMARY KEY, booking_id INTEGER NOT NULL REFERENCES studio_bookings,
    detail TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""
