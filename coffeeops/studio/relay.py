"""Build and settle a single negotiation inside the caller's SQLite transaction."""

import re

from .rules import HOURLY_YUAN, evaluate, reward_cents, uncovered
from ..database import rows, shift
from .catalog import SPECIAL_ROLE

CLOSED = ("已调整", "店长已接管", "已撤销")


def log_event(db, rid, detail):
    db.execute("INSERT INTO audit (request_id,detail) VALUES (?,?)", (rid, detail))


def clock_text(value):
    return f"{value//60:02}:{value%60:02}"


def time_reply(text, offer):
    """Accept a single unambiguous range or one explicit start/end boundary."""
    if not isinstance(text, str) or not 0 < len(text.strip()) <= 120:
        raise ValueError("请填写可接班时间，例如“我只能上到20:00”。")
    normal = text.strip().replace("：", ":")
    token = r"(?<!\d)([01]?\d|2[0-3])(?::([0-5]\d)|点(半|[0-5]?\d分?)?)"
    times = list(re.finditer(token, normal))
    values = []
    for m in times:
        minute = 30 if m[3] == "半" else int(m[2] or (m[3] or "0").rstrip("分"))
        values.append(int(m[1]) * 60 + minute)
    if (
        len(values) == 2
        and re.search(r"到不了|来不了|不能到", normal[times[0].end() : times[1].start()])
        and re.fullmatch(
            r"\s*(以后|之后|后|起)(可以|能来|能上班|可到店)?[。！!\s]*", normal[times[1].end() :]
        )
    ):
        return [values[1], offer[1]]
    if re.search(r"不|没法|有事|除外|除了|不能|不行", normal):
        raise ValueError("请只填写可以接班的时段，例如“19:00 到 21:00”。")
    if len(values) == 2 and re.fullmatch(
        r"\s*(?:到|至|[-~—–～])\s*", normal[times[0].end() : times[1].start()]
    ):
        return values
    if len(values) == 1:
        before, after = normal[: times[0].start()], normal[times[0].end() :]
        if re.search(r"(上到|做到|最晚到|只能到|截止到?)\s*$", before) or re.match(
            r"\s*(之前|以前|前结束)", after
        ):
            return [offer[0], values[0]]
        if re.search(r"(只能从|可以从|能从|从)\s*$", before) or re.match(
            r"\s*(之后|以后|后|开始|起)", after
        ):
            return [values[0], offer[1]]
    raise ValueError("请明确起止时间，如“18:00 到 20:00”“只能上到20:00”或“19:00以后可以”。")


def legal(person, start, end):
    return (
        person is not None
        and person["eligible"]
        and start < end
        and end - start <= person["capacity"]
        and not any(lo < start < hi or lo < end < hi for lo, hi in person["protected"])
        and any(a <= start and end <= b for a, b in person["windows"])
    )


def segments(db, rid):
    return rows(
        db,
        """SELECT h.*,p.name FROM relay h JOIN staff p ON p.id=h.staff_id
        WHERE h.request_id=? ORDER BY h.start""",
        (rid,),
    )


