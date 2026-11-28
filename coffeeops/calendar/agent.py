from ..intake import receive, matching_shifts, Clarify
from ..leaves import register_leave
import json
from collections import defaultdict

from ..studio.catalog import BY_CODE, REMOTE_ROLE
from .dates import calendar_date, monday, shanghai_today, shift_date
from .emergency import (
    APPROVED, CROSS_RECORDED, CROSS_STORE, DEGRADED, PENDING, REJECTED,
    active_operations, load_review, plan_options, synchronize_review,
)
from .intake import parse
from . import relay
from .roster import EMPLOYEE_CATEGORIES, OPEN_HOURS, PART_TIME, STAFF_HOURS, add_shift, populate_week
from .rules import evaluate, overtime_rate, public_rules, slot_cost
from .store import ensure_week
from ..database import rows, shift, transaction

OPEN_STATUSES = ("待确认", "待人工处理", PENDING)
APPLIED_STATUSES = ("已接力", "已调整", "已降级", "已歇店")
CANCELLED = "已取消"
RESET = "已恢复初始"


def analyze(path, messages, selected_week=None, today=None):
    today = today or shanghai_today()
    week = monday(calendar_date(selected_week) if selected_week else today)
    return receive(path, messages, parse, resolve, apply_leaves, week, today)


def resolve(db, item, start, end):
    try:
        day = calendar_date(item.get("date"))
    except ValueError as error:
        raise Clarify("请补充有效的日历日期。") from error
    week = monday(day).isoformat()
    ensure_week(db, week)
    shifts = matching_shifts(db, item["name"], day.weekday(), start, end,
                             " AND s.week_start=? AND s.role<>?", (week, REMOTE_ROLE))
    for target in shifts:
        protect_maker(db, target)
    return shifts


def protect_maker(db, shift):
    day = calendar_date(shift["week_start"]).toordinal() + shift["day"]
    if db.execute("""SELECT 1 FROM studio_bookings WHERE day=? AND maker=? AND status='制作中'
                     AND start<? AND end>?""", (day, shift["staff_id"], shift["end"], shift["start"])).fetchone():
        raise ValueError("该员工有正在制作的预约，请先完成出品。")


def apply_leaves(db, targets, messages):
    for target, start, end in targets.values():
        register_leave(db, target, start, end, messages)


    weeks = {target["week_start"] for target, _, _ in targets.values()}
    reviewed = [case for week_start in sorted(weeks) for case in review_pending(db, week_start)]
    results = [case for case in reviewed if case["shift"]["id"] in targets]
    return results


def review_pending(db, week_start):
    """Recheck the week because a change can affect staffing and hours on other days."""
    results = []
    pending = rows(db, """SELECT r.* FROM requests r JOIN shifts s ON s.id=r.shift_id
        WHERE s.archived=0 AND s.week_start=? AND r.version=s.version AND r.status IN ('待确认','待人工处理','待店长审核')
        ORDER BY s.day,r.id""", (week_start,))
    for request in pending:
        target = dict(shift(db, request["shift_id"]))
        target["date"] = shift_date(week_start, target["day"])
        target["name"] = db.execute("SELECT name FROM staff WHERE id=?", (target["staff_id"],)).fetchone()["name"]
        first_review = not db.execute("SELECT 1 FROM audit WHERE request_id=?", (request["id"],)).fetchone()
        existing_review = load_review(db, request["id"])
        candidates, plan, analysis = plan_options(db, target)
        negotiation = relay.state(db, request["id"], target)
        if negotiation["parts"]:
            plan = None
        review = synchronize_review(db, request["id"], plan, existing_review)
        if negotiation["parts"] or any(person["eligible"] for person in candidates):
            status = "待确认"
        elif review and review["status"] == PENDING:
            status = PENDING
        else:
            status = "待人工处理"
        encoded = json.dumps(analysis, ensure_ascii=False)
        if first_review or status != request["status"] or encoded != request["analysis_details"]:
            db.execute("UPDATE requests SET status=?,analysis_details=? WHERE id=?", (status, encoded, request["id"]))
            detail = ("收到请假，" if first_review else "重新核对替班人，") + analysis["classification"] + " · " + status
            db.execute("INSERT INTO audit (request_id,detail) VALUES (?,?)", (request["id"], detail))
        request["status"] = status
        last_contact = db.execute("SELECT staff_id FROM studio_contacts WHERE request_id=? ORDER BY rowid DESC LIMIT 1",
                                  (request["id"],)).fetchone()
        request["invited_staff"] = last_contact[0] if last_contact else None
        results.append({"request": request, "shift": target, "candidates": candidates, "review": review, "analysis": analysis, "relay": negotiation})
    return results


