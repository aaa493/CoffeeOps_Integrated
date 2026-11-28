"""Consent and full-window settlement for dated shifts, under calendar staffing rules."""
import json

from ..database import rows, shift
from ..studio.catalog import SPECIAL_ROLE
from ..studio.relay import clock_text, time_reply
from ..studio.rules import reward_cents, uncovered
from .dates import calendar_date
from .emergency import CROSS_RECORDED, CROSS_STORE, plan_options
from .roster import add_shift


def parts(db, rid):
    return rows(db, """SELECT h.*,p.name FROM relay_parts h JOIN staff p ON h.staff_id=p.id
                       WHERE h.request_id=? ORDER BY h.start""", (rid,))


def state(db, rid, target):
    held = parts(db, rid)
    return dict(parts=held, gaps=uncovered(target["start"], target["end"],
                                          [(p["start"], p["end"]) for p in held]),
                declines=rows(db, """SELECT p.name,d.reason FROM relay_declines d JOIN staff p
                                     ON p.id=d.staff_id WHERE request_id=? ORDER BY d.rowid""", (rid,)))


def validate_part(db, rid, target, pid, start, end):
    if target["role"] == SPECIAL_ROLE:
        day = calendar_date(target["week_start"]).toordinal() + target["day"]
        if db.execute("""SELECT 1 FROM studio_bookings WHERE store=? AND day=?
                         AND status IN ('待核单','已核单','制作中')
                         AND ((start<? AND ?<end) OR (start<? AND ?<end))""",
                      (target["store"], day, start, start, end, end)).fetchone():
            raise ValueError("接力交接不能切断一杯已预约的限定饮品。")
    slot = {**target, "start": start, "end": end, "ignore_hold": rid,
            "other_relay_staff": {p["staff_id"] for p in parts(db, rid) if p["staff_id"] != pid}}
    candidates, _, _ = plan_options(db, slot)
    choice = next((p for p in candidates if p["id"] == pid and p["eligible"]), None)
    if choice is None:
        raise ValueError("此员工无法按当前班表和运营规则接下该时段，请重新选择。")
    return choice


def apply_reply(db, rid, action, pid, text, open_statuses, protect_maker):
    request = db.execute("SELECT * FROM requests WHERE id=?", (rid,)).fetchone()
    if not request:
        raise ValueError("请假单不存在。")
    target = dict(shift(db, request["shift_id"]))
    week = target["week_start"]
    old = parts(db, rid)
    previous = next((p for p in old if p["staff_id"] == pid), None)
    if request["status"] == "已接力" and previous and action == "counter":
        window = time_reply(text, (target["start"], target["end"]))
        if window == [previous["start"], previous["end"]]:
            return "该接力已落班。", week
    if (request["status"] not in open_statuses or target["archived"] or not week
            or target["version"] != request["version"] or target["staff_id"] != request["original_staff"]):
        raise ValueError("请假单已处理或班表已更新。")
    if action == "release":
        db.execute("DELETE FROM relay_parts WHERE request_id=?", (rid,))
        detail = "已释放本单的暂定接力时段。"
    elif action == "decline":
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 200:
            raise ValueError("请填写 1 至 200 字的拒绝原因。")
        employee = db.execute("SELECT name FROM staff WHERE id=?", (pid,)).fetchone()
        if not employee or pid == target["staff_id"]:
            raise ValueError("替班员工无效。")
        db.execute("DELETE FROM relay_parts WHERE request_id=? AND staff_id=?", (rid, pid))
        saved = db.execute("INSERT OR IGNORE INTO relay_declines VALUES(?,?,?)", (rid, pid, text.strip()))
        detail = f"{employee['name']}拒绝替班：{text.strip()}"
        if not saved.rowcount:
            return "拒绝回复已记录。", week
    else:
        start, end = time_reply(text, (target["start"], target["end"]))
        if previous and [previous["start"], previous["end"]] == [start, end]:
            return "此时段已登记。", week
        gaps = uncovered(target["start"], target["end"], [(p["start"], p["end"]) for p in old])
        if previous or not any(a <= start < end <= b for a,b in gaps):
            raise ValueError("请选择未被承诺的时段，每名员工每单只能接一段。")
        choice = validate_part(db, rid, target, pid, start, end)
        db.execute("INSERT INTO relay_parts(request_id,staff_id,start,end) VALUES(?,?,?,?)",
                   (rid, pid, start, end))
        detail = f"{choice['name']}愿接 {clock_text(start)}–{clock_text(end)}。"
        proposal = state(db, rid, target)
        if not proposal["gaps"]:
            protect_maker(db, target)
            cross = []
            for part in proposal["parts"]:
                choice = validate_part(db, rid, target, part["staff_id"], part["start"], part["end"])
                if choice["cross_store"]:
                    cross.append((part, choice["store"]))
            db.execute("UPDATE shifts SET archived=1 WHERE id=?", (target["id"],))
            db.execute("UPDATE requests SET status='已接力' WHERE id=?", (rid,))
            db.execute("UPDATE emergency_reviews SET status='已失效' WHERE request_id=?", (rid,))
            for part in proposal["parts"]:
                a, b = part["start"], part["end"]
                add_shift(db, target["store"], target["day"], (a,b), target["role"], part["staff_id"],
                          week_start=week, created_by_request=rid)
                db.execute("UPDATE relay_parts SET reward_cents=? WHERE request_id=? AND staff_id=?",
                           (reward_cents(a,b), rid, part["staff_id"]))
            if cross:
                plan = dict(kind=CROSS_STORE, windows=[[p["start"], p["end"]] for p, _ in cross],
                            reason="分段跨店支援已确认：" + "、".join(store+" "+p["name"] for p,store in cross))
                db.execute("""INSERT INTO emergency_reviews(request_id,status,plan,decided_at)
                           VALUES(?,?,?,CURRENT_TIMESTAMP) ON CONFLICT(request_id) DO UPDATE SET
                           status=excluded.status,plan=excluded.plan,note='',decided_at=CURRENT_TIMESTAMP""",
                           (rid, CROSS_RECORDED, json.dumps(plan, ensure_ascii=False)))
            detail += "整班已覆盖，班次与分段奖励已一并登记。"
    db.execute("INSERT INTO audit(request_id,detail) VALUES(?,?)", (rid, detail))
    return detail, week

