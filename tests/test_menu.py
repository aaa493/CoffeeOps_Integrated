import os
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from coffeeops.studio.agent import analyze, confirm, respond, resume
from coffeeops.studio.bar import STORES, counter
from coffeeops.studio.store import initialize, transaction


class MenuTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "studio.sqlite3"
        initialize(self.path)
        env = patch.dict(os.environ, {"COFFEEOPS_MODEL": ""})
        env.start()
        self.addCleanup(env.stop)

    def call(self, action, **data):
        return counter(self.path, {"store": STORES[0], "action": action, **data})

    def book(self, coffee="moon", start=540, **data):
        args = {"coffee": coffee, "day": 0, "start": start, "nonce": uuid4().hex, **data}
        return self.call("book", **args)["booking"]

    def test_catalog_and_resident_specialists_after_upgrade(self):
        source = Path(__file__).resolve().parents[1] / "coffeeops.studio.sqlite3"
        if source.exists():
            shutil.copyfile(source, self.path)
        initialize(self.path)
        initialize(self.path)
        for store, name in zip(STORES, ("夏棠", "江屿")):
            menu = self.call("menu", store=store, day=1)
            products = menu["products"]
            self.assertEqual(menu["resident"], name)
            self.assertEqual(len(products), 20)
            for key in ("name", "code", "price"):
                self.assertEqual(len({p[key] for p in products}), 20)
            self.assertEqual([p["price"] for p in products if p["minutes"]], [58, 68])
            with transaction(self.path) as db:
                staff = db.execute(
                    "SELECT p.* FROM staff p JOIN studio_staff k ON k.staff_id=p.id WHERE p.store=?",
                    (store,),
                ).fetchall()
                self.assertEqual([p["name"] for p in staff], [name])
                self.assertTrue(all(p["name"] in staff[0]["skills"] for p in products if p["minutes"]))
                count = db.execute(
                    "SELECT count(*) FROM shifts WHERE staff_id=? AND archived=0", (staff[0]["id"],)
                ).fetchone()[0]
                self.assertEqual(count, 6)

    def test_specialty_only_and_shift_hours(self):
        for params in (
            {"coffee": "cold"},
            {"start": 525},
            {"day": 6},
            {"start": 555, "store": STORES[1]},
            {"start": 547},
            {"coffee": "tide", "start": 690},
        ):
            with self.subTest(params=params), self.assertRaises(ValueError):
                self.book(**params)
        self.call("clock", day=0, minute=540)
        with self.assertRaises(ValueError):
            self.book()
        self.assertEqual(self.book(store=STORES[1], start=840)["chef"], "江屿")

    def test_simultaneous_booking_for_one_shared_station(self):
        def attempt(code):
            try:
                return self.book(coffee=code)["ticket"]
            except ValueError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(bool(ticket) for ticket in pool.map(attempt, ("moon", "tide"))), 1)
        self.assertEqual(self.book(start=585)["status"], "待核单")
        self.assertEqual(self.book(start=840, store=STORES[1])["status"], "待核单")

    def test_retry_move_cancel_and_release(self):
        first = self.book(nonce="repeat-one")["ticket"]
        self.assertEqual(self.book(nonce="repeat-one")["ticket"], first)
        other = self.book(start=600)["ticket"]
        with self.assertRaises(ValueError):
            self.call("move", ticket=first, day=0, start=600)
        self.assertEqual(self.call("lookup", ticket=first)["booking"]["start"], 540)
        own_menu = self.call("menu", day=0, ticket=first)
        self.assertIn(555, [s["start"] for s in own_menu["products"][-2]["slots"]])
        self.call("move", ticket=first, day=0, start=555)
        self.call("cancel", ticket=first)
        self.book(start=555)
        self.assertEqual(self.call("lookup", ticket=other)["booking"]["status"], "待核单")

    def test_verified_order_requires_its_maker_and_clock(self):
        t = self.book()["ticket"]
        chefs = self.call("desk")["chefs"]
        maker = next(p["id"] for p in chefs if p["name"] == "夏棠")
        for ticket in (t, "NO-TICKET"):
            with self.assertRaises(ValueError):
                self.call("start", ticket=ticket, staff_id=maker)
        self.call("check", ticket=t)
        with self.assertRaises(ValueError):
            self.call("start", ticket=t, staff_id=maker)
        self.call("clock", day=0, minute=540)
        for wrong in (1, next(p["id"] for p in chefs if p["name"] == "江屿")):
            with self.assertRaises(ValueError):
                self.call("start", ticket=t, staff_id=wrong)
        self.assertEqual(self.call("start", ticket=t, staff_id=maker)["booking"]["status"], "制作中")
        with self.assertRaises(ValueError):
            self.call("cancel", ticket=t)
        with self.assertRaises(ValueError):
            self.call("finish", ticket=t, staff_id=maker)
        self.call("clock", day=0, minute=570)
        self.assertEqual(self.call("finish", ticket=t, staff_id=maker)["booking"]["status"], "已出品")
        self.assertEqual(len(self.call("finish", ticket=t, staff_id=maker)["booking"]["history"]), 4)

    def test_equipment_fallback_and_human_approval(self):
        t = self.book(coffee="tide")["ticket"]
        self.call("fault")
        self.assertIn("停机", self.call("lookup", ticket=t)["booking"]["issue"])
        menu = self.call("menu", day=0)
        self.assertEqual(menu["mode"], "快取待店长批准")
        self.assertTrue(menu["products"][-2]["slots"])
        self.assertFalse(menu["products"][-1]["slots"])
        self.call("quick")
        fast = [p["code"] for p in self.call("menu", day=0)["products"] if p["status"] == "现场供应"]
        self.assertCountEqual(fast, ["cold", "citrus", "plum", "filter"])
        with self.assertRaises(ValueError):
            self.call("full")
        self.call("restore")
        self.call("full")
        self.assertEqual(self.call("lookup", ticket=t)["booking"]["issue"], "")

    def test_remote_support_is_paid_once_and_blocks_overlap(self):
        t = self.book()["ticket"]
        other = self.book(start=600)["ticket"]
        pid = self.call("desk")["remote_team"][0]["id"]
        b = self.call("remote", ticket=t, staff_id=pid)["booking"]
        self.assertEqual((b["status"], b["support_cents"]), ("已核单", 500))
        again = self.call("remote", ticket=t, staff_id=pid)["booking"]
        self.assertEqual(again["remote_shift"], b["remote_shift"])
        with self.assertRaises(ValueError):
            self.call("remote", ticket=other, staff_id=pid)

    def test_leave_protects_a_booked_cup_until_licensed_cover_accepts(self):
        t = self.book("tide", 570)["ticket"]
        case = analyze(self.path, "夏棠周一09:00到12:00请假")["results"][0]
        rid, pid = case["request"]["id"], case["request"]["invited_staff"]
        self.assertEqual(case["protected_cups"], 1)
        self.assertTrue(self.call("lookup", ticket=t)["booking"]["issue"])
        with self.assertRaisesRegex(ValueError, "交接"):
            respond(self.path, rid, pid, counter="只能上到10:00")
        confirm(self.path, rid, pid)
        b = self.call("lookup", ticket=t)["booking"]
        self.assertEqual((b["issue"], b["chef"]), ("", "江屿"))

    def test_quiet_time_rest_and_cross_store_preferences(self):
        desk = self.call("desk")
        pid = next(p["id"] for p in desk["chefs"] if p["name"] == "江屿")
        self.call("clock", day=0, minute=1340)
        case = analyze(self.path, "夏棠周二09:00到12:00请假")["results"][0]
        rid = case["request"]["id"]
        self.assertEqual(case["request"]["status"], "待白天联系")
        self.call("clock", day=1, minute=480)
        self.assertEqual(resume(self.path, rid)["request"]["invited_staff"], pid)
        for rest, cross in ((1, True), (-1, False)):
            self.call("preferences", staff_id=pid, rest=rest, cross_ok=cross, night_ok=False)
            self.assertEqual(resume(self.path, rid)["request"]["status"], "待店长审核")