def pending_case(path, request_id):
    with transaction(path) as db:
        row = db.execute("""SELECT s.week_start FROM requests r JOIN shifts s ON s.id=r.shift_id WHERE r.id=?""",
                         (request_id,)).fetchone()
        if row and row["week_start"]:
            for case in review_pending(db, row["week_start"]):
                if case["request"]["id"] == request_id:
                    return case
        raise ValueError("该请假申请已处理，请刷新班表或到处理记录查看。")


def invite(path, rid, pid):
    with transaction(path) as db:
        request = db.execute("SELECT * FROM requests WHERE id=?", (rid,)).fetchone()
        if not request or request["status"] not in OPEN_STATUSES:
            raise ValueError("此请假单已处理。")
        target = dict(shift(db, request["shift_id"]))
        if target["archived"] or target["version"] != request["version"] or relay.parts(db, rid):
            raise ValueError("班次或接力方案已变更，请刷新后查看。")
        candidates, _, _ = plan_options(db, target)
        if not any(p["id"] == pid and p["eligible"] for p in candidates):
            raise ValueError("此员工当前无法接下整班。")
        prior = db.execute("SELECT staff_id FROM studio_contacts WHERE request_id=? ORDER BY rowid DESC LIMIT 1",
                           (rid,)).fetchone()
        if not prior or prior[0] != pid:
            minute = db.execute("SELECT minute FROM studio_clock WHERE id=1").fetchone()[0]
            pref = db.execute("SELECT night_ok FROM studio_preferences WHERE staff_id=?", (pid,)).fetchone()
            if not 480 <= minute < 1320 and not (pref and pref[0]):
                raise ValueError("当前为夜间静默时段，该员工尚未同意夜间联络。")
            db.execute("INSERT INTO studio_contacts(staff_id,request_id) VALUES(?,?)", (pid,rid))
        return {"message": "已模拟邀请，等待员工回复。", "updates": review_pending(db, target["week_start"])}


def reply(path, rid, action, pid, text):
    with transaction(path) as db:
        message, week = relay.apply_reply(db, rid, action, pid, text, OPEN_STATUSES, protect_maker)
        return {"message": message, "updates": review_pending(db, week)}


