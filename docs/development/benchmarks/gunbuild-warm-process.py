"""Offline Linux performance experiment. Only public fixtures, no HTTP listeners or live service changes.

Run in the private benchmark directory containing case.json. Requires the trial
virtual environment and its public, version-pinned release. The benchmark
driver emulates a browser. The separate parent never receives a request body.
"""

import gc
import json
import os
import resource
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# The cold-release experiment uses the old one-shot worker API.
LIVE = Path(os.environ["GUNBUILD_COLD_REF"]).resolve()
MODES = ("pve", "pvp", "pvps")
PARTS = os.getenv("BENCH_PUBLIC_PARTS") == "1"
now = time.monotonic
sys.path[:0] = [str(LIVE), str(LIVE / "src")]


def rss():
    line = next(
        r
        for r in Path("/proc/self/status").read_text().splitlines()
        if r.startswith("VmRSS:")
    )
    return round(int(line.split()[1]) / 1024, 1)


def defaults(mode):
    from tarkov_optimizer_webui.choices import MAGAZINE_CATEGORY

    return {
        "mode": mode,
        "root_item_id": json.loads(Path("case.json").read_bytes())[mode],
        "unpriced_policy": "off",
        "excluded_category_ids": [MAGAZINE_CATEGORY],
        "excluded_item_ids": json.loads((LIVE / "default-blocked.json").read_bytes()),
        "allow_sights": False,
        "recoil_weight_milli": 3000,
        "time_limit_seconds": 30,
    }


def argv(args, db):
    import worker

    assert args.keys() <= worker.FIELDS
    return worker.command_registry()["loadout/optimize"].argv(
        db, args, "zh-CN", lambda _: None
    )


def compute(req, db, kind, bank):
    import worker

    worker.DB = db
    args = req["args"]
    command = argv(args, db)
    if "seed" not in req:
        worker.calculate(args, command)
        return
    from tarkov_optimizer_webui import equivalents as eq

    stats = {"hit": False}
    if kind in ("S", "M", "P"):
        # Bench-only dependency substitution in the disposable child.
        # Keep the production prepare(), validation and search routines.
        snap, request, template = bank[args["mode"]]
        original = eq.OptimizeModelBuilder.build

        def freeze(self, selector):
            assert selector == snap.selector
            return snap

        def build(self, incoming, snapshot):
            if kind == "M" and incoming == request and snapshot is snap:
                stats["hit"] = True
                return template
            return original(self, incoming, snapshot)

        eq.FrozenLoadoutSnapshotGateway.freeze = freeze
        eq.OptimizeModelBuilder.build = build
        if kind == "P":
            from tarkov_optimizer_cli import loadout_optimize_service as service

            def public_rows(snapshot, item_ids):
                assert snapshot is snap and not snapshot.economy.profile
                return tuple(template[k] for k in sorted(item_ids)), ()

            service._procurement_projection = public_rows
    before = eq.prepare

    def timed(*a):
        start = now()
        result = before(*a)
        stats["prepare_ms"] = round((now() - start) * 1000, 1)
        return result

    eq.prepare = timed
    worker.variants(command, req["seed"], req.get("choice"))
    stats["peak_mib"] = round(
        resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1
    )
    print(json.dumps(stats), flush=True)


def master(control, db):
    gc.disable()
    start = now()
    import worker
    from tarkov_optimizer_webui import equivalents as eq

    ready = {"imports_ms": round((now() - start) * 1000), "import_mib": rss()}
    snapshots = {}
    t = now()
    for mode in MODES:
        parsed = eq.build_parser().parse_args(argv(defaults(mode), db))
        eq._normalize_context_options(parsed)
        req = eq.optimize_request_from_namespace(parsed)
        snap = eq.FrozenLoadoutSnapshotGateway(worker.DatabaseManager(db)).freeze(
            req.snapshot
        )
        assert snap.selector == req.snapshot and snap.economy.profile is None
        snapshots[mode] = (snap, req)
        gc.collect()
    ready.update(snapshot_ms=round((now() - t) * 1000), snapshot_mib=rss())
    t = now()
    # Neither variant is populated on demand. P indexes public facts, without
    # applying any request-specific constraints. M is an exact-match ceiling.
    if PARTS:
        from tarkov_optimizer_cli import loadout_optimize_service as service

        bank = {}
        for m, (s, q) in snapshots.items():
            keys = {
                child
                for row in s.catalog.projection.items
                for slot in row.slots
                for child in slot.allowed_item_ids
            }
            rows, availability = service._procurement_projection(s, keys)
            assert not availability
            bank[m] = (s, q, {row.item_id: row for row in rows})
            gc.collect()
        ready["indexed"] = sum(len(data[2]) for data in bank.values())
    else:
        bank = {
            m: (s, q, eq.OptimizeModelBuilder().build(q, s))
            for m, (s, q) in snapshots.items()
        }
    del snapshots
    gc.collect()
    gc.freeze()
    ready.update(
        template_ms=round((now() - t) * 1000),
        template_mib=rss(),
        threads=len(os.listdir("/proc/self/task")),
    )
    assert ready["threads"] == 1
    control.sendall(json.dumps(ready).encode())
    while True:
        label, fds, _, _ = socket.recv_fds(control, 1, 1)
        if not label:
            break
        assert len(fds) == 1 and label in (b"I", b"S", b"M", b"P")
        assert len(os.listdir("/proc/self/task")) == 1
        pid = os.fork()
        if pid == 0:
            control.close()
            gc.enable()
            os.dup2(fds[0], 1)
            with os.fdopen(fds[0], "rb") as channel:
                payload = json.loads(channel.readline())
            # A child's writes must not be visible to the next child.
            assert "marker" not in bank
            bank["marker"] = payload.pop("marker")
            compute(payload, db, label.decode(), bank)
            sys.stdout.flush()
            os._exit(0)
        os.close(fds[0])
        _, status = os.waitpid(pid, 0)
        assert "marker" not in bank and len(bank) == 3
        control.sendall(json.dumps([status, rss()]).encode())


