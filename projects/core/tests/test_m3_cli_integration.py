from __future__ import annotations

import copy
import io
import json
from pathlib import Path
from typing import Any

import pytest

from tarkov_optimizer_cli.catalog_publisher import CatalogRevisionPublisher, stage_catalog
from tarkov_optimizer_cli.cli import run
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_publisher import EconomyGenerationPublisher
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.head_taxonomy_contract import HEAD_TAXONOMY_ROLES
from tarkov_optimizer_cli.loadout_optimize_service import _materialize
from tarkov_optimizer_cli.loadout_production import materialize_solver_solution, project_production_model
from tarkov_optimizer_cli.loadout_requests import (
    AttributeConstraint,
    LoadoutConstraints,
    OptimizeRequest,
    OptimizeSpec,
    PresetSpec,
    RootProcurementPolicy,
)
from tarkov_optimizer_cli.loadout_snapshot import (
    FrozenLoadoutSnapshotGateway,
    SnapshotCapabilityProfile,
    SnapshotSelector,
)
from tarkov_optimizer_cli.settings import SettingsService


def _catalog() -> dict[str, object]:
    categories = [{"categoryId": f"role-{role}"} for role in HEAD_TAXONOMY_ROLES]
    categories.append({"categoryId": "weapon-part"})
    categories.append({"categoryId": "upgrade-only"})
    return {
        "revisionId": "m3-cli-catalog",
        "presetsComplete": True,
        "categoryConflictsComplete": True,
        "slotConflictsComplete": True,
        "loadoutAttributesComplete": True,
        "attributeScale": 1000,
        "categories": categories,
        "headTaxonomy": {
            "taxonomyVersion": "head-v1",
            "complete": True,
            "roles": [{"role": role, "categoryId": f"role-{role}"} for role in HEAD_TAXONOMY_ROLES],
        },
        "items": [
            {
                "itemId": "gun",
                "width": 2,
                "height": 1,
                "stackMaxSize": 1,
                "texts": {"en": {"name": "Integration Gun"}},
                "types": ["weapon"],
                "scaledAttributes": {"ergonomics": 50_000, "recoil": 100_000},
                "slots": [
                    {
                        "slotId": "mod",
                        "required": True,
                        "allowedItemIds": ["part-a", "part-b"],
                        "excludedItemIds": [],
                    }
                ],
            },
            {
                "itemId": "part-a",
                "width": 1,
                "height": 1,
                "stackMaxSize": 1,
                "texts": {"en": {"name": "Baseline Part"}},
                "types": ["mod"],
                "categoryIds": ["weapon-part"],
                "scaledAttributes": {"ergonomics": 1_000, "recoil": -1_000},
            },
            {
                "itemId": "part-b",
                "width": 1,
                "height": 1,
                "stackMaxSize": 1,
                "texts": {"en": {"name": "Upgrade Part"}},
                "types": ["mod"],
                "categoryIds": ["upgrade-only", "weapon-part"],
                "scaledAttributes": {"ergonomics": 5_000, "recoil": -5_000},
            },
            {
                "itemId": "preset-default",
                "width": 2,
                "height": 1,
                "stackMaxSize": 1,
                "texts": {"en": {"name": "Default Preset Bundle"}},
                "scaledAttributes": {},
            },
            {
                "itemId": "helmet",
                "width": 2,
                "height": 2,
                "stackMaxSize": 1,
                "texts": {"en": {"name": "Integration Helmet"}},
                "categoryIds": ["role-helmet"],
                "scaledAttributes": {},
            },
        ],
        "presets": [
            {
                "presetId": "preset-default",
                "baseItemId": "gun",
                "isDefault": True,
                "contents": [
                    {"itemId": "gun", "quantity": 1},
                    {"itemId": "part-a", "quantity": 1},
                ],
            }
        ],
    }


def _economy(*, root_price: int | None = None) -> dict[str, object]:
    return {
        "generationId": "m3-cli-economy",
        "catalogRevisionId": "m3-cli-catalog",
        "mode": "pve",
        "sourceFetchedAt": "2026-09-29T00:00:00Z",
        "quotes": [
            {"itemId": "part-a", "source": "flea", "unitPriceRUB": 10_000},
            {"itemId": "part-b", "source": "flea", "unitPriceRUB": 20_000},
            {"itemId": "preset-default", "source": "flea", "unitPriceRUB": 25_000},
            *([{"itemId": "gun", "source": "flea", "unitPriceRUB": root_price}] if root_price is not None else []),
        ],
        "traderSellOffers": [
            {
                "offerId": "sell-part-a",
                "itemId": "part-a",
                "traderId": "mechanic",
                "priceRUB": 4_000,
                "originalPrice": 4_000,
                "currency": "RUB",
                "legal": True,
                "missingReason": None,
                "unavailableReason": None,
            }
        ],
    }