def confirm(path, request_id, replacement):
    with transaction(path) as db:
        request = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
        if request is None:
            raise ValueError("请假单不存在。")
        target = shift(db, request["shift_id"])
        week_start = target["week_start"]
        if not week_start:
            raise ValueError("该请假单属于历史班表，请查看当前周排班。")
        if request["status"] == "已调整":
            if request["replacement"] == replacement:
                return {
                    "message": "该方案已写入班表。",
                    "change": json.loads(request["change_details"] or "null"),
                    "updates": review_pending(db, week_start),
                }
            raise ValueError("此请假单已有已确认的替班人。")
        if request["status"] != "待确认" or target["archived"]:
            raise ValueError("该请假单当前不能确认替班，请刷新班表。")
        if target["version"] != request["version"] or target["staff_id"] != request["original_staff"]:
            raise ValueError("班表已变化，请重新分析。")
        if relay.parts(db, request_id):
            raise ValueError("本单已有分段承诺，请完成接力或先释放暂定时段。")
        candidates, _, analysis = plan_options(db, dict(target))
        eligible = [person for person in candidates if person["eligible"]]
        rank = next((index for index, person in enumerate(eligible) if person["id"] == replacement), None)
        if rank is None:
            raise ValueError("此人当前不满足替班条件，请重新分析。")
        choice = eligible[rank]
        original = db.execute("SELECT name,position,hourly_cents FROM staff WHERE id=?", (target["staff_id"],)).fetchone()
        initial_minutes = db.execute(
            "SELECT SUM(end-start) FROM shifts WHERE archived=0 AND week_start=? AND staff_id=?",
            (week_start, target["staff_id"]),
        ).fetchone()[0]
        duration = target["end"] - target["start"]
        previous_pay = slot_cost(
            original["hourly_cents"], initial_minutes - duration, duration, original["position"],
        ) if original["hourly_cents"] is not None else None
        pay = choice["pay"]
        change = {
            "original_name": original["name"], "replacement_name": choice["name"],
            "original_before_minutes": initial_minutes, "original_after_minutes": initial_minutes - duration,
            "replacement_before_minutes": choice["weekly_minutes"], "replacement_after_minutes": choice["projected_minutes"],
            "before_cost_cents": previous_pay["cost_cents"] if previous_pay else None,
            "after_cost_cents": pay["cost_cents"] if pay else None,
            "before_overtime_minutes": previous_pay["overtime_minutes"] if previous_pay else None,
            "after_overtime_minutes": pay["overtime_minutes"] if pay else None,
            "cost_delta_cents": pay["cost_cents"] - previous_pay["cost_cents"] if previous_pay and pay else None,
            "before_pay": previous_pay, "after_pay": pay,
            "rank": rank + 1, "reasons": choice["reasons"], "classification": analysis["classification"],
        }
        if choice["cross_store"]:
            plan = {"kind": CROSS_STORE, "windows": [[target["start"], target["end"]]], "staff_id": choice["id"],
                    "name": choice["name"], "from_store": choice["store"],
                    "reason": "异常请假按工时余量调配，员工确认后自动备案。"}
            db.execute("""INSERT INTO emergency_reviews(request_id,status,plan,decided_at)
                VALUES (?,?,?,CURRENT_TIMESTAMP)
                ON CONFLICT(request_id) DO UPDATE SET status=excluded.status,plan=excluded.plan,
                note='',decided_at=CURRENT_TIMESTAMP""",
                (request_id, CROSS_RECORDED, json.dumps(plan, ensure_ascii=False)))
            change["reasons"] = [*choice["reasons"], f"异常跨店已备案，调出门店为{choice['store']}"]
        db.execute("UPDATE shifts SET staff_id=?, version=version+1 WHERE id=?", (replacement, target["id"]))
        db.execute("UPDATE requests SET status='已调整',replacement=?,change_details=?,analysis_details=? WHERE id=?",
                   (replacement, json.dumps(change, ensure_ascii=False), json.dumps(analysis, ensure_ascii=False), request_id))
        db.execute("INSERT INTO audit (request_id,detail) VALUES (?,?)", (request_id, f'{target["store"]}{target["role"]}由{choice["name"]}替班'))
        return {"message": f'{choice["name"]}已写入班表。', "change": change, "updates": review_pending(db, week_start)}


def review_emergency(path, request_id, decision, expected_plan, note):
    with transaction(path) as db:
        review = load_review(db, request_id)
        if review is None:
            raise ValueError("找不到需要审核的应急申请。")
        request = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
        target = dict(shift(db, request["shift_id"]))
        week_start = target["week_start"]
        if not week_start or request["status"] in (CANCELLED, RESET):
            raise ValueError("该申请已失效。")
        if review["status"] in (APPROVED, REJECTED) and review["plan"] == expected_plan:
            if (review["status"] == APPROVED) == decision:
                return {"message": "该应急申请已完成审核。", "updates": review_pending(db, week_start)}
            raise ValueError("该应急申请已有审核结果。")
        if review["status"] != PENDING or review["plan"] != expected_plan:
            return {"message": "应急方案已变化，请核对最新审核记录。", "updates": review_pending(db, week_start)}
        if target["archived"] or target["version"] != request["version"] or target["staff_id"] != request["original_staff"]:
            raise ValueError("班表已变化，当前应急方案已失效。")
        _, plan, analysis = plan_options(db, target)
        if plan != expected_plan:
            return {"message": "人员或班表已变化，已重新计算方案。", "updates": review_pending(db, week_start)}

        outcome = APPROVED if decision else REJECTED
        db.execute("""UPDATE emergency_reviews SET status=?,note=?,decided_at=CURRENT_TIMESTAMP WHERE request_id=?""",
                   (outcome, note, request_id))
        db.execute("INSERT INTO audit(request_id,detail) VALUES (?,?)",
                   (request_id, f"模拟{outcome}《{plan['kind']}》" + (f"（{note}）" if note else "")))

        if decision and analysis["classification"] == "极端情况":
            for assignment in plan.get("additions", []):
                add_shift(db, target["store"], target["day"], (assignment["start"], assignment["end"]),
                          PART_TIME, assignment["id"], week_start=week_start, created_by_request=request_id)
            status = "已降级" if plan["kind"] == DEGRADED else "已歇店"
            db.execute("UPDATE shifts SET archived=1 WHERE id=?", (target["id"],))
            db.execute("UPDATE requests SET status=? WHERE id=?", (status, request_id))
        return {"message": f"《{plan['kind']}》{outcome}。", "updates": review_pending(db, week_start)}


