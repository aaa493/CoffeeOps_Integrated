"""CoffeeOps service and offline legacy import entry point."""
import argparse
import errno
import logging
import os
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from coffeeops.config import load_environment
from coffeeops.demo import DemoSessions
from coffeeops.migration import import_database
from coffeeops.server import ROOT, create_server
from coffeeops.workspaces import WORKSPACES, open_workspaces


def main():
    parser = argparse.ArgumentParser(description="CoffeeOps 门店运营工作台")
    try:
        load_environment(ROOT / ".env")
    except ValueError as error:
        parser.error(str(error))
    parser.add_argument("--port", type=int, default=os.getenv("COFFEEOPS_PORT", "8010"))
    parser.add_argument("--data-dir", type=Path, default=os.getenv("COFFEEOPS_DATA_DIR") or ROOT / "data")
    parser.add_argument("--offline", action="store_true", help="仅使用本地请假解析")
    parser.add_argument("--demo", action="store_true", help="临时、访客隔离的十店演示")
    parser.add_argument("--ai-calls", type=int, default=100, help="隔离演示的全场解析额度")
    sub = parser.add_subparsers(dest="command")
    importer = sub.add_parser("import-db", help="复制并升级旧库到未占用的目标")
    importer.add_argument("workspace", choices=WORKSPACES)
    importer.add_argument("source", type=Path)
    args = parser.parse_args()
    if args.command == "import-db":
        try:
            print(import_database(args.source, args.data_dir, args.workspace))
        except (ValueError, OSError) as error:
            parser.exit(1, f"{error}\n")
        return
    if not 0 <= args.port <= 65535 or args.ai_calls < 1:
        parser.error("请检查端口或演示额度。")
    if args.offline:
        os.environ.pop("COFFEEOPS_MODEL", None)
    level = os.getenv("COFFEEOPS_LOG_LEVEL", "INFO").upper()
    if level not in ("DEBUG", "INFO", "WARNING", "ERROR"):
        parser.error("不支持的日志等级。")
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    with ExitStack() as stack:
        demo = None
        if args.demo:
            tmp = stack.enter_context(TemporaryDirectory(prefix="coffeeops-demo-"))
            demo = DemoSessions(Path(tmp), args.ai_calls)
        try:
            server = stack.enter_context(create_server(args.port, {}, demo))
        except OSError as error:
            if error.errno in (errno.EADDRINUSE, errno.EACCES) or getattr(error, "winerror", None) in (10013, 10048):
                parser.exit(1, f"整合版无法监听 127.0.0.1:{args.port}。请检查端口占用或权限，"
                               "也可用 --port 0 选择空闲端口，并打开启动后显示的地址。\n")
            raise
        if demo is None:
            server.paths = open_workspaces(args.data_dir)
        print(f"CoffeeOps http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()

