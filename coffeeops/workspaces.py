"""Workspace ownership, initialization and the shared operations read model."""
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .database import read_snapshot, rows, transaction
from .calendar import agent as calendar
from .calendar.dates import monday, shanghai_today
from .calendar.store import initialize as initialize_calendar
from .coverage import agent as coverage
from .coverage.store import initialize as initialize_coverage
from .studio import agent as studio
from .studio.store import initialize as initialize_studio


def calendar_start(path):
    today = shanghai_today()
    initialize_calendar(path, today)
    with transaction(path) as db:
        calendar.review_pending(db, monday(today).isoformat())


@dataclass(frozen=True)
class Workspace:
    label: str
    initialize: Callable
    analyze: Callable
    dashboard: Callable
    pending_case: Callable


WORKSPACES = {
    "calendar": Workspace("门店运营日历", calendar_start, calendar.analyze, calendar.dashboard, calendar.pending_case),
    "studio": Workspace("固定周协商演练", initialize_studio, studio.analyze, studio.dashboard, studio.resume),
    "coverage": Workspace("十店高峰调度", initialize_coverage, coverage.analyze, coverage.dashboard, coverage.pending_case),
}


def open_workspaces(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    paths = {}
    for key, workspace in WORKSPACES.items():
        path = directory / f"{key}.sqlite3"
        workspace.initialize(path)
        paths[key] = path
    return paths


def overview(paths):
    summaries, records = [], []
    week = monday(shanghai_today()).isoformat()
    for key, path in paths.items():
        with read_snapshot(path) as db:
            condition = {"calendar": " AND week_start=?", "coverage": " AND excused=0"}.get(key, "")
            args = (week,) if key == "calendar" else ()
            counts = db.execute("SELECT count(*) FROM shifts WHERE archived=0" + condition, args).fetchone()
            people = db.execute("SELECT count(*) FROM staff").fetchone()[0]
            week_column = "s.week_start" if key == "calendar" else "NULL"
            cases = rows(db, f"""
                SELECT r.id, r.status, r.created, p.name, s.store, s.day, s.role, s.archived, s.version AS shift_version, r.version, {week_column} AS week_start
                FROM requests r JOIN shifts s ON r.shift_id=s.id
                JOIN staff p ON r.original_staff=p.id
                """ + (" WHERE s.archived IN (0,1)" if key == "studio" else ""))
            summaries.append(dict(key=key, label=WORKSPACES[key].label, staff=people,
                                  shifts=counts[0], requests=len(cases),
                                  period=week if key == "calendar" else "固定演示周"))
            records.extend(dict(workspace=key, **case) for case in cases)
    records.sort(key=lambda row: (row["created"] or "", row["workspace"], row["id"]), reverse=True)
    return dict(workspaces=summaries, requests=records)

