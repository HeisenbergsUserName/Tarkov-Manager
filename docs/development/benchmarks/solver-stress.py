"""Controlled offline stress fixtures. Expected optima use independent per-group upper bounds."""

from __future__ import annotations

import json
import random
import sys
import time
from pathlib import Path

from tarkov_optimizer_cli.loadout_execution import MonotonicDeadline, StopToken
from tarkov_optimizer_cli.loadout_model import CapacityLimit, CapacityUse, project_reachable_model
from tarkov_optimizer_cli.loadout_solver_adapter import ProductionSolverAdapter
from tarkov_optimizer_cli.loadout_solver_port import ProductionSolveConstraints
from tarkov_optimizer_cli.loadout_validation import ProjectedSlot

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "projects/cli/tests"))
from test_loadout_production_solver import _catalog, _item, _procurement


def case(groups: int, width: int, conflicts: bool = False, seconds: int = 10) -> dict[str, object]:
    start = time.perf_counter()
    randomizer = random.Random(20261214)
    keys = [f"g{i}-v{j}" for i in range(groups) for j in range(width)]
    slots = tuple(ProjectedSlot(f"s{i}", True, tuple(keys[i * width : (i + 1) * width]), ()) for i in range(groups))
    items = [_item("root", slots=slots)]
    procurement = []
    for index, key in enumerate(keys):
        j = index % width
        targets = tuple(sorted(set(randomizer.sample(keys, 14)) - {key})) if conflicts and j < width - 1 else ()
        items.append(_item(key, ergonomics=width - j, item_conflicts=targets))
        procurement.append(_procurement(key, j + 1, capacity=(CapacityUse("shared", 1),) if j == 0 else ()))
    model = project_reachable_model(
        _catalog(tuple(items)),
        "root",
        tuple(procurement),
        capacity_limits=(CapacityLimit("shared", groups // 2),),
        item_graph=True,
    )
    projected = time.perf_counter()
    result = ProductionSolverAdapter().solve_full(
        model,
        recoil_weight_milli=0,
        constraints=ProductionSolveConstraints(),
        deadline=MonotonicDeadline.start(seconds),
        stop_token=StopToken(),
    )
    if not conflicts:
        # Each group can contribute at most width - 1, plus at most one shared bonus.
        assert result.optimality_proven and result.solution is not None
        assert result.solution.score_micro == 1000 * (groups * (width - 1) + groups // 2)
        assert result.solution.known_net_cost_rub == groups * 2 - groups // 2
    return dict(
        groups=groups,
        options=width,
        conflicts=conflicts,
        seconds=seconds,
        projection=round(projected - start, 4),
        solve=round(time.perf_counter() - projected, 4),
        status=result.status.value,
        cutoff=any("cutoff" in code or "deadline" in code for code in result.diagnostics),
        proven=result.optimality_proven,
    )


if __name__ == "__main__":
    out = Path(".test-runs/solver-envelope")
    out.mkdir(parents=True, exist_ok=True)
    samples = []
    for args in [
        (20, 24, False, 10),
        (50, 30, False, 10),
        (120, 40, False, 10),
        (50, 14, True, 10),
        (80, 16, True, 10),
    ]:
        row = case(*args)
        print(row, flush=True)
        samples.append(row)
    (out / "stress.json").write_text(json.dumps(samples, indent=2), encoding="utf8")
    repeat = [case(50, 14, True, 120), case(80, 16, True, 120)]
    (out / "stress-120.json").write_text(json.dumps(repeat, indent=2), encoding="utf8")
