import json
from functools import lru_cache
from itertools import combinations

from ..studio.catalog import SPECIAL_ROLE
from .roster import OPEN_HOURS, PART_TIME, PEAK_BLOCKS, PEAK_DAYS, SENIOR_BARISTA
from .rules import DEGRADED_PART_TIME_MINIMUM, evaluate
from ..database import rows


PENDING = "待店长审核"
APPROVED = "店长已通过"
REJECTED = "店长已驳回"
CROSS_STORE = "跨店调配备案"
CROSS_RECORDED = "异常跨店已备案"
DEGRADED = "暂停复杂饮品与餐食"
CLOSED = "临时歇店"


def load_review(db, request_id):
    row = db.execute("SELECT * FROM emergency_reviews WHERE request_id=?", (request_id,)).fetchone()
    if row is None:
        return None
    return {**dict(row), "plan": json.loads(row["plan"])}


def active_operations(db, week_start, store=None, day=None):
    records = rows(db, """SELECT e.plan, e.note, e.request_id, s.store, s.day
        FROM emergency_reviews e JOIN requests r ON r.id=e.request_id
        JOIN shifts s ON s.id=r.shift_id
        WHERE e.status=? AND r.status IN ('已降级','已歇店') AND s.week_start IS ?
          AND (? IS NULL OR s.store=?) AND (? IS NULL OR s.day=?)
        ORDER BY s.day,e.request_id""", (APPROVED, week_start, store, store, day, day))
    operations = []
    for entry in records:
        plan = json.loads(entry.pop("plan"))
        if plan["kind"] == CLOSED:
            operations.append({**entry, "kind": CLOSED, "windows": plan["windows"]})
        else:
            operations.append({**entry, "kind": DEGRADED,
                               "windows": [[item["start"], item["end"]] for item in plan["coverage"]]})
            if plan.get("closed_windows"):
                operations.append({**entry, "kind": CLOSED, "windows": plan["closed_windows"]})
    return operations


def available_assignments(db, target):
    return rows(db, """SELECT s.*, p.name FROM shifts s JOIN staff p ON p.id=s.staff_id
        WHERE s.archived=0 AND s.week_start IS ? AND s.store=? AND s.day=? AND s.id<>?
          AND NOT EXISTS (SELECT 1 FROM requests r WHERE r.shift_id=s.id AND r.version=s.version
            AND r.status IN ('待确认','待人工处理','待店长审核'))""",
        (target.get("week_start"), target["store"], target["day"], target["id"]))


def uncovered_windows(target, staffed, operations):
    start, end = max(target["start"], OPEN_HOURS[0]), min(target["end"], OPEN_HOURS[1])
    if start >= end:
        return []
    role = target["role"]
    if role not in (SENIOR_BARISTA, PART_TIME):
        return []
    peaks = PEAK_BLOCKS if target["day"] in PEAK_DAYS else ()
    boundaries = {start, end}
    boundaries.update(point for window in peaks for point in window if start < point < end)
    for shift in staffed:
        boundaries.update(shift[key] for key in ("start", "end") if start < shift[key] < end)
    for operation in operations:
        boundaries.update(point for window in operation["windows"] for point in window if start < point < end)
    cuts = sorted(boundaries)
    uncovered = []
    for left, right in zip(cuts, cuts[1:]):
        modes = {item["kind"] for item in operations if any(lo <= left < hi for lo, hi in item["windows"])}
        if CLOSED in modes or (DEGRADED in modes and role == SENIOR_BARISTA):
            continue
        minimum = 1
        if role == PART_TIME:
            if DEGRADED in modes:
                minimum = DEGRADED_PART_TIME_MINIMUM
            elif any(lo <= left < hi for lo, hi in peaks):
                minimum = 2
        count = len({s["staff_id"] for s in staffed if s["role"] == role and s["start"] <= left and s["end"] >= right})
        if count < minimum:
            if uncovered and uncovered[-1][1] == left:
                uncovered[-1][1] = right
            else:
                uncovered.append([left, right])
    return uncovered


