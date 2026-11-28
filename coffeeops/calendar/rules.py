from decimal import Decimal, ROUND_HALF_UP

from .roster import (
    CORE_BLOCKS, EMPLOYEE_CATEGORIES, MAX_WEEKLY_MINUTES, OPEN_HOURS,
    OVERTIME_MULTIPLIER, OVERTIME_WEEKLY_MINUTES, PART_TIME, PART_TIME_DAILY_AVERAGE_MINUTES,
    PART_TIME_WEEKLY_MINUTES, PEAK_BLOCKS, PEAK_DAYS, SENIOR_BARISTA, STAFF_HOURS,
)
from ..database import rows

MAX_DAILY_MINUTES = 480
TRAVEL_MINUTES = 30
DEGRADED_PART_TIME_MINIMUM = 3
PART_TIME_BUDGET_MINUTES = 20 * 60
PART_TIME_BUDGET_MULTIPLIER = 1.25
PRIORITY = ("人员配置", "工时合规", "成本")


def pay_policy(category):
    if category == PART_TIME:
        return PART_TIME_BUDGET_MINUTES, PART_TIME_BUDGET_MULTIPLIER
    return OVERTIME_WEEKLY_MINUTES, OVERTIME_MULTIPLIER


def public_rules():
    return {
        "open_hours": OPEN_HOURS,
        "staff_hours": STAFF_HOURS,
        "core_blocks": CORE_BLOCKS,
        "peak_blocks": PEAK_BLOCKS,
        "peak_days": PEAK_DAYS,
        "senior_minimum": 1,
        "part_time_minimum": 2,
        "degraded_part_time_minimum": DEGRADED_PART_TIME_MINIMUM,
        "max_weekly_minutes": MAX_WEEKLY_MINUTES,
        "max_daily_minutes": MAX_DAILY_MINUTES,
        "part_time_weekly_minutes": PART_TIME_WEEKLY_MINUTES,
        "part_time_daily_average_minutes": PART_TIME_DAILY_AVERAGE_MINUTES,
        "priority": PRIORITY,
        "pay_policies": {
            category: {"threshold_minutes": threshold, "multiplier": multiplier}
            for category in (SENIOR_BARISTA, PART_TIME)
            for threshold, multiplier in (pay_policy(category),)
        },
        "travel_minutes": TRAVEL_MINUTES,
    }