def cancel_request(path, request_id):
    with transaction(path) as db:
        request = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
        if request is None:
            raise ValueError("请假单不存在。")
        target = dict(shift(db, request["shift_id"]))
        week_start = target["week_start"]
        status = request["status"]
        if status == CANCELLED:
            return {"message": "该请假申请已取消。", "updates": review_pending(db, week_start)}
        if not week_start or status not in OPEN_STATUSES + APPLIED_STATUSES:
            raise ValueError("该请假单当前不能取消。")

        applied = status in APPLIED_STATUSES
        swapped = status == "已调整"
        expected_staff = request["replacement"] if swapped else request["original_staff"]
        if (target["staff_id"] != expected_staff or target["archived"] != int(applied and not swapped)
            or (not applied and target["version"] != request["version"])):
            raise ValueError("该班次已有后续调整。请先处理后续申请，或恢复此周初始班表。")
        if swapped and db.execute("""SELECT 1 FROM requests WHERE shift_id=? AND id>?
            AND status NOT IN ('已取消','已恢复初始')""", (target["id"], request_id)).fetchone():
            raise ValueError("该班次有后续请假或调班。请先取消后续申请。")

        db.execute("UPDATE requests SET status=? WHERE id=?", (CANCELLED, request_id))
        if applied:
            protect_maker(db, target)
            if any(start < target["end"] and end > target["start"]
                   for operation in active_operations(db, week_start, target["store"], target["day"])
                   for start, end in operation["windows"]):
                raise ValueError("该时段已有其他生效的应急方案。请先处理相关方案，或恢复此周初始班表。")
            if not swapped:
                review = load_review(db, request_id)
                additions = rows(db, "SELECT * FROM shifts WHERE created_by_request=?", (request_id,))
                if status == "已接力":
                    expected = [(p["staff_id"], p["start"], p["end"]) for p in relay.parts(db, request_id)]
                    for part in additions:
                        protect_maker(db, part)
                else:
                    expected = [(part["id"], part["start"], part["end"]) for part in review["plan"].get("additions", [])]
                actual = [(part["staff_id"], part["start"], part["end"]) for part in additions if not part["archived"]]
                if sorted(actual) != sorted(expected) or db.execute("""SELECT 1 FROM requests r JOIN shifts s ON s.id=r.shift_id
                    WHERE s.created_by_request=? AND r.status NOT IN ('已取消','已恢复初始')""", (request_id,)).fetchone():
                    raise ValueError("该应急方案的补班已有后续变更。请先处理相关申请，或恢复此周初始班表。")
                db.execute("UPDATE shifts SET archived=1 WHERE created_by_request=?", (request_id,))
            db.execute("UPDATE shifts SET archived=1 WHERE id=?", (target["id"],))
            original = next(person for person in evaluate(db, {**target, "staff_id": -1})
                            if person["id"] == request["original_staff"])
            if not original["eligible"]:
                raise ValueError("原员工当前无法合规复班。请先处理冲突的班次，或恢复此周初始班表。")

        db.execute("UPDATE shifts SET staff_id=?,archived=0,version=version+1 WHERE id=?",
                   (request["original_staff"], target["id"]))
        db.execute("UPDATE emergency_reviews SET status='已撤销' WHERE request_id=?", (request_id,))
        db.execute("UPDATE relay_parts SET reward_cents=0 WHERE request_id=?", (request_id,))
        detail = "已取消请假并恢复原班" if applied else "已取消请假并解除缺岗"
        db.execute("INSERT INTO audit(request_id,detail) VALUES (?,?)", (request_id, detail))
        return {"message": detail + "。", "updates": review_pending(db, week_start)}


