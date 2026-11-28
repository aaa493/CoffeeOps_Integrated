"""Read-only worked example built with the same scheduler as the live desk."""
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

from .agent import review_pending
from .store import initialize, transaction


@lru_cache(maxsize=1)
def team_example():
    with TemporaryDirectory() as directory:
        path = Path(directory) / "example.sqlite3"
        initialize(path)
        with transaction(path) as db:
            # All part-time staff have declined additional Monday shifts in this exercise.
            db.execute("""DELETE FROM roster_availability WHERE day=0
                          AND staff_id IN (SELECT id FROM staff WHERE position='兼职咖啡师')""")
            db.execute("""INSERT INTO requests(shift_id,original_staff,version,status,note,leave_start,leave_end)
                          SELECT id,staff_id,version,'待确认','独立试算：两名兼职均请假',start,end FROM shifts
                          WHERE store='南山店' AND day=0 AND start=690 AND role='兼职咖啡师'""")
            case = review_pending(db, {0})[0]
            return {k: case[k] for k in ("tier", "steps", "exclusions", "team")}
