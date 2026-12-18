"""Measure one rollover with every public series active, using an isolated temporary store."""

import resource
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from tarkov_server import history as h

pairs = 3942
step = 1800000
base = 1700000000000
with TemporaryDirectory() as tmp:
    p = Path(tmp) / h.DB_NAME
    with h.writer(p) as db:
        db.executemany(
            "INSERT INTO series(mode,item) VALUES (?,?)",
            ((m, f"{i:024x}") for m in h.MODES for i in range(pairs)),
        )
        # Old and recent pages for each series, with the same primary and expiry indexes as production.
        db.execute(
            """WITH RECURSIVE ticks(n) AS (VALUES(0) UNION ALL SELECT n+1 FROM ticks WHERE n<119)
  INSERT INTO samples SELECT id,? + (CASE WHEN n<60 THEN n ELSE n+1320 END)*?,0,?,135000+id+n,142,156000,125000,200000,NULL
  FROM series CROSS JOIN ticks""",
            (base, step, base + h.KEEP),
        )
        db.commit()
    print("size-before", p.stat().st_size, flush=True)
    with h.writer(p) as db:
        started = time.monotonic()
        h.prune(db, base + h.KEEP + 1)
        elapsed = time.monotonic() - started
        next_time = base + h.KEEP
        count = 0
        for m in h.MODES:
            count += h.append(
                db,
                (
                    (m, f"{i:024x}", next_time, 0, next_time, 135000 + i, 152, 152000, 125000, 200000, None)
                    for i in range(pairs)
                ),
            )
        j = Path(str(p) + "-journal")
        journal = j.stat().st_size if j.exists() else 0
        db.commit()
        total = time.monotonic() - started
        print(
            "rolled",
            count,
            "pruned_s",
            round(elapsed, 3),
            "total_s",
            round(total, 3),
            "journal_B",
            journal,
            "size_after_B",
            p.stat().st_size,
            "peak_KiB",
            resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        )
        assert (
            count == 3 * pairs and db.execute("select count(*) from samples").fetchone()[0] == 3 * pairs * 120
        )
