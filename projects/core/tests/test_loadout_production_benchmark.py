from __future__ import annotations

import io
import json
import time
from pathlib import Path
from typing import Any, cast

from tarkov_optimizer_cli.catalog_publisher import CatalogRevisionPublisher, stage_catalog
from tarkov_optimizer_cli.cli import run
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_publisher import EconomyGenerationPublisher
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.head_taxonomy_contract import HEAD_TAXONOMY_ROLES
from tarkov_optimizer_cli.loadout_catalog_repository import LoadoutCatalogRepository
from tarkov_optimizer_cli.loadout_execution import MonotonicDeadline, StopToken
from tarkov_optimizer_cli.loadout_model import (
    ProcurementChoice,
    ProcurementSourceKind,
    ProjectedItemProcurement,
    project_reachable_model,
)
from tarkov_optimizer_cli.loadout_solver_adapter import ProductionSolverAdapter
from tarkov_optimizer_cli.loadout_solver_port import ProductionSolveConstraints, ProductionSolveStatus
from tarkov_optimizer_cli.migrations import SCHEMA_VERSION

FIXTURE = Path(__file__).parent / "fixtures" / "t12-production-solver-benchmark.json"


def _configuration() -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(FIXTURE.read_text(encoding="utf-8")))


def _published_payload(slot_count: int, candidates_per_slot: int) -> dict[str, object]:
    slots: list[dict[str, object]] = []
    items: list[dict[str, object]] = []
    for slot_index in range(slot_count):
        item_ids = [f"part-{slot_index:02d}-{candidate_index:02d}" for candidate_index in range(candidates_per_slot)]
        slots.append(
            {
                "slotId": f"slot-{slot_index:02d}",
                "required": True,
                "allowedItemIds": item_ids,
                "excludedItemIds": [],
            }
        )
        for candidate_index, item_id in enumerate(item_ids):
            items.append(
                {
                    "itemId": item_id,
                    "width": 1,
                    "height": 1,
                    "stackMaxSize": 1,
                    "texts": {"en": {"name": item_id}},
                    "scaledAttributes": {
                        "ergonomics": (candidates_per_slot - candidate_index) * 1000,
                        "recoil": 0,
                    },
                }
            )
    items.append(
        {
            "itemId": "benchmark-root",
            "types": ["weapon"],
            "width": 1,
            "height": 1,
            "stackMaxSize": 1,
            "texts": {"en": {"name": "Benchmark root"}},
            "scaledAttributes": {"ergonomics": 50_000, "recoil": 0},
            "slots": slots,
        }
    )
    return {
        "revisionId": "t12-benchmark-catalog",
        "categoryConflictsComplete": True,
        "slotConflictsComplete": True,
        "loadoutAttributesComplete": True,
        "attributeScale": 1000,
        "categories": [],
        "items": items,
    }


def run_published_catalog_benchmark(tmp_path: Path) -> dict[str, int | float | str]:
    config = _configuration()
    slot_count = int(config["slotCount"])
    candidates_per_slot = int(config["candidatesPerSlot"])
    database = DatabaseManager(tmp_path / "t12-benchmark.sqlite3")
    database.initialize()
    CatalogRevisionPublisher(database).publish(stage_catalog(_published_payload(slot_count, candidates_per_slot)))
    context = ComputationContext(
        SCHEMA_VERSION,
        "pve",
        "t12-benchmark-catalog",
        "benchmark-economy",
        None,
        "loadout-v1",
        (("disabledItemsRevision", 0),),
    )
    catalog = LoadoutCatalogRepository(database).load(context).projection
    procurement = tuple(
        ProjectedItemProcurement(
            item.item_id,
            (
                ProcurementChoice(
                    f"choice-{item.item_id}",
                    f"batch-{item.item_id}",
                    ProcurementSourceKind.ROUTE,
                    f"route-{item.item_id}",
                    f"supply-{item.item_id}",
                    10_000,
                ),
            ),
            True,
        )
        for item in catalog.items
        if item.item_id != "benchmark-root"
    )

    projection_started = time.perf_counter()
    model = project_reachable_model(catalog, "benchmark-root", procurement)
    projection_ms = (time.perf_counter() - projection_started) * 1000
    solve_started = time.perf_counter()
    result = ProductionSolverAdapter().solve_full(
        model,
        recoil_weight_milli=3_000,
        constraints=ProductionSolveConstraints(),
        deadline=MonotonicDeadline.start(10),
        stop_token=StopToken(),
    )
    solve_ms = (time.perf_counter() - solve_started) * 1000

    assert len(model.slots) == slot_count
    assert len(model.candidates) == int(config["expectedReachableCandidateCount"])
    assert result.status is ProductionSolveStatus.OPTIMAL
    assert result.solution is not None
    assert result.solution.selected_item_ids == tuple(f"part-{slot_index:02d}-00" for slot_index in range(slot_count))
    assert result.explored_nodes <= int(config["maximumExploredNodes"])
    assert projection_ms <= int(config["maximumProjectionMs"])
    assert solve_ms <= int(config["maximumSolveMs"])
    return {
        "fixtureId": str(config["fixtureId"]),
        "publishedItemCount": slot_count * candidates_per_slot + 1,
        "slotCount": len(model.slots),
        "reachableCandidateCount": len(model.candidates),
        "exploredNodes": result.explored_nodes,
        "projectionMs": round(projection_ms, 3),
        "solveMs": round(solve_ms, 3),
        "status": result.status.value,
    }


