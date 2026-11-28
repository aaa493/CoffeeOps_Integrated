"""Common registration for a leave overlapping a versioned roster shift."""


def register_leave(db, target, start, end, messages, *, negotiate=False):
    columns = "shift_id, original_staff, version, status, note, leave_start, leave_end"
    values = [target["id"], target["staff_id"], target["version"], "待确认",
              "\n".join(messages), start, end]
    if negotiate:
        columns += ", window_start, window_end"
        values.extend([target["start"], target["end"]])
    placeholders = ", ".join("?" for _ in values)
    db.execute(f"""
        INSERT INTO requests ({columns}) VALUES ({placeholders})
        ON CONFLICT(shift_id, version, original_staff) DO UPDATE SET
            leave_start=MIN(COALESCE(requests.leave_start, excluded.leave_start), excluded.leave_start),
            leave_end=MAX(COALESCE(requests.leave_end, excluded.leave_end), excluded.leave_end)
        """, values)