def driver(db):
    driver_sock, parent_sock = socket.socketpair()
    parent = os.fork()
    if parent == 0:
        driver_sock.close()
        try:
            master(parent_sock, db)
        except BaseException:  # noqa: BLE001 - never unwind a fork into the driver's cleanup
            import traceback

            traceback.print_exc()
            os._exit(1)
        os._exit(0)
    parent_sock.close()
    driver_sock.settimeout(90)
    try:
        print("preheat", json.loads(driver_sock.recv(2000)), flush=True)

        def cold(payload):
            start = now()
            p = subprocess.run(
                [sys.executable, "-B", __file__, "cold", str(db)],
                input=json.dumps(payload).encode(),
                stdout=subprocess.PIPE,
                timeout=65,
                check=True,
            )
            return round((now() - start) * 1000, 1), p.stdout.splitlines()

        def warm(payload, kind):
            start = now()
            sender, receiver = socket.socketpair()
            with sender, receiver:
                sender.settimeout(45)
                socket.send_fds(driver_sock, [kind.encode()], [receiver.fileno()])
                receiver.close()
                sender.sendall(
                    json.dumps(dict(payload, marker=os.urandom(12).hex())).encode()
                    + b"\n"
                )
                sender.shutdown(socket.SHUT_WR)
                with sender.makefile("rb") as output:
                    rows = output.read().splitlines()
            status, mem = json.loads(driver_sock.recv(2000))
            assert status == 0
            return round((now() - start) * 1000, 1), rows, mem

        for mode in (*MODES, "custom"):
            args = defaults(mode if mode != "custom" else "pve")
            if mode == "custom":
                args.update(budget_max_rub=2000000000, excluded_item_ids=[])
            _, main = cold({"args": args})
            seed = json.loads(main[-1])["seed"]
            assert seed
            base = {"args": args, "seed": seed}
            _, initial = cold(base)
            result = json.loads(initial[-2])
            choices = list(
                dict.fromkeys(
                    o["key"]
                    for p in result["variants"]["panels"]
                    for o in p["options"]
                    if o["key"] != result["variants"]["key"]
                    and o["key"] in result["previews"]
                )
            )
            assert choices
            for k in choices[:2]:
                payload = dict(base, choice=result["previews"][k])
                ms, control = cold(payload)
                expected = json.loads(control[-2])
                assert expected["variants"]["view"] == payload["choice"]["view"]
                report = {
                    "mode": mode,
                    "cold": ms,
                    "cold_prepare": json.loads(control[-1])["prepare_ms"],
                }
                for kind in ("P",) if PARTS else ("I", "S", "M"):
                    duration, lines, mem = warm(payload, kind)
                    actual, stats = map(json.loads, lines[-2:])
                    assert actual == expected, ("different outputs", mode, kind)
                    assert stats["hit"] == (kind == "M" and mode != "custom")
                    report[kind] = duration
                    report[kind + "_prepare"] = stats["prepare_ms"]
                    report["master_mib"] = mem
                    report[kind + "_peak"] = stats["peak_mib"]
                print("sample", json.dumps(report), flush=True)
    finally:
        driver_sock.close()
        _, status = os.waitpid(parent, 0)
        assert status == 0


if __name__ == "__main__":
    if len(sys.argv) > 1:
        compute(json.load(sys.stdin), Path(sys.argv[2]), "cold", None)
    else:
        with tempfile.TemporaryDirectory(dir="/dev/shm") as tmp:
            db = Path(tmp) / "catalog.db"
            shutil.copyfile(LIVE / "catalog.db", db)
            db.chmod(0o400)
            driver(db)
