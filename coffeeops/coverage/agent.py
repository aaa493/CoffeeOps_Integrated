from ..intake import receive, matching_shifts, weekday_number
from ..leaves import register_leave
import json

from .intake import parse
from .roster import STORES
from .planning import EXTREME, OPEN, assess, clock, money
from .rules import service_timeline, summarize_peaks, weekly_minutes
from ..database import rows, shift, transaction


def analyze(path, messages):
    return receive(path, messages, parse, resolve, apply_leaves)


def resolve(db, item, start, end):
    return matching_shifts(db, item["name"], weekday_number(item), start, end,
                           " AND s.excused=0 AND (s.break_start IS NULL OR ? < s.break_start OR ? > s.break_end)",
                           (start, end))


def apply_leaves(db, targets, messages):
    for target, start, end in targets.values():
        register_leave(db, target, start, end, messages)


    reviewed = review_pending(db, {target["day"] for target, _, _ in targets.values()})
    results = [case for case in reviewed if case["shift"]["id"] in targets]
    return results


def review_pending(db, days):
    """Recheck open requests when one absence or replacement changes a day's coverage."""
    results = []
    state = read_state(db)
    for day in sorted(days):
        pending = rows(db, """SELECT r.* FROM requests r JOIN shifts s ON s.id=r.shift_id
            WHERE s.archived=0 AND s.day=? AND r.version=s.version AND r.status IN ('待确认','待人工处理')
            ORDER BY r.id""", (day,))
        for request in pending:
            target = dict(shift(db, request["shift_id"]))
            target["name"] = db.execute("SELECT name FROM staff WHERE id=?", (target["staff_id"],)).fetchone()["name"]
            analysis = assess(db, request, target, state)
            tier = analysis["tier"]
            status = "待人工处理" if tier == EXTREME else "待确认"
            evidence = json.dumps({k: analysis[k] for k in ("tier", "steps", "exclusions")}, ensure_ascii=False)
            if request["evidence"] != evidence:
                db.execute("UPDATE requests SET evidence=? WHERE id=?", (evidence, request["id"]))
            first_review = not db.execute("SELECT 1 FROM audit WHERE request_id=?", (request["id"],)).fetchone()
            if first_review or status != request["status"] or tier != request["tier"]:
                db.execute("UPDATE requests SET status=?,tier=? WHERE id=?", (status, tier, request["id"]))
                detail = f'{tier} · {status}。' + analysis["steps"][-1]["detail"]
                db.execute("INSERT INTO audit (request_id,detail) VALUES (?,?)", (request["id"], detail))
            request.update(status=status, tier=tier)
            results.append({"request": request, "shift": target, **analysis})
    return results


def confirm(path, request_id, replacement, quote=None):
    with transaction(path) as db:
        request = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
        if request is None:
            raise ValueError("请假单不存在。")
        if request["status"] == "已调整":
            if request["replacement"] == replacement:
                return {"message": "该方案已写入班表。", "updates": review_pending(db, range(7))}
            raise ValueError("此请假单已有已确认的替班人。")
        target = shift(db, request["shift_id"])
        if target["archived"]:
            raise ValueError("该请假单属于历史班表，请查看当前周排班。")
        if target["version"] != request["version"] or target["staff_id"] != request["original_staff"]:
            raise ValueError("班表已变化，请重新分析。")
        if request["status"] not in OPEN or target["excused"]:
            raise ValueError("该请假单已有处理结果。")
        analysis = current_analysis(db, request, target)
        choice = next((p for p in analysis["candidates"] if p["id"] == replacement and p["eligible"]), None)
        if choice is None:
            raise ValueError("此人当前不满足替班条件，请重新分析。")
        current_quote = {k: choice[k] for k in ("week_after", "cost_before", "cost_after")}
        current_quote["tier"] = analysis["tier"]
        if quote is not None and quote != current_quote:
            raise ValueError("方案分级、工时或成本已变化，请重新分析后确认。")
        db.execute("UPDATE shifts SET staff_id=?, version=version+1 WHERE id=?", (replacement, target["id"]))
        db.execute("UPDATE requests SET status='已调整', tier=?, replacement=? WHERE id=?", (analysis["tier"], replacement, request_id))
        detail = (f'{analysis["tier"]} · {target["store"]}{target["role"]}由{choice["name"]}替班。'
                  f'本周原员工 {choice["original_before"]/60:g} → {choice["original_after"]/60:g} 小时，'
                  f'替班人 {choice["week_before"]/60:g} → {choice["week_after"]/60:g} 小时。'
                  f'班次参考成本 ¥{choice["cost_before"]/100:.2f} → ¥{choice["cost_after"]/100:.2f}。')
        db.execute("INSERT INTO audit (request_id,detail) VALUES (?,?)", (request_id, detail))
        return {"message": f'{choice["name"]}已写入班表。', "updates": review_pending(db, range(7))}

def dashboard(path):
    with transaction(path) as db:
        return read_state(db)


