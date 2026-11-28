"""Anonymous coverage exercise. Data and quotas live only for this server run."""
from http.cookies import CookieError, SimpleCookie
from secrets import token_urlsafe
from threading import Lock

from .coverage.store import initialize


class DemoSessions:
    def __init__(self, directory, calls):
        self.directory = directory
        self.remaining = calls
        self.paths = {}
        self.lock = Lock()

    def select(self, cookie_header, *, create):
        cookies = SimpleCookie()
        try:
            cookies.load(cookie_header)
        except CookieError:
            cookies.clear()
        cookie = cookies.get("coffeeops_demo")
        with self.lock:
            if cookie and cookie.value in self.paths:
                return self.paths[cookie.value], None
            if not create:
                raise ValueError("请先打开工作台以建立演示班表。")
            if len(self.paths) >= 200:
                raise RuntimeError("访客名额已满。")
            token = token_urlsafe(32)
            path = self.directory / (token + ".sqlite3")
            initialize(path)
            self.paths[token] = path
            return path, token

    def consume(self):
        with self.lock:
            if self.remaining <= 0:
                raise RuntimeError("演示解析次数已用完，仍可确认已有方案。")
            self.remaining -= 1

