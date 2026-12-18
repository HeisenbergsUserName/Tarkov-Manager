"""Rolling, mode-scoped upstream evidence. No HTTP request can write to this store."""

import shutil
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

from tarkov_optimizer_cli.economy_evidence import PublishedPriceHistoryPoint

GIB = 1024**3
DB_NAME = "market.sqlite3"
MAX_BYTES = 4 * GIB
BACKFILL_STOP = 3 * GIB
MIN_FREE = 10 * GIB
BUILD_RESERVE = 1 * GIB
DAY = 86_400_000
KEEP = 30 * DAY
BUCKET = 7_200_000
MODES = ("pve", "pvp", "pvps")

SCHEMA = """
CREATE TABLE IF NOT EXISTS series(
  id INTEGER PRIMARY KEY,
  mode TEXT NOT NULL CHECK(mode IN ('pve','pvp','pvps')), item TEXT NOT NULL, UNIQUE(mode,item)
);
CREATE TABLE IF NOT EXISTS samples(
  series_id INTEGER NOT NULL REFERENCES series(id),
  observed INTEGER NOT NULL, source INTEGER NOT NULL CHECK(source IN (0,1)),
  received INTEGER NOT NULL, low INTEGER, offers INTEGER,
  mean INTEGER, low24 INTEGER, high24 INTEGER, offers_min INTEGER,
  PRIMARY KEY(series_id,observed,source)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS retention ON samples(observed);
CREATE TABLE IF NOT EXISTS scans(
  received INTEGER PRIMARY KEY, items INTEGER NOT NULL, accepted INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS polled(
  mode TEXT NOT NULL, item TEXT NOT NULL, last_ms INTEGER NOT NULL, ok INTEGER NOT NULL,
  PRIMARY KEY(mode,item)
) WITHOUT ROWID;
"""


def millis(text):
    stamp = datetime.fromisoformat(text)
    if stamp.tzinfo is None:
        raise ValueError("Expected a timezone-aware UTC timestamp")
    return round(stamp.timestamp() * 1000)


