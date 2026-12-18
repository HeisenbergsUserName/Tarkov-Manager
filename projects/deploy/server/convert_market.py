"""One-time conversion for the first Linux release. Run as the publisher between updates."""

import argparse
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from tarkov_server import history as h


def convert(folder):
    source = folder / "history.sqlite3"
    destination = folder / h.DB_NAME
    if not source.is_file() or source.is_symlink() or destination.exists() or destination.is_symlink():
        raise FileExistsError("Need an existing source and a new destination")
    h.require_space(source)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        staged = Path(tmp) / "converted.db"
        with h.writer(staged) as db:
            db.execute("ATTACH DATABASE ? AS original", (source.as_uri() + "?mode=ro",))
            db.execute("BEGIN")
            db.execute(
                "INSERT INTO series(mode,item) SELECT DISTINCT mode,item FROM original.samples ORDER BY mode,item"
            )
            db.execute("""INSERT INTO main.samples
                SELECT x.id,p.observed,p.source,p.received,p.low,p.offers,p.mean,p.low24,p.high24,p.offers_min
                FROM original.samples p JOIN series x USING(mode,item)""")
            for table in ("scans", "polled"):
                db.execute(f"INSERT INTO main.{table} SELECT * FROM original.{table}")
                if db.execute(f"SELECT * FROM original.{table} EXCEPT SELECT * FROM main.{table}").fetchone():
                    raise ValueError("Incomplete scan metadata")
            rows = db.execute("SELECT count(*) FROM original.samples").fetchone()[0]
            if db.execute("SELECT count(*) FROM main.samples").fetchone()[0] != rows:
                raise ValueError("Incomplete samples")
            missing = db.execute("""SELECT 1 FROM original.samples p
                LEFT JOIN series x USING(mode,item)
                LEFT JOIN main.samples t ON t.series_id=x.id AND t.observed=p.observed AND t.source=p.source
                WHERE t.received IS NOT p.received OR t.low IS NOT p.low OR t.offers IS NOT p.offers
                OR t.mean IS NOT p.mean OR t.low24 IS NOT p.low24 OR t.high24 IS NOT p.high24
                OR t.offers_min IS NOT p.offers_min LIMIT 1""").fetchone()
            if missing or db.execute("PRAGMA main.foreign_key_check").fetchone():
                raise ValueError("Sample mismatch")
        with closing(sqlite3.connect(staged.as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise ValueError("Archive verification failed")
        staged.chmod(0o640)
        os.link(staged, destination)
        print(
            f"Verified {rows} samples, original={source.stat().st_size} compact={destination.stat().st_size}"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state", type=Path)
    convert(parser.parse_args().state.resolve())
