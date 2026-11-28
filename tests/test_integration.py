import json
import os
import unittest
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from coffeeops.database import read_snapshot, transaction
from coffeeops.demo import DemoSessions
from coffeeops.migration import import_database
from coffeeops.server import create_server
from coffeeops.workspaces import open_workspaces


class OperationsTest(unittest.TestCase):
    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        self.directory = Path(resources.enter_context(TemporaryDirectory()))
        resources.enter_context(patch.dict(os.environ, COFFEEOPS_MODEL=""))
        self.paths = open_workspaces(self.directory)
        self.base = self.start(self.paths)

    def start(self, paths, demo=None):
        server = create_server(0, paths, demo)
        self.addCleanup(server.server_close)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def call(self, path, data=None, *, cookie="", base=None):
        request = Request((base or self.base) + path, headers={"Cookie": cookie})
        if data is not None:
            request.add_header("Content-Type", "application/json")
            request.data = json.dumps(data).encode()
        with urlopen(request, timeout=10) as response:
            return json.load(response), response.headers

    def test_second_server_cannot_share_active_port(self):
        with self.assertRaises(OSError):
            with create_server(urlsplit(self.base).port, self.paths):
                pass
        with urlopen(self.base + "/calendar/", timeout=10) as response:
            self.assertEqual(response.status, 200)
            self.assertIn(b"/calendar/app.js", response.read())

    def test_scoped_intake_and_overview(self):
        for key in self.paths:
            data, _ = self.call(f"/api/{key}/analyze", {"message": "林可周一早班请假"})
            self.assertEqual(data["results"][0]["request"]["id"], 1)
            pending, _ = self.call(f"/api/{key}/pending-case?id=1")
            self.assertEqual(pending["shift"]["id"], data["results"][0]["shift"]["id"])
        summary, _ = self.call("/api/overview")
        self.assertEqual({(r["workspace"], r["id"]) for r in summary["requests"]},
                         {(key, 1) for key in self.paths})
        for key in self.paths:
            with read_snapshot(self.paths[key]) as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertIsNone(db.execute("PRAGMA foreign_key_check").fetchone())

    def test_calendar_confirmation_retry_cancel_and_week_reset(self):
        date = "2030-01-07"
        data, _ = self.call("/api/calendar/analyze", {"message": date + " 林可早班请假"})
        case = data["results"][0]
        rid = case["request"]["id"]
        chosen = next(p for p in case["candidates"] if p["eligible"])
        command = {"request_id": rid, "replacement": chosen["id"]}
        first, _ = self.call("/api/calendar/confirm", command)
        again, _ = self.call("/api/calendar/confirm", command)
        self.assertEqual(first["change"], again["change"])
        self.assertIsInstance(first["change"]["after_cost_cents"], int)
        self.call("/api/calendar/cancel", {"request_id": rid})
        state, _ = self.call("/api/calendar/dashboard?date=" + date)
        shift = next(s for s in state["shifts"] if s["id"] == case["shift"]["id"])
        self.assertEqual(shift["staff_id"], case["request"]["original_staff"])
        self.call("/api/calendar/reset-week", {"date": date})
        next_week, _ = self.call("/api/calendar/dashboard?date=2030-01-14")
        self.assertFalse(next_week["requests"])

    def test_calendar_extreme_plan_and_cancel(self):
        with transaction(self.paths["calendar"]) as db:
            db.execute("""DELETE FROM roster_availability WHERE staff_id NOT IN
                          (SELECT id FROM staff WHERE name='林可')""")
        case = self.call("/api/calendar/analyze", {"message": "林可周一早班请假"})[0]["results"][0]
        self.assertEqual(case["analysis"]["classification"], "极端情况")
        rid = case["request"]["id"]
        plan = case["review"]["plan"]
        self.call("/api/calendar/review", {"request_id": rid, "approve": True, "plan": plan})
        statuses = self.call("/api/overview")[0]["requests"]
        self.assertIn(statuses[0]["status"], ("已歇店", "已降级"))
        self.call("/api/calendar/cancel", {"request_id": rid})
        self.assertEqual(self.call("/api/overview")[0]["requests"][0]["status"], "已取消")

    def test_demo_isolation_and_quota(self):
        base = self.start({}, DemoSessions(self.directory, 1))
        url = "/api/coverage/"
        guests = [self.call(url + "dashboard", base=base)[1]["Set-Cookie"].split(";")[0] for _ in range(2)]
        self.assertNotEqual(*guests)
        self.call(url + "analyze", {"message": "林可周一早班请假"}, cookie=guests[0], base=base)
        self.assertFalse(self.call(url + "dashboard", cookie=guests[1], base=base)[0]["requests"])
        for path, data, status in ((url + "analyze", {"message": "请假"}, 503),
                                   ("/api/overview", None, 404), ("/api/studio/dashboard", None, 404)):
            with self.assertRaises(HTTPError) as raised:
                self.call(path, data, cookie=guests[1], base=base)
            self.assertEqual(raised.exception.code, status)

    def test_import_has_no_overwrite_and_checks_profile(self):
        source = self.paths["calendar"]
        home = self.directory / "imports"
        with self.assertRaises(ValueError):
            import_database(source, home, "studio")
        self.assertFalse((home / "studio.sqlite3").exists())
        imported = import_database(source, home, "calendar")
        self.assertTrue(imported.exists())
        with self.assertRaises(ValueError):
            import_database(source, home, "calendar")

    def test_assets_and_error_contract(self):
        for page in ("/", "/coverage/rules.md", "/employee-snapshot", "/studio/menu", "/studio/bar",
                     "/calendar/rules", "/coverage/employees", "/studio/records", "/widgets.js"):
            with urlopen(self.base + page, timeout=5) as response:
                self.assertEqual(response.status, 200)
                self.assertTrue(response.read())
        for path, data, status in (("/api/studio/menu", {"action": "fault"}, 400),
                                   ("/api/coverage/analyze", {"messages": []}, 400),
                                   ("/api/calendar/confirm-team", {}, 404)):
            with self.assertRaises(HTTPError) as raised:
                self.call(path, data)
            self.assertEqual(raised.exception.code, status)
            self.assertIn("error", json.load(raised.exception))

