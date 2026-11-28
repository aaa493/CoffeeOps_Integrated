from ..database import rows
from .catalog import REMOTE_ROLE, SPECIAL_ROLE

MAX_DAILY_MINUTES = 480
MAX_WEEKLY_MINUTES = 2400
TRAVEL_MINUTES = 30
HOURLY_YUAN = 20


def reward_cents(start, end):
    return ((end - start) * HOURLY_YUAN * 100 + 30) // 60


def uncovered(start, end, occupied):
    """Complement of overlapping intervals within [start, end)."""
    cursor = start
    gaps = []
    for left, right in sorted(occupied):
        if right <= cursor or left >= end:
            continue
        if left > cursor:
            gaps.append((cursor, left))
        cursor = max(cursor, right)
    if cursor < end:
        gaps.append((cursor, end))
    return gaps


def evaluate(db, target, request_id=None):
    start, end = target["start"], target["end"]
    remote = target["role"] == REMOTE_ROLE
    protected = []
    if target["role"] == SPECIAL_ROLE:
        protected = [
            (r["start"], r["end"])
            for r in db.execute(
                """SELECT start,end FROM studio_bookings
            WHERE store=? AND day=? AND start<? AND end>? AND status IN ('待核单','已核单','制作中')""",
                (target["store"], target["day"], end, start),
            )
        ]
    candidates = []
    people = rows(
        db,
        """SELECT p.*,f.rest,f.cross_ok,f.night_ok,
        EXISTS(SELECT 1 FROM studio_staff k WHERE k.staff_id=p.id) AS licensed,
        (SELECT count(*) FROM studio_contacts c WHERE c.staff_id=p.id
         AND c.created>=datetime('now','-28 days') AND (c.request_id IS NULL OR c.request_id IS NOT ?))
         AS contacts FROM staff p JOIN studio_preferences f ON f.staff_id=p.id
         WHERE p.id IS NOT ?""",
        (request_id, target["staff_id"]),
    )
    for person in people:
        pid = person["id"]
        cross = person["store"] != target["store"]
        skills = person["skills"].split(",")
        reasons = []
        if ("收银" if remote else target["role"]) not in skills:
            reasons.append("岗位技能不匹配")
        if target["role"] == SPECIAL_ROLE and not person["licensed"]:
            reasons.append("没有限定咖啡的专席制作资格")
        if remote and not cross:
            reasons.append("远程核单由另一家门店承接")
        if cross and not person["cross_ok"]:
            reasons.append("员工未选择跨店支援")
        if target["day"] == person["rest"]:
            reasons.append("员工保护休息日")
        assigned = rows(
            db,
            """SELECT day,start,end,role,store FROM shifts WHERE archived=0 AND staff_id=?
            UNION ALL SELECT s.day,h.start,h.end,s.role,s.store FROM relay h
            JOIN requests r ON r.id=h.request_id JOIN shifts s ON s.id=r.shift_id
            WHERE s.archived=0 AND h.staff_id=? AND h.booked=0 AND h.request_id IS NOT ?""",
            (pid, pid, request_id),
        )
        daily = sum(a["end"] - a["start"] for a in assigned if a["day"] == target["day"])
        weekly = sum(a["end"] - a["start"] for a in assigned)
        capacity = min(MAX_DAILY_MINUTES - daily, MAX_WEEKLY_MINUTES - weekly)
        if capacity <= 0:
            reasons.append("已达到每日 8 小时或每周 40 小时演示上限")
        occupied = []
        for a in assigned:
            if a["day"] == target["day"]:
                origin = person["store"] if a["role"] == REMOTE_ROLE else a["store"]
                destination = person["store"] if remote else target["store"]
                travel = TRAVEL_MINUTES if origin != destination else 0
                occupied.append((a["start"] - travel, a["end"] + travel))
        leaves = rows(
            db,
            """SELECT COALESCE(r.leave_start,s.start) AS a,COALESCE(r.leave_end,s.end) AS b
            FROM requests r JOIN shifts s ON s.id=r.shift_id WHERE s.archived=0 AND s.day=? AND r.original_staff=?""",
            (target["day"], pid),
        )
        occupied.extend((a["a"], a["b"]) for a in leaves)
        windows = []
        for slot in db.execute(
            "SELECT start,end FROM roster_availability WHERE staff_id=? AND day=?", (pid, target["day"])
        ):
            left = max(start, slot["start"])
            right = min(end, slot["end"])
            if left < right and capacity > 0:
                windows.extend(uncovered(left, right, occupied))
        if not windows and not reasons:
            reasons.append("该时段受可用时间、已排班、请假或跨店路程限制")
        eligible = bool(windows) and not reasons
        # Offer one contiguous window. Counteroffers can move within any legal window.
        offers = []
        if eligible:
            for left, right in windows:
                # A booked cup must stay with one maker from start to finish.
                starts = {left} | {b for _, b in protected if left < b < right}
                for a in starts:
                    if any(lo < a < hi for lo, hi in protected):
                        continue
                    b = min(right, a + capacity)
                    b = min([b] + [lo for lo, hi in protected if lo < b < hi])
                    if a < b:
                        offers.append([a, b])
        offer = max(offers, key=lambda w: (w[1] - w[0], -w[0])) if offers else None
        if eligible and offer is None:
            eligible = False
            reasons.append("无法连续覆盖专席预约")
        full = offer == [start, end]
        candidates.append(
            {
                "id": pid,
                "name": person["name"],
                "store": person["store"],
                "cross_store": cross,
                "eligible": eligible,
                "reasons": reasons or ["可覆盖整个缺口" if full else "可分段接力"],
                "offer": offer,
                "windows": windows if eligible else [],
                "capacity": max(0, capacity),
                "protected": protected,
                "contacts": person["contacts"],
                "night_ok": bool(person["night_ok"]),
                "full": full,
            }
        )
    return sorted(
        candidates,
        key=lambda p: (not p["eligible"], not p["full"], p["cross_store"], p["contacts"], p["id"]),
    )
