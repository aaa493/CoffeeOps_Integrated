"""Exercise the real CLI in a temporary directory, optionally rendering pages in Chromium."""
from datetime import date, timedelta
from urllib.parse import urlencode

import argparse
import json
import os
import shutil
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser", help="chrome, or an explicit path to Chrome/Edge")
    args = parser.parse_args()
    browser = args.browser
    if browser == "chrome":
        browser = shutil.which("google-chrome") or shutil.which("chrome") or str(
            Path(os.getenv("ProgramFiles", ".")) / "Google/Chrome/Application/chrome.exe")
    with TemporaryDirectory() as tmp:
        command = [sys.executable, "-B", str(ROOT / "app.py"), "--offline", "--port", "0", "--data-dir", tmp]
        server = subprocess.Popen(command, stdout=subprocess.PIPE, encoding="utf-8")
        try:
            line = server.stdout.readline().strip()
            match = re.fullmatch(r"CoffeeOps (http://127\.0\.0\.1:\d+/)", line)
            if not match:
                raise RuntimeError("启动失败：" + line)
            url = match.group(1)
            opener = build_opener(ProxyHandler({}))
            with opener.open(url + "api/overview", timeout=10) as response:
                desks = json.load(response)["workspaces"]
            if {w["key"] for w in desks} != {"studio", "calendar", "coverage"}:
                raise RuntimeError("总览缺少班表")
            print(line, [(w["key"], w["staff"], w["shifts"]) for w in desks])
            if browser:
                pages = {"": "名员工 ·", "studio/": 'class="store-button"', "calendar/": 'class="store-button"',
                         "coverage/": 'class="store-button"', "studio/menu": "霁月桂香虹吸", "studio/bar": "意式机可用",
                         "calendar/menu": "霁月桂香虹吸", "calendar/bar": "意式机可用"}
                for desk in desks:
                    key = desk["key"]
                    request = Request(url + f"api/{key}/analyze",
                                      data=json.dumps({"message": "林可周一早班请假"}).encode(),
                                      headers={"Content-Type": "application/json"})
                    with opener.open(request, timeout=10) as response:
                        rid = json.load(response)["results"][0]["request"]["id"]
                    pages[f"{key}/#request-{rid}"] = 'class="case"'
                current_week = next(desk["period"] for desk in desks if desk["key"] == "calendar")
                booking_date = (date.fromisoformat(current_week) + timedelta(days=7)).isoformat()
                scope = {"date": booking_date, "store": "栖桥咖啡"}
                order = {**scope, "action": "book", "coffee": "tide", "start": 840, "nonce": "smoke-calendar-order"}
                with opener.open(Request(url + "api/calendar/menu", json.dumps(order).encode(),
                                         {"Content-Type": "application/json"}), timeout=10) as response:
                    ticket = json.load(response)["booking"]["ticket"]
                query = "?" + urlencode(scope)
                pages["calendar/" + query] = "潮汐黑芝麻双奏 · 待核单"
                pages["calendar/bar" + query] = ticket
                pages["calendar/menu" + query + "#ticket=" + ticket] = "潮汐黑芝麻双奏 · 待核单"
                for page, expected in pages.items():
                    result = subprocess.run([browser, "--headless=new", "--disable-gpu", "--no-first-run",
                                             "--disable-extensions", "--disable-background-networking",
                                             "--user-data-dir=" + str(Path(tmp) / "browser"), "--dump-dom",
                                             "--virtual-time-budget=4000", url + page],
                                            capture_output=True, timeout=40, check=True)
                    if expected not in result.stdout.decode("utf-8"):
                        raise RuntimeError("页面未渲染预期数据：" + page)
                    print("渲染通过", "/" + page)
        finally:
            server.terminate()
            server.wait(timeout=10)
            server.stdout.close()


if __name__ == "__main__":
    main()

