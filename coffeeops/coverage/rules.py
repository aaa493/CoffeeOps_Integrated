"""Deterministic constraints shared by the dashboard and the confirmation transaction."""
from collections import defaultdict

from .roster import PART_TIME, PEAKS, SENIOR, SERVICE_BLOCKS
from ..database import rows

TRAVEL_MINUTES = 30


def work_intervals(shift):
    if shift["break_start"] is None:
        return [(shift["start"], shift["end"])]
    return [(shift["start"], shift["break_start"]), (shift["break_end"], shift["end"])]


def weekly_minutes(shifts):
    total = 0
    previous = None
    for item in sorted(shifts, key=lambda s: (s["day"], s["start"])):
        total += sum(end - start for start, end in work_intervals(item))
        if previous and previous["day"] == item["day"] and previous["store"] != item["store"]:
            total += TRAVEL_MINUTES
        previous = item
    return total


def hours_limit(position):
    return (240, 1440) if position == PART_TIME else (480, 2400)


def qualifies(person, role):
    return person["position"] == role and (role != SENIOR or bool(person["certified"]))


def service_timeline(shifts, staff, requests):
    """One row per distinct on-duty team and demand period, including uncovered periods."""
    people = {p["id"]: p for p in staff}
    pending = {(r["shift_id"], r["version"]): r for r in requests
               if not r["archived"] and r["status"] in ("待确认", "待人工处理")}
    team_peaks = {(r["store"], r["day"], r["start"], r["end"]) for r in requests
                  if r["status"] == "已启用三资深" and not r["archived"]}
    by_store_day = defaultdict(list)
    for shift in shifts:
        role = shift["role"]
        if role not in (SENIOR, PART_TIME) or not qualifies(people[shift["staff_id"]], role):
            continue
        request = pending.get((shift["id"], shift["version"]))
        for start, end in work_intervals(shift):
            pieces = [(start, end)]
            if request:
                leave_start = request["leave_start"] if request["leave_start"] is not None else shift["start"]
                leave_end = request["leave_end"] if request["leave_end"] is not None else shift["end"]
                pieces = [(start, min(end, leave_start)), (max(start, leave_end), end)]
            for a, b in pieces:
                if a < b:
                    by_store_day[shift["store"], shift["day"]].append((a, b, shift))

    opening, closing = SERVICE_BLOCKS[0][0], SERVICE_BLOCKS[-1][1]
    boundaries = {opening, closing, *(minute for _, a, b in PEAKS for minute in (a, b))}
    timeline = []
    for store in sorted({p["store"] for p in staff}):
        for day in range(7):
            intervals = by_store_day[store, day]
            cuts = boundaries.union(t for a, b, _ in intervals for t in (a, b) if opening < t < closing)
            times = sorted(cuts)
            for a, b in zip(times, times[1:]):
                duty = {SENIOR: {}, PART_TIME: {}}
                for start, end, shift in intervals:
                    if start <= a < end:
                        duty[shift["role"]].setdefault(shift["staff_id"], shift)
                peak = next((p for p in PEAKS if p[1] <= a < p[2]), None)
                label = peak[0] if peak else None
                team_mode = bool(peak and (store, day, peak[1], peak[2]) in team_peaks)
                # The latest starting qualified shift takes the counter at handover.
                lead = max(duty[SENIOR].values(), key=lambda s: (s["start"], -s["id"]), default=None)
                timeline.append(dict(store=store, day=day, start=a, end=b, peak=label, senior_team=team_mode,
                                     lead_senior=lead["id"] if lead else None,
                                     seniors=[s["id"] for s in duty[SENIOR].values()],
                                     partners=[s["id"] for s in duty[PART_TIME].values()]))
    return timeline


