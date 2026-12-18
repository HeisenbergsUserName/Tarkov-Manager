"""Local deterministic storage simulation. Uses only generated item IDs and observations."""

import json
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from tarkov_server import history as h  # noqa: E402

STEPS = 1440
PAIRS = 3942
STEP = 1800000
START = 1_796_659_200_000
work = Path(".test-runs")
work.mkdir(exist_ok=True)

with TemporaryDirectory(dir=work) as temp:
    path = Path(temp) / h.DB_NAME
    t = time.monotonic()
    with h.writer(path) as db:
        db.executemany(
            "INSERT INTO series(mode,item) VALUES (?,?)",
            ((m, f"{k:024x}") for m in h.MODES for k in range(PAIRS)),
        )
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("CREATE TEMP TABLE ticks(n INTEGER PRIMARY KEY)")
        db.executemany("INSERT INTO ticks VALUES(?)", ((i,) for i in range(STEPS)))
        db.commit()

        def measure(label):
            pg = db.execute("pragma page_size").fetchone()[0]
            print(
                json.dumps(
                    {
                        "label": label,
                        "bytes": path.stat().st_size,
                        "rows": db.execute("SELECT count(*) FROM samples").fetchone()[0],
                        "unusedPagesBytes": pg * db.execute("pragma freelist_count").fetchone()[0],
                        "seconds": round(time.monotonic() - t, 2),
                    }
                ),
                flush=True,
            )

        # Populate a day at a time so that indexes repeatedly grow and split.
        for day in range(30):
            db.execute(
                """INSERT INTO samples
                        SELECT id,?+?*n,0,?+?*n+30000,125000+id+n,150,145000,120000,190000,NULL
                        FROM series CROSS JOIN ticks WHERE n BETWEEN ? AND ?""",
                (START, STEP, START, STEP, day * 48, day * 48 + 47),
            )
            db.commit()
            if day in (0, 6, 29):
                measure("direct-day-" + str(day + 1))
        db.execute(
            """INSERT INTO samples
                     SELECT id,?+?*n,1,?,105000+id+n,128,147000,NULL,NULL,85
                     FROM series CROSS JOIN ticks WHERE n%4=0""",
            (START, STEP, START + STEP * STEPS),
        )
        db.commit()
        measure("plus-two-hour-history")
        h.prune(db, START + STEP * (STEPS + 48))
        measure("after-expiring-a-day")
        db.execute(
            """INSERT INTO samples
                     SELECT id,?+?*n,0,?+?*n+30000,125000+id+n,150,145000,120000,190000,NULL
                     FROM series CROSS JOIN ticks WHERE n BETWEEN 0 AND 47""",
            (START + STEP * STEPS, STEP, START + STEP * STEPS, STEP),
        )
        db.commit()
        db.execute(
            """INSERT INTO samples
                     SELECT id,?+?*n,1,?,105000+id+n,128,147000,NULL,NULL,85
                     FROM series CROSS JOIN ticks WHERE n BETWEEN 0 AND 47 AND n%4=0""",
            (START + STEP * STEPS, STEP, START + STEP * (STEPS + 48)),
        )
        db.commit()
        measure("after-refilling-a-day")
        print("half-hour prune/write check", flush=True)
        t = time.monotonic()
        h.prune(db, START + STEP * (STEPS + 48) + 1)
        db.execute(
            """INSERT INTO samples
                     SELECT id,?,0,?,125000+id,150,145000,120000,190000,NULL FROM series""",
            (START + STEP * (STEPS + 48), START + STEP * (STEPS + 48) + 30000),
        )
        side = Path(str(path) + "-journal")
        print("journal bytes", side.stat().st_size if side.exists() else 0)
        db.commit()
        measure("next-scan")
