"""HTTP command adapters. Domain functions own policy validation and transactions."""
from .calendar import agent as calendar
from .calendar.counter import counter as calendar_counter
from .coverage import agent as coverage
from .studio import agent as studio
from .studio.bar import counter as bar_action
from .workspaces import WORKSPACES


def identifier(data, field):
    value = data.get(field)
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        value = int(value)
    if type(value) is not int or not 0 < value <= 2**63 - 1:
        raise ValueError(f"{field} 需要有效的正整数。")
    return value


def messages(data):
    values = data.get("messages", [data.get("message")])
    if not isinstance(values, list) or not 1 <= len(values) <= 8 or any(
        not isinstance(v, str) or not v.strip() or len(v) > 600 for v in values
    ):
        raise ValueError("请每次提交 1 至 8 条消息，每条最多 600 字。")
    return [v.strip() for v in values]


def schedule_command(key, path, action, data):
    if action == "analyze":
        args = (data.get("date"),) if key == "calendar" else ()
        return WORKSPACES[key].analyze(path, messages(data), *args)
    if key in ("studio", "calendar") and action in ("menu", "bar"):
        allowed = (("menu", "book", "lookup", "cancel", "move") if action == "menu" else
                   ("desk", "check", "remote", "start", "finish", "clock", "preferences", "fault", "restore", "quick", "full"))
        if data.get("action") not in allowed:
            raise ValueError("此入口不支持该操作。")
        counter = calendar_counter if key == "calendar" else bar_action
        return counter(path, data)
    if key == "calendar" and action == "reset-week":
        return calendar.reset_week(path, data.get("date"))
    rid = identifier(data, "request_id")
    if key == "calendar" and action == "invite":
        return calendar.invite(path, rid, identifier(data, "replacement"))
    if key == "calendar" and action in ("counter", "decline", "release"):
        pid = None if action == "release" else identifier(data, "replacement")
        return calendar.reply(path, rid, action, pid, data.get("reason" if action == "decline" else "time_reply"))
    if action == "confirm":
        pid = identifier(data, "replacement")
        if key == "calendar":
            return calendar.confirm(path, rid, pid)
        if key == "coverage":
            return coverage.confirm(path, rid, pid, data.get("quote"))
        return studio.confirm(path, rid, pid, data.get("expected"))
    if key == "calendar":
        if action == "cancel":
            return calendar.cancel_request(path, rid)
        decision, plan, note = data.get("approve"), data.get("plan"), data.get("note", "")
        if type(decision) is not bool or not isinstance(plan, dict) or not isinstance(note, str) or len(note) > 300:
            raise ValueError("请核对审核结果、方案和备注。")
        return calendar.review_emergency(path, rid, decision, plan, note.strip())
    if key == "coverage":
        if action == "confirm-team":
            return coverage.confirm_team(path, rid, data.get("token"))
        return coverage.manager_decision(path, rid, data.get("action"), data.get("note"))
    if action == "resume":
        return studio.resume(path, rid)
    if action == "review":
        return studio.manager_review(path, rid, data.get("note"))
    pid = identifier(data, "replacement")
    if action == "decline":
        return studio.decline(path, rid, pid, data.get("reason"), data.get("expected"))
    if not data.get("time_reply"):
        raise ValueError("请说明能接班的时间。")
    return studio.respond(path, rid, pid, counter=data["time_reply"], expected=data.get("expected"))


POST_ACTIONS = {
    "calendar": {"analyze", "confirm", "reset-week", "review", "cancel", "menu", "bar", "invite", "decline", "counter", "release"},
    "studio": {"analyze", "confirm", "decline", "counter", "review", "resume", "menu", "bar"},
    "coverage": {"analyze", "confirm", "confirm-team", "manager-review"},
}

