from concurrent.futures import ThreadPoolExecutor
from datetime import date
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from coffeeops.calendar import agent
from coffeeops.calendar.store import initialize
from coffeeops.database import transaction
from coffeeops.commands import schedule_command
from coffeeops.studio.catalog import SPECIAL_ROLE


class CalendarCounterTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, COFFEEOPS_MODEL="")
        env.start()
        self.addCleanup(env.stop)
        self.path = Path(temp.name) / "calendar.sqlite3"
        self.date = "2030-01-07"
        self.store = "禾岸咖啡"
        initialize(self.path, date.fromisoformat(self.date))

    def menu(self, action, **kwargs):
        payload = dict(store=self.store, date=self.date, action=action)
        return schedule_command("calendar", self.path, "menu", {**payload, **kwargs})

    def bar(self, action, **kwargs):
        payload = dict(store=self.store, date=self.date, action=action)
        return schedule_command("calendar", self.path, "bar", {**payload, **kwargs})

    def book(self, nonce="first-cup", **kwargs):
        return self.menu("book", nonce=nonce, coffee="moon", start=540, **kwargs)["booking"]

    def leave(self, name):
        return agent.analyze(self.path, [f"{self.date} {name} 早班请假"])["results"][0]

    def test_booking_contention_and_week_identity(self):
        def reserve(nonce):
            try:
                return self.book(nonce)
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            winners = [b for b in pool.map(reserve, ("nonce-0001", "nonce-0002")) if b]
        self.assertEqual(len(winners), 1)
        original = winners[0]
        second = self.book("another-week", date="2030-01-14")
        self.assertNotEqual(original["ticket"], second["ticket"])
        self.assertEqual([original["ticket"]], [b["ticket"] for b in self.bar("desk")["bookings"]])
        self.menu("move", ticket=original["ticket"], date="2030-01-15", start=555)
        self.assertFalse(self.bar("desk")["bookings"])
        self.assertEqual(self.menu("lookup", ticket=original["ticket"])["booking"]["date"], "2030-01-15")
        self.menu("cancel", ticket=original["ticket"])
        self.assertEqual(self.menu("lookup", ticket=second["ticket"])["booking"]["status"], "待核单")

    def test_specialist_leave_reassignment_and_production(self):
        ticket = self.book()["ticket"]
        case = self.leave("夏棠")
        self.assertTrue(self.menu("lookup", ticket=ticket)["booking"]["issue"])
        replacement = next(p for p in case["candidates"] if p["eligible"])
        agent.confirm(self.path, case["request"]["id"], replacement["id"])
        self.assertEqual(self.menu("lookup", ticket=ticket)["booking"]["chef"], replacement["name"])
        self.bar("check", ticket=ticket)
        self.bar("clock", minute=540)
        self.bar("start", ticket=ticket, staff_id=replacement["id"])
        with self.assertRaisesRegex(ValueError, "制作"):
            self.leave(replacement["name"])
        with self.assertRaisesRegex(ValueError, "制作"):
            agent.reset_week(self.path, self.date)
        with self.assertRaisesRegex(ValueError, "制作"):
            agent.cancel_request(self.path, case["request"]["id"])
        self.bar("clock", minute=570)
        self.bar("finish", ticket=ticket, staff_id=replacement["id"])
        state = agent.dashboard(self.path, self.date)
        self.assertEqual(state["bookings"][0]["status"], "已出品")
        self.assertTrue(any(s["role"] == SPECIAL_ROLE and s["staff_id"] == replacement["id"]
                            and s["day"] == 0 and s["store"] == self.store for s in state["shifts"]))

    def test_emergency_closure_blocks_reservation_and_cancel_reopens(self):
        ticket = self.book()["ticket"]
        with transaction(self.path) as db:
            db.execute("DELETE FROM roster_availability WHERE staff_id NOT IN (SELECT id FROM staff WHERE name='林可')")
        case = self.leave("林可")
        rid, plan = case["request"]["id"], case["review"]["plan"]
        agent.review_emergency(self.path, rid, True, plan, "")
        self.assertEqual(self.menu("menu")["mode"], "临时歇店")
        self.assertIn("歇店", self.menu("lookup", ticket=ticket)["booking"]["issue"])
        with self.assertRaises(ValueError):
            self.menu("book", coffee="moon", start=585, nonce="closed-slot")
        agent.cancel_request(self.path, rid)
        self.assertFalse(self.menu("lookup", ticket=ticket)["booking"]["issue"])
        self.assertEqual(self.menu("menu")["mode"], "完整菜单")

    def test_equipment_fallback_and_remote_support_use_calendar_hours(self):
        ticket = self.book()["ticket"]
        self.bar("fault")
        self.assertEqual(self.menu("menu")["mode"], "快取待店长批准")
        self.bar("quick")
        products = self.menu("menu")["products"]
        self.assertFalse(any(p["slots"] for p in products if p["minutes"]))
        self.assertTrue(any(p["status"] == "现场供应" for p in products if p["method"] == "batch"))
        self.bar("restore")
        self.bar("full")
        person = self.bar("desk")["remote_team"][0]
        first = self.bar("remote", ticket=ticket, staff_id=person["id"])["booking"]
        retry = self.bar("remote", ticket=ticket, staff_id=person["id"])["booking"]
        self.assertEqual(first["remote_shift"], retry["remote_shift"])
        self.assertEqual(first["support_cents"], 500)
        agent.reset_week(self.path, self.date)
        shifts = agent.dashboard(self.path, self.date)["shifts"]
        self.assertTrue(any(s["id"] == first["remote_shift"] and s["end"]-s["start"] == 15 for s in shifts))

    def test_relay_settles_once_and_cancel_restores(self):
        case = self.leave("林可")
        rid = case["request"]["id"]
        first = next(p["id"] for p in case["candidates"] if p["name"] == "陆遥")
        second = next(p["id"] for p in case["candidates"] if p["name"] == "周宁")
        agent.reply(self.path, rid, "counter", first, "06:30 到 10:00")
        pending = agent.pending_case(self.path, rid)["relay"]
        self.assertEqual(pending["gaps"], [(600, 840)])
        self.assertEqual(pending["parts"][0]["reward_cents"], 0)
        with self.assertRaises(ValueError):
            agent.confirm(self.path, rid, first)
        for _ in range(2):
            agent.reply(self.path, rid, "counter", second, "10:00 到 14:00")
        state = agent.dashboard(self.path, self.date)
        self.assertEqual(state["requests"][0]["status"], "已接力")
        self.assertEqual(state["requests"][0]["review"]["status"], "异常跨店已备案")
        self.assertEqual(sum(p["reward_cents"] for p in state["requests"][0]["relay_parts"]), 15000)
        self.assertEqual(len([s for s in state["shifts"] if s["created_by_request"] == rid]), 2)
        agent.cancel_request(self.path, rid)
        state = agent.dashboard(self.path, self.date)
        self.assertFalse(any(s["created_by_request"] == rid for s in state["shifts"]))
        self.assertEqual(sum(p["reward_cents"] for p in state["requests"][0]["relay_parts"]), 0)

    def test_protected_handoff_and_decline(self):
        self.book()
        case = self.leave("夏棠")
        rid = case["request"]["id"]
        pid = next(p["id"] for p in case["candidates"] if p["eligible"])
        with self.assertRaisesRegex(ValueError, "交接"):
            agent.reply(self.path, rid, "counter", pid, "09:00 到 09:15")
        agent.reply(self.path, rid, "decline", pid, "无法到店")
        case = agent.pending_case(self.path, rid)
        self.assertEqual(case["relay"]["declines"][0]["reason"], "无法到店")
        self.assertFalse(next(p for p in case["candidates"] if p["id"] == pid)["eligible"])

    def test_v5_upgrade_is_repeatable(self):
        with transaction(self.path) as db:
            db.execute("DELETE FROM shifts WHERE role=?", (SPECIAL_ROLE,))
            db.execute("DELETE FROM studio_staff")
            db.execute("DELETE FROM studio_preferences")
            db.execute("DELETE FROM roster_availability WHERE staff_id IN (SELECT id FROM staff WHERE position=?)", (SPECIAL_ROLE,))
            db.execute("DELETE FROM staff WHERE position=?", (SPECIAL_ROLE,))
            db.execute("PRAGMA user_version=5")
        for _ in range(2):
            initialize(self.path, date.fromisoformat(self.date))
        state = agent.dashboard(self.path, self.date)
        self.assertEqual(sum(s["role"] == SPECIAL_ROLE for s in state["shifts"]), 12)
        self.assertEqual(len(self.menu("menu")["products"]), 20)
        with transaction(self.path) as db:
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())


    def test_approved_degraded_windows_and_restoration(self):
        with transaction(self.path) as db:
            db.execute("""DELETE FROM roster_availability WHERE staff_id IN
                          (SELECT id FROM staff WHERE position='持证资深咖啡师' AND name!='林可')""")
        case = self.leave("林可")
        rid, plan = case["request"]["id"], case["review"]["plan"]
        agent.review_emergency(self.path, rid, True, plan, "")
        menu = self.menu("menu")
        self.assertEqual(menu["mode"], "快取菜单")
        self.assertTrue(all(p["status"] == "暂停供应" for p in menu["products"]
                            if not p["minutes"] and p["method"] != "batch"))
        self.assertFalse(next(p for p in menu["products"] if p["code"] == "moon")["slots"])
        agent.cancel_request(self.path, rid)
        self.assertEqual(self.menu("menu")["mode"], "完整菜单")

    def test_quiet_hours_and_invitation_retries(self):
        case = self.leave("夏棠")
        pid = next(p["id"] for p in case["candidates"] if p["eligible"])
        rid = case["request"]["id"]
        self.bar("clock", minute=1350)
        with self.assertRaisesRegex(ValueError, "静默"):
            agent.invite(self.path, rid, pid)
        self.bar("preferences", staff_id=pid, rest=-1, cross_ok=True, night_ok=True)
        for _ in range(2):
            result = agent.invite(self.path, rid, pid)
            self.assertEqual(result["updates"][0]["request"]["invited_staff"], pid)
        preferences = self.bar("desk")["preferences"]
        self.assertEqual(next(p["contacts"] for p in preferences if p["id"] == pid), 1)
