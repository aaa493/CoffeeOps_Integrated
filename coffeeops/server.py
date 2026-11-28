"""One HTTP boundary for static views, shared queries and policy-specific commands."""
import json
import logging
import os
import socket
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .commands import POST_ACTIONS, schedule_command
from .coverage.example import team_example
from .workspaces import WORKSPACES, overview

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
MIME = {".html": "text/html", ".md": "text/plain", ".js": "text/javascript", ".css": "text/css"}
LOG = logging.getLogger("coffeeops.http")


def assets():
    files = {"/": WEB / "index.html", "/employee-snapshot": WEB / "employee-snapshot.html",
             "/coverage/rules.md": ROOT / "docs" / "排班合规规则.md"}
    for name in ("client.js", "widgets.js", "overview.js", "overview.css"):
        files["/" + name] = WEB / name
    for key in WORKSPACES:
        directory = WEB / key
        for f in directory.iterdir():
            if f.suffix in (".css", ".js"):
                files[f"/{key}/{f.name}"] = f
            elif f.suffix == ".html":
                page = "" if f.stem == "index" else f.stem
                files[f"/{key}/{page}"] = f
        for page in ("employees", "records", "rules"):
            if page != "rules" or key != "studio":
                files[f"/{key}/{page}"] = directory / "index.html"
    for page in ("menu", "bar"):
        files["/calendar/" + page] = WEB / "studio" / (page + ".html")
    return files


class HTTPError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        # Avoid logging queries, message bodies, cookies and external credentials.
        LOG.info("%s %s %s", self.command, urlsplit(self.path).path, args[1] if len(args) > 1 else "")

    def reply(self, status, body, kind="application/json", headers=()):
        if kind == "application/json":
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in headers:
            self.send_header(name, value)
        if getattr(self, "new_session", None):
            self.send_header("Set-Cookie", f"coffeeops_demo={self.new_session}; Path=/; HttpOnly; Secure; SameSite=Lax")
        self.end_headers()
        self.wfile.write(body)

    def read_payload(self):
        if self.headers.get_content_type() != "application/json":
            raise HTTPError(415, "请使用 JSON 请求。")
        length = int(self.headers.get("Content-Length", 0))
        if not 0 < length <= 8192:
            raise ValueError("请求长度须在 1 至 8192 字节之间。")
        data = json.loads(self.rfile.read(length))
        if not isinstance(data, dict):
            raise ValueError("需要 JSON 对象。")
        return data

    def dispatch(self):
        url = urlsplit(self.path)
        path = url.path
        demo = self.server.demo
        if self.command == "GET":
            if path == "/" and demo:
                return self.reply(302, b"", "text/plain", [("Location", "/coverage/")])
            asset = self.server.assets.get(path)
            if asset and (not demo or path.startswith("/coverage/") or path in ("/client.js", "/widgets.js")):
                return self.reply(200, asset.read_bytes(), MIME[asset.suffix])
            if path == "/api/overview" and not demo:
                return self.reply(200, overview(self.server.paths))
        parts = path.strip("/").split("/")
        if len(parts) != 3 or parts[0] != "api" or parts[1] not in WORKSPACES:
            raise HTTPError(404, "找不到该资源。")
        _, key, action = parts
        if demo and key != "coverage":
            raise HTTPError(404, "演示未开放此资源。")
        if self.command == "GET" and key == "coverage" and action == "team-example":
            return self.reply(200, team_example())
        if self.command == "POST" and action not in POST_ACTIONS[key]:
            raise HTTPError(404, "接口不存在。")
        if demo:
            try:
                db, self.new_session = demo.select(self.headers.get("Cookie", ""),
                                                   create=self.command == "GET" and action == "dashboard")
            except ValueError as error:
                raise HTTPError(409, str(error)) from error
        else:
            db = self.server.paths[key]
        if self.command == "POST":
            data = self.read_payload()
            if demo and action == "analyze":
                demo.consume()
            result = schedule_command(key, db, action, data)
        else:
            query = parse_qs(url.query)
            if action == "dashboard":
                options = {} if key != "calendar" else {
                    "selected_week": query.get("date", [None])[0], "history": query.get("history") == ["1"]}
                result = {**WORKSPACES[key].dashboard(db, **options), "model": os.getenv("COFFEEOPS_MODEL"),
                          "public_demo": bool(demo)}
            elif action == "pending-case":
                result = WORKSPACES[key].pending_case(db, int(query.get("id", [""])[0]))
            else:
                raise HTTPError(404, "接口不存在。")
        self.reply(200, result)

    def handle_request(self):
        try:
            self.dispatch()
        except HTTPError as error:
            self.reply(error.status, {"error": str(error)})
        except (ValueError, KeyError, TypeError, OverflowError) as error:
            self.reply(400, {"error": str(error) or "请求格式无效。"})
        except RuntimeError as error:
            self.reply(503, {"error": str(error)})
        except sqlite3.OperationalError as error:
            if getattr(error, "sqlite_errorname", None) in ("SQLITE_BUSY", "SQLITE_LOCKED"):
                self.reply(503, {"error": "班表正忙，请重试。"})
            else:
                LOG.exception("Database operation failed")
                self.reply(500, {"error": "数据库操作失败。"})
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except Exception:
            LOG.exception("Unhandled request failure")
            self.reply(500, {"error": "处理失败，请检查服务日志。"})

    do_GET = handle_request
    do_POST = handle_request


class LocalServer(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR can allow two HTTP servers to share one port.
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def create_server(port, paths, demo=None):
    server = LocalServer(("127.0.0.1", port), Handler)
    server.assets = assets()
    server.paths = paths
    server.demo = demo
    return server

