"""Isolated first-solve A/B/C timing on the pre-C release. No visitor data or public listener."""

import gc
import json
import os
import shutil
import socket
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(os.environ["GUNBUILD_COLD_REF"]).resolve()
if not (ROOT / "worker.py").is_file():
    raise SystemExit("GUNBUILD_COLD_REF must point to the pre-C reference release")
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
clock = time.perf_counter


def matches_public_file(db, stamp, snap):
    import worker

    def valid():
        return (
            worker.generation() == stamp
            and not db.stat().st_mode & 0o222
            and not any(
                Path(str(db) + tail).exists() for tail in ("-wal", "-journal", "-shm")
            )
        )

    if not valid():
        return False
    ctx = snap.context
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as con:
        con.execute("BEGIN")
        if con.execute("pragma journal_mode").fetchone() != ("delete",):
            return False
        if con.execute("pragma user_version").fetchone() != (ctx.schema_version,):
            return False
        if con.execute(
            "select revision_id from catalog_revisions where active=1"
        ).fetchall() != [(ctx.catalog_revision,)]:
            return False
        if con.execute(
            "select generation_id,catalog_revision_id from economy_generations where active=1 and mode=?",
            (ctx.mode,),
        ).fetchall() != [(ctx.economy_generation, ctx.catalog_revision)]:
            return False
        if (
            con.execute("select 1 from platform_settings limit 1").fetchone()
            or ctx.profile_revision
        ):
            return False
    return valid()


def instrument(process):
    # Called only after fork. Any instrumentation and request state die with that child.
    def test(payload, bank):
        import tarkov_optimizer_cli.loadout_optimize_service as opt
        import worker
        from tarkov_optimizer_cli.loadout_snapshot import (
            FrozenLoadoutSnapshotGateway as Gateway,
        )
        from tarkov_optimizer_cli.loadout_solver_adapter import ProductionSolverAdapter

        stamp, cache = bank
        path = payload.pop("experiment")
        public = cache[payload["args"]["mode"]]
        snap = public.snapshot
        counters = {"freeze": [], "build": [], "search": [], "drift": [], "detail": []}
        freeze = Gateway.freeze
        build = opt.OptimizeModelBuilder.build
        check = Gateway.assert_current

        def timed(name, fn):
            start = clock()
            try:
                return fn()
            finally:
                counters[name].append(round(1000 * (clock() - start), 2))

        def load(self, selector):
            assert selector == snap.selector
            if path == "A" or counters["freeze"]:
                return timed("freeze", lambda: freeze(self, selector))
            return timed("freeze", lambda: snap)

        def project(self, request, snapshot):
            builder = self if path == "A" else opt.OptimizeModelBuilder(public)
            return timed("build", lambda: build(builder, request, snapshot))

        def verify(self, snapshot):
            def verify_now():
                if path != "C":
                    return check(self, snapshot)
                if snapshot is not snap or not matches_public_file(
                    worker.DB, stamp, snapshot
                ):
                    raise ValueError("changed public snapshot")
                assert not matches_public_file(worker.DB, (*stamp[:-1], -1), snapshot)

            return timed("drift", verify_now)

        Gateway.freeze = load
        Gateway.assert_current = verify
        opt.OptimizeModelBuilder.build = project

        def wrap(target, key, name):
            orig = getattr(target, key)

            def measured(*a, **kw):
                return timed(name, lambda: orig(*a, **kw))

            setattr(target, key, measured)

        wrap(ProductionSolverAdapter, "solve_full", "search")
        wrap(worker, "details", "detail")
        process(payload, bank)
        print(json.dumps(counters), flush=True)

    return test


def master(control):
    import warm_parent
    import worker

    worker.process = instrument(worker.process)
    warm_parent.main(control)


def exchange(sock, payload):
    t = clock()
    client, child = socket.socketpair()
    lease, monitor = socket.socketpair()
    with client, child, lease, monitor:
        client.settimeout(55)
        lease.settimeout(10)
        socket.send_fds(sock, [b"F"], [child.fileno(), monitor.fileno()])
        child.close()
        monitor.close()
        client.sendall(json.dumps(payload).encode())
        client.shutdown(socket.SHUT_WR)
        with client.makefile("rb") as f:
            lines = f.read().splitlines()
        assert lease.recv(1) == b"Y", "benchmark worker failed"
    wall = round((clock() - t) * 1000, 2)
    data, counts = map(json.loads, lines[-2:])
    assert data.get("seed") and data["result"]["status"] in ("OPTIMAL", "FEASIBLE")
    assert len(counts["freeze"]) == (1 if payload["experiment"] == "C" else 2)
    assert len(counts["build"]) == 2 and counts["search"] and len(counts["drift"]) == 1
    seed = data["seed"]["result"]
    seed.pop("elapsedMs", None)
    return data, {
        "wall_ms": wall,
        "initial_read": counts["freeze"][0],
        "build": counts["build"][0],
        "solve": round(sum(counts["search"]), 2),
        "rebuild": counts["build"][1],
        "final_read": counts["drift"][0],
        "details": round(sum(counts["detail"]), 2),
        "status": seed["status"],
    }


