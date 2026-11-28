"""A shared leave workflow. Policies resolve shifts and review the committed intent."""
from .database import read_snapshot, rows, transaction


class Clarify(ValueError):
    def __init__(self, text, restart=False):
        super().__init__(text)
        self.restart = restart


def weekday_number(item):
    day = item.get("day")
    if type(day) is not int or not 0 <= day <= 6:
        raise Clarify("请补充有效的请假星期。")
    return day


def matching_shifts(db, name, day, start, end, condition="", args=()):
    return rows(db, """
        SELECT s.*, p.name FROM shifts s JOIN staff p ON p.id=s.staff_id
        WHERE s.archived=0 AND p.name=? AND s.day=? AND s.start<? AND s.end>?
        """ + condition + " ORDER BY s.start", (name, day, end, start, *args))


def receive(path, messages, parser, resolve, apply, *context):
    if isinstance(messages, str):
        messages = [messages]
    with read_snapshot(path) as db:
        names = [row[0] for row in db.execute("SELECT name FROM staff")]
    parsed, mode = parser(messages, names, *context)
    try:
        question = parsed.get("question")
        if isinstance(question, str) and question.strip():
            raise Clarify(question[:400], parsed.get("restart") is True)
        leaves = parsed.get("leaves")
        if not isinstance(leaves, list) or not 1 <= len(leaves) <= 2:
            raise Clarify("请每次提交一到两名员工的姓名、日期或星期及请假时段。")
        with transaction(path) as db:
            targets = {}
            for item in leaves:
                if not isinstance(item, dict) or item.get("name") not in names:
                    raise Clarify("请补充员工在班表上的完整姓名。")
                start, end = item.get("start"), item.get("end")
                if type(start) is not int or type(end) is not int or not 0 <= start < end <= 1440:
                    raise Clarify(f"请补充{item['name']}的有效请假时段。")
                shifts = resolve(db, item, start, end)
                if not shifts:
                    raise Clarify(f"{item['name']}在该时段没有排班。请核对姓名、日期和时间。", True)
                for shift in shifts:
                    _, earlier, later = targets.get(shift["id"], (shift, start, end))
                    targets[shift["id"]] = shift, min(start, earlier), max(end, later)
            return {"results": apply(db, targets, messages), "mode": mode}
    except Clarify as question:
        return {"question": str(question), "mode": mode, "restart": question.restart}