def degraded_plan(db, target, windows, staffed):
    """Maximize peak and total coverage, then prefer more unused hours."""
    part_timers = [assignment for assignment in staffed if assignment["role"] == PART_TIME]
    peaks = PEAK_BLOCKS if target["day"] in PEAK_DAYS else ()
    segments = []
    candidates = {}
    for start, end in windows:
        cuts = {start, end} | {part[edge] for part in part_timers for edge in ("start", "end") if start < part[edge] < end}
        cuts.update(point for peak in peaks for point in peak if start < point < end)
        boundaries = sorted(cuts)
        for left, right in zip(boundaries, boundaries[1:]):
            people = {part["staff_id"]: part["name"] for part in part_timers
                      if part["start"] <= left and part["end"] >= right}
            slot = {**target, "start": left, "end": right, "role": PART_TIME, "staff_id": -1}
            extras = [p for p in evaluate(db, slot) if not p["staffing_issues"] and not p["hour_issues"]
                      and not p["cross_store"] and p["id"] not in people]
            extras.sort(key=lambda p: (-p["remaining_minutes"], p["id"]))
            candidates.update((p["id"], p) for p in extras)
            needed = max(0, DEGRADED_PART_TIME_MINIMUM - len(people))
            options = tuple(combinations((p["id"] for p in extras), needed))
            is_peak = any(lo <= left < hi for lo, hi in peaks)
            segments.append((left, right, people, options, is_peak))

    indices = {staff_id: index for index, staff_id in enumerate(candidates)}

    @lru_cache(maxsize=None)
    def solve(segment_index, used):
        if segment_index == len(segments):
            return (0, 0, 0), ()
        left, right, _, options, is_peak = segments[segment_index]
        duration = right - left
        best_score, rest = solve(segment_index + 1, used)
        best_choices = (None, *rest)
        for team in options:
            if any(used[indices[person]] + duration > candidates[person]["remaining_minutes"] for person in team):
                continue
            next_used = list(used)
            headroom = sum(candidates[person]["remaining_minutes"] - used[indices[person]] - duration for person in team)
            for person in team:
                next_used[indices[person]] += duration
            score, continuation = solve(segment_index + 1, tuple(next_used))
            score = score[0] + (duration if is_peak else 0), score[1] + duration, score[2] + headroom
            if score > best_score:
                best_score, best_choices = score, (team, *continuation)
        return best_score, best_choices

    score, choices = solve(0, (0,) * len(indices))
    solve.cache_clear()
    if not score[1]:
        return None
    additions, coverage, closed = [], [], []
    for (left, right, people, _, _), team in zip(segments, choices):
        if team is None:
            closed.append([left, right])
            continue
        for employee in team:
            name = candidates[employee]["name"]
            additions.append({"id": employee, "name": name, "start": left, "end": right})
            people[employee] = name
        coverage.append({"start": left, "end": right, "names": list(people.values())})
    return {"kind": DEGRADED, "windows": windows, "coverage": coverage, "additions": additions, "closed_windows": closed,
            "reason": "暂无合规资深替补。优先保证高峰和可运营时长，三名兼职可到岗的时段提供简化服务。"}


def plan_options(db, target):
    candidates = evaluate(db, target)
    operations = active_operations(db, target.get("week_start"), target["store"], target["day"])
    staffed = available_assignments(db, target)
    windows = uncovered_windows(target, staffed, operations)
    closure = any(start < target["end"] and end > target["start"]
                  for operation in operations if operation["kind"] == CLOSED
                  for start, end in operation["windows"])
    local = any(not p["staffing_issues"] and not p["hour_issues"] and not p["cross_store"] for p in candidates)
    absences = db.execute("""SELECT COUNT(DISTINCT r.original_staff) FROM requests r
        JOIN shifts s ON s.id=r.shift_id WHERE s.week_start IS ? AND s.store=? AND s.day=?
        AND (s.archived=0 OR r.status IN ('已降级','已歇店','已接力'))
        AND r.status IN ('待确认','待人工处理','待店长审核','已调整','已降级','已歇店','已接力')""",
        (target.get("week_start"), target["store"], target["day"])).fetchone()[0]
    abnormal = absences >= 2 or (not local and (bool(windows) or target["role"] == SPECIAL_ROLE))
    analysis = {"classification": "异常请假" if abnormal else "正常请假",
                "reason": "同店同日有多名员工请假。" if absences >= 2 else
                    "同店没有能补齐班次且符合工时红线的人选。" if abnormal else "按常态人员配置和同店安排处理。"}
    plan = None
    for person in candidates:
        if abnormal:
            checks = person["staffing_issues"] + person["hour_issues"]
            person["eligible"] = not checks
            person["reasons"] = checks or ["覆盖缺岗且符合工时红线"]
        if person["eligible"] and closure:
            person["eligible"] = False
            person["reasons"] = ["班次与已批准的临时歇店时段重叠"]
            person["routing_blocked"] = True
        elif person["eligible"] and not abnormal and person["cross_store"]:
            person["eligible"] = False
            person["reasons"] = ["正常请假按同店安排"]
            person["routing_blocked"] = True
    if abnormal:
        candidates.sort(key=lambda p: (not p["eligible"], p["projected_minutes"] - p["weekly_limit_minutes"],
                                       -p["remaining_minutes"], p["id"]))
    if not any(p["eligible"] for p in candidates) and windows and (abnormal or closure):
        if target["role"] == SENIOR_BARISTA:
            plan = degraded_plan(db, target, windows, staffed)
        if plan is None:
            plan = {"kind": CLOSED, "windows": windows,
                    "reason": "暂无合规替补，受影响时段也无法组成满足要求的降级班组。"}
    if plan:
        analysis = {"classification": "极端情况", "reason": "可到岗的合规候补仍无法维持该班次，提交店长审核。"}
    return candidates, plan, analysis


def synchronize_review(db, request_id, plan, review):
    if plan is None:
        if review and review["status"] in (PENDING, APPROVED):
            db.execute("UPDATE emergency_reviews SET status='已失效',decided_at=CURRENT_TIMESTAMP WHERE request_id=?",
                       (request_id,))
        return None
    if review and review["status"] in (PENDING, APPROVED, REJECTED) and review["plan"] == plan:
        return review
    db.execute("""INSERT INTO emergency_reviews(request_id,status,plan) VALUES (?,?,?)
        ON CONFLICT(request_id) DO UPDATE SET status=excluded.status,plan=excluded.plan,note='',decided_at=NULL""",
        (request_id, PENDING, json.dumps(plan, ensure_ascii=False)))
    db.execute("INSERT INTO audit(request_id,detail) VALUES (?,?)", (request_id, f"提交店长审核《{plan['kind']}》"))
    return load_review(db, request_id)
