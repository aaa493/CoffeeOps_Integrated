import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from coffeeops.studio.agent import analyze, confirm, dashboard, decline, manager_review, resume
from coffeeops.studio.store import initialize, transaction


class NegotiationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "demo.db"
        initialize(self.path)
        env = patch.dict(os.environ, COFFEEOPS_MODEL="")
        env.start()
        self.addCleanup(env.stop)

    def evening_case(self):
        return analyze(self.path, "叶舟周一晚班请假")["results"][0]

    def test_refusal_advances_and_acceptance_credits_once(self):
        case = self.evening_case()
        rid = case["request"]["id"]
        first, second = [p["id"] for p in case["candidates"] if p["full"]][:2]
        self.assertEqual(first, case["request"]["invited_staff"])
        with self.assertRaises(ValueError):
            confirm(self.path, rid, second)
        for reason in (None, "", "   ", "长" * 201):
            with self.assertRaises(ValueError):
                decline(self.path, rid, first, reason)
        for _ in range(2):
            decline(self.path, rid, first, "明早有课")
        initialize(self.path)
        reopened = self.evening_case()
        self.assertEqual([reply["reason"] for reply in reopened["declines"]], ["明早有课"])
        self.assertEqual(reopened["request"]["invited_staff"], second)
        with self.assertRaises(ValueError):
            confirm(self.path, rid, first)
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda _: confirm(self.path, rid, second), range(2)))
        for reply in replies:
            self.assertEqual(reply["case"]["request"]["reward_yuan"], 80)
        snap = dashboard(self.path)
        target = next(s for s in snap["shifts"] if s["id"] == case["shift"]["id"])
        self.assertEqual((target["staff_id"], target["version"]), (second, 1))
        self.assertEqual(sum("登记现金奖励" in e["detail"] for e in snap["audit"]), 1)

    def test_exhaustion_and_manager_handoff_survive_resubmission(self):
        case = self.evening_case()
        rid = case["request"]["id"]
        with self.assertRaises(ValueError):
            manager_review(self.path, rid, "提前接管")
        for person in [p for p in case["candidates"] if p["eligible"]]:
            decline(self.path, rid, person["id"], "无法到店")
        self.assertEqual(resume(self.path, rid)["request"]["status"], "待店长审核")
        for _ in range(2):
            manager_review(self.path, rid, "缩减柜台服务，店长现场协调")
        request = self.evening_case()["request"]
        self.assertEqual(request["status"], "店长已接管")
        self.assertEqual(request["manager_note"], "缩减柜台服务，店长现场协调")
        self.assertIsNone(request["replacement"])
        self.assertEqual(request["reward_yuan"], 0)
        snap = dashboard(self.path)
        target = next(s for s in snap["shifts"] if s["id"] == case["shift"]["id"])
        self.assertEqual(target["staff_id"], request["original_staff"])
        self.assertEqual(sum("店长接管缺岗" in e["detail"] for e in snap["audit"]), 1)

    def test_shared_candidate_rechecked(self):
        a, b = analyze(self.path, "周一早班林可和许晴请假")["results"]
        person = a["request"]["invited_staff"]
        self.assertEqual(person, b["request"]["invited_staff"])
        updates = confirm(self.path, a["request"]["id"], person)["updates"]
        self.assertNotEqual(updates[0]["request"]["invited_staff"], person)
        with self.assertRaises(ValueError):
            confirm(self.path, b["request"]["id"], person)

    def test_no_candidate_escalates_immediately(self):
        with transaction(self.path) as db:
            db.execute("DELETE FROM roster_availability WHERE day=0")
        empty = analyze(self.path, "陆遥周一晚班请假")["results"][0]
        self.assertEqual(empty["request"]["status"], "待店长审核")

    def test_migration_keeps_old_record_and_does_not_backfill_rewards(self):
        # Simulate the bundled schema before invitations and rewards existed.
        with transaction(self.path) as db:
            db.execute("DROP TABLE requests")
            db.execute("""CREATE TABLE requests (id INTEGER PRIMARY KEY, shift_id INTEGER,
                original_staff INTEGER, version INTEGER, status TEXT, replacement INTEGER,
                note TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP, leave_start INTEGER,
                leave_end INTEGER, UNIQUE(shift_id, version, original_staff))""")
            target = db.execute("SELECT * FROM shifts LIMIT 1").fetchone()
            db.execute("""INSERT INTO requests (shift_id,original_staff,version,status,note)
                VALUES (?,?,0,'已调整','旧记录')""", (target["id"], target["staff_id"]))
        initialize(self.path)
        initialize(self.path)
        record = dashboard(self.path)["requests"][0]
        self.assertEqual((record["status"], record["note"], record["reward_yuan"]), ("已调整", "旧记录", 0))