def negotiation(db, rid):
    row = db.execute(
        """SELECT r.*,p.name AS original_name,q.name AS replacement_name FROM requests r
        LEFT JOIN staff p ON p.id=r.original_staff LEFT JOIN staff q ON q.id=r.replacement WHERE r.id=?""",
        (rid,),
    ).fetchone()
    if not row:
        raise ValueError("调度单不存在。")
    request = dict(row)
    target = dict(shift(db, request["shift_id"]))
    target["name"] = request["original_name"]
    target["start"] = request["window_start"] if request["window_start"] is not None else target["start"]
    target["end"] = request["window_end"] if request["window_end"] is not None else target["end"]
    if target["archived"]:
        raise ValueError("该单属于历史班表。")
    declines = rows(
        db,
        """SELECT d.staff_id,p.name,d.reason FROM declines d JOIN staff p ON p.id=d.staff_id
        WHERE d.request_id=? ORDER BY d.rowid""",
        (rid,),
    )
    parts = segments(db, rid)
    pending = request["status"] not in CLOSED
    if pending:
        if target["version"] != request["version"] or target["staff_id"] != request["original_staff"]:
            raise ValueError("班表已变化，请重新分析。")
        for part in parts[:]:
            a, b = part["start"], part["end"]
            people = evaluate(db, dict(target, start=a, end=b), rid)
            person = next((p for p in people if p["id"] == part["staff_id"]), None)
            if not legal(person, a, b):
                db.execute(
                    "DELETE FROM relay WHERE request_id=? AND staff_id=? AND booked=0",
                    (rid, part["staff_id"]),
                )
                parts.remove(part)
                log_event(db, rid, f'{part["name"]}的暂定时段已失效，重新寻找接力。')
    gaps = uncovered(target["start"], target["end"], [(p["start"], p["end"]) for p in parts])
    candidates = []
    offer = None
    if pending and gaps:
        a, b = gaps[0]
        candidates = evaluate(db, dict(target, start=a, end=b), rid)
        skip = {d["staff_id"] for d in declines} | {p["staff_id"] for p in parts}
        available = [p for p in candidates if p["eligible"] and p["id"] not in skip]
        minute = db.execute("SELECT minute FROM studio_clock WHERE id=1").fetchone()[0]
        quiet = minute < 480 or minute >= 1320
        contactable = [
            p
            for p in available
            if not quiet
            or p["night_ok"]
            or (
                p["id"] == request["invited_staff"]
                and p["offer"] == [request["offer_start"], request["offer_end"]]
            )
        ]
        current = next((p for p in contactable if p["id"] == request["invited_staff"]), None)
        if current is None and contactable:
            current = contactable[0]
        status = "待确认" if current else ("待白天联系" if available else "待店长审核")
        invited = current["id"] if current else None
        offer = current["offer"] if current else None
        left, right = offer or (None, None)
        if (status, invited, left, right) != (
            request["status"],
            request["invited_staff"],
            request["offer_start"],
            request["offer_end"],
        ):
            db.execute(
                "UPDATE requests SET status=?,invited_staff=?,offer_start=?,offer_end=? WHERE id=?",
                (status, invited, left, right, rid),
            )
            request.update(status=status, invited_staff=invited, offer_start=left, offer_end=right)
            if current:
                db.execute("INSERT INTO studio_contacts(staff_id,request_id) VALUES(?,?)", (invited, rid))
                detail = f'邀请{current["name"]}接 {clock_text(left)}–{clock_text(right)}，每小时 {HOURLY_YUAN} 元。'
            else:
                detail = "夜间静默，待白天联系。" if available else "剩余时段无合规候补，转店长审核。"
            log_event(db, rid, detail)
    return {
        "request": request,
        "shift": target,
        "segments": parts,
        "gaps": gaps,
        "offer": offer,
        "candidates": candidates,
        "declines": declines,
        "hourly_yuan": HOURLY_YUAN,
        "offer_yuan": reward_cents(*offer) / 100 if offer else 0,
        "protected_cups": (
            db.execute(
                """SELECT COUNT(*) FROM studio_bookings WHERE store=? AND day=?
            AND start<? AND end>? AND status IN ('待核单','已核单','制作中')""",
                (target["store"], target["day"], target["end"], target["start"]),
            ).fetchone()[0]
            if target["role"] == SPECIAL_ROLE
            else 0
        ),
    }


def settle(db, case):
    """The caller has revalidated all holds under BEGIN IMMEDIATE; post only complete coverage."""
    target, rid = case["shift"], case["request"]["id"]
    parts = segments(db, rid)
    if uncovered(target["start"], target["end"], [(p["start"], p["end"]) for p in parts]):
        return False
    total = 0
    details = []
    for index, part in enumerate(parts):
        start, end, pid = part["start"], part["end"], part["staff_id"]
        if index == 0:
            db.execute(
                "UPDATE shifts SET start=?,end=?,staff_id=?,version=version+1 WHERE id=?",
                (start, end, pid, target["id"]),
            )
        else:
            db.execute(
                "INSERT INTO shifts(store,day,role,start,end,staff_id,version) VALUES(?,?,?,?,?,?,1)",
                (target["store"], target["day"], target["role"], start, end, pid),
            )
        cents = reward_cents(start, end)
        db.execute("UPDATE relay SET booked=1,cents=? WHERE request_id=? AND staff_id=?", (cents, rid, pid))
        total += cents
        details.append(f'{part["name"]} {clock_text(start)}–{clock_text(end)} ¥{cents/100:.2f}')
    db.execute(
        """UPDATE requests SET status='已调整',invited_staff=NULL,offer_start=NULL,offer_end=NULL,
        replacement=?,reward_yuan=?,window_start=?,window_end=? WHERE id=?""",
        (
            parts[0]["staff_id"] if len(parts) == 1 else None,
            total / 100,
            target["start"],
            target["end"],
            rid,
        ),
    )
    log_event(db, rid, "班表已写入，登记现金奖励：" + "；".join(details))
    return True