def _published_database(path: Path, *, root_price: int | None = None) -> None:
    manager = DatabaseManager(path)
    manager.initialize()
    CatalogRevisionPublisher(manager).publish(stage_catalog(_catalog()))
    EconomyGenerationPublisher(manager).publish(_economy(root_price=root_price))


def _run(database: Path, arguments: list[str]) -> tuple[int, dict[str, Any], list[dict[str, Any]]]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    code = run(
        ["--format", "json", "--db", str(database), *arguments],
        stdout=stdout,
        stderr=stderr,
    )
    payload = {} if not stdout.getvalue() else json.loads(stdout.getvalue())
    events = [json.loads(line) for line in stderr.getvalue().splitlines() if line]
    return code, payload, events


def _act(database: Path, result: dict[str, Any], action: str, *args: str) -> dict[str, Any]:
    source = database.with_suffix(".input.json")
    source.write_text(json.dumps(result), encoding="utf-8")
    code, data, errors = _run(database, ["loadout", action, "--input", str(source), *args])
    assert code == 0, errors
    return data


def test_result_actions_reject_bad_input_and_do_not_recompute(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tarkov_optimizer_cli.loadout_solver_adapter import ProductionSolverAdapter

    database = tmp_path / "after.sqlite3"
    _published_database(database)
    command = ["loadout", "optimize", "gun", "--mode", "pve", "--root-owned"]
    for flag in ("--save", "--export-json", "--export-markdown"):
        assert _run(database, [*command, flag, "old"])[0] == 2
    code, result, _ = _run(database, command)
    assert code == 0 and not result["persistence"]["saved"]
    monkeypatch.setattr(ProductionSolverAdapter, "solve_full", lambda *_a, **_k: pytest.fail("unexpected solve"))
    invalid = tmp_path / "edited.json"
    invalid.write_text(json.dumps({**result, "elapsedMs": -1}), encoding="utf-8")
    assert _run(database, ["loadout", "save", "--input", str(invalid)])[0] == 2
    exported = tmp_path / "build.json"
    _act(database, result, "export", "--output", str(exported))
    short_json = tmp_path / "compact.json"
    _act(database, result, "export", "--output", str(short_json), "--brief")
    doc = json.loads(short_json.read_bytes())
    assert doc == {
        "domain": {"tree": result["domain"]["tree"], "storage": {"nodes": result["domain"]["storage"]["nodes"]}}
    }
    assert _run(database, ["loadout", "save", "--input", str(short_json)])[0] == 2
    short_md = tmp_path / "compact.md"
    _act(database, result, "export", "--output", str(short_md), "--brief")
    text = short_md.read_text(encoding="utf8")
    assert "Integration Gun" in text and "Upgrade Part" in text
    assert not any(word in text for word in ("方案 1", "目录版本", "经济版本", "后坐力修正", "₽", "part-b", "PVE"))
    source = ["loadout", "export", "--input", str(exported), "--output", str(exported)]
    assert _run(database, source)[0] != 0
    assert json.loads(exported.read_bytes())["domain"] == result["domain"]
    assert _run(database, ["result", "list", "--module", "loadout"])[1]["count"] == 0
    monkeypatch.setattr("sys.stdin", io.StringIO(exported.read_text(encoding="utf-8")))
    code, receipt, _ = _run(database, ["loadout", "save", "--input", "-"])
    assert code == 0 and receipt["persistence"]["saved"]
    SettingsService(DatabaseManager(database)).set_loadout_items(("part-b",), disabled=True)
    assert _run(database, ["loadout", "save", "--input", str(exported)])[0] != 0


def test_all_six_cli_commands_and_result_lifecycle_use_published_facts(tmp_path: Path) -> None:
    database = tmp_path / "m3.sqlite3"
    export = tmp_path / "optimized.json"
    preset_export = tmp_path / "preset.md"
    result_export = tmp_path / "result.json"
    _published_database(database)

    head_code, head, head_progress = _run(database, ["loadout", "head", "helmet", "--mode", "pve"])
    assert head_code == 0
    assert head["domain"]["compatible"] is True
    assert head_progress[-1]["phaseCode"] == "complete"

    optimize_code, optimized, optimize_progress = _run(
        database,
        [
            "loadout",
            "optimize",
            "gun",
            "--root-owned",
            "--mode",
            "pve",
        ],
    )
    assert optimize_code == 0
    assert optimized["domain"]["solution"]["selectedItemIds"] == ["part-b"]
    assert optimized["persistence"]["saved"] is False
    _act(database, optimized, "export", "--output", str(export))
    assert _run(database, ["result", "list", "--module", "loadout"])[1]["count"] == 0
    result_id = _act(database, optimized, "save")["persistence"]["resultId"]
    assert _act(database, optimized, "save")["persistence"]["resultId"] == result_id
    assert export.exists()
    exported_optimized = json.loads(export.read_text(encoding="utf-8"))
    assert exported_optimized["elapsedMs"] == optimized["elapsedMs"]
    assert optimize_progress[-1]["phaseCode"] == "complete"

    preset_code, preset, _ = _run(
        database,
        [
            "loadout",
            "preset",
            "--root",
            "gun",
            "--preset",
            "preset-default",
            "--mode",
            "pve",
        ],
    )
    assert preset_code == 0
    assert preset["domain"]["baseline"]["presetId"] == "preset-default"
    assert not preset["persistence"]["saved"]
    _act(database, preset, "export", "--output", str(preset_export))
    assert _act(database, preset, "save")["persistence"]["saved"]
    assert preset_export.exists()

    reprice_code, repriced, reprice_errors = _run(
        database,
        [
            "loadout",
            "reprice",
            "--result",
            result_id,
            "--mode",
            "pve",
        ],
    )
    assert reprice_code == 0, json.dumps(reprice_errors[-1], ensure_ascii=False)
    assert repriced["domain"]["sourceResultId"] == result_id
    assert _act(database, repriced, "save")["persistence"]["parentResultId"] == result_id

    substitute_code, substituted, _ = _run(
        database,
        [
            "loadout",
            "substitute",
            "--result",
            result_id,
            "--target-path",
            "gun/mod:part-b@0",
            "--candidate",
            "part-a",
            "--apply",
            "part-a",
            "--mode",
            "pve",
        ],
    )
    assert substitute_code == 0
    assert substituted["domain"]["substituteCandidates"][0]["selectable"] is True
    assert substituted["domain"]["appliedCandidateId"] == "part-a"
    assert _act(database, substituted, "save")["persistence"]["parentResultId"] == result_id

    sensitivity_code, sensitivity, sensitivity_progress = _run(
        database,
        [
            "loadout",
            "sensitivity",
            "gun",
            "--mode",
            "pve",
            "--build-mode",
            "full",
            "--axis",
            "budget",
            "--budget-boundary-count",
            "1",
            "--required-category",
            "upgrade-only",
            "--time-limit-seconds",
            "10",
        ],
    )
    assert sensitivity_code == 0
    assert sensitivity["domain"]["contract"] == "loadout.sensitivity.v1"
    approved = [row for row in sensitivity["domain"]["points"] if row.get("approved")]
    assert approved
    assert all(
        "part-b" in row["pointPayload"]["solution"]["selectedItemIds"]
        for row in approved
        if row.get("pointPayload") is not None
    )
    assert _act(database, sensitivity, "save")["persistence"]["saved"] is True
    assert sensitivity_progress[-1]["event"] == "progress"

    list_code, listed, _ = _run(database, ["result", "list", "--module", "loadout"])
    show_code, shown, _ = _run(database, ["result", "show", result_id])
    export_code, exported, _ = _run(
        database,
        [
            "result",
            "export",
            result_id,
            "--export-format",
            "json",
            "--output",
            str(result_export),
        ],
    )
    assert list_code == show_code == export_code == 0
    assert listed["count"] == 4
    selected = next(row for row in approved if row["selectable"])
    point = f"{selected['axis']}:{selected['pointIndex']}"
    saved_point = _act(database, sensitivity, "save", "--point", point)
    point_id = saved_point["persistence"]["resultId"]
    point_view = _run(database, ["result", "show", point_id])[1]["result"]["payload"]["domain"]
    assert point_view["sensitivitySelection"]["solutionId"] == selected["solutionId"]
    assert shown["summary"]["resultId"] == result_id
    assert exported["export"]["fileName"] == result_export.name
    assert result_export.exists()


def test_optimize_enforces_both_ergonomics_bounds(tmp_path: Path) -> None:
    database = tmp_path / "ergonomics-bounds.sqlite3"
    _published_database(database)
    code, optimized, errors = _run(
        database,
        [
            "loadout",
            "optimize",
            "gun",
            "--root-owned",
            "--mode",
            "pve",
            "--min-attribute",
            "ergonomics=51000",
            "--max-attribute",
            "ergonomics=51000",
        ],
    )
    assert code == 0, errors
    assert optimized["domain"]["tree"]["actualCostRUB"] == 10_000
    assert {node["itemId"] for node in optimized["domain"]["storage"]["nodes"]} == {"gun", "part-a"}


def test_preset_warns_about_missing_subtrees_and_keeps_valid_locks(tmp_path: Path) -> None:
    database = tmp_path / "subtree-warning.sqlite3"
    _published_database(database)
    args = ["loadout", "preset", "--root", "gun", "--preset", "preset-default", "--mode", "pve"]
    for path in ("root/mod", "root"):
        code, locked, _ = _run(database, [*args, "--lock-subtree", path])
        assert code == 0 and "loadout_subtree_lock_ignored" not in locked["warnings"]
        assert locked["domain"]["solution"]["selectedItemIds"] == ["part-a"]
    mixed = [*args, "--lock-subtree", "root/z", "--lock-subtree", "root/mod", "--lock-subtree", "root/a"]
    code, result, events = _run(database, mixed)
    assert code == 0 and events[-1]["phaseCode"] == "complete"
    assert result["domain"]["solution"]["selectedItemIds"] == ["part-a"]
    assert result["warnings"].count("loadout_subtree_lock_ignored") == 1
    assert {"code": "loadout_subtree_lock_ignored", "parameters": {"paths": ["root/a", "root/z"]}} in (
        result["diagnostics"]
    )
    for locale, label in (("en", "Warning:"), ("zh-CN", "警告")):
        stdout, stderr = io.StringIO(), io.StringIO()
        code = run(["--locale", locale, "--db", str(database), *mixed], stdout=stdout, stderr=stderr)
        assert code == 0
        warning = next(line for line in stderr.getvalue().splitlines() if line.startswith(label))
        assert "--lock-subtree" in warning and "root/a" in warning and "root/z" in warning
        assert "root/mod" not in warning


def test_optimize_rejects_empty_types_even_when_the_item_exists(tmp_path: Path) -> None:
    database = tmp_path / "empty-root.sqlite3"
    _published_database(database)
    code, _, errors = _run(database, ["loadout", "optimize", "helmet", "--mode", "pve"])
    assert code == 2
    assert errors[-1]["error"]["code"] == "loadout_root_not_weapon"


def test_optimize_rejects_a_part_as_the_weapon_root(tmp_path: Path) -> None:
    database = tmp_path / "part-as-root.sqlite3"
    _published_database(database)
    code, _, errors = _run(database, ["loadout", "optimize", "part-a", "--mode", "pve"])
    assert code == 2
    assert errors[-1]["error"]["code"] == "loadout_root_not_weapon"


def test_paid_root_survives_substitution_and_reprice(tmp_path: Path) -> None:
    database = tmp_path / "paid-root.sqlite3"
    _published_database(database, root_price=100_000)
    code, optimized, errors = _run(
        database,
        ["loadout", "optimize", "gun", "--mode", "pve", "--budget", "120000"],
    )
    assert code == 0, errors
    assert optimized["domain"]["tree"]["actualCostRUB"] == 120_000
    assert optimized["domain"]["tree"]["rootProcurementPolicy"] == "include"
    base = ["loadout", "optimize", "gun", "--mode", "pve", "--budget", "20000"]
    limited_code, limited, _ = _run(database, base)
    assert limited_code == 0 and limited["status"] == "INFEASIBLE"
    owned_code, owned, _ = _run(database, [*base, "--root-owned"])
    assert owned_code == 0 and owned["domain"]["tree"]["actualCostRUB"] == 20_000
    assert owned["domain"]["tree"]["rootProcurementPolicy"] == "owned"
    parent_id = _act(database, optimized, "save")["persistence"]["resultId"]

    code, substituted, errors = _run(
        database,
        [
            "loadout",
            "substitute",
            "--result",
            parent_id,
            "--target-path",
            "gun/mod:part-b@0",
            "--candidate",
            "part-a",
            "--apply",
            "part-a",
            "--mode",
            "pve",
        ],
    )
    assert code == 0, errors
    assert substituted["domain"]["tree"]["actualCostRUB"] == 110_000
    child_id = _act(database, substituted, "save")["persistence"]["resultId"]

    refreshed = _economy(root_price=105_000)
    refreshed["generationId"] = "m3-paid-root-refreshed"
    EconomyGenerationPublisher(DatabaseManager(database)).publish(refreshed)
    code, repriced, errors = _run(
        database,
        ["loadout", "reprice", "--result", child_id, "--mode", "pve"],
    )
    assert code == 0, errors
    assert repriced["domain"]["tree"]["actualCostRUB"] == 115_000
    assert _act(database, repriced, "save")["persistence"]["parentResultId"] == child_id
    storage = repriced["domain"]["storage"]
    (root,) = (node for node in storage["nodes"] if node["parentInstanceId"] is None)
    (root_batch,) = (batch for batch in storage["procurementBatches"] if batch["batchId"] == root["procurementBatchId"])
    assert root_batch["grossCostRUB"] == 105_000


@pytest.mark.parametrize(("minimum", "cheapest_cost"), [(51_000, 10_000), (55_000, 20_000)])
def test_preset_and_sensitivity_keep_ergonomics_bounds(tmp_path: Path, minimum: int, cheapest_cost: int) -> None:
    database = tmp_path / "shared-ergonomics-bounds.sqlite3"
    _published_database(database)
    bounds = ["--min-attribute", f"ergonomics={minimum}", "--max-attribute", "ergonomics=55000"]
    preset_code, preset, errors = _run(
        database, ["loadout", "preset", "--root", "gun", "--preset", "preset-default", "--mode", "pve", *bounds]
    )
    assert preset_code == 0, errors
    assert preset["domain"]["tree"]["attributes"]["ergonomics"] == 55_000
    assert {node["itemId"] for node in preset["domain"]["storage"]["nodes"]} == {"gun", "part-b"}

    sensitivity_code, sensitivity, errors = _run(
        database,
        [
            "loadout",
            "sensitivity",
            "gun",
            "--mode",
            "pve",
            "--build-mode",
            "full",
            "--axis",
            "budget",
            "--budget-boundary-count",
            "1",
            *bounds,
        ],
    )
    assert sensitivity_code == 0, errors
    (cheapest,) = (
        row for row in sensitivity["domain"]["budgetSensitivity"]["references"] if row["role"] == "cheapest_feasible"
    )
    assert cheapest["approved"] is True and cheapest["proven"] is True
    assert cheapest["ergonomicsMilli"] == minimum
    assert cheapest["costRUB"] == cheapest_cost
    report = tmp_path / "analysis.md"
    _act(database, sensitivity, "export", "--output", str(report))
    text = report.read_text(encoding="utf8")
    unique = {p["solutionId"] for p in sensitivity["domain"]["points"] if p.get("pointPayload")}
    assert text.count("## 配装结构") == len(unique)
    assert not any(word in text for word in ("方案 1", "目录版本", "经济版本", "后坐力修正"))
    assert "垂直后坐力" in text and "水平后坐力" in text
    assert "Upgrade Part" in text and "20,000 ₽" in text


def test_distinct_budget_solutions_each_get_one_markdown_tree(tmp_path: Path) -> None:
    database = tmp_path / "multi.sqlite3"
    _published_database(database)
    code, result, errors = _run(
        database,
        [
            "loadout",
            "sensitivity",
            "gun",
            "--mode",
            "pve",
            "--build-mode",
            "full",
            "--axis",
            "budget",
            "--budget-max-rub",
            "20000",
            "--budget-boundary-count",
            "2",
        ],
    )
    assert code == 0, errors
    points = [p for p in result["domain"]["points"] if p.get("pointPayload")]
    assert len(points) >= 3 and len({p["solutionId"] for p in points}) == 2
    for brief in (False, True):
        report = tmp_path / f"analysis-{brief}.md"
        _act(database, result, "export", "--output", str(report), *(["--brief"] if brief else []))
        text = report.read_text(encoding="utf8")
        assert text.count("## 配装结构") == 2
        assert "方案 1" not in text and "方案 2" not in text
        assert "Baseline Part" in text and "Upgrade Part" in text
        assert ("₽" in text) != brief


def test_substitute_preserves_saved_item_and_attribute_constraints(tmp_path: Path) -> None:
    database = tmp_path / "substitute-constraints.sqlite3"
    _published_database(database)
    code, optimized, errors = _run(
        database,
        [
            "loadout",
            "optimize",
            "gun",
            "--root-owned",
            "--mode",
            "pve",
            "--require-item",
            "part-b",
            "--min-attribute",
            "ergonomics=55000",
        ],
    )
    assert code == 0, errors
    result_id = _act(database, optimized, "save")["persistence"]["resultId"]
    args = [
        "loadout",
        "substitute",
        "--result",
        result_id,
        "--target-path",
        "gun/mod:part-b@0",
        "--candidate",
        "part-a",
        "--mode",
        "pve",
    ]
    code, preview, errors = _run(database, args)
    assert code == 0, errors
    (candidate,) = preview["domain"]["substituteCandidates"]
    assert candidate["structuralCompatible"] is True and candidate["selectable"] is False
    assert set(candidate["rejectionCodes"]) == {"required_item_missing", "attribute_below_minimum"}
    code, _, errors = _run(database, [*args, "--apply", "part-a"])
    assert code == 5
    assert errors[-1]["error"]["code"] == "loadout_substitute_candidate_not_selectable"
    code, listed, errors = _run(database, ["result", "list", "--module", "loadout"])
    assert code == 0 and listed["count"] == 1, errors


def test_loadout_cli_rejects_abbreviated_options_without_writing(tmp_path: Path) -> None:
    database = tmp_path / "m3.sqlite3"
    _published_database(database)
    code, payload, errors = _run(database, ["loadout", "optimize", "gun", "--mo", "pve"])
    assert code == 2
    assert payload == {}
    assert errors[-1]["error"]["code"] == "invalid_arguments"
    with DatabaseManager(database).read_session() as connection:
        assert connection.execute("SELECT COUNT(*) FROM loadout_results").fetchone()[0] == 0

    timeout_code, timeout_payload, timeout_errors = _run(
        database,
        [
            "loadout",
            "preset",
            "--root",
            "gun",
            "--preset",
            "preset-default",
            "--mode",
            "pve",
            "--time-limit",
            "101",
        ],
    )
    assert timeout_code == 2
    assert timeout_payload == {}
    assert timeout_errors[-1]["error"]["code"] == "loadout_time_limit_invalid"


def test_incremental_sensitivity_manual_reprice_and_human_progress_use_real_adapters(tmp_path: Path) -> None:
    database = tmp_path / "m3-extra.sqlite3"
    manual_tree = tmp_path / "manual-tree.json"
    _published_database(database)

    optimize_code, optimized, _ = _run(
        database,
        ["loadout", "optimize", "gun", "--mode", "pve", "--root-owned"],
    )
    assert optimize_code == 0
    context = dict(optimized["context"])
    context["parameters"] = {**context["parameters"], "priceMode": "smart"}
    manual_tree.write_text(
        json.dumps(
            {
                "schema": "loadout.manual-tree.v1",
                "context": context,
                "rootItemId": "gun",
                "budgetMaxRUB": 1,
                "nodes": [
                    {
                        "path": "gun",
                        "itemId": "gun",
                        "parentPath": None,
                        "slotId": None,
                        "occurrence": 0,
                    },
                    {
                        "path": "gun/mod:part-a@0",
                        "itemId": "part-a",
                        "parentPath": "gun",
                        "slotId": "mod",
                        "occurrence": 0,
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    reprice_code, repriced, reprice_errors = _run(
        database,
        [
            "loadout",
            "reprice",
            "--tree",
            str(manual_tree),
            "--mode",
            "pve",
        ],
    )
    assert reprice_code == 0, json.dumps(reprice_errors[-1], ensure_ascii=False)
    original = tmp_path / "over-budget.json"
    original.write_text(json.dumps(repriced), encoding="utf-8")
    assert _run(database, ["loadout", "save", "--input", str(original)])[0] == 2
    repriced = _act(database, repriced, "save", "--allow-violation-save")
    assert repriced["persistence"]["saved"] is True
    show_code, shown, _ = _run(database, ["result", "show", repriced["persistence"]["resultId"]])
    assert show_code == 0
    assert shown["result"]["valid"] is False
    assert shown["result"]["violationCodes"] == ["budget_exceeded"]

    sensitivity_code, sensitivity, _ = _run(
        database,
        [
            "loadout",
            "sensitivity",
            "gun",
            "--mode",
            "pve",
            "--build-mode",
            "incremental",
            "--preset-id",
            "preset-default",
            "--axis",
            "budget",
            "--budget-boundary-count",
            "1",
            "--time-limit-seconds",
            "10",
        ],
    )
    assert sensitivity_code == 0
    assert sensitivity["domain"]["buildMode"] == "incremental"
    references = sensitivity["domain"]["budgetSensitivity"]["references"]
    assert {row["role"] for row in references} == {"official_baseline", "unbounded_performance"}

    stdout, stderr = io.StringIO(), io.StringIO()
    human_code = run(
        ["--db", str(database), "loadout", "head", "helmet", "--mode", "pve"],
        stdout=stdout,
        stderr=stderr,
    )
    assert human_code == 0
    assert "command: head\n" in stdout.getvalue()
    assert "progress complete 100%" in stderr.getvalue()


def test_optimize_materialization_rejects_tampered_solver_evidence(tmp_path: Path) -> None:
    database_path = tmp_path / "m3-tamper.sqlite3"
    _published_database(database_path)
    code, optimized, errors = _run(database_path, ["loadout", "optimize", "gun", "--mode", "pve", "--root-owned"])
    assert code == 0, json.dumps(errors, ensure_ascii=False)

    manager = DatabaseManager(database_path)
    snapshot = FrozenLoadoutSnapshotGateway(manager).freeze(
        SnapshotSelector("pve", SnapshotCapabilityProfile.OPTIMIZATION)
    )
    request = OptimizeRequest(
        SnapshotSelector("pve", SnapshotCapabilityProfile.OPTIMIZATION),
        OptimizeSpec("gun"),
        root_procurement_policy=RootProcurementPolicy.OWNED,
    )
    solution = optimized["domain"]["solution"]
    assert isinstance(solution, dict)
    assert _materialize(request, snapshot, solution).summary["rootItemId"] == "gun"

    def tampered() -> dict[str, Any]:
        return copy.deepcopy(solution)

    corruptions: list[dict[str, Any]] = []

    value = tampered()
    value["retainedBaselineInstanceIds"] = ["forged"]
    corruptions.append(value)
    value = tampered()
    value["removedBaselineInstanceIds"] = ["forged"]
    corruptions.append(value)
    value = tampered()
    value["removedRecoveryNetRUB"] = 1
    corruptions.append(value)
    value = tampered()
    value["selections"][0]["path"] = "invalid"
    corruptions.append(value)
    value = tampered()
    value["rootProcurementPolicy"] = "include"
    corruptions.append(value)
    value = tampered()
    value["rootProcurementBatchId"] = "forged"
    corruptions.append(value)
    value = tampered()
    value["procurementBatches"].append(copy.deepcopy(value["procurementBatches"][0]))
    corruptions.append(value)
    value = tampered()
    value["procurementBatches"][0]["sourceKind"] = "default_preset"
    corruptions.append(value)
    value = tampered()
    value["procurementBatches"][0]["batchId"] = "forged"
    corruptions.append(value)
    value = tampered()
    value["selections"][0]["procurementBatchId"] = "forged"
    corruptions.append(value)
    value = tampered()
    value["selections"][0]["suppliedInstanceId"] = "forged"
    corruptions.append(value)
    value = tampered()
    value["selections"][0]["procurementChoiceId"] = "forged"
    corruptions.append(value)
    value = tampered()
    value["procurementBatches"][0]["costRUB"] += 1
    corruptions.append(value)
    value = tampered()
    value["procurementBatches"][0]["complete"] = False
    corruptions.append(value)
    value = tampered()
    value["procurementBatches"][0]["missingPriceReason"] = "forged"
    corruptions.append(value)
    value = tampered()
    value["procurementBatches"][0]["capacityUsage"] = [{"capacityId": "forged", "units": 1}]
    corruptions.append(value)
    value = tampered()
    value["procurementBatches"] = []
    corruptions.append(value)
    for field in (
        "netCostRUB",
        "purchaseCostRUB",
        "knownNetCostRUB",
        "knownPurchaseCostRUB",
        "unpricedBatchCount",
        "ergonomicsMilli",
        "recoilPercentageMilli",
        "scoreMicro",
        "scoreScale",
    ):
        value = tampered()
        value[field] += 1
        corruptions.append(value)

    for corrupted in corruptions:
        with pytest.raises((KeyError, ValueError)):
            _materialize(request, snapshot, corrupted)


def test_shared_production_projection_and_materialization_fail_closed(tmp_path: Path) -> None:
    database_path = tmp_path / "m3-production-tamper.sqlite3"
    _published_database(database_path)
    code, optimized, errors = _run(database_path, ["loadout", "optimize", "gun", "--mode", "pve", "--root-owned"])
    assert code == 0, json.dumps(errors, ensure_ascii=False)
    snapshot = FrozenLoadoutSnapshotGateway(DatabaseManager(database_path)).freeze(
        SnapshotSelector("pve", SnapshotCapabilityProfile.OPTIMIZATION)
    )

    projected = project_production_model(
        snapshot,
        "gun",
        LoadoutConstraints(
            attribute_constraints=(
                AttributeConstraint("ergonomics", minimum_milli=1),
                AttributeConstraint("recoil", minimum_milli=1, maximum_milli=100_000),
            )
        ),
    )
    assert projected.constraints.minimum_ergonomics_milli == 1
    assert projected.constraints.minimum_recoil_percentage_milli == 1
    assert projected.constraints.maximum_recoil_percentage_milli == 100_000

    with pytest.raises(AppError, match="同一物品"):
        project_production_model(
            snapshot,
            "gun",
            LoadoutConstraints(required_item_ids=("part-b",), excluded_category_ids=("upgrade-only",)),
        )
    with pytest.raises(AppError, match="不支持"):
        project_production_model(
            snapshot,
            "gun",
            LoadoutConstraints(attribute_constraints=(AttributeConstraint("weight", minimum_milli=1),)),
        )
    with pytest.raises(AppError, match="根物品"):
        project_production_model(snapshot, "missing-root", LoadoutConstraints())

    solution = optimized["domain"]["solution"]
    assert isinstance(solution, dict)
    specification = PresetSpec("gun", "unused")
    materialized = materialize_solver_solution(specification, snapshot, solution, baseline=None)
    assert materialized.summary["rootItemId"] == "gun"

    corruptions: list[dict[str, Any]] = []
    value = copy.deepcopy(solution)
    value["selections"][0]["path"] = "invalid"
    corruptions.append(value)
    value = copy.deepcopy(solution)
    value["netCostRUB"] = None
    value["knownNetCostRUB"] = None
    corruptions.append(value)
    value = copy.deepcopy(solution)
    value["netCostRUB"] += 1
    corruptions.append(value)
    value = copy.deepcopy(solution)
    value["selections"][0]["reuseInstanceId"] = "forged"
    value["purchaseCostRUB"] = None
    corruptions.append(value)
    for corrupted in corruptions:
        with pytest.raises((KeyError, ValueError)):
            materialize_solver_solution(specification, snapshot, corrupted, baseline=None)


def test_loadout_exclusions_refresh_the_solve_context_and_reject_stale_results(tmp_path: Path) -> None:
    path = tmp_path / "settings.sqlite3"
    _published_database(path)
    db = DatabaseManager(path)
    gateway = FrozenLoadoutSnapshotGateway(db)
    selector = SnapshotSelector("pve", SnapshotCapabilityProfile.OPTIMIZATION)
    initial = gateway.freeze(selector)
    settings = SettingsService(db)
    settings.set_loadout_items(("part-a",), disabled=True)
    with pytest.raises(AppError) as error:
        gateway.assert_current(initial)
    assert error.value.code == "loadout_snapshot_drift"
    updated = gateway.freeze(selector)
    assert dict(updated.context.parameters)["loadoutDisabledRevision"] == 1
    assert updated.catalog.projection.disabled_item_ids == ("part-a",)
    assert settings.get_disabled_item_ids()["disabledItemIds"] == []
    code, result, errors = _run(path, ["loadout", "optimize", "gun", "--mode", "pve", "--root-owned"])
    assert code == 0, errors
    assert {node["itemId"] for node in result["domain"]["storage"]["nodes"]} == {"gun", "part-b"}
