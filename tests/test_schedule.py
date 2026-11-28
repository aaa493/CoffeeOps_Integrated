import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from coffeeops.coverage.agent import analyze, confirm, confirm_team, dashboard, manager_decision
from coffeeops.coverage.intake import local_parse
from coffeeops.coverage.roster import PART_TIME, SENIOR, SERVICE_BLOCKS
from coffeeops.coverage.rules import evaluate, hours_limit, weekly_minutes
from coffeeops.coverage.store import SCHEMA, initialize, transaction


class ScheduleTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "shifts.sqlite3"
        initialize(self.path)
        parser = patch("coffeeops.coverage.agent.parse", lambda messages, names: (local_parse(messages, names), "本地解析"))
        parser.start()
        self.addCleanup(parser.stop)

    def test_standard_week(self):
        data = dashboard(self.path)
        self.assertEqual(len(data["peaks"]), 210)
        self.assertTrue(all(not peak["shortages"] for peak in data["peaks"]))
        self.assertEqual(len(data["staff"]), 130)
        self.assertEqual(len(set(data["stores"])), 10)
        self.assertEqual(data["stores"][0], "南山店")
        self.assertEqual(set(data["stores"]), {s["store"] for s in data["shifts"]})
        self.assertEqual(len({p["name"] for p in data["staff"]}), 130)
        for store in data["stores"]:
            self.assertEqual(sum(p["store"] == store for p in data["staff"]), 13)
        for person in data["staff"]:
            shifts = [s for s in data["shifts"] if s["staff_id"] == person["id"]]
            days = {s["day"] for s in shifts}
            daily, weekly = hours_limit(person["position"])
            self.assertLessEqual(person["weekly_minutes"], weekly)
            self.assertLess(len(days), 7)
            for day in days:
                self.assertLessEqual(weekly_minutes(s for s in shifts if s["day"] == day), daily)
        for store in {p["store"] for p in data["staff"]}:
            for day in range(7):
                team = [s for s in data["shifts"] if s["store"] == store and s["day"] == day]
                seniors = [s for s in team if s["role"] == SENIOR]
                self.assertEqual([(s["start"], s["end"]) for s in seniors], list(SERVICE_BLOCKS))
                self.assertTrue(all(weekly_minutes([s]) == 480 for s in seniors))
                self.assertEqual(sum(s["role"] == PART_TIME for s in team), 6)
                self.assertEqual(sum(s["role"] == "店长" for s in team), 1)

    def test_timeline_covers_service_hours_and_handoffs(self):
        data = dashboard(self.path)
        names = {shift["id"]: shift["name"] for shift in data["shifts"]}
        for store in {p["store"] for p in data["staff"]}:
            for day in range(7):
                periods = [r for r in data["timeline"] if r["store"] == store and r["day"] == day]
                self.assertEqual((periods[0]["start"], periods[-1]["end"]), (390, 1350))
                self.assertTrue(all(a["end"] == b["start"] for a, b in zip(periods, periods[1:])))
                for row in periods:
                    self.assertIn(row["lead_senior"], row["seniors"])
                    self.assertEqual(len(row["partners"]), 2 if row["peak"] else 0)
        monday = {r["start"]: r for r in data["timeline"] if r["store"] == "南山店" and r["day"] == 0}
        self.assertEqual([names[i] for i in monday[600]["seniors"]], ["陈晓"])
        self.assertEqual({names[i] for i in monday[810]["seniors"]}, {"林可", "陈晓", "陆遥"})
        self.assertEqual([names[i] for i in monday[1110]["seniors"]], ["陆遥"])
        self.assertEqual(monday[1110]["peak"], "晚高峰")
        self.assertEqual(names[monday[810]["lead_senior"]], "陆遥")
        self.assertEqual(names[monday[960]["lead_senior"]], "陈晓")

    def test_lead_handover_during_partial_leave(self):
        analyze(self.path, "周一陈晓 11:40–12:00 临时请假。")
        data = dashboard(self.path)
        names = {shift["id"]: shift["name"] for shift in data["shifts"]}
        lunch = [(r["start"], names[r["lead_senior"]]) for r in data["timeline"]
                 if r["store"] == "南山店" and r["day"] == 0 and r["peak"] == "午高峰"]
        self.assertEqual(lunch, [(690, "陈晓"), (700, "林可"), (720, "陈晓")])


    def test_partial_leave_confirmation_and_idempotence(self):
        plan = analyze(self.path, "周一林可和许晴 08:00–09:00 临时请假。")
        self.assertEqual(len(plan["results"]), 2)
        def morning():
            return next(p for p in dashboard(self.path)["peaks"]
                        if p["store"] == "南山店" and p["day"] == 0 and p["start"] == 450)
        self.assertEqual(morning()["shortages"], [[480, 540]])
        self.assertIsNone(next(r["lead_senior"] for r in dashboard(self.path)["timeline"]
                               if r["store"] == "南山店" and r["day"] == 0 and r["start"] == 480))
        self.assertEqual((morning()["senior_min"], morning()["partner_min"]), (0, 1))
        periods = [r for r in dashboard(self.path)["timeline"]
                   if r["store"] == "南山店" and r["day"] == 0 and r["peak"] == "早高峰"]
        self.assertEqual([(r["start"], r["end"], len(r["seniors"]), len(r["partners"])) for r in periods],
                         [(450, 480, 1, 2), (480, 540, 0, 1), (540, 570, 1, 2)])
        for case in plan["results"]:
            candidate = next(c for c in case["candidates"] if c["eligible"])
            req = case["request"]["id"]
            confirm(self.path, req, candidate["id"])
            confirm(self.path, req, candidate["id"])
            people = {p["id"]: p for p in dashboard(self.path)["staff"]}
            self.assertEqual(people[candidate["id"]]["weekly_minutes"], candidate["week_after"])
            self.assertEqual(people[case["shift"]["staff_id"]]["weekly_minutes"], candidate["original_after"])
        self.assertFalse(morning()["shortages"])
        initialize(self.path)
        self.assertEqual(len(dashboard(self.path)["shifts"]), 700)
        self.assertEqual(len(dashboard(self.path)["requests"]), 2)

    def test_resume_rejects_invalid_certificate(self):
        case = analyze(self.path, "周一林可早班请假")["results"][0]
        candidate = next(c for c in case["candidates"] if c["eligible"])
        with transaction(self.path) as db:
            db.execute("UPDATE staff SET certified=0 WHERE id=?", (candidate["id"],))
            again = next(c for c in evaluate(db, case["shift"]) if c["id"] == candidate["id"])
            self.assertFalse(again["eligible"])
        with self.assertRaises(ValueError):
            confirm(self.path, case["request"]["id"], candidate["id"])

    def test_break_week_limit_and_transfer(self):
        self.assertIn("question", analyze(self.path, "周一林可 10:00–10:30 请假"))
        cross = analyze(self.path, "周一周宁早班请假")["results"][0]
        self.assertTrue(all(c["cross_store"] for c in cross["candidates"] if c["eligible"]))
        self.assertTrue(any(c["eligible"] for c in cross["candidates"]))
        self.assertTrue(any("本周计划工时超过 40 小时" in c["reasons"] for c in cross["candidates"]))
        manager = next(p for p in dashboard(self.path)["staff"] if p["name"] == "唐悦")
        self.assertEqual(manager["weekly_minutes"], 21 * 60 + 30)
        failed = analyze(self.path, "唐悦周一 09:00–12:00 请假")["results"][0]
        self.assertEqual(failed["request"]["status"], "待人工处理")

    def test_two_store_upgrade_keeps_confirmed_and_pending_requests(self):
        # Re-create the last release's two-branch roster in this temporary database.
        with transaction(self.path) as db:
            db.execute("DELETE FROM shifts WHERE store NOT IN ('南山店','福田店')")
            db.execute("""DELETE FROM roster_availability WHERE staff_id IN
                          (SELECT id FROM staff WHERE store NOT IN ('南山店','福田店'))""")
            db.execute("DELETE FROM staff WHERE store NOT IN ('南山店','福田店')")
            for current, old in (("南山店","禾岸咖啡"), ("福田店","栖桥咖啡")):
                db.execute("UPDATE staff SET store=? WHERE store=?", (old, current))
                db.execute("UPDATE shifts SET store=? WHERE store=?", (old, current))
            db.execute("PRAGMA user_version = 0")
        case = analyze(self.path, "周一林可早班请假")["results"][0]
        replacement = next(p["id"] for p in case["candidates"] if p["eligible"])
        confirm(self.path, case["request"]["id"], replacement)
        pending = analyze(self.path, "周一韩青 07:30–09:30 请假")["results"][0]
        initialize(self.path)
        initialize(self.path)
        state = dashboard(self.path)
        self.assertEqual(len(state["shifts"]), 700)
        self.assertEqual(len(state["staff"]), 130)
        shift = next(s for s in state["shifts"] if s["id"] == case["shift"]["id"])
        self.assertEqual((shift["store"], shift["staff_id"], shift["version"]), ("南山店", replacement, 1))
        self.assertEqual({(r["id"], r["status"], r["archived"]) for r in state["requests"]},
                         {(case["request"]["id"], "已调整", 0), (pending["request"]["id"], "待确认", 0)})

    def test_legacy_records_survive_roster_upgrade(self):
        legacy = self.path.with_name("legacy.sqlite3")
        db = sqlite3.connect(legacy)
        with db:
            db.executescript(SCHEMA)
            db.executescript("""
                ALTER TABLE staff ADD COLUMN position TEXT DEFAULT '';
                ALTER TABLE shifts ADD COLUMN day INTEGER DEFAULT 0;
                ALTER TABLE shifts ADD COLUMN archived INTEGER DEFAULT 0;
                INSERT INTO staff(id,name,store,skills,position) VALUES(1,'许晴','禾岸咖啡','收银','收银');
                INSERT INTO shifts(id,store,role,start,end,staff_id) VALUES(1,'禾岸咖啡','收银',480,780,1);
                INSERT INTO requests(shift_id,original_staff,version,status,note)
                    VALUES(1,1,0,'待人工处理','旧班表事件');
            """)
        db.close()
        initialize(legacy)
        state = dashboard(legacy)
        self.assertEqual(state["requests"][0]["archived"], 1)
        self.assertEqual(state["requests"][0]["role"], "收银")
        self.assertEqual(next(p for p in state["staff"] if p["name"] == "许晴")["id"], 1)
        self.assertTrue(all(s["role"] != "收银" for s in state["shifts"]))

    def test_three_priority_levels_and_cost(self):
        normal = analyze(self.path, "叶舟周一 11:30–13:30 请假")["results"][0]
        self.assertEqual(normal["tier"], "正常情况")
        self.assertTrue(all(not p["cross_store"] and p["cost_after"] <= p["cost_before"]
                            for p in normal["candidates"] if p["eligible"]))
        increase = analyze(self.path, "林可周一早班请假")["results"][0]
        self.assertEqual(increase["tier"], "异常情况")
        best = next(p for p in increase["candidates"] if p["eligible"])
        self.assertGreater(best["cost_after"], best["cost_before"])
        cross = analyze(self.path, "周宁周一早班请假")["results"][0]
        self.assertEqual(cross["tier"], "异常情况")
        self.assertTrue(next(p for p in cross["candidates"] if p["eligible"])["cross_store"])
        self.assertIn("同一时段已在其他门店排班", dict(cross["exclusions"]))

    def test_peak_team_is_atomic_and_hours_and_coverage_agree(self):
        with transaction(self.path) as db:
            # One standard candidate cannot fill both simultaneous seats.
            db.execute("""DELETE FROM roster_availability WHERE day=0 AND staff_id IN
                          (SELECT id FROM staff WHERE position='兼职咖啡师' AND name<>'许晴')""")
        before = dashboard(self.path)
        cases = analyze(self.path, "叶舟和顾宁周一 11:30–13:30 请假")["results"]
        case = cases[0]
        team = case["team"]
        self.assertEqual(case["tier"], "异常情况")
        self.assertEqual(len(team["request_ids"]), 2)
        self.assertEqual(len(team["additions"]), 1)
        self.assertEqual(team["token"], cases[1]["team"]["token"])
        self.assertTrue(all(len(set(row["names"])) >= 3 for row in team["coverage"]))
        rid = case["request"]["id"]
        with self.assertRaises(ValueError):
            confirm_team(self.path, rid, "old-offer")
        self.assertEqual(len(dashboard(self.path)["shifts"]), 700)
        confirm_team(self.path, rid, team["token"])
        confirm_team(self.path, rid, team["token"])
        after = dashboard(self.path)
        self.assertEqual(len(after["shifts"]), 699)
        self.assertEqual({r["status"] for r in after["requests"]}, {"已启用三资深"})
        noon = [r for r in after["timeline"] if r["store"] == "南山店" and r["day"] == 0 and r["peak"] == "午高峰"]
        self.assertTrue(all(r["senior_team"] and len(r["seniors"]) >= 3 for r in noon))
        peak = next(p for p in after["peaks"] if p["store"] == "南山店" and p["day"] == 0 and p["start"] == 690)
        self.assertEqual(peak["shortages"], [])
        def cost(state):
            return sum(p["weekly_minutes"] * p["hourly_cents"] // 60 for p in state["staff"])
        self.assertEqual(cost(after)-cost(before), team["cost_after"]-team["cost_before"])
        addition = team["additions"][0]
        analyze(self.path, f'{addition["name"]}周一 12:00–12:30 请假')
        later = dashboard(self.path)
        peak = next(p for p in later["peaks"] if p["store"] == "南山店" and p["day"] == 0 and p["start"] == 690)
        self.assertEqual(peak["shortages"], [[720, 750]])

    def test_three_seniors_must_cover_the_entire_peak(self):
        with transaction(self.path) as db:
            db.execute("DELETE FROM roster_availability WHERE day=0")
        case = analyze(self.path, "方可周一 17:00–19:00 请假")["results"][0]
        self.assertEqual(case["tier"], "极端情况")
        self.assertIsNone(case["team"])
        self.assertIn("已有最少 1 名", case["steps"][-2]["detail"])
        rid = case["request"]["id"]
        with self.assertRaises(ValueError):
            manager_decision(self.path, rid, "忽略工时安排员工", "强行派班")
        manager_decision(self.path, rid, "批准限制接单", "南山店晚高峰限单，协调支援。")
        manager_decision(self.path, rid, "批准限制接单", "南山店晚高峰限单，协调支援。")
        state = dashboard(self.path)
        self.assertEqual(state["requests"][0]["manager_action"], "批准限制接单")
        self.assertEqual(state["requests"][0]["decision"]["tier"], "极端情况")
        self.assertEqual(len([r for r in state["audit"] if "模拟店长审批" in r["detail"]]), 1)
        self.assertTrue(any(p["shortages"] for p in state["peaks"]))
