"""Explainable leave triage over the same staffing and hours used at confirmation."""
import hashlib
import json
from collections import Counter

from .roster import PART_TIME, PEAKS, SENIOR
from .rules import evaluate, service_timeline, summarize_peaks

NORMAL, EXCEPTION, EXTREME = "正常情况", "异常情况", "极端情况"
OPEN = ("待确认", "待人工处理")


def clock(minutes):
    return f"{minutes // 60:02}:{minutes % 60:02}"


def money(cents):
    return f"¥{cents / 100:.2f}"


def rank(candidate):
    if candidate["cross_store"]:
        return 2
    return int(candidate["cost_after"] > candidate["cost_before"])


def coverage_after(target, replacement, state):
    """Check the proposed same-role swap against other outstanding absences at this store."""
    local = [s for s in state["shifts"] if s["store"] == target["store"] and s["day"] == target["day"]]
    projected = [{**s, "staff_id": replacement, "version": s["version"] + 1}
                 if s["id"] == target["id"] else s for s in local]
    # Include the home-store roster as well as any visiting workers.
    ids = {s["staff_id"] for s in projected}
    people = [p for p in state["staff"] if p["store"] == target["store"] or p["id"] in ids]
    rows = service_timeline(projected, people, state["requests"])
    affected = [r for r in rows if r["store"] == target["store"] and r["day"] == target["day"]
                and r["peak"] and r["start"] < target["end"] and target["start"] < r["end"]]
    shortages = [(max(a, target["start"]), min(b, target["end"]))
                 for peak in summarize_peaks(affected) for a, b in peak["shortages"]]
    if shortages:
        return "确认本单后仍有其他缺口：" + "、".join(f"{clock(a)}–{clock(b)}" for a,b in shortages) + "，须继续协调。"
    return "按首选方案试算，所涉高峰各段均满足配置。"


def senior_plan(db, target, group, periods, state):
    """Reuse staff already present. Only book additional full-peak shifts for the shortfall."""
    eligible = [p for p in evaluate(db, {**target, "role": SENIOR}) if p["eligible"]]
    needed = 3 - min(3, min(len(r["seniors"]) for r in periods))
    if len(eligible) < needed:
        return None, f"每段至少需 3 名不同的持证资深，已有最少 {3-needed} 名，还需 {needed} 名，全程可增援 {len(eligible)} 名。"
    additions = eligible[:needed]
    shifts = {s["id"]: s for s in state["shifts"]}
    coverage = []
    for row in periods:
        present = [shifts[i]["name"] for i in row["seniors"]]
        coverage.append(dict(start=row["start"], end=row["end"], names=present + [p["name"] for p in additions]))
    # Each released short shift belongs to a different employee at this store and time.
    old_cost = sum(options[0]["cost_before"] for _, options in group)
    plan = dict(request_ids=sorted(r["id"] for r, _ in group),
                additions=[{k: p[k] for k in ("id", "name", "store", "week_before", "week_after", "cost_after")}
                           for p in additions],
                coverage=coverage, cost_before=old_cost, cost_after=sum(p["cost_after"] for p in additions))
    encoded = json.dumps(plan, ensure_ascii=False, sort_keys=True).encode()
    plan["token"] = hashlib.sha256(encoded).hexdigest()
    return plan, f"逐段核对 {len(coverage)} 段覆盖，新增 {needed} 名全程支援，原已在岗人员不重复计时。"


