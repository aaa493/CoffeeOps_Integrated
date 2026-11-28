"""Read the project .env before argparse defaults. Process variables take precedence."""
import os

SETTINGS = frozenset(("COFFEEOPS_PORT", "COFFEEOPS_DATA_DIR", "COFFEEOPS_MODEL",
                      "COFFEEOPS_API_BASE", "COFFEEOPS_API_KEY", "COFFEEOPS_LOG_LEVEL"))


def load_environment(path):
    if path.exists():
        for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            name, separator, value = line.partition("=")
            if not separator or name.strip() not in SETTINGS:
                raise ValueError(f".env 第 {number} 行不是支持的配置项。")
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("\"", "'"):
                value = value[1:-1]
            os.environ.setdefault(name.strip(), value)

