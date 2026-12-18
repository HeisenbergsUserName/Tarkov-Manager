"""Validate isolated solver runs and export per-job measurements. No credentials or user traffic."""

import argparse
import csv
import json
import math
import statistics
from collections import Counter, defaultdict
from pathlib import Path


def read(path):
    with path.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file]


def stats(values):
    ordered = sorted(values)
    return {
        "n": len(ordered),
        "mean": round(statistics.mean(ordered), 5),
        "p50": round(statistics.median(ordered), 5),
        "p95": ordered[math.ceil(0.95 * len(ordered)) - 1],
        "max": ordered[-1],
    }


def summarize(rows):
    wall = [row["seconds"] for row in rows]
    groups = defaultdict(list)
    for row in rows:
        groups[row["label"]].append(row["seconds"])
    blocks = {row["trial"] for row in rows}
    elapsed = sum(
        max(row["start"] + row["seconds"] for row in rows if row["trial"] == block) for block in blocks
    )
    return {
        "worker_s": stats(wall),
        "cp_sat_s": stats([row["sat_s"] for row in rows]),
        "cpu_s": stats([row["cpu"] for row in rows]),
        "valid": sum(row["valid"] for row in rows),
        "statuses": dict(Counter(row["status"] for row in rows)),
        "same_score_cost": sum(row["match"] for row in rows),
        "over_30s": sum(t > 30 for t in wall),
        "per_minute": round(60 * len(rows) / elapsed, 3),
        "by_item_s": {name: stats(vals) for name, vals in groups.items()},
        "sampled_mib": round(max(r["memory"] for r in rows) / 2**20, 1) or None,
    }


def process(data, dest):
    dest.mkdir(parents=True, exist_ok=True)
    warm = [item for item in data if item["event"] == "warm"]
    assert len({r["snapshot"] for r in warm}) == 1
    assert all(r["defaults"] == warm[0]["defaults"] and r["items"] == warm[0]["items"] for r in warm)
    assert all(r["cpu_max"] == "180000 100000" and r["memory_max"] == 1500 * 2**20 for r in warm)
    starts = {r["trial"]: r for r in data if r["event"] == "start"}
    done = {r["trial"]: r for r in data if r["event"] == "done"}
    assert starts.keys() == done.keys(), "truncated run"
    samples = []
    reference = {}
    for row in data:
        if row["event"] != "job":
            continue
        assert row["threads"] == starts[row["trial"]]["threads"]
        assert row["width"] == starts[row["trial"]]["width"]
        if row["threads"]:
            assert all(t == 1 for t, _, _ in row["stages"])
        pair = row["score"], row["cost"]
        if row["trial"] == "stock":
            assert row["valid"] and row["status"] == "OPTIMAL"
            assert reference.setdefault(row["label"], pair) == pair
        fields = (
            "trial",
            "index",
            "measured",
            "width",
            "threads",
            "label",
            "start",
            "seconds",
            "cpu",
            "status",
            "valid",
            "proof",
            "all_stages",
            "score",
            "cost",
            "rss",
        )
        sample = {key: row[key] for key in fields}
        sample["match"] = pair == reference[row["label"]]
        sample["sat_s"] = round(sum(t for _, _, t in row["stages"]), 4)
        sample["memory"] = row.get("memory", 0)
        sample["stages"] = " ".join(f"{t}/{s}/{v}" for t, s, v in row["stages"])
        sample["solver_diagnostics"] = " ".join(d for d in row["diagnostics"] if ":" not in d)
        samples.append(sample)
    blocks = {}
    conditions = defaultdict(list)
    mix = Counter(M4=3, HK=2, AKM=2, AK74=1, MP5=1, MDR=1)
    for name, start in starts.items():
        all_jobs = [s for s in samples if s["trial"] == name]
        measured = [s for s in all_jobs if s["measured"]]
        assert len(all_jobs) == done[name]["jobs"]
        assert sorted(s["index"] for s in measured) == list(range(start["count"]))
        assert all(s["start"] + s["seconds"] <= done[name]["seconds"] + 0.002 for s in all_jobs)
        if not name.startswith("smoke"):
            assert Counter(s["label"] for s in measured) == {
                k: v * len(measured) // 10 for k, v in mix.items()
            }
        blocks[name] = {"start": start, "end": done[name], "observed": summarize(measured)}
        key = name[:-1] if name.startswith("mix") and name[-1] in "ab" else name
        conditions[key].extend(measured)
    results = {k: summarize(rows) for k, rows in conditions.items()}
    if "mix3" in results:
        for key in ("mix3", "mix4", "mix5"):
            assert results[key]["worker_s"]["n"] == 60
    with (dest / "samples.csv").open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(samples[0]))
        writer.writeheader()
        writer.writerows(samples)
    with (dest / "summary.json").open("w", encoding="utf-8") as file:
        json.dump({"warmup": warm, "conditions": results, "blocks": blocks}, file, indent=2)
    for name, item in results.items():
        print(
            name,
            item["worker_s"],
            item["statuses"],
            item["same_score_cost"],
            item["per_minute"],
            "cpu",
            item["cpu_s"]["mean"],
            "sat",
            item["cp_sat_s"]["mean"],
            item["cp_sat_s"]["p95"],
            "mib",
            item["sampled_mib"],
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dest", type=Path)
    parser.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args()
    process([row for path in args.files for row in read(path)], args.dest)