def summarize_peaks(timeline):
    """Keep the peak totals API and derive it from the same personnel as the visible rows."""
    grouped = defaultdict(list)
    for row in timeline:
        if row["peak"]:
            grouped[row["store"], row["day"], row["peak"]].append(row)
    return [
        dict(store=store, day=day, label=label, start=items[0]["start"], end=items[-1]["end"],
             senior_min=min(len(r["seniors"]) for r in items), partner_min=min(len(r["partners"]) for r in items),
             shortages=[[r["start"], r["end"]] for r in items if not (
                 (r["seniors"] and len(r["partners"]) >= 2) or (r["senior_team"] and len(r["seniors"]) >= 3))])
        for (store, day, label), items in grouped.items()
    ]


def evaluate(db, target):
    all_shifts = defaultdict(list)
    for item in rows(db, "SELECT * FROM shifts WHERE archived=0 AND excused=0"):
        all_shifts[item["staff_id"]].append(item)
    staff = rows(db, "SELECT * FROM staff ORDER BY id")
    original = next(p for p in staff if p["id"] == target["staff_id"])
    original_shifts = all_shifts[original["id"]]
    original_before = weekly_minutes(original_shifts)
    original_after = weekly_minutes([s for s in original_shifts if s["id"] != target["id"]])
    original_cost = round((original_before - original_after) * original["hourly_cents"] / 60)
    candidates = []
    for person in staff:
        if person["id"] == original["id"]:
            continue
        reasons = []
        start, end, day = target["start"], target["end"], target["day"]
        cross_store = person["store"] != target["store"]
        if not qualifies(person, target["role"]):
            reasons.append("资深岗位须为已核验持证的资深咖啡师" if target["role"] == SENIOR else "岗位不匹配")
        if not db.execute(
            "SELECT 1 FROM roster_availability WHERE staff_id=? AND day=? AND start<=? AND end>=?",
            (person["id"], day, start, end),
        ).fetchone():
            reasons.append("可用时段未覆盖该班次")
        if db.execute("""SELECT 1 FROM requests r JOIN shifts s ON s.id=r.shift_id
            WHERE s.archived=0 AND r.original_staff=? AND s.day=? AND COALESCE(r.leave_start,s.start)<? AND COALESCE(r.leave_end,s.end)>?
              AND r.status IN ('待确认','待人工处理','已调整','已启用三资深')""", (person["id"], day, end, start)).fetchone():
            reasons.append("员工在该时段也已请假")
        assigned = all_shifts[person["id"]]
        today = [s for s in assigned if s["day"] == day]
        for existing in today:
            if existing["start"] < end and existing["end"] > start:
                reasons.append("同一时段已在其他门店排班" if existing["store"] != target["store"] else "与本店已有班次重叠")
            elif existing["store"] != target["store"]:
                if max(start - existing["end"], existing["start"] - end) < TRAVEL_MINUTES:
                    reasons.append("跨店间隔不足 30 分钟")
        daily_limit, weekly_limit = hours_limit(person["position"])
        before = weekly_minutes(assigned)
        after = weekly_minutes([*assigned, target])
        if weekly_minutes([*today, target]) > daily_limit:
            reasons.append(f"当日计划工时超过 {daily_limit // 60} 小时")
        if after > weekly_limit:
            reasons.append(f"本周计划工时超过 {weekly_limit // 60} 小时")
        if len({s["day"] for s in assigned} | {day}) == 7:
            reasons.append("本周须保留至少一个完整休息日")
        cost = round((after - before) * person["hourly_cents"] / 60)
        candidates.append(dict(id=person["id"], name=person["name"], store=person["store"],
                               cross_store=cross_store, eligible=not reasons,
                               reasons=list(dict.fromkeys(reasons)) or ["岗位、出勤时段、日周工时及休息日均符合"],
                               week_before=before, week_after=after, original_before=original_before,
                               original_after=original_after, cost_before=original_cost, cost_after=cost))
    return sorted(candidates, key=lambda p: (not p["eligible"], p["cross_store"], p["cost_after"], p["id"]))