def test_published_catalog_projection_and_solver_meet_local_threshold(tmp_path: Path) -> None:
    metrics = run_published_catalog_benchmark(tmp_path)
    assert metrics["status"] == "OPTIMAL"


def _m3_command_payload() -> dict[str, object]:
    command_slot_count = 4
    payload = _published_payload(command_slot_count, 8)
    items = cast(list[dict[str, object]], payload["items"])
    root = next(row for row in items if row["itemId"] == "benchmark-root")
    for item in items:
        if item is not root:
            item["types"] = ["mod"]
    items.extend(
        [
            {
                "itemId": "benchmark-preset",
                "width": 1,
                "height": 1,
                "stackMaxSize": 1,
                "texts": {"en": {"name": "Benchmark preset"}},
                "scaledAttributes": {},
            },
            {
                "itemId": "benchmark-helmet",
                "width": 1,
                "height": 1,
                "stackMaxSize": 1,
                "texts": {"en": {"name": "Benchmark helmet"}},
                "categoryIds": ["role-helmet"],
                "scaledAttributes": {},
            },
        ]
    )
    payload["presetsComplete"] = True
    payload["categories"] = [{"categoryId": f"role-{role}"} for role in HEAD_TAXONOMY_ROLES]
    payload["headTaxonomy"] = {
        "taxonomyVersion": "head-v1",
        "complete": True,
        "roles": [{"role": role, "categoryId": f"role-{role}"} for role in HEAD_TAXONOMY_ROLES],
    }
    payload["presets"] = [
        {
            "presetId": "benchmark-preset",
            "baseItemId": "benchmark-root",
            "isDefault": True,
            "contents": [
                {"itemId": "benchmark-root", "quantity": 1},
                *[{"itemId": f"part-{slot_index:02d}-00", "quantity": 1} for slot_index in range(command_slot_count)],
            ],
        }
    ]
    return payload


def _benchmark_command(database: Path, arguments: list[str]) -> tuple[float, dict[str, object]]:
    stdout, stderr = io.StringIO(), io.StringIO()
    started = time.perf_counter()
    code = run(
        ["--format", "json", "--db", str(database), *arguments],
        stdout=stdout,
        stderr=stderr,
    )
    elapsed = time.perf_counter() - started
    error_lines = stderr.getvalue().splitlines()
    assert code == 0, error_lines[-1] if error_lines else "command failed without stderr"
    return elapsed, cast(dict[str, object], json.loads(stdout.getvalue()))