def scale_cases():
    """Match the public scale benchmark's three input-size percentiles."""
    with closing(
        sqlite3.connect((ROOT / "catalog.db").as_uri() + "?mode=ro", uri=True)
    ) as db:
        graph = {}
        for key, raw in db.execute("select item_id,raw_json from catalog_slots"):
            slot = json.loads(raw)
            graph.setdefault(key, set()).update(
                set(slot["allowedItemIds"]) - set(slot["excludedItemIds"])
            )
        roots = [
            key
            for (key,) in db.execute(
                "select distinct item_id from catalog_item_types where item_type in ('gun','weapon')"
            )
            if graph.get(key)
        ]

    def size(key):
        seen, todo, edges = set(), [key], 0
        while todo:
            node = todo.pop()
            if node not in seen:
                seen.add(node)
                children = graph.get(node, ())
                todo.extend(children)
                edges += len(children)
        return edges, len(seen)

    samples = sorted((size(root), root) for root in roots)
    return {
        f"p{q}": samples[round((len(samples) - 1) * q / 100)][1] for q in (10, 50, 90)
    }


def bench(control):
    from tarkov_optimizer_webui.choices import MAGAZINE_CATEGORY

    ids = json.loads(Path("case.json").read_bytes())
    defaults = json.loads((ROOT / "default-blocked.json").read_bytes())
    cases = [
        ("pve", "ABC"),
        ("pvp", "BCA"),
        ("pvps", "CAB"),
        ("custom", "CBA"),
        ("repeat", "CBA"),
    ]
    scale = scale_cases() if "--scale" in sys.argv else {}
    if scale:
        cases = [("p10", "ABC"), ("p50", "BCA"), ("p90", "CAB")]
    for case, order in cases:
        mode = case if case in ids else "pve"
        args = {
            "mode": mode,
            "root_item_id": scale.get(case, ids[mode]),
            "excluded_item_ids": defaults,
            "excluded_category_ids": [MAGAZINE_CATEGORY],
            "allow_sights": False,
            "unpriced_policy": "off",
            "time_limit_seconds": 30,
            "recoil_weight_milli": 3000,
        }
        if case == "custom":
            args.update(excluded_item_ids=[], budget_max_rub=2000000000)
        outputs = {}
        for variant in order:
            data, metrics = exchange(control, {"args": args, "experiment": variant})
            outputs[variant] = data
            print(json.dumps(dict(case=case, path=variant, **metrics)), flush=True)
        a = outputs["A"]
        for variant in ("B", "C"):
            other = outputs[variant]
            same = other == a
            domain_equal = (
                other["seed"]["result"]["domain"] == a["seed"]["result"]["domain"]
            )
            print(
                json.dumps(
                    {
                        "check": case,
                        "path": variant,
                        "exact": same,
                        "domain_equal": domain_equal,
                        "markdown_equal": other["markdown"] == a["markdown"],
                    }
                ),
                flush=True,
            )
            assert domain_equal and other["markdown"] == a["markdown"]
        del outputs
        gc.collect()


def run():
    with tempfile.TemporaryDirectory(dir="/dev/shm") as tmp:
        db = Path(tmp) / "catalog.db"
        shutil.copyfile(ROOT / "catalog.db", db)
        db.chmod(0o400)
        os.environ["GUNBUILD_DB"] = str(db)
        client, broker = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        pid = os.fork()
        if pid == 0:
            client.close()
            try:
                master(broker)
            finally:
                os._exit(0 if sys.exc_info()[0] is None else 1)
        broker.close()
        try:
            client.settimeout(90)
            assert client.recv(1) == b"R"
            print(json.dumps({"ready": True, "release": ROOT.name}), flush=True)
            bench(client)
        finally:
            client.close()
            _, status = os.waitpid(pid, 0)
            assert status == 0
        assert db.read_bytes() == (ROOT / "catalog.db").read_bytes()
        print("PASS", flush=True)


if __name__ == "__main__":
    run()
