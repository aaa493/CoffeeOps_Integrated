from ..intake import receive, matching_shifts, weekday_number
from ..leaves import register_leave
from .intake import parse
from .relay import clock_text, legal, log_event, negotiation, settle, time_reply
from .rules import reward_cents
from ..database import rows, transaction


def analyze(path, messages):
    return receive(path, messages, parse, resolve, apply_leaves)


def resolve(db, item, start, end):
    day = weekday_number(item)
    shifts = matching_shifts(db, item["name"], day, start, end)
    for target in shifts:
        making = db.execute("""SELECT 1 FROM studio_bookings WHERE maker=? AND day=? AND status='制作中'
                              AND start<? AND end>?""", (target["staff_id"], day, target["end"], target["start"]))
        if making.fetchone():
            raise ValueError("该班段有正在制作的预约，请先处理这杯咖啡再调整班表。")
    return shifts


def apply_leaves(db, targets, messages):
    request_ids = []
    for target, start, end in targets.values():
        register_leave(db, target, start, end, messages, negotiate=True)
        request_id = db.execute(
            "SELECT id FROM requests WHERE shift_id=? AND version=? AND original_staff=?",
            (target["id"], target["version"], target["staff_id"]),
        ).fetchone()["id"]
        request_ids.append(request_id)
        if not db.execute("SELECT 1 FROM audit WHERE request_id=?", (request_id,)).fetchone():
            log_event(db, request_id, "收到请假，开始核对替班人。")

    reviewed = review_pending(db, {target["day"] for target, _, _ in targets.values()})
    by_id = {case["request"]["id"]: case for case in reviewed}
    results = [by_id.get(rid) or negotiation(db, rid) for rid in request_ids]
    return results


def review_pending(db, days=range(7)):
    results = []
    for day in sorted(days):
        pending = rows(
            db,
            """SELECT r.id FROM requests r JOIN shifts s ON s.id=r.shift_id
            WHERE s.archived=0 AND s.day=? AND r.version=s.version
            AND r.status NOT IN ('已调整','店长已接管','已撤销') ORDER BY r.id""",
            (day,),
        )
        results.extend(negotiation(db, r["id"]) for r in pending)
    return results


def resume(path, request_id):
    with transaction(path) as db:
        return negotiation(db, request_id)