@lru_cache(maxsize=32768)
def iso(stamp):
    return datetime.fromtimestamp(stamp / 1000, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def number(value, *, allow_zero=False):
    if type(value) is int and int(not allow_zero) <= value <= 2**63 - 1:
        return value
    return None


def snapshot_points(mode, items, received):
    for key, row in items.items():
        # Only the flea scan timestamps a quote. Item metadata may update independently.
        if "noFlea" in row.get("types", ()) or not row.get("lastScan"):
            continue
        observed = millis(row["lastScan"])
        if not received - KEEP <= observed <= received:
            continue
        yield (
            mode,
            key,
            observed,
            0,
            received,
            number(row.get("lastLowPrice")),
            number(row.get("lastOfferCount"), allow_zero=True),
            number(row.get("avg24hPrice")),
            number(row.get("low24hPrice")),
            number(row.get("high24hPrice")),
            None,
        )


def historical_points(mode, key, prices, received):
    for point in prices:
        observed = point.get("timestamp")
        if type(observed) is not int or not received - KEEP <= observed <= received:
            continue
        yield (
            mode,
            key,
            observed,
            1,
            received,
            number(point.get("priceMin")),
            number(point.get("offerCount"), allow_zero=True),
            number(point.get("price")),
            None,
            None,
            number(point.get("offerCountMin"), allow_zero=True),
        )


def append(db, rows):
    rows = list(rows)
    if not rows:
        return 0
    pairs = sorted({(row[0], row[1]) for row in rows})
    db.executemany("INSERT OR IGNORE INTO series(mode,item) VALUES(?,?)", pairs)
    if len(pairs) == 1:
        ids = {pairs[0]: db.execute("SELECT id FROM series WHERE mode=? AND item=?", pairs[0]).fetchone()[0]}
    else:
        ids = {(mode, item): key for key, mode, item in db.execute("SELECT id,mode,item FROM series")}
    before = db.total_changes
    db.executemany(
        "INSERT INTO samples VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
        ((ids[mode, key], *values) for mode, key, *values in rows),
    )
    return db.total_changes - before


def prune(db, now):
    cutoff = now - KEEP
    # Keep cleanup transactions short even if the updater missed several days.
    # This work runs before ingestion and never commits a partial snapshot.
    while True:
        removed = db.execute(
            "DELETE FROM samples WHERE (series_id,observed,source) IN "
            "(SELECT series_id,observed,source FROM samples INDEXED BY retention WHERE observed<? LIMIT 2048)",
            (cutoff,),
        ).rowcount
        db.commit()
        if removed < 2048:
            break
    db.execute("DELETE FROM scans WHERE received<?", (cutoff,))
    db.execute("DELETE FROM polled WHERE last_ms<?", (cutoff,))
    db.commit()


def capacity(path):
    free = shutil.disk_usage(path.parent).free
    used = path.stat().st_size if path.is_file() else 0
    # SQLite's rollback journal and a generation under construction must fit
    # without consuming the reserve for the OS and other services.
    room = free - used - BUILD_RESERVE
    return {
        "freeBytes": free,
        "archiveBytes": used,
        "reserveBytes": MIN_FREE,
        "canPublish": room >= MIN_FREE and used <= MAX_BYTES,
        "canBackfill": room >= MIN_FREE + GIB and used < BACKFILL_STOP,
    }


def require_space(path):
    status = capacity(path)
    if not status["canPublish"]:
        raise OSError("Insufficient space for a safe market update")
    return status


@contextmanager
def writer(path: Path, *, max_bytes=MAX_BYTES):
    with closing(sqlite3.connect(path.resolve().as_uri(), timeout=20, uri=True)) as db:
        page = db.execute("PRAGMA page_size").fetchone()[0]
        limit = max_bytes // page
        if db.execute(f"PRAGMA max_page_count={limit}").fetchone()[0] != limit:
            raise OSError("Market database exceeds page budget")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA journal_mode=DELETE")
        db.execute("PRAGMA cache_size=-65536")
        db.executescript(SCHEMA)
        with db:
            yield db


def record(path, packages, received):
    require_space(path)
    with writer(path) as db:
        prune(db, received)
        counts = {}
        rows = 0
        for mode in MODES:
            data = packages[mode]["data"]
            items = data["items"]
            rows += len(items)
            counts[mode] = (
                append(db, snapshot_points(mode, items, received)) if data["fleaMarket"]["enabled"] else 0
            )
        db.execute("INSERT OR IGNORE INTO scans VALUES(?,?,?)", (received, rows, sum(counts.values())))
    return counts


def pending(path, packages, now, limit):
    """Rotate through eligible item histories, oldest check first, with bounded retries."""
    with writer(path) as db:
        checked = {(m, i): (t, ok) for m, i, t, ok in db.execute("SELECT * FROM polled")}
    queue = []
    for mode in MODES:
        data = packages[mode]["data"]
        if not data["fleaMarket"]["enabled"]:
            continue
        for key, row in data["items"].items():
            if "noFlea" in row.get("types", ()) or not (row.get("lastLowPrice") or row.get("avg24hPrice")):
                continue
            previous, ok = checked.get((mode, key), (0, True))
            if now - previous >= (DAY if ok else 3_600_000):
                queue.append((previous, key, mode))
    return [(mode, key) for _, key, mode in sorted(queue)[:limit]]


def store_histories(path, batch, received):
    with writer(path) as db:
        count = 0
        for mode, item, data in batch:
            if data is not None:
                count += append(db, historical_points(mode, item, data, received))
            db.execute(
                "INSERT OR REPLACE INTO polled VALUES(?,?,?,?)", (mode, item, received, int(data is not None))
            )
    return count


class Archive:
    """Request-local reads, pinned to the publication cutoff and bounded to one item at a time."""

    def __init__(self, path, cutoff):
        self.cutoff = cutoff
        self.db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
        self.db.execute("PRAGMA query_only=ON")

    def close(self):
        self.db.close()

    def recent_lows(self, mode):
        """The historical endpoint has its own observation timestamps, independent of item metadata."""
        return self.db.execute(
            "SELECT series.item, max(observed), low, offers FROM samples JOIN series ON series.id=series_id "
            "WHERE series.mode=? AND source=1 AND low>0 AND observed BETWEEN ? AND ? AND received<=? "
            "GROUP BY series_id",
            (mode, self.cutoff - 7 * DAY, self.cutoff, self.cutoff),
        )

    def rows(self, mode, item, since=None):
        start = max(self.cutoff - KEEP, millis(since) if since else 0)
        return self.db.execute(
            "SELECT observed,source,low,offers,mean,low24,high24,offers_min,received FROM samples "
            "WHERE series_id=(SELECT id FROM series WHERE mode=? AND item=?) AND observed BETWEEN ? AND ? AND received<=? ORDER BY observed,source",
            (mode, item, start, self.cutoff, self.cutoff),
        ).fetchall()

    def points(self, mode, item, since=None):
        start = max(self.cutoff - KEEP, millis(since) if since else 0)
        raw = self.db.execute(
            "SELECT observed,source,low,offers FROM samples WHERE series_id=(SELECT id FROM series WHERE mode=? AND item=?) "
            "AND observed BETWEEN ? AND ? AND received<=? AND low IS NOT NULL ORDER BY observed,source",
            (mode, item, start, self.cutoff, self.cutoff),
        ).fetchall()
        # Keep the independent upstream series intact in storage. For the existing
        # two-hour analysis, prefer finer snapshot lows and only fill empty buckets
        # with the source's historical minima. Never count an average as a low.
        direct = {ts // BUCKET for ts, source, low, _ in raw if not source and low}
        return tuple(
            PublishedPriceHistoryPoint(item, "flea", iso(ts), low, None, offers)
            for ts, source, low, offers in raw
            if low and (not source or ts // BUCKET not in direct)
        )

    def detail(self, mode, key, days):
        return {
            "itemId": key,
            "mode": mode,
            "days": days,
            "asOf": iso(self.cutoff),
            "points": [
                {
                    "observedAt": iso(ts),
                    "receivedAt": iso(seen),
                    "source": "prices" if src else "items",
                    "lowRUB": low,
                    "offerCount": offers,
                    "avg24hRUB": None if src else mean,
                    "priceRUB": mean if src else None,
                    "low24hRUB": low24,
                    "high24hRUB": high24,
                    "offerCountMin": minimum,
                }
                for ts, src, low, offers, mean, low24, high24, minimum, seen in self.rows(
                    mode, key, iso(self.cutoff - days * DAY)
                )
            ],
        }
