"""Benchmark the production solver in one frozen PVE snapshot. No writes to the game database."""

from __future__ import annotations

import json
import statistics
import time
from collections import Counter
from pathlib import Path

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.loadout_execution import MonotonicDeadline, NullProgressSink, StopToken
from tarkov_optimizer_cli.loadout_optimize_service import build_optimize_operation_binding
from tarkov_optimizer_cli.loadout_requests import LoadoutConstraints, OptimizeRequest, OptimizeSpec
from tarkov_optimizer_cli.loadout_snapshot import (
    FrozenLoadoutSnapshotGateway,
    SnapshotCapabilityProfile,
    SnapshotSelector,
)
from tarkov_optimizer_cli.loadout_solver_adapter import ProductionSolverAdapter
from tarkov_optimizer_cli.paths import DEFAULT_DATABASE


def main():
    gateway = FrozenLoadoutSnapshotGateway(DatabaseManager(DEFAULT_DATABASE))
    selector = SnapshotSelector("pve", SnapshotCapabilityProfile.OPTIMIZATION, rules_version="loadout-v1")
    snapshot = gateway.freeze(selector)
    binding = build_optimize_operation_binding(ProductionSolverAdapter())
    keys = sorted(row.item_id for row in snapshot.catalog.projection.items if set(row.item_types) & {"gun", "weapon"})
    out = Path(".test-runs/solver-envelope")
    out.mkdir(exist_ok=True, parents=True)
    rows = []
    for i, k in enumerate(keys):
        start = time.perf_counter()
        request = OptimizeRequest(selector, OptimizeSpec(k, LoadoutConstraints(), 3000, "loadout-objective-v1"))
        deadline = MonotonicDeadline.start(120)
        binding.validator.validate(request)
        model = binding.model.build(request, snapshot)
        outcome = binding.solver.solve(
            model, deadline=deadline, stop_token=StopToken(), progress_sink=NullProgressSink()
        )
        result = outcome.status.value
        verified = False
        if outcome.payload is not None:
            canonical = binding.canonical.build(request, snapshot, outcome)
            verified = binding.revalidator.revalidate(request, snapshot, canonical).valid
            assert verified
        codes = {d.code for d in outcome.diagnostics}
        elapsed = round(time.perf_counter() - start, 4)
        rows.append(
            dict(
                index=i,
                elapsed=elapsed,
                status=result,
                verified=verified,
                timeout=deadline.is_expired() or bool(codes & {"search_cutoff_for_revalidation", "deadline_exceeded"}),
                complete=outcome.procurement_complete,
                modelProven="cp_sat_all_objectives_proven" in codes,
                proven=outcome.all_stages_optimal,
                edges=len(model.production_model.candidates),
            )
        )
        if len(rows) % 10 == 0 or i == len(keys) - 1:
            (out / "all-pve.json").write_text(json.dumps(rows, indent=2), encoding="utf8")
            print(len(rows), Counter(row["status"] for row in rows), flush=True)
    gateway.assert_current(snapshot)
    times = sorted(row["elapsed"] for row in rows)
    print("median/p95/max", statistics.median(times), times[int(0.95 * len(times))], times[-1])
    print("cutoff", sum(row["timeout"] for row in rows), "verified", sum(row["verified"] for row in rows))


if __name__ == "__main__":
    main()
