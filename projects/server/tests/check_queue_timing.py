"""Exercise a real waiting line with the same HTTP stream consumed by the UI."""

import argparse
import http.client
import json
import os
import secrets
import time
from contextlib import ExitStack
from ipaddress import IPv4Address

ROOTS = {
    "m": "5447a9cd4bdc2dbd208b4567",
    "a": "59d6088586f774275f37482f",
    "h": "5bb2475ed4351e00853264e3",
    "k": "5644bd2b4bdc2d3b4c8b4572",
}


def check(host, pattern, *, tls=False):
    assert len(pattern) == 5
    connect = http.client.HTTPSConnection if tls else http.client.HTTPConnection
    headers = {
        "Origin": ("https://" if tls else "http://") + host,
        "X-Requested-With": "XMLHttpRequest",
        "Content-Type": "application/json",
    }
    with ExitStack() as stack:

        def request(path, args=None):
            client = connect(host, timeout=250)
            stack.callback(client.close)
            data = json.dumps({"args": args, "progressId": secrets.token_hex(16)}) if args else None
            client.request("POST" if args else "GET", path, data, headers)
            return stack.enter_context(client.getresponse())

        def health():
            return json.loads(request("/health").read())

        assert health()["active"] == 0
        probes = []
        before = time.monotonic()
        for item in pattern:
            probes.append(
                request(
                    "/api/run/loadout/optimize",
                    {
                        "root_item_id": ROOTS[item],
                        "mode": "pve",
                        "time_limit_seconds": 40,
                        "allow_sights": True,
                        "unpriced_policy": "off",
                    },
                )
            )
            assert probes[-1].status == 200
        waiting = []
        for position in range(1, 4):
            stream = request("/api/run/data/search", {"query": "water", "limit": 1})
            assert stream.status == 200
            initial = json.loads(stream.readline())["queue"]
            assert initial["position"] == position, initial
            waiting.append((stream, initial))
        h = health()
        assert h["waiting"] == 3 and h["active"] == 5, h
        start = time.monotonic()
        refused = request("/api/run/data/search", {"query": "water"})
        assert refused.status == 503 and json.loads(refused.read())["error"]["code"] == "capacity_full"
        rejection = round(time.monotonic() - start, 3)
        rows = []
        for stream, initial in waiting:
            events = [json.loads(line) for line in stream]
            assert "result" in events[-1], events[-1].keys()
            messages = [e["queue"] for e in events if "queue" in e]
            assert messages[-1]["state"] == "running"
            actual = messages[-1]["waited"]
            last = messages[-2] if len(messages) > 1 else initial
            rows.append(
                {
                    "eta": initial["eta"],
                    "wait": actual,
                    "delta": round(initial["eta"] - actual, 3),
                    "last_delta": round(last["eta"] + last["waited"] - actual, 3),
                    "updates": len(messages),
                }
            )
        results = [json.loads(stream.read().splitlines()[-1])["result"]["status"] for stream in probes]
        assert health()["active"] == 0 and health()["waiting"] == 0
        print(
            json.dumps(
                dict(
                    pattern=pattern,
                    queued=rows,
                    reject_s=rejection,
                    results=results,
                    total=round(time.monotonic() - before, 3),
                )
            ),
            flush=True,
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--public", action="store_true")
    p.add_argument("patterns", nargs="+")
    args = p.parse_args()
    if args.public and args.patterns != ["aaaaa"]:
        p.error("Public smoke test is limited to one short batch")
    for pat in args.patterns:
        host = str(IPv4Address(os.environ["PUBLIC_HOST"])) if args.public else "127.0.0.1:18767"
        check(host, pat, tls=args.public)
