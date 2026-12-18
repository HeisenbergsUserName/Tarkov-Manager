"""Bounded, event-loop-local FIFO. Queue entries never hold request bodies or client identities."""

import asyncio
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

from tarkov_linux.warm_client import MAX_JOBS
from tarkov_optimizer_cli.loadout_execution import DEFAULT_TIMEOUT_SECONDS, OPTIMIZE_TIMEOUT_SECONDS

MAX_WAITING = 3
CPU_BUDGET = 1.8
# Single-core seconds from the 2026-12-18 mixed workload, before any local observations.
ROOT_WORK = {
    "5447a9cd4bdc2dbd208b4567": 8.71,
    "5bb2475ed4351e00853264e3": 2.63,
    "59d6088586f774275f37482f": 2.01,
    "5644bd2b4bdc2d3b4c8b4572": 4.02,
    "5c488a752e221602b412af63": 0.55,
    "5926bb2186f7744b1c6c6e60": 0.38,
}
WORK = {
    "loadout/preset": 6.5,
    "loadout/sensitivity": 12,
    "loadout/head": 1,
    "market/radar": 3.3,
    "market/price-gap": 3.3,
    "data/search": 0.12,
    "price/route": 0.18,
    "price/sell": 0.18,
    "variants": 0.6,
}


def service_cpu():
    """Cgroup CPU seconds include forked jobs. No process or client details are returned."""
    try:
        group = Path("/proc/self/cgroup").read_text().strip().split("::")[1].lstrip("/")
        path = Path("/sys/fs/cgroup") / group / "cpu.stat"
        return int(path.read_text().splitlines()[0].split()[1]) / 1_000_000
    except (OSError, IndexError, ValueError):
        return None


@dataclass(eq=False)
class Ticket:
    key: tuple
    estimate: float
    limit: float
    entered: float
    started: float | None = None
    consumed: float = 0
    correction: float = 1
    extra: float = 0
    cancelled: bool = False
    changed: asyncio.Event = field(default_factory=asyncio.Event)


class Admission:
    def __init__(self, clock=time.monotonic, usage=service_cpu):
        self.clock = clock
        self.last = clock()
        self.usage = usage
        self.sample = None
        self.capacity = CPU_BUDGET
        self.running = set()
        self.waiting = []
        self.history = OrderedDict()
        self.idle = asyncio.Event()
        self.idle.set()

    def _advance(self):
        now = self.clock()
        # Observe actual CPU delivery only at saturation. A refresh or another
        # service can temporarily leave the solver less than its nominal quota.
        if len(self.running) < MAX_JOBS:
            self.capacity = CPU_BUDGET
            self.sample = None
        elif self.sample is None or now - self.sample[0] >= 0.8:
            used = self.usage()
            if used is not None and self.sample is not None:
                elapsed = now - self.sample[0]
                cores = max(0.9, min(CPU_BUDGET, (used - self.sample[1]) / elapsed))
                self.capacity = 0.35 * self.capacity + 0.65 * cores
            self.sample = (now, used) if used is not None else None
        share = min(1, self.capacity / max(1, len(self.running)))
        for task in self.running:
            task.consumed += (now - self.last) * share
        self.last = now
        return now

    def admit(self, command, args):
        if len(self.waiting) >= MAX_WAITING:
            return None
        now = self._advance()
        root = args.get("root_item_id")
        key = (command, args.get("mode"), root, bool(args.get("query")), bool(args.get("budget_max_rub")))
        work = WORK.get(command, 4.1)
        if command == "loadout/optimize":
            work = ROOT_WORK.get(root, work)
        elif command.startswith("market/") and args.get("query"):
            work = 0.8
        default = OPTIMIZE_TIMEOUT_SECONDS if command == "loadout/optimize" else DEFAULT_TIMEOUT_SECONDS
        limit = min(115, args.get("time_limit_seconds", default) + 1)
        ticket = Ticket(key, self.history.get(key, work), limit, now)
        self.idle.clear()
        if len(self.running) < MAX_JOBS:
            ticket.started = now
            self.running.add(ticket)
        else:
            # The earliest of several nearly simultaneous, similar solves finishes
            # before the average job. Preserve the adjustment after a sibling exits.
            for task in self.running:
                peers = sum(
                    other.key == task.key and abs(other.started - task.started) < 0.6
                    for other in self.running
                )
                # Short jobs had no consistent first-finisher advantage over HTTPS.
                if (
                    task.key[0] == "loadout/optimize"
                    and peers >= 3
                    and task.estimate / (CPU_BUDGET / MAX_JOBS) >= 6
                ):
                    task.correction = 0.94 if task.estimate >= 4 else 0.92
            self.waiting.append(ticket)
        return ticket

    def snapshot(self, ticket):
        now = self._advance()
        if ticket.cancelled:
            return {"state": "cancelled"}
        if ticket.started is not None:
            return {
                "state": "running",
                "elapsed": round(now - ticket.started, 3),
                "waited": round(ticket.started - ticket.entered, 3),
            }
        # Project the next free slot. Each person ahead takes the first available
        # slot and can themselves finish before the original long jobs.
        speed = self.capacity / MAX_JOBS
        free = []
        for job in self.running:
            elapsed = now - job.started
            remaining = (job.estimate * job.correction - job.consumed) / speed + job.extra
            if remaining < -0.8 and elapsed < job.limit:
                # A missed estimate is evidence that this instance is more expensive.
                # Extend its prediction without changing the actual solver deadline.
                extension = min(2, max(1, elapsed * 0.15))
                job.extra += extension - remaining
                remaining = extension
            free.append(max(0.1, min(remaining, job.limit - elapsed)))
        position = self.waiting.index(ticket)
        for ahead in self.waiting[:position]:
            i = free.index(min(free))
            free[i] += min(ahead.limit, ahead.estimate / speed)
        return {
            "state": "waiting",
            "position": position + 1,
            "eta": round(min(free), 3),
            "waited": round(now - ticket.entered, 3),
        }

    def cancel(self, ticket):
        if ticket not in self.waiting:
            return False
        self.waiting.remove(ticket)
        ticket.cancelled = True
        ticket.changed.set()
        for other in self.waiting:
            other.changed.set()
        return True

    def release(self, ticket, completed):
        if ticket.cancelled or self.cancel(ticket):
            return
        now = self._advance()
        self.running.remove(ticket)
        if completed:
            # Limit the influence of one atypical request. Keep aggregates only.
            observed = max(0.05, min(ticket.consumed, ticket.estimate * 3))
            prior = self.history.get(ticket.key, ticket.estimate)
            self.history[ticket.key] = 0.7 * prior + 0.3 * observed
            self.history.move_to_end(ticket.key)
            if len(self.history) > 256:
                self.history.popitem(last=False)
        if self.waiting:
            first = self.waiting.pop(0)
            first.started = now
            self.running.add(first)
            first.changed.set()
            for other in self.waiting:
                other.changed.set()
        if not self.running:
            self.idle.set()