def explanation(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 200:
        raise ValueError("请填写 1 至 200 字的原因或处理意见。")
    return value.strip()


def respond(path, rid, pid, *, reason=None, counter=None, expected=None):
    with transaction(path) as db:
        case = negotiation(db, rid)
        req = case["request"]
        prior = next((p for p in case["segments"] if p["staff_id"] == pid), None)
        if reason is not None and any(
            d["staff_id"] == pid and d["reason"] == reason for d in case["declines"]
        ):
            message = "该拒绝回复已记录。"
        elif reason is None and (prior or (req["status"] == "已调整" and req["replacement"] == pid)):
            if prior and counter is not None:
                basis = expected or [case["shift"]["start"], case["shift"]["end"]]
                retry = time_reply(counter, basis) if isinstance(counter, str) else counter
                if list(retry) != [prior["start"], prior["end"]]:
                    raise ValueError("此员工已经确认了另一个时段，请刷新查看。")
            message = "已收到此员工的接班回复。"
        elif (
            req["status"] != "待确认"
            or req["invited_staff"] != pid
            or (expected is not None and expected != case["offer"])
        ):
            raise ValueError("邀请或时段已变更，请刷新后查看当前邀请。")
        else:
            person = next(p for p in case["candidates"] if p["id"] == pid)
            if reason is not None:
                db.execute(
                    "INSERT INTO declines(request_id,staff_id,reason) VALUES(?,?,?)", (rid, pid, reason)
                )
                message = f'{person["name"]}拒绝替班，原因：{reason}'
                log_event(db, rid, message)
            else:
                interval = time_reply(counter, case["offer"]) if isinstance(counter, str) else counter
                if interval is None:
                    interval = case["offer"]
                if (
                    not isinstance(interval, (list, tuple))
                    or len(interval) != 2
                    or any(type(t) != int for t in interval)
                ):
                    raise ValueError("接班时段格式无效。")
                a, b = interval
                if any(lo < a < hi or lo < b < hi for lo,hi in person["protected"]):
                    raise ValueError("接力交接不能落在一杯已预约咖啡的制作时段内，请调整交接时间。")
                if not legal(person, a, b) or not any(lo <= a < b <= hi for lo, hi in case["gaps"]):
                    raise ValueError("此时段超出当前缺口、员工可用范围或工时上限。")
                db.execute(
                    "INSERT INTO relay(request_id,staff_id,start,end) VALUES(?,?,?,?)", (rid, pid, a, b)
                )
                message = f'{person["name"]}愿接 {clock_text(a)}–{clock_text(b)}，预计奖励 {reward_cents(a,b)/100:.2f} 元。'
                if isinstance(counter, str):
                    message += " 员工回复：" + counter.strip()
                log_event(db, rid, message)
                if settle(db, case):
                    message = "所有时段已确认，班表与分人奖励已一起登记。"
                else:
                    message += " 已保留意向，继续协商剩余时段。"
        updates = review_pending(db)
        current = next((item for item in updates if item["request"]["id"] == rid), None)
        return {"message": message, "case": current or negotiation(db, rid), "updates": updates}


def confirm(path, request_id, replacement, expected=None):
    return respond(path, request_id, replacement, expected=expected)


def decline(path, request_id, replacement, reason, expected=None):
    return respond(path, request_id, replacement, reason=explanation(reason), expected=expected)


def manager_review(path, request_id, note):
    note = explanation(note)
    with transaction(path) as db:
        case = negotiation(db, request_id)
        req = case["request"]
        if req["status"] == "店长已接管" and req["manager_note"] == note:
            return {"message": "店长处理意见已登记。", "case": case}
        if req["status"] not in ("待店长审核","待白天联系"):
            raise ValueError("此单当前不需要店长接管。")
        db.execute("DELETE FROM relay WHERE request_id=? AND booked=0", (request_id,))
        db.execute("UPDATE requests SET status='店长已接管',manager_note=? WHERE id=?", (note, request_id))
        log_event(db, request_id, "店长接管缺岗，释放未落班意向。处理意见：" + note)
        return {
            "message": "处理意见已登记，缺岗由店长跟进。",
            "case": negotiation(db, request_id),
            "updates": review_pending(db),
        }


def dashboard(path):
    with transaction(path) as db:
        return {
            "staff": rows(db,"SELECT * FROM staff ORDER BY store,id"),
            "shifts": rows(
                db,
                """SELECT s.*,p.name FROM shifts s LEFT JOIN staff p ON p.id=s.staff_id
                WHERE s.archived=0 ORDER BY day,start,store,s.id""",
            ),
            "requests": rows(
                db,
                """SELECT r.*,COALESCE(p.name,s.role) AS name,s.archived,s.day,s.store,s.role,
                COALESCE(r.window_start,s.start) AS start,COALESCE(r.window_end,s.end) AS end,
                sub.name AS replacement_name FROM requests r JOIN shifts s ON s.id=r.shift_id
                LEFT JOIN staff p ON p.id=r.original_staff LEFT JOIN staff sub ON sub.id=r.replacement WHERE s.archived IN (0,1) ORDER BY r.id DESC""",
            ),
            "audit": rows(db, """SELECT a.* FROM audit a JOIN requests r ON r.id=a.request_id
                JOIN shifts s ON s.id=r.shift_id WHERE s.archived IN (0,1) ORDER BY a.id DESC"""),
            "segments": rows(
                db, """SELECT h.*,p.name FROM relay h JOIN staff p ON p.id=h.staff_id JOIN requests r ON r.id=h.request_id
                JOIN shifts s ON s.id=r.shift_id WHERE s.archived IN (0,1) ORDER BY h.start"""
            ),
        }