def read_state(db):
    staff = rows(db, "SELECT * FROM staff ORDER BY store, id")
    shifts = rows(db, """SELECT s.*, p.name FROM shifts s JOIN staff p ON p.id=s.staff_id
                      WHERE s.archived=0 AND s.excused=0 ORDER BY day, start, store, s.id""")
    requests = rows(db, """SELECT r.*, p.name, s.archived, s.day, s.store, s.role, s.start, s.end,
                        substitute.name AS replacement_name, m.action AS manager_action, m.note AS manager_note FROM requests r
                        JOIN staff p ON p.id=r.original_staff JOIN shifts s ON s.id=r.shift_id
                        LEFT JOIN staff substitute ON substitute.id=r.replacement LEFT JOIN manager_reviews m ON m.request_id=r.id ORDER BY r.id DESC""")
    for request in requests:
        request["decision"] = json.loads(request.pop("evidence") or "null")
    for person in staff:
        person["weekly_minutes"] = weekly_minutes(s for s in shifts if s["staff_id"] == person["id"])
    timeline = service_timeline(shifts, staff, requests)
    return {"triage": True, "stores": [branch[0] for branch in STORES],
            "staff": staff, "shifts": shifts, "requests": requests, "timeline": timeline,
            "peaks": summarize_peaks(timeline), "audit": rows(db, "SELECT * FROM audit ORDER BY id DESC")}

def current_analysis(db, request, target):
    named = dict(target)
    named["name"] = db.execute("SELECT name FROM staff WHERE id=?", (target["staff_id"],)).fetchone()["name"]
    return assess(db, request, named, read_state(db))


def confirm_team(path, request_id, token):
    with transaction(path) as db:
        request = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
        if request and request["status"] == "已启用三资深":
            if token != request["team_token"]:
                raise ValueError("该请假单已按其他方案处理，请刷新班表。")
            resolved = [row["id"] for row in db.execute("SELECT id FROM requests WHERE team_token=? ORDER BY id", (token,))]
            return {"message": "该高峰已采用三资深方案。", "resolved": resolved, "updates": review_pending(db, range(7))}
        if not request or request["status"] not in OPEN:
            raise ValueError("请假单不存在或已处理。")
        target = shift(db, request["shift_id"])
        if target["archived"] or target["excused"] or request["version"] != target["version"]:
            raise ValueError("班表已变化，请重新分析。")
        plan = current_analysis(db, request, target)["team"]
        if not plan or plan["token"] != token:
            raise ValueError("人员、优先级或成本已变化，请重新分析三资深方案。")
        for person in plan["additions"]:
            db.execute("""INSERT INTO shifts (store,day,start,end,role,staff_id) VALUES (?,?,?,?,?,?)""",
                       (target["store"], target["day"], target["start"], target["end"], "资深咖啡师", person["id"]))
        detail = ("异常情况 · 确认三资深高峰方案。" +
                  "；".join(f'{clock(row["start"])}–{clock(row["end"])} {"、".join(row["names"])}' for row in plan["coverage"]) +
                  f'。本组参考成本 {money(plan["cost_before"])} → {money(plan["cost_after"])}。')
        for rid in plan["request_ids"]:
            db.execute("UPDATE shifts SET excused=1,version=version+1 WHERE id=(SELECT shift_id FROM requests WHERE id=?)", (rid,))
            db.execute("UPDATE requests SET status='已启用三资深',tier='异常情况',team_token=? WHERE id=?", (token, rid))
            db.execute("INSERT INTO audit(request_id,detail) VALUES (?,?)", (rid, detail))
        return {"message": "三资深方案已写入班表。", "resolved": plan["request_ids"], "updates": review_pending(db, range(7))}


MANAGER_ACTIONS = ("批准限制接单", "批准调整营业或巡店安排", "退回继续协调")


def manager_decision(path, request_id, action, note):
    if action not in MANAGER_ACTIONS or not isinstance(note, str) or not 1 <= len(note.strip()) <= 300:
        raise ValueError("请选择审批决定，并填写 1 至 300 字的处理说明。")
    note = note.strip()
    with transaction(path) as db:
        request = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
        if not request or request["status"] not in OPEN:
            raise ValueError("该请假单当前不需要审批。")
        target = shift(db, request["shift_id"])
        if target["archived"] or target["version"] != request["version"] or current_analysis(db, request, target)["tier"] != EXTREME:
            raise ValueError("已出现可行方案或班表已变更，请重新分析。")
        previous = db.execute("SELECT action,note FROM manager_reviews WHERE request_id=?", (request_id,)).fetchone()
        if previous:
            if (previous["action"], previous["note"]) == (action, note):
                return {"message": "该审批决定已记录。"}
            raise ValueError("此单已有店长决定，请刷新处理记录。")
        db.execute("UPDATE requests SET tier='极端情况',status='待人工处理' WHERE id=?", (request_id,))
        db.execute("INSERT INTO manager_reviews (request_id,action,note) VALUES (?,?,?)", (request_id, action, note))
        db.execute("INSERT INTO audit(request_id,detail) VALUES (?,?)",
                   (request_id, f"模拟店长审批 · {action}。{note}。缺岗继续跟踪。"))
        return {"message": "店长决定已记录，缺岗继续跟踪。"}

def pending_case(path, request_id):
    with transaction(path) as db:
        row = db.execute("""SELECT s.day FROM requests r JOIN shifts s ON s.id=r.shift_id
                            WHERE r.id=?""", (request_id,)).fetchone()
        if row:
            for case in review_pending(db, {row["day"]}):
                if case["request"]["id"] == request_id:
                    return case
        raise ValueError("该请假申请已处理，请查看处理记录。")