def run_m3_published_catalog_command_benchmark(tmp_path: Path) -> dict[str, object]:
    database_path = tmp_path / "m3-command-benchmark.sqlite3"
    database = DatabaseManager(database_path)
    database.initialize()
    payload = _m3_command_payload()
    CatalogRevisionPublisher(database).publish(stage_catalog(payload))
    item_ids = [str(row["itemId"]) for row in cast(list[dict[str, object]], payload["items"])]
    EconomyGenerationPublisher(database).publish(
        {
            "generationId": "m3-command-economy",
            "catalogRevisionId": "t12-benchmark-catalog",
            "mode": "pve",
            "sourceFetchedAt": "2026-09-29T00:00:00Z",
            "quotes": [
                {"itemId": item_id, "source": "flea", "unitPriceRUB": 10_000 + index}
                for index, item_id in enumerate(item_ids)
                if item_id != "benchmark-root"
            ],
        }
    )

    optimize_seconds, optimize = _benchmark_command(
        database_path,
        ["loadout", "optimize", "benchmark-root", "--mode", "pve", "--root-owned", "--time-limit", "30"],
    )
    preset_seconds, preset = _benchmark_command(
        database_path,
        [
            "loadout",
            "preset",
            "--root",
            "benchmark-root",
            "--preset",
            "benchmark-preset",
            "--mode",
            "pve",
            "--time-limit",
            "30",
        ],
    )
    head_seconds, head = _benchmark_command(
        database_path,
        ["loadout", "head", "benchmark-helmet", "--mode", "pve", "--time-limit", "30"],
    )
    sensitivity_seconds, sensitivity = _benchmark_command(
        database_path,
        [
            "loadout",
            "sensitivity",
            "benchmark-root",
            "--mode",
            "pve",
            "--build-mode",
            "full",
            "--axis",
            "budget",
            "--budget-boundary-count",
            "1",
            "--time-limit-seconds",
            "30",
        ],
    )

    return {
        "publishedItemCount": len(item_ids),
        "slotCount": 4,
        "candidatesPerSlot": 8,
        "optimizeSeconds": round(optimize_seconds, 6),
        "presetSeconds": round(preset_seconds, 6),
        "headSeconds": round(head_seconds, 6),
        "sensitivitySeconds": round(sensitivity_seconds, 6),
        "optimizeStatus": optimize["status"],
        "presetStatus": preset["status"],
        "headCompatible": cast(dict[str, object], head["domain"])["compatible"],
        "sensitivityContract": cast(dict[str, object], sensitivity["domain"])["contract"],
    }


def test_m3_published_catalog_commands_meet_local_threshold(tmp_path: Path) -> None:
    metrics = run_m3_published_catalog_command_benchmark(tmp_path)
    for field in ("optimizeSeconds", "presetSeconds", "headSeconds", "sensitivitySeconds"):
        elapsed = metrics[field]
        assert isinstance(elapsed, (int, float))
        assert elapsed < 30
    assert metrics["optimizeStatus"] == metrics["presetStatus"] == "OPTIMAL"
    assert metrics["headCompatible"] is True
    assert metrics["sensitivityContract"] == "loadout.sensitivity.v1"


def test_headless_results_roundtrip_with_the_shared_data_store(tmp_path: Path) -> None:
    path = tmp_path / "standalone.db"
    db = DatabaseManager(path)
    db.initialize()
    catalog = _m3_command_payload()
    items = cast(list[dict[str, object]], catalog["items"])
    CatalogRevisionPublisher(db).publish(stage_catalog(catalog))
    EconomyGenerationPublisher(db).publish(
        {
            "generationId": "public-fixture",
            "catalogRevisionId": "t12-benchmark-catalog",
            "mode": "pve",
            "sourceFetchedAt": "2026-09-29T00:00:00Z",
            "quotes": [
                {"itemId": item["itemId"], "source": "flea", "unitPriceRUB": 2000 + i} for i, item in enumerate(items)
            ],
        }
    )
    for name, args in (
        ("direct", ["optimize", "benchmark-root"]),
        ("preset", ["preset", "--root", "benchmark-root", "--preset", "benchmark-preset"]),
        ("scan", ["sensitivity", "benchmark-root", "--axis", "weight", "--build-mode", "full"]),
    ):
        _, solved = _benchmark_command(path, ["loadout", *args, "--mode", "pve"])
        assert solved["status"] in {"FEASIBLE", "OPTIMAL"}
        ticket = tmp_path / (name + ".input.json")
        ticket.write_text(json.dumps(solved), encoding="utf8")
        for ext in ("md", "json"):
            for brief in (True, False):
                dest = tmp_path / f"{name}-{brief}.{ext}"
                export = ["loadout", "export", "--input", str(ticket), "--output", str(dest)]
                _benchmark_command(path, [*export, "--brief"] if brief else export)
                if ext == "json":
                    view = json.loads(dest.read_bytes())
                    assert "domain" in view
                    assert ("resultDigest" in view) == (not brief)
                else:
                    assert "benchmark-root" in dest.read_text("utf8") or "Benchmark root" in dest.read_text("utf8")
        save = ["loadout", "save", "--input", str(ticket)]
        if name == "scan":
            points = cast(dict[str, Any], solved["domain"])["points"]
            assert len(points) == 201 and all(point["approved"] for point in points)
            save.extend(["--point", "recoil_weight:0"])
        _, saved = _benchmark_command(path, save)
        identity = cast(dict[str, Any], saved["persistence"])["resultId"]
        _, opened = _benchmark_command(path, ["result", "show", identity])
        assert cast(dict[str, Any], opened["summary"])["resultId"] == identity
