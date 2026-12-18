"""Private, bounded, allowlisted request metadata. Never queue a request object."""

import asyncio
import sqlite3
import time
from collections import deque
from contextlib import closing
from ipaddress import ip_address
from pathlib import Path

from aiohttp import web

ACTION = web.RequestKey("action", str)
OUTCOME = web.RequestKey("outcome", str)
STREAMING = web.RequestKey("streaming", bool)
ACTIONS = frozenset(
    {
        "home",
        "asset",
        "catalog",
        "solve",
        "variants",
        "replace",
        "other",
        "market",
        "preset",
        "sensitivity",
        "head",
        "route",
        "sell",
        "search",
        "history",
    }
)
OUTCOMES = {"ok", "error", "rejected", "timeout", "busy", "disconnected"}
RETENTION = 30 * 86400


class Usage:
    def __init__(self, path):
        self.path = path
        self.pending = deque(maxlen=8192)
        self.dropped = 0
        self.next_cleanup = 0
        self.next_sample = 0
        self.previous = {}

    @web.middleware
    async def capture(self, request, handler):
        start = time.monotonic()
        # Direct HTTP listener. Never trust client-provided forwarding headers.
        peer = request.transport.get_extra_info("peername") if request.transport else None
        status = 500
        outcome = "error"
        try:
            response = await handler(request)
            status = response.status
            outcome = request.get(OUTCOME, "ok")
            return response
        except web.HTTPException as exc:
            status = exc.status
            outcome = request.get(OUTCOME, "rejected" if status < 500 else "error")
            raise
        except (asyncio.CancelledError, ConnectionError):
            status = 200 if request.get(STREAMING) else 499
            outcome = "disconnected"
            raise
        finally:
            if peer:
                ip = ip_address(peer[0])
                if not ip.is_loopback:
                    self.record(str(ip), request.get(ACTION), status, outcome, start)

    def record(self, ip, action, status, outcome, start):
        if len(self.pending) == self.pending.maxlen:
            self.dropped += 1
        self.pending.append(
            (
                int(time.time()),
                ip,
                action if action in ACTIONS else "other",
                status,
                outcome if outcome in OUTCOMES else "error",
                round((time.monotonic() - start) * 1000),
            )
        )

    @staticmethod
    def counters():
        source = Path("/proc/net/dev")
        if not source.exists():
            return {}
        readings = {}
        for line in source.read_text().splitlines()[2:]:
            name, data = line.split(":", 1)
            values = data.split()
            if name.strip() != "lo":
                readings[name.strip()] = (int(values[0]), int(values[8]))
        return readings

    def sample(self, db, now):
        snapshot = self.counters()
        for name, (rx, tx) in snapshot.items():
            if name in self.previous:
                old_rx, old_tx = self.previous[name]
                db.execute(
                    "INSERT INTO traffic VALUES (?,?,?,?)",
                    (now, name, max(0, rx - old_rx), max(0, tx - old_tx)),
                )
        self.previous = snapshot
        self.next_sample = now + 60

    def write(self, rows, dropped, initialize=False):
        now = int(time.time())
        with closing(sqlite3.connect(self.path, timeout=2)) as db, db:
            if initialize:
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS access (
                        ts INTEGER NOT NULL, ip TEXT NOT NULL, action TEXT NOT NULL,
                        status INTEGER NOT NULL, outcome TEXT NOT NULL, ms INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS by_time ON access(ts);
                    CREATE TABLE IF NOT EXISTS traffic (
                        ts INTEGER NOT NULL, interface TEXT NOT NULL, rx INTEGER NOT NULL, tx INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS traffic_time ON traffic(ts);
                    CREATE TABLE IF NOT EXISTS health (id INTEGER PRIMARY KEY, dropped INTEGER NOT NULL);
                    INSERT OR IGNORE INTO health VALUES(1,0);
                """)
            db.execute("PRAGMA secure_delete=ON")
            page = db.execute("PRAGMA page_size").fetchone()[0]
            limit = 256 * 1024**2 // page
            db.execute(f"PRAGMA max_page_count={limit}")
            if now >= self.next_cleanup:
                db.execute("DELETE FROM access WHERE ts < ?", (now - RETENTION + 3600,))
                db.execute("DELETE FROM traffic WHERE ts < ?", (now - RETENTION + 3600,))
            if now >= self.next_sample:
                self.sample(db, now)
            size = db.execute("PRAGMA page_count").fetchone()[0]
            if size >= limit * 0.90 and db.execute("PRAGMA freelist_count").fetchone()[0] < limit * 0.05:
                db.execute(
                    "DELETE FROM access WHERE rowid IN (SELECT rowid FROM access ORDER BY rowid LIMIT 50000)"
                )
            db.executemany("INSERT INTO access VALUES (?,?,?,?,?,?)", rows)
            if dropped:
                db.execute("UPDATE health SET dropped=dropped+? WHERE id=1", (dropped,))
        if now >= self.next_cleanup:
            self.next_cleanup = now + 3600

    async def flush(self):
        if not self.pending and not self.dropped and time.time() < min(self.next_cleanup, self.next_sample):
            return
        rows = list(self.pending)
        self.pending.clear()
        dropped, self.dropped = self.dropped, 0
        try:
            await asyncio.to_thread(self.write, rows, dropped)
        except (sqlite3.Error, OSError):
            # Keep the site usable while storage is unavailable, account for losses on recovery.
            self.dropped += len(rows) + dropped

    async def lifecycle(self, app):
        # Hold the WAL open as the service user while administrators run read-only reports.
        anchor = sqlite3.connect(self.path)
        anchor.execute("PRAGMA journal_mode=WAL")
        await asyncio.to_thread(self.write, [], 0, True)
        stop = asyncio.Event()

        async def writer():
            while not stop.is_set():
                try:
                    await asyncio.wait_for(stop.wait(), timeout=1)
                except TimeoutError:
                    pass
                await self.flush()

        task = asyncio.create_task(writer())
        try:
            yield
        finally:
            stop.set()
            await task
            await self.flush()
            anchor.close()
