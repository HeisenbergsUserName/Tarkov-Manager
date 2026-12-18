"""Offline CLI benchmark. No saved results. No tests assume that FEASIBLE is optimal."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3] / "projects" / "cli"
out = ROOT / ".test-runs" / "solver-envelope"
out.mkdir(parents=True, exist_ok=True)


def catalog():
    db = sqlite3.connect((ROOT / "var/tarkov_optimizer.db").as_uri() + "?mode=ro", uri=True)
    graph = {}
    for item, raw in db.execute(
        "SELECT item_id,raw_json FROM catalog_slots JOIN catalog_revisions USING(revision_id) WHERE active=1"
    ):
        row = json.loads(raw)
        graph.setdefault(item, set()).update(set(row["allowedItemIds"]) - set(row["excludedItemIds"]))

    def size(key):
        pending, seen = [key], set()
        count = 0
        while pending:
            nxt = pending.pop()
            if nxt in seen:
                continue
            seen.add(nxt)
            edges = graph.get(nxt, ())
            count += len(edges)
            pending.extend(edges)
        return (count, len(seen))

    rows = sorted(
        (size(k), k)
        for (k,) in db.execute(
            "SELECT DISTINCT item_id FROM catalog_item_types JOIN catalog_revisions USING(revision_id) "
            "WHERE active=1 AND item_type IN ('gun','weapon')"
        )
    )
    presets = dict(
        db.execute(
            "SELECT base_item_id,preset_id FROM catalog_presets JOIN catalog_revisions USING(revision_id) "
            "WHERE active=1 AND is_default=1 ORDER BY preset_id"
        )
    )
    db.close()
    return rows, presets


def run():
    rows, presets = catalog()
    samples = []
    for q in (0.1, 0.5, 0.9, 1):
        samples.append((f"p{int(q * 100)}", rows[round(q * (len(rows) - 1))]))
    big = rows[-1]
    previous = next(row for row in rows if row[1] == "5447a9cd4bdc2dbd208b4567")
    checks = [(name, case, "pve", "optimize", [], 120) for name, case in samples]
    checks.extend(("baseline", previous, mode, "optimize", [], 120) for mode in ("pve", "pvp", "pvps"))
    checks.extend(("largest", big, mode, "optimize", [], 120) for mode in ("pvp", "pvps"))
    checks.extend(
        [
            ("cap", big, "pve", "optimize", ["--budget", "180000"], 120),
            ("zero", big, "pve", "optimize", ["--budget", "0"], 120),
            ("paid", big, "pve", "optimize", ["--include-root"], 120),
            ("repeat", big, "pve", "optimize", [], 120),
            ("tight", big, "pve", "optimize", [], 10),
        ]
    )
    target = next(row for row in reversed(rows) if row[1] in presets)
    checks.extend(
        [
            ("preset", target, "pve", "preset", ["--preset", presets[target[1]]], 120),
            ("sweep", big, "pve", "sensitivity", ["--build-mode", "full", "--axis", "both"], 120),
        ]
    )
    records = []
    for label, ((edges, n), key), mode, task, flags, limit in checks:
        args = [str(ROOT / ".venv/Scripts/tarkov.exe"), "--format", "json", "loadout", task]
        if task == "preset":
            args.append("--root")
        args.extend(
            [
                key,
                "--mode",
                mode,
                *flags,
                "--time-limit-seconds" if task == "sensitivity" else "--time-limit",
                str(limit),
            ]
        )
        t = time.monotonic()
        try:
            proc = subprocess.run(
                args,
                capture_output=True,
                cwd=ROOT,
                creationflags=subprocess.CREATE_NO_WINDOW,
                timeout=limit + 25,
            )
            result = json.loads(proc.stdout) if proc.returncode == 0 else {}
            status = result.get("status") or json.loads(proc.stderr.splitlines()[-1])["error"]["code"]
            meta = result.get("domain", {})
            diag = [r["code"] for r in result.get("diagnostics", [])]
            if result:
                (out / f"{label}-{mode}.json").write_bytes(proc.stdout)
            row = dict(
                case=label,
                mode=mode,
                seconds=round(time.monotonic() - t, 3),
                limit=limit,
                edges=edges,
                items=n,
                status=status,
                partial=result.get("partial"),
                proof=meta.get("proof"),
                points=len(meta.get("points", [])),
                timedOut=any("deadline" in s or "cutoff" in s for s in [status, *diag]),
                modelProven="cp_sat_all_objectives_proven" in diag,
            )
        except subprocess.TimeoutExpired:
            row = dict(case=label, mode=mode, status="wall_timeout", timedOut=True)
        records.append(row)
        print(row, flush=True)
        (out / "summary.json").write_text(json.dumps(dict(roots=len(rows), cases=records), indent=2), encoding="utf8")


if __name__ == "__main__":
    run()
