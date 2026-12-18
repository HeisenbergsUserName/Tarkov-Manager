"""Linux private stress test with synthetic observations in a temporary directory."""

import json
import resource
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from tarkov_optimizer_cli.cli import _normalize_context_options, build_parser

from tarkov_server.history import Archive, writer
from tarkov_server.market_windows import read_windows, write_windows
from tarkov_server.policy import arguments
from tarkov_server.public_model import PublicDatabase
from tarkov_server.worker import calculate

folder = Path(sys.argv[1]).resolve()
cutoff = json.loads((folder / "manifest.json").read_bytes())["received"]
db = PublicDatabase(folder / "catalog.db")
with db.read_session() as conn:
    keys = conn.execute(
        "SELECT item_id FROM economy_quotes WHERE mode='pve' AND source='flea' AND unit_price_rub>0 ORDER BY item_id"
    ).fetchall()
    all_keys = [row[0] for row in conn.execute("SELECT item_id FROM catalog_items ORDER BY item_id")]
with tempfile.TemporaryDirectory() as tmp:
    store = Path(tmp) / "history.sqlite3"
    with writer(store) as c:
        c.executemany("INSERT INTO series(mode,item) VALUES('pve',?)", keys)
        # Deliberately denser than today's feed. No missing hours or cached timestamps.
        c.execute(
            """WITH RECURSIVE ticks(n) AS (VALUES(0) UNION ALL SELECT n+1 FROM ticks WHERE n<1439)
                  INSERT INTO samples SELECT id,? - 1800000*n,0,?,1500+n%15,12,1505,1480,1520,NULL
                  FROM series CROSS JOIN ticks""",
            (cutoff, cutoff),
        )
        print(
            "items",
            len(keys),
            "observations",
            c.execute("select count(*) from samples").fetchone()[0],
            flush=True,
        )
    windows = Path(tmp) / "market-windows.json.gz"
    start = time.monotonic()
    write_windows(windows, store, all_keys, cutoff, ("pve",))
    bank = SimpleNamespace(cutoff=cutoff, windows=read_windows(windows, cutoff, ("pve",)))
    print("prepared", round(time.monotonic() - start, 2), "bytes", windows.stat().st_size, flush=True)
    with closing(Archive(store, cutoff)) as archive:
        db.history_reader = archive.points
        for days in (7, 30):
            params = {
                "args": {
                    "mode": "pve",
                    "history_days": days,
                    "basis": "robust_history",
                    "sale_price_basis": "robust_history",
                    "min_confidence": "unavailable",
                }
            }
            args = build_parser().parse_args(arguments(db.path, "market/radar", params))
            _normalize_context_options(args)
            start = time.monotonic()
            cpu = time.process_time()
            result = calculate(db, "market/radar", args, None, bank)
            rows = result["result"]["rows"]
            assert len(rows) >= len(keys)
            print(
                "days",
                days,
                "wall",
                round(time.monotonic() - start, 2),
                "cpu",
                round(time.process_time() - cpu, 2),
                "peak_kib",
                resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                "usable",
                sum(bool(row["history"]["basisUsable"]) for row in rows),
                flush=True,
            )
            del result, rows
