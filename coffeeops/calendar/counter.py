"""Connect the reservation state machine to the dated operating roster.

The shared counter compares integer day keys. Here each key is a date ordinal.
The HTTP boundary accepts ISO dates and the roster retains (week_start, weekday).
"""
from datetime import date

from ..database import rows
from ..studio.bar import Counter, FAST, NORMAL, STORES, machine
from ..studio.catalog import REMOTE_ROLE
from .dates import calendar_date, monday
from .emergency import CLOSED, DEGRADED, active_operations
from .roster import OPEN_HOURS, PART_TIME, PEAK_BLOCKS, SENIOR_BARISTA
from .rules import DEGRADED_PART_TIME_MINIMUM, evaluate
from .store import ensure_week


def roster_day(db, ordinal):
    day = date.fromordinal(ordinal)
    week = monday(day).isoformat()
    ensure_week(db, week)
    return week, day.weekday()


class CalendarCounter(Counter):
    opening = OPEN_HOURS

    def select_day(self, db, data):
        day = calendar_date(data.get("date")).toordinal()
        roster_day(db, day)
        return day

    def day_label(self, day):
        return date.fromordinal(day).isoformat()

    def menu_day(self, selected, now):
        return selected

    def queue(self, db, store, data):
        day = self.select_day(db, data)
        return rows(db, "SELECT * FROM studio_bookings WHERE store=? AND day=? ORDER BY start,id", (store, day))

    def duty(self, db, store, day):
        week, weekday = roster_day(db, day)
        shifts = rows(db, """
            SELECT s.*, p.name, p.skills, k.staff_id IS NOT NULL AS certified FROM shifts s
            JOIN staff p ON p.id=s.staff_id LEFT JOIN studio_staff k ON k.staff_id=p.id
            WHERE s.store=? AND s.week_start=? AND s.day=? AND s.archived=0
              AND NOT EXISTS (SELECT 1 FROM requests r WHERE r.shift_id=s.id AND r.version=s.version
                              AND r.status IN ('待确认','待人工处理','待店长审核'))
            ORDER BY s.start,s.id""", (store, week, weekday))
        # Translate the operating roster's two floor roles into the counter's vocabulary.
        roles = {PART_TIME: "收银", SENIOR_BARISTA: "咖啡师"}
        for shift in shifts:
            shift["role"] = roles.get(shift["role"], shift["role"])
        return shifts

    def equipment(self, db, store, day):
        state = machine(db, store)
        week, weekday = roster_day(db, day)
        operations = active_operations(db, week, store, weekday)
        duties = self.duty(db, store, day)
        cuts = {0, 1440, *OPEN_HOURS}
        for shift in duties:
            cuts.update((shift["start"], shift["end"]))
        for period in PEAK_BLOCKS:
            cuts.update(period)
        for operation in operations:
            for period in operation["windows"]:
                cuts.update(period)
        cuts = sorted(cuts)
        windows = []
        for start, end in zip(cuts, cuts[1:]):
            modes = {op["kind"] for op in operations if any(a <= start < b for a, b in op["windows"])}
            present = [s for s in duties if s["start"] <= start < s["end"]]
            partners = len({s["staff_id"] for s in present if s["role"] == "收银"})
            minimum = 2 if any(a <= start < b for a, b in PEAK_BLOCKS) else 1
            if start < OPEN_HOURS[0] or end > OPEN_HOURS[1]:
                mode = "非营业时段"
            elif CLOSED in modes:
                mode = CLOSED
            elif DEGRADED in modes:
                mode = FAST if partners >= DEGRADED_PART_TIME_MINIMUM else "降级班组缺岗"
            elif partners < minimum or not any(s["role"] == "咖啡师" for s in present):
                mode = "现场排班缺岗"
            elif state["quick"]:
                mode = FAST
            else:
                mode = NORMAL
            windows.append((start, end, mode))
        return {**state, "service_windows": windows}

    def remote_team(self, db, store, now):
        week, weekday = roster_day(db, now["day"])
        start = now["minute"]
        if start + 15 > 1440:
            return []
        home = next(name for name in STORES if name != store)
        target = dict(store=home, week_start=week, day=weekday, start=start, end=start + 15,
                      role=PART_TIME, staff_id=-1)
        prefs = {p["staff_id"]: p for p in rows(db, "SELECT * FROM studio_preferences")}
        return [p for p in evaluate(db, target) if p["eligible"] and p["store"] == home
                and prefs[p["id"]]["cross_ok"] and (480 <= start < 1320 or prefs[p["id"]]["night_ok"])]

    def record_remote(self, db, store, now, person):
        week, weekday = roster_day(db, now["day"])
        # The support employee stays at their home store; the booking identifies the recipient.
        return db.execute("""INSERT INTO shifts(store,week_start,day,role,start,end,staff_id)
                             VALUES(?,?,?,?,?,?,?)""", (person["store"], week, weekday, REMOTE_ROLE,
                             now["minute"], now["minute"] + 15, person["id"])).lastrowid

    def review(self, db, day=None):
        from .agent import review_pending
        if day is not None:
            weeks = [monday(date.fromordinal(day)).isoformat()]
        else:
            weeks = [row[0] for row in db.execute("""
                SELECT DISTINCT s.week_start FROM requests r JOIN shifts s ON s.id=r.shift_id
                WHERE s.archived=0 AND r.version=s.version AND s.week_start IS NOT NULL
                AND r.status IN ('待确认','待人工处理','待店长审核')""")]
        for week in weeks:
            review_pending(db, week)

    def counter(self, path, data):
        result = super().counter(path, data)
        dated = [result, result.get("clock"), result.get("booking"), *result.get("bookings", ())]
        for row in dated:
            if row and "day" in row:
                day = date.fromordinal(row["day"])
                row.update(date=day.isoformat(), day=day.weekday())
        return result


counter = CalendarCounter().counter