def reset_week(path, selected_week):
    week_start = monday(calendar_date(selected_week)).isoformat()
    with transaction(path) as db:
        first = calendar_date(week_start).toordinal()
        if db.execute("SELECT 1 FROM studio_bookings WHERE status='制作中' AND day BETWEEN ? AND ?",
                      (first, first + 6)).fetchone():
            raise ValueError("本周有进行中的制作，请出品后再恢复班表。")
        db.execute("""INSERT INTO audit (request_id,detail) SELECT r.id,'恢复该周初始班表'
            FROM requests r JOIN shifts s ON s.id=r.shift_id WHERE s.week_start=?
            AND r.status IN ('待确认','待人工处理','待店长审核','已调整','已降级','已歇店','已接力')""", (week_start,))
        db.execute("""UPDATE requests SET status=? WHERE shift_id IN (SELECT id FROM shifts WHERE week_start=?)
            AND status IN ('待确认','待人工处理','待店长审核','已调整','已降级','已歇店','已接力')""", (RESET, week_start))
        db.execute("""UPDATE emergency_reviews SET status='已撤销' WHERE request_id IN
            (SELECT r.id FROM requests r JOIN shifts s ON s.id=r.shift_id WHERE s.week_start=? AND r.status=?)""",
            (week_start, RESET))
        db.execute("UPDATE shifts SET archived=1 WHERE week_start=? AND archived=0 AND role<>?", (week_start, REMOTE_ROLE))
        db.execute("""UPDATE relay_parts SET reward_cents=0 WHERE request_id IN
                      (SELECT r.id FROM requests r JOIN shifts s ON r.shift_id=s.id
                       WHERE s.week_start=? AND r.status=?)""", (week_start, RESET))
        populate_week(db, week_start)
        for remote in rows(db, "SELECT * FROM shifts WHERE archived=0 AND week_start=? AND role=?",
                           (week_start, REMOTE_ROLE)):
            slot = {**remote, "role": PART_TIME, "staff_id": -1, "exclude_shift": remote["id"]}
            owner = next(p for p in evaluate(db, slot) if p["id"] == remote["staff_id"])
            if not owner["eligible"]:
                raise ValueError("初始班表与已登记的远程核单工时冲突，无法恢复此周。")
        return {"message": f"{week_start} 起的一周已恢复初始班表，处理记录已保留。", "updates": []}


def open_intervals(windows, blocked):
    joined = []
    for start, end in sorted(windows):
        if joined and start <= joined[-1][1]:
            joined[-1][1] = max(end, joined[-1][1])
        else:
            joined.append([start, end])
    for start, end in joined:
        for busy_start, busy_end in sorted(blocked):
            if busy_end <= start:
                continue
            if busy_start >= end:
                break
            if busy_start > start:
                yield start, busy_start
            start = max(start, busy_end)
        if start < end:
            yield start, end