def rounded_cents(amount):
    return int(amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def overtime_rate(hourly_cents, category):
    _, multiplier = pay_policy(category)
    return rounded_cents(Decimal(hourly_cents) * Decimal(str(multiplier)))


def slot_cost(hourly_cents, previous_minutes, minutes, category):
    threshold, _ = pay_policy(category)
    overtime = min(minutes, max(0, previous_minutes + minutes - threshold))
    normal = minutes - overtime
    overtime_cents = overtime_rate(hourly_cents, category)
    normal_cost = rounded_cents(Decimal(hourly_cents * normal) / 60)
    overtime_cost = rounded_cents(Decimal(overtime_cents * overtime) / 60)
    overtime_base = rounded_cents(Decimal(hourly_cents * overtime) / 60)
    return {
        "hourly_cents": hourly_cents, "overtime_hourly_cents": overtime_cents,
        "normal_minutes": normal, "overtime_minutes": overtime,
        "normal_cost_cents": normal_cost, "overtime_cost_cents": overtime_cost,
        "overtime_premium_cents": overtime_cost - overtime_base, "cost_cents": normal_cost + overtime_cost,
    }


def evaluate(db, target):
    start, end = target["start"], target["end"]
    minutes = end - start
    role = target["role"]
    candidates = []
    holds = rows(db, """SELECT s.id,h.staff_id, h.start, h.end, s.store, s.role, s.day FROM relay_parts h
        JOIN requests r ON r.id=h.request_id JOIN shifts s ON s.id=r.shift_id
        WHERE s.week_start IS ? AND s.archived=0 AND r.version=s.version
          AND r.status IN ('待确认','待人工处理','待店长审核') AND r.id IS NOT ?""",
        (target.get("week_start"), target.get("ignore_hold")))
    declined = {r[0] for r in db.execute("""SELECT d.staff_id FROM relay_declines d JOIN requests r
        ON r.id=d.request_id WHERE r.shift_id=? AND r.version=? AND r.original_staff=?""",
        (target.get("id"), target.get("version"), target["staff_id"]))}
    for person in rows(db, """SELECT s.*, f.rest, f.cross_ok FROM staff s
                       LEFT JOIN studio_preferences f ON f.staff_id=s.id WHERE s.id<>?""", (target["staff_id"],)):
        staffing_issues, hour_issues = [], []
        if person["id"] in target.get("other_relay_staff", ()):
            staffing_issues.append("已承诺本单另一时段")
        if person["id"] in declined:
            staffing_issues.append("已拒绝本次替班")
        cross_store = person["store"] != target["store"]
        if cross_store and person["cross_ok"] == 0:
            staffing_issues.append("员工未选择跨店支援")
        if person["rest"] == target["day"]:
            staffing_issues.append("员工保护休息日")
        category = person["position"]
        if role in EMPLOYEE_CATEGORIES and category != role:
            staffing_issues.append(f"该班次须由{role}顶替")
        if role not in EMPLOYEE_CATEGORIES and role not in person["skills"].split(","):
            staffing_issues.append("岗位技能不匹配")
        if not db.execute(
            "SELECT 1 FROM roster_availability WHERE staff_id=? AND day=? AND start<=? AND end>=?",
            (person["id"], target["day"], start, end),
        ).fetchone():
            staffing_issues.append("可用时段未覆盖该班次")
        if db.execute("""SELECT 1 FROM requests r JOIN shifts s ON s.id=r.shift_id
            WHERE (s.archived=0 OR r.status IN ('已降级','已歇店','已接力'))
              AND r.original_staff=? AND s.week_start IS ? AND s.day=?
              AND COALESCE(r.leave_start,s.start)<? AND COALESCE(r.leave_end,s.end)>?
              AND r.status IN ('待确认','待人工处理','待店长审核','已调整','已降级','已歇店','已接力')""",
            (person["id"], target.get("week_start"), target["day"], end, start),
        ).fetchone():
            staffing_issues.append("员工在该时段也已请假")
        week = rows(db, "SELECT * FROM shifts WHERE archived=0 AND week_start IS ? AND staff_id=? AND id IS NOT ?",
                    (target.get("week_start"), person["id"], target.get("exclude_shift")))
        week.extend(part for part in holds if part["staff_id"] == person["id"])
        assigned = [item for item in week if item["day"] == target["day"]]
        for existing in assigned:
            if existing["start"] < end and existing["end"] > start:
                staffing_issues.append("与已有班次重叠")
                if cross_store and existing["store"] == person["store"] and not db.execute(
                    """SELECT 1 FROM shifts WHERE archived=0 AND week_start IS ?
                    AND id<>? AND day=? AND store=? AND role=? AND start<=? AND end>=?""",
                    (target.get("week_start"), existing["id"], target["day"], existing["store"],
                     existing["role"], existing["start"], existing["end"]),
                ).fetchone():
                    staffing_issues.append("调出后原店岗位缺岗")
            elif existing["store"] != target["store"]:
                gap = max(start - existing["end"], existing["start"] - end)
                if gap < TRAVEL_MINUTES:
                    staffing_issues.append("跨店间隔不足 30 分钟")
        daily_minutes = sum(item["end"] - item["start"] for item in assigned)
        if daily_minutes + minutes > MAX_DAILY_MINUTES:
            hour_issues.append("当日工时超过 8 小时")
        weekly_minutes = sum(item["end"] - item["start"] for item in week)
        weekly_limit = PART_TIME_WEEKLY_MINUTES if category == PART_TIME else MAX_WEEKLY_MINUTES
        projected_minutes = weekly_minutes + minutes
        if projected_minutes > weekly_limit:
            hour_issues.append(f"替班后周工时超过 {weekly_limit // 60} 小时")
        workdays = {item["day"] for item in week} | {target["day"]}
        remaining = min(MAX_DAILY_MINUTES - daily_minutes, weekly_limit - weekly_minutes)
        if category == PART_TIME and projected_minutes > len(workdays) * PART_TIME_DAILY_AVERAGE_MINUTES:
            hour_issues.append(f"替班后兼职工作日平均超过 {PART_TIME_DAILY_AVERAGE_MINUTES // 60} 小时")
        if category == PART_TIME:
            remaining = min(remaining, len(workdays) * PART_TIME_DAILY_AVERAGE_MINUTES - weekly_minutes)
        hourly_cents = person["hourly_cents"]
        pay = slot_cost(hourly_cents, weekly_minutes, minutes, category) if hourly_cents is not None else None
        eligible = not (staffing_issues or hour_issues)
        reasons = staffing_issues + hour_issues
        if eligible:
            reasons = ["符合岗位、可用时段及工时规则"]
            if pay is None:
                reasons.append("员工档案缺少模拟时薪，成本待补充")
        candidates.append({
            "id": person["id"], "name": person["name"], "store": person["store"],
            "category": category,
            "cross_store": cross_store, "eligible": eligible,
            "weekly_minutes": weekly_minutes, "projected_minutes": projected_minutes, "weekly_limit_minutes": weekly_limit,
            "remaining_minutes": remaining,
            "staffing_issues": list(dict.fromkeys(staffing_issues)), "hour_issues": hour_issues,
            "pay": pay, "cost_cents": pay["cost_cents"] if pay else None,
            "reasons": list(dict.fromkeys(reasons)),
        })
    return sorted(candidates, key=lambda item: (
        not item["eligible"], item["cross_store"],
        item["cost_cents"] if item["pay"] else float("inf"),
        item["pay"]["overtime_premium_cents"] if item["pay"] else float("inf"), item["id"],
    ))
