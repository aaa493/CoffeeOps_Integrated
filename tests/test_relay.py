import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from coffeeops.studio.agent import (
    analyze,
    confirm,
    dashboard,
    decline,
    manager_review,
    respond,
    resume,
)
from coffeeops.studio.relay import time_reply
from coffeeops.studio.rules import evaluate
from coffeeops.studio.store import initialize, transaction


class RelayTests(unittest.TestCase):
    def test_retiring_service_tasks_preserves_an_open_relay(self):
        case = self.evening()
        rid = case["request"]["id"]
        first = case["request"]["invited_staff"]
        case = respond(self.db, rid, first, counter="只能上到20:00")["case"]
        second = case["request"]["invited_staff"]
        with transaction(self.db) as db:
            db.execute("ALTER TABLE shifts ADD COLUMN event_id INTEGER")
            sid = db.execute("""INSERT INTO shifts(store,day,start,end,role,event_id)
                VALUES('禾岸咖啡',0,1200,1320,'旧任务',1)""").lastrowid
            old = db.execute("INSERT INTO requests(shift_id,version,status) VALUES(?,0,'待确认')", (sid,)).lastrowid
            db.execute("INSERT INTO relay(request_id,staff_id,start,end) VALUES(?,?,1200,1320)", (old,second))
            db.execute("INSERT INTO audit(request_id,detail) VALUES(?,'旧任务')", (old,))
            db.execute("UPDATE requests SET status='待白天联系', invited_staff=NULL WHERE id=?", (rid,))
        initialize(self.db)
        initialize(self.db)
        snap = dashboard(self.db)
        self.assertFalse(any(s["id"] == sid for s in snap["shifts"]))
        self.assertFalse(any(r["id"] == old for r in snap["requests"]))
        self.assertFalse(any(x["request_id"] == old for x in snap["audit"] + snap["segments"]))
        with self.assertRaises(ValueError):
            resume(self.db, old)
        self.assertEqual(resume(self.db, rid)["request"]["invited_staff"], second)
        completed = confirm(self.db, rid, second)["case"]
        self.assertEqual([p["cents"] for p in completed["segments"]], [4000,4000])

    def test_pending_segment_reserves_time_without_paying(self):
        case = self.evening()
        rid = case["request"]["id"]
        person = case["request"]["invited_staff"]
        reply = respond(self.db, rid, person, counter="只能上到20:00", expected=case["offer"])
        self.assertEqual(reply["case"]["segments"][0]["cents"], 0)
        with transaction(self.db) as db:
            options = evaluate(db, dict(store="禾岸咖啡", day=0, role="收银", start=1080, end=1200, staff_id=None))
        self.assertFalse(next(p for p in options if p["id"] == person)["eligible"])
        with self.assertRaises(ValueError):
            respond(self.db, rid, person, counter="只能上到21:00", expected=case["offer"])

    def test_weekly_cap(self):
        with transaction(self.db) as db:
            target = dict(store="禾岸咖啡", day=0, role="收银", start=1200, end=1320, staff_id=None)
            ranked = [p for p in evaluate(db, target) if p["full"] and not p["cross_store"]]
            self.assertGreaterEqual(len(ranked), 2)
            pid = ranked[0]["id"]
            db.execute("UPDATE shifts SET archived=1 WHERE staff_id=?", (pid,))
            for day in range(1, 6):
                db.execute("INSERT INTO shifts(store,role,staff_id,day,start,end) VALUES('禾岸咖啡','收银',?,?,480,960)", (pid,day))
            self.assertFalse(next(p for p in evaluate(db,target) if p["id"] == pid)["eligible"])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "demo.db"
        initialize(self.db)
        env = patch.dict(os.environ, COFFEEOPS_MODEL="")
        env.start()
        self.addCleanup(env.stop)

    def evening(self):
        return analyze(self.db, "叶舟周一晚班请假")["results"][0]

    def test_middle_relay_both_gaps_and_accurate_duration(self):
        case = self.evening()
        rid = case["request"]["id"]
        first = case["request"]["invited_staff"]
        c = respond(self.db, rid, first, counter="19:00 到 20:01", expected=case["offer"])["case"]
        self.assertEqual(c["gaps"], [(1080, 1140), (1201, 1320)])
        self.assertEqual(c["request"]["reward_yuan"], 0)
        snap = dashboard(self.db)
        self.assertEqual(next(s for s in snap["shifts"] if s["id"] == case["shift"]["id"])["name"], "叶舟")
        initialize(self.db)
        c = resume(self.db, rid)
        for _ in range(2):
            c = confirm(self.db, rid, c["request"]["invited_staff"], c["offer"])["case"]
        self.assertEqual(c["request"]["status"], "已调整")
        self.assertEqual([p["cents"] for p in c["segments"]], [2000, 2033, 3967])
        self.assertEqual(c["request"]["reward_yuan"], 80)
        self.assertEqual(c["shift"]["start"], 1080)
        shifts = [
            s
            for s in dashboard(self.db)["shifts"]
            if s["day"] == 0 and s["store"] == "禾岸咖啡" and s["role"] == "收银" and s["start"] >= 1080
        ]
        self.assertEqual(
            [(s["start"], s["end"], s["staff_id"]) for s in shifts],
            [(p["start"], p["end"], p["staff_id"]) for p in c["segments"]],
        )

    def test_parse_counter_and_reject_bad_window(self):
        self.assertEqual(time_reply("18:00到不了，但19:00以后可以", [1080, 1320]), [1140, 1320])
        self.assertEqual(time_reply("只能上到20点半", [1080, 1320]), [1080, 1230])
        case = self.evening()
        rid = case["request"]["id"]
        for text in ("还没确定", "只能上到23:00", "18:20–17:00", "明天能来两小时"):
            with self.assertRaises(ValueError):
                respond(self.db, rid, case["request"]["invited_staff"], counter=text)
        self.assertFalse(resume(self.db, rid)["segments"])
        with self.assertRaises(ValueError):
            confirm(self.db, rid, case["request"]["invited_staff"], [1080, 1199])

    def test_manager_releases_only_provisional_commitments(self):
        c = self.evening()
        rid = c["request"]["id"]
        c = respond(self.db, rid, c["request"]["invited_staff"], counter="只能上到20:00")["case"]
        while c["request"]["invited_staff"]:
            c = decline(self.db, rid, c["request"]["invited_staff"], "不能到店")["case"]
        self.assertEqual(c["request"]["status"], "待店长审核")
        self.assertEqual(len(c["segments"]), 1)
        final = manager_review(self.db, rid, "安排人工支援")["case"]
        self.assertEqual(final["segments"], [])
        self.assertEqual(final["request"]["reward_yuan"], 0)