def dashboard(path, selected_week=None, *, history=False, today=None):
    today = today or shanghai_today()
    week_start = monday(calendar_date(selected_week) if selected_week else today).isoformat()
    with transaction(path) as db:
        ensure_week(db, week_start)
        staff = rows(db, "SELECT * FROM staff ORDER BY store, id")
        shifts = rows(db, """SELECT s.*, p.name FROM shifts s JOIN staff p ON p.id=s.staff_id
            WHERE s.archived=0 AND s.week_start=? ORDER BY day,start,store,s.id""", (week_start,))
        requests = rows(db, """SELECT r.*, p.name, s.archived, s.week_start, s.day, s.store, s.role, s.start, s.end,
            s.version AS shift_version,
            substitute.name AS replacement_name FROM requests r JOIN staff p ON p.id=r.original_staff
            JOIN shifts s ON s.id=r.shift_id LEFT JOIN staff substitute ON substitute.id=r.replacement
            WHERE (? OR s.week_start=?) ORDER BY r.id DESC""", (history, week_start))
        for request in requests:
            request["relay_parts"] = relay.parts(db, request["id"])
        audit = rows(db, "SELECT * FROM audit ORDER BY id DESC") if history else []
        reviews = {entry["request_id"]: entry for entry in rows(db, """SELECT e.* FROM emergency_reviews e
            JOIN requests r ON r.id=e.request_id JOIN shifts s ON s.id=r.shift_id WHERE (? OR s.week_start=?)""",
            (history, week_start))}
        first = calendar_date(week_start).toordinal()
        bookings = rows(db, """SELECT day-? AS day,store,coffee,start,end,status FROM studio_bookings
                             WHERE day BETWEEN ? AND ? ORDER BY day,start,id""", (first, first, first + 6))
        for booking in bookings:
            booking["name"] = BY_CODE[booking["coffee"]].name
        operations = active_operations(db, week_start)
        holds = rows(db, """SELECT h.staff_id,s.day,h.start,h.end FROM relay_parts h
                         JOIN requests r ON r.id=h.request_id JOIN shifts s ON s.id=r.shift_id
                         WHERE s.week_start=? AND s.archived=0 AND s.version=r.version
                         AND r.status IN ('待确认','待人工处理','待店长审核')""", (week_start,))
        declared = defaultdict(list)
        for window in rows(db, "SELECT * FROM roster_availability"):
            declared[window["staff_id"], window["day"]].append((window["start"], window["end"]))

    totals = defaultdict(int)
    blocked = defaultdict(list)
    for part in holds:
        blocked[part["staff_id"], part["day"]].append((part["start"], part["end"]))
    for assignment in shifts:
        assignment["date"] = shift_date(week_start, assignment["day"])
        staff_id, day, start, end = (assignment[key] for key in ("staff_id", "day", "start", "end"))
        totals[staff_id] += end - start
        blocked[staff_id, day].append((start, end))
    for request in requests:
        request["date"] = shift_date(request["week_start"], request["day"])
        request["pending"] = (not request["archived"] and request["status"] in OPEN_STATUSES
                              and request["version"] == request["shift_version"])
        request["can_cancel"] = bool(request["week_start"]) and (request["pending"] or request["status"] in APPLIED_STATUSES)
        request["change_details"] = json.loads(request["change_details"] or "null")
        request["analysis_details"] = json.loads(request["analysis_details"] or "null")
        request["review"] = reviews.get(request["id"])
        if request["review"]:
            request["review"]["plan"] = json.loads(request["review"]["plan"])
        if request["week_start"] == week_start and (request["pending"] or request["status"] in APPLIED_STATUSES):
            start = request["leave_start"] if request["leave_start"] is not None else request["start"]
            end = request["leave_end"] if request["leave_end"] is not None else request["end"]
            blocked[request["original_staff"], request["day"]].append((start, end))
    for person in staff:
        position = person["position"]
        person["employee_category"] = position if position in EMPLOYEE_CATEGORIES else None
        person["weekly_minutes"] = totals[person["id"]]
        hourly_cents = person["hourly_cents"]
        person["overtime_hourly_cents"] = overtime_rate(hourly_cents, position) if hourly_cents is not None else None
        earliest, latest = OPEN_HOURS if person["employee_category"] == PART_TIME else STAFF_HOURS
        person["free_windows"] = [
            {"day": day, "start": max(start, earliest), "end": min(end, latest)}
            for day in range(7)
            for start, end in open_intervals(declared[person["id"], day], blocked[person["id"], day])
            if max(start, earliest) < min(end, latest)
        ]
    return {"staff": staff, "shifts": shifts, "requests": requests, "audit": audit,
            "bookings": bookings, "operations": operations, "rules": public_rules(), "today": today.isoformat(), "week_start": week_start,
            "dates": [shift_date(week_start, day) for day in range(7)]}
