"""Run only against a private Ubuntu candidate. Deliberately disconnect waiting and running requests."""

import gzip
import http.client
import json
import sys
import time
from contextlib import closing
from pathlib import Path

from tarkov_server.public_model import check_database, generation

port, main = map(int, sys.argv[1:3])
state = Path(sys.argv[3]).resolve()
folder = (state / "current").resolve()
catalog = folder / "catalog.db"
initial = generation(catalog)
assert port > 1024 and main > 1 and "tarkov-candidate" in Path(f"/proc/{main}/cgroup").read_text()
assert state.name == "feed" and "tarkov-stage." in str(state)
addr = f"127.0.0.1:{port}"
headers = {
    "Origin": "http://" + addr,
    "X-Requested-With": "XMLHttpRequest",
    "Accept-Encoding": "gzip",
    "Content-Type": "application/json",
}


def children(pid):
    return [int(x) for x in Path(f"/proc/{pid}/task/{pid}/children").read_text().split()]


def wait(predicate, seconds=12):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if predicate():
            return
        time.sleep(0.06)
    raise TimeoutError("Expected worker transition")


def start(path, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=125)
    conn.request(
        "POST" if body is not None else "GET", path, None if body is None else json.dumps(body), headers
    )
    return conn


def call(path, body=None, expected=200):
    with closing(start(path, body)) as conn, conn.getresponse() as reply:
        assert reply.status == expected, (path, reply.status)
        raw = reply.read()
        if reply.getheader("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        if "json" not in reply.getheader("Content-Type"):
            return raw
        return json.loads(raw.splitlines()[-1])


def run(key, **args):
    start_time = time.monotonic()
    reply = call("/api/run/" + key, {"args": args})
    assert "result" in reply, (key, reply.get("error"))
    print(
        key,
        args.get("mode"),
        reply["result"].get("status", "ok"),
        round(time.monotonic() - start_time, 2),
        flush=True,
    )
    return reply


assert b'data-runtime="server"' in call("/")
assert call("/health")["ready"]
assert len(call("/api/bootstrap")["commands"]) == 10
ch = call("/api/choices")
assert ch["headProtection"]["status"] == ch["headAudio"]["status"] == "ok"
assert ch["defaultPresets"] and not ch.keys() & {"saved", "profiles", "buildPolicies"}
root = "5447a9cd4bdc2dbd208b4567"
preset = next(p for p in ch["defaultPresets"] if p["rootId"] == root)
small = min(
    (row for row in ch["items"] if row["buildRoot"] and row["partIndexes"]),
    key=lambda row: len(row["partIndexes"]),
)["id"]
assert call("/api/catalog/presets?root=" + root)["presets"]
assert call("/api/catalog/preset-slots?root=" + root + "&mode=pve")["slots"]
(master,) = children(main)
for action in (
    "jobs",
    "jobs/p/output",
    "jobs/p/cancel",
    "shutdown",
    "uploads",
    "loadout/item-state",
    "run/profile/set",
    "run/profile/list",
    "run/loadout/save",
    "run/loadout/export",
    "run/data/disable",
    "run/data/enable",
    "run/db/backup",
    "run/db/restore",
    "run/data/refresh/catalog",
    "run/data/refresh/economy",
    "run/data/import-legacy",
    "run/result/show",
    "run/result/export",
    "run/market/save",
    "run/loadout/substitute",
    "solve",
):
    call("/api/" + action, {}, 404)
for key in (
    "profile_id",
    "profile_revision_id",
    "export_json",
    "export_markdown",
    "save_key",
    "db",
    "output",
    "save",
    "source_url",
):
    call("/api/run/market/radar", {"args": {"mode": "pve", key: "reject"}}, 400)
call("/api/variants", {"seed": ["not-a-result", "invalid"]}, 400)
assert not children(master)
print("restricted inputs rejected before computation", flush=True)
request = {"args": {"mode": "pve", "root_item_id": root}}
conn = start("/api/run/loadout/optimize", request)
response = conn.getresponse()
wait(lambda: len(children(master)) == 1)
(pid,) = children(master)
info = {
    k: v.strip()
    for k, v in (s.split(":", 1) for s in Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines()[1:])
}
shared = sum(int(info[k].split()[0]) for k in ("Shared_Clean", "Shared_Dirty"))
assert shared > 16384
others = [start("/api/run/loadout/optimize", request) for _ in range(4)]
streams = [other.getresponse() for other in others]
assert all(stream.status == 200 for stream in streams)
wait(lambda: len(children(master)) == 5)
assert call("/health")["active"] == 5
queued = [
    start("/api/run/data/search", {"args": {"query": "water"}, "progressId": str(i) * 32}) for i in range(3)
]
pending = [item.getresponse() for item in queued]
assert call("/health")["waiting"] == 3
started = time.monotonic()
assert call("/api/run/loadout/optimize", request, 503)["error"]["code"] == "capacity_full"
assert time.monotonic() - started < 2
pending[1].close()
queued[1].close()
wait(lambda: call("/health")["waiting"] == 2)
assert call("/api/queue/cancel", {"progressId": "2" * 32}) == {"cancelled": True}
pending[2].read()
queued[2].close()
assert call("/health")["waiting"] == 1
response.close()
conn.close()
messages = [json.loads(line) for line in gzip.decompress(pending[0].read()).splitlines()]
queued[0].close()
assert messages[0]["queue"]["state"] == "waiting" and messages[-2]["queue"]["state"] == "running"
assert "result" in messages[-1] and not call("/health")["waiting"]
wait(lambda: len(children(master)) == 4 and call("/health")["active"] == 4)
assert pid not in children(master)
run("data/search", query="water", limit=10)
assert len(children(master)) == 4
for other, stream in zip(others, streams, strict=True):
    stream.close()
    other.close()
wait(lambda: not children(master) and not call("/health")["busy"])
print("fork shared KiB", shared, "busy and disconnect OK", flush=True)
item = "590a3efd86f77437d351a25b"
run("data/search", query="water", limit=10)
for mode in ("pve", "pvp", "pvps"):
    assert call("/api/market/history?item=" + item + "&mode=" + mode)["mode"] == mode
    for command in ("price/route", "price/sell"):
        snap = run(command, mode=mode, item_id=item)["result"]
        assert snap["context"]["mode"] == mode
    results = run(
        "market/radar",
        mode=mode,
        query=item,
        basis="robust_history",
        history_days=30,
        min_confidence="unavailable",
    )
    assert results["result"]["result"]["mode"] == mode
    wait(lambda: not children(master))
assert run("market/radar", mode="pve")["result"]["result"]["rowCount"] > 1000
for key, args in [("optimize", {}), ("preset", {"preset_id": preset["id"]})]:
    solved = run("loadout/" + key, mode="pve", root_item_id=root, time_limit_seconds=45, **args)
    assert solved["markdown"]["short"]
    if solved.get("seed"):
        base = {"seed": solved["seed"]}
        out = call("/api/variants", base)
        assert "variants" in out, out.get("error")
        if out.get("previews"):
            choice = next(iter(out["previews"].values()))
            assert (
                call("/api/variants/select", dict(base, choice=choice))["variants"]["key"]
                != out["variants"]["original"]
            )
            call("/api/variants/select", dict(base, choice=[choice[0], "invalid"]), 400)
        print("preview", key, len(out["previews"]), flush=True)
for blocked in (
    {"axis": "budget"},
    {"axis": "both"},
    {"build_mode": "incremental"},
    {"budget_max_rub": 1},
    {"preset_id": preset["id"]},
):
    call("/api/run/loadout/sensitivity", {"args": {"mode": "pve", "root_item_id": small, **blocked}}, 400)
solved = run("loadout/sensitivity", mode="pve", root_item_id=small, time_limit_seconds=40)
domain = solved["result"]["domain"]
assert domain["buildMode"] == "full" and {p["axis"] for p in domain["points"]} == {"recoil_weight"}
print("analysis weight", domain.get("terminalState"), len(domain["points"]))
assert children(main) == [master] and not children(master)
check_database(catalog, initial)
assert generation(catalog) == initial
print("same warm parent, no remaining child, database unchanged")
