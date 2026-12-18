"""Linux offline benchmark. Run only in an isolated systemd unit with copied public data."""

import argparse
import gc
import json
import os
import resource
import signal
import time
from pathlib import Path

from ortools.sat.python import cp_model as cp
from tarkov_linux.warm_parent import bind_lifetime, single_thread

from tarkov_server import worker

ITEMS = {
    "M4": "5447a9cd4bdc2dbd208b4567",
    "HK": "5bb2475ed4351e00853264e3",
    "AKM": "59d6088586f774275f37482f",
    "AK74": "5644bd2b4bdc2d3b4c8b4572",
    "MDR": "5c488a752e221602b412af63",
    "MP5": "5926bb2186f7744b1c6c6e60",
}
MIX = "M4 HK AKM MDR M4 AK74 HK MP5 AKM M4".split()
ROOT = Path(__file__).resolve().parent
CLOCK = time.perf_counter
CGROUP = Path("/sys/fs/cgroup") / Path("/proc/self/cgroup").read_text().strip().split("::")[1].lstrip("/")
DEFAULTS = dict(
    mode="pve", recoil_weight_milli=3000, unpriced_policy="off", time_limit_seconds=30, allow_sights=True
)


def dump(**data):
    print(json.dumps(data, separators=(",", ":")), flush=True)


def solve(bank, label, threads):
    stages = []
    memory = []
    original = cp.CpSolver.solve

    def timed(self, *args, **kwargs):
        if threads:
            self.parameters.num_search_workers = threads
        start = CLOCK()
        status = original(self, *args, **kwargs)
        stages.append([self.parameters.num_search_workers, status.name, round(CLOCK() - start, 4)])
        memory.append(int((CGROUP / "memory.current").read_text()))
        return status

    cp.CpSolver.solve = timed
    args = dict(DEFAULTS, root_item_id=ITEMS[label])
    request = {"command": "loadout/optimize", "body": {"locale": "zh-CN", "args": args}}
    raw = json.dumps(worker.execute(request, bank), ensure_ascii=False, separators=(",", ":")).encode()
    doc = json.loads(raw)["result"]
    domain = doc.get("domain") or {}
    sol = domain.get("solution") or {}
    proof = domain.get("proof") or {}
    return dict(
        status=doc["status"],
        valid=bool(sol and domain.get("tree")),
        proof=proof.get("status"),
        all_stages=proof.get("allStagesOptimal"),
        score=sol.get("scoreMicro"),
        cost=sol.get("knownNetCostRUB"),
        diagnostics=[
            d["code"]
            for d in doc.get("diagnostics", [])
            if isinstance(d, dict) and "code" in d and ":" not in d["code"]
        ][:16],
        memory=max(memory, default=0),
        stages=stages,
        cpu=round(time.process_time(), 4),
        rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        bytes=len(raw),
    )


def run(bank, trial, width, threads, labels, fill):
    active = {}
    start = CLOCK()
    submitted = finished = 0
    owner = os.getpid()
    dump(event="start", trial=trial, width=width, threads=threads, count=len(labels), epoch=time.time())
    while active or submitted < len(labels):
        while len(active) < width and (submitted < len(labels) or (fill and finished < len(labels))):
            label = labels[submitted % len(labels)]
            read, write = os.pipe()
            single_thread()
            tic = CLOCK()
            pid = os.fork()
            if not pid:
                try:
                    os.close(read)
                    bind_lifetime(owner)
                    signal.alarm(115)
                    gc.enable()
                    worker.send = lambda **kwargs: None
                    row = solve(bank, label, threads)
                except BaseException as exc:
                    row = dict(status=type(exc).__name__, error=str(exc)[:180], valid=False)
                row["end"] = CLOCK()
                os.write(write, json.dumps(row).encode())
                os._exit(0)
            os.close(write)
            active[pid] = (read, submitted, label, tic)
            submitted += 1
        pid, code = os.waitpid(-1, 0)
        read, index, label, tic = active.pop(pid)
        with os.fdopen(read, "rb") as pipe:
            raw = pipe.read()
        row = json.loads(raw) if raw else dict(status=f"exit-{code}", valid=False)
        end = row.pop("end", CLOCK())
        measured = index < len(labels)
        finished += int(measured)
        dump(
            event="job",
            trial=trial,
            width=width,
            threads=threads,
            measured=measured,
            index=index,
            label=label,
            start=round(tic - start, 5),
            seconds=round(end - tic, 5),
            **row,
        )
        if row.get("error") or code:
            raise RuntimeError(row)
    dump(
        event="done",
        trial=trial,
        seconds=round(CLOCK() - start, 5),
        jobs=submitted,
        peak=int((CGROUP / "memory.peak").read_text()),
        epoch=time.time(),
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("plan", nargs="+", help="label:width:threads:count:mix-or-item")
    opt = parser.parse_args()
    assert ROOT.name.startswith("tarkov-bench-") and CGROUP.name.startswith("tarkov-scale-")
    assert os.geteuid() != 0
    if not 1 <= len(opt.plan) <= 20:
        parser.error("one to twenty blocks")
    for spec in opt.plan:
        trial, width, threads, count, pattern = spec.split(":")
        if not (1 <= int(width) <= 5 and int(threads) in (0, 1) and 1 <= int(count) <= 100):
            parser.error("unsupported concurrency or workload")
    start = CLOCK()
    gc.disable()
    bank = worker.preheat(ROOT / "feed/generation")
    gc.collect()
    gc.freeze()
    dump(
        event="warm",
        seconds=CLOCK() - start,
        snapshot=bank.cutoff,
        defaults=DEFAULTS,
        items=ITEMS,
        cpu_max=(CGROUP / "cpu.max").read_text().strip(),
        memory_max=int((CGROUP / "memory.max").read_text()),
    )
    for spec in opt.plan:
        trial, width, threads, count, pattern = spec.split(":")
        cycle = MIX if pattern == "mix" else pattern.split(",")
        labels = [cycle[i % len(cycle)] for i in range(int(count))]
        run(bank, trial, int(width), int(threads), labels, fill=len(set(labels)) > 1)


if __name__ == "__main__":
    main()