def assess(db, request, target, state):
    candidates = evaluate(db, target)
    qualified = [p for p in candidates if p["eligible"]]
    same = sum(not p["cross_store"] for p in qualified)
    reasons = Counter(reason for p in candidates if not p["eligible"] for reason in p["reasons"])
    day, store = target["day"], target["store"]
    start, end = target["start"], target["end"]
    periods = [r for r in state["timeline"] if r["day"] == day and r["store"] == store
               and r["peak"] and r["start"] < end and start < r["end"]]
    gap = f'{target["name"]} · {store} · 周{"一二三四五六日"[day]}，请假 {clock(request["leave_start"] if request["leave_start"] is not None else start)}–{clock(request["leave_end"] if request["leave_end"] is not None else end)}。'
    if periods:
        gap += (f' 涉及高峰，当前各段最低在岗为持证资深 {min(len(r["seniors"]) for r in periods)} 名、'
                f'兼职 {min(len(r["partners"]) for r in periods)} 名。')
    steps = [("定位请假班次", gap),
             ("核对硬性条件", f"按岗位、持证、可用时段、重叠、转场、日周工时和休息日筛选。"
               f"同岗位合格人选：本店 {same} 人，跨店 {len(qualified)-same} 人。")]
    peak_slot = target["role"] == PART_TIME and any((start, end) == (a, b) for _, a, b in PEAKS)
    group = [(request, candidates)]
    if peak_slot:
        # A two-seat peak may have two simultaneous absences. Reserve distinct people.
        shifts = {s["id"]: s for s in state["shifts"]}
        for other in state["requests"]:
            if (other["id"] != request["id"] and other["status"] in OPEN and not other["archived"]
                    and (other["store"], other["day"], other["start"], other["end"], other["role"])
                    == (store, day, start, end, PART_TIME)):
                other_shift = shifts.get(other["shift_id"])
                if other_shift and other_shift["version"] == other["version"]:
                    group.append((other, evaluate(db, other_shift)))
    if len(group) == 2:
        others = {p["id"] for p in group[1][1] if p["eligible"]}
        for p in qualified:
            if not (others - {p["id"]}):
                p.update(eligible=False, reasons=["该人选无法同时为另一缺口留下不同的合格兼职"])
        steps.append(("同时请假", "本高峰有两名兼职请假，每个缺口须分配不同人员。"))
    available = [p for p in candidates if p["eligible"]]
    team = None
    if available:
        priority = min(rank(p) for p in available)
        for p in available:
            if rank(p) != priority:
                p.update(eligible=False, reasons=["已有更高优先级的可行方案，本轮暂缓"])
        best = next(p for p in available if p["eligible"])
        active_exception = any(r["senior_team"] and len(r["partners"]) < 2 for r in periods)
        tier = NORMAL if priority == 0 and not active_exception else EXCEPTION
        why = ("同店同岗，参考成本持平或下降", "同店同岗，允许提高参考成本", "本店无可行人选，协调跨店同岗支援")[priority]
        delta = best["cost_after"] - best["cost_before"]
        steps.extend([("确定协调顺序", why + "。同一优先级按新增参考成本排序。"),
                      ("推荐与成本", f'首选{best["name"]}（{best["store"]}），班次参考成本 '
                       f'{money(best["cost_before"])} → {money(best["cost_after"])}，差额 {delta/100:+.2f} 元。')])
        if active_exception:
            steps.append(("既有例外", "此班涉及已确认的三资深高峰，继续执行异常覆盖核验。"))
        if periods and target["role"] in (SENIOR, PART_TIME):
            steps.append(("确认前试算", coverage_after(target, best["id"], state)))
    else:
        if peak_slot and periods:
            team, detail = senior_plan(db, target, group, periods, state)
            steps.append(("核验三资深方案", detail))
        if team:
            tier = EXCEPTION
            steps.append(("组合成本", f'被替代短班 {money(team["cost_before"])}，新增支援 {money(team["cost_after"])}，'
                          f'差额 {(team["cost_after"]-team["cost_before"])/100:+.2f} 元。等待确认。'))
        else:
            tier = EXTREME
            steps.append(("转店长审批", "无可执行的合规替班方案。保留缺岗，请店长审批运营预案。"))
    return dict(tier=tier, steps=[dict(title=t, detail=d) for t, d in steps],
                exclusions=reasons.most_common(), team=team,
                candidates=sorted(candidates, key=lambda p: (not p["eligible"], rank(p), p["cost_after"], p["id"])))
