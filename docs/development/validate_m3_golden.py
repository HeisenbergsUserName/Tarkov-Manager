"""Independently recompute the hand-authored M3-00 golden fixture expectations."""

from __future__ import annotations

import hashlib
import json
import math
from fractions import Fraction
from pathlib import Path
from typing import Any

GOLDEN = Path(__file__).resolve().parent / "golden"
M3_FILES = (
    "m3-loadout-core-small-graph.json",
    "m3-default-preset-hydration.json",
    "m3-incremental-net-budget.json",
    "m3-flea-recovery-allocation.json",
    "m3-joint-preset-procurement.json",
    "m3-budget-sensitivity.json",
    "m3-weight-sensitivity.json",
    "m3-head-and-substitute.json",
    "m3-result-lifecycle.json",
)


def git_text_bytes(path: Path) -> bytes:
    """Hash text fixtures independently of Git's Windows CRLF checkout policy."""
    return path.read_bytes().replace(b"\r\n", b"\n")


def load(name: str) -> dict[str, Any]:
    return json.loads((GOLDEN / name).read_text(encoding="utf-8"))


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def validate_core() -> None:
    data = load(M3_FILES[0])
    root = data["input"]["root"]
    weight = Fraction(data["input"]["recoil_weight"])
    candidates = {
        row["item_id"]: row
        for row in (
            data["input"]["primary_candidates"]
            + data["input"]["supporting_required_attachments"]
        )
    }
    require(
        len(data["input"]["primary_candidates"]) == 4,
        "primary candidate count mismatch",
    )
    rows = data["hand_enumerated_legal_trees"]
    for row in rows:
        parts = [candidates[item_id] for item_id in row["items"]]
        cost = sum(part["cost_rub"] for part in parts)
        ergonomics = root["base_ergonomics"] + sum(
            part["ergonomics_delta"] for part in parts
        )
        recoil = Fraction(str(root["base_recoil_modifier"])) + sum(
            (Fraction(str(part["recoil_modifier_delta"])) for part in parts),
            start=Fraction(),
        )
        score = Fraction(ergonomics) - weight * 100 * recoil
        require(cost == row["cost_rub"], f"core cost mismatch: {row['items']}")
        require(
            ergonomics == row["ergonomics"], f"core ergonomics mismatch: {row['items']}"
        )
        require(
            recoil == Fraction(str(row["recoil_modifier"])),
            f"core recoil mismatch: {row['items']}",
        )
        require(score == Fraction(row["score"]), f"core score mismatch: {row['items']}")
    best = max(
        rows, key=lambda row: (row["score"], -row["cost_rub"], tuple(row["items"]))
    )
    require(
        best["items"] == data["expected"]["unique_optimal_items"],
        "core optimum mismatch",
    )
    for case in data["expected"]["budget_cases"]:
        feasible = [row for row in rows if row["cost_rub"] <= case["budget_max_rub"]]
        chosen = max(
            feasible,
            key=lambda row: (row["score"], -row["cost_rub"], tuple(row["items"])),
        )
        require(
            chosen["items"] == case["items"] and chosen["score"] == case["score"],
            "core budget case mismatch",
        )


def validate_hydration() -> None:
    data = load(M3_FILES[1])
    expected = data["expected"]
    instances = expected["normalized_instances"]
    paths = [row["path"] for row in instances]
    require(len(paths) == len(set(paths)), "hydrated paths are not unique")
    duplicate_count = sum(row["item_id"] == "optic-dup" for row in instances)
    require(
        duplicate_count == expected["duplicate_item_instances_preserved"] == 2,
        "duplicate instances lost",
    )
    ignored_ids = {row["item_id"] for row in expected["ignored_ammunition"]}
    require(
        ignored_ids == {"ammo-stack", "chamber-ammo"}, "ammunition ignore set mismatch"
    )
    require(
        not ignored_ids.intersection(row["item_id"] for row in instances),
        "ammunition entered hydrated tree",
    )
    require(
        all(
            case["status"] == "INVALID_BASELINE" and case["path"]
            for case in data["invalid_reference_cases"]
        ),
        "invalid reference diagnostics incomplete",
    )


def validate_incremental() -> None:
    data = load(M3_FILES[2])
    expected = data["expected"]
    purchase = sum(row["complete_cost_rub"] for row in data["input"]["purchase_routes"])
    recovery = [
        max(row["valid_rub_quotes"], default=0)
        for row in data["input"]["removed_trader_quotes"]
    ]
    require(
        purchase == expected["incremental_purchase_rub"] == 90000,
        "incremental purchase mismatch",
    )
    require(
        recovery == expected["recovery_by_instance_rub"], "instance recovery mismatch"
    )
    require(
        sum(recovery) == expected["removed_recovery_net_rub"], "recovery total mismatch"
    )
    require(
        purchase - sum(recovery) == expected["net_upgrade_rub"], "net upgrade mismatch"
    )
    require(
        expected["budget_cases"][0]["budget_max_rub"] == expected["net_upgrade_rub"],
        "exact budget boundary missing",
    )
    require(
        expected["budget_cases"][1]["budget_max_rub"] + 1
        == expected["net_upgrade_rub"],
        "minus-one budget boundary missing",
    )
    require(
        not expected["default_preset_initial_value_included"],
        "preset initial value incorrectly included",
    )


def validate_flea() -> None:
    data = load(M3_FILES[3])
    rows = data["removed_instances"]
    for row in rows:
        require(
            row["flea_gross_rub"] - row["flea_fee_rub"] == row["flea_net_rub"],
            f"flea net mismatch: {row['instance_id']}",
        )
        require(
            row["flea_net_rub"] - row["trader_rub"] == row["advantage_rub"],
            f"flea advantage mismatch: {row['instance_id']}",
        )
    eligible = [row for row in rows if row["eligible"] and row["advantage_rub"] > 0]
    eligible.sort(
        key=lambda row: (
            -row["advantage_rub"],
            -row["flea_net_rub"],
            row["path"],
            row["item_id"],
        )
    )
    require(
        [row["instance_id"] for row in eligible]
        == data["expected"]["eligible_positive_order"],
        "flea stable order mismatch",
    )
    by_id = {row["instance_id"]: row for row in rows}
    for case in data["expected"]["limits"]:
        selected = eligible[: case["flea_resale_item_limit"]]
        selected_ids = [row["instance_id"] for row in selected]
        total = sum(
            by_id[item_id]["flea_net_rub"]
            if item_id in selected_ids
            else by_id[item_id]["trader_rub"]
            for item_id in by_id
        )
        require(selected_ids == case["flea_instances"], "flea allocation mismatch")
        require(
            total == case["recovery_net_rub"] and len(selected) == case["used_slots"],
            "flea recovery total mismatch",
        )


def validate_joint() -> None:
    data = load(M3_FILES[4])
    expected = data["expected"]
    independent = sum(row["cost_rub"] for row in data["input"]["independent_routes"])
    eligible_recovery = sum(
        row.get("highest_legal_trader_rub", 0)
        for row in data["input"]["preset"]["instances"]
        if row["role"] == "unretained_non_ammo"
    )
    purchase = data["input"]["preset"]["purchase_route_cost_rub"]
    require(
        independent == expected["independent_total_rub"],
        "independent route total mismatch",
    )
    require(
        purchase - eligible_recovery == expected["batch_net_cost_rub"],
        "joint batch net mismatch",
    )
    require(
        len({row["procurement_batch_id"] for row in expected["node_references"]}) == 1,
        "nodes do not share one batch",
    )
    require(
        expected["batch_purchase_count"] == 1
        and sum(row["node_cost_rub"] for row in expected["node_references"]) == 0,
        "batch was double counted",
    )
    incremental = expected["incremental"]
    require(
        incremental["new_purchase_pool_rub"] - incremental["baseline_recovery_pool_rub"]
        == incremental["net_upgrade_rub"],
        "incremental pools mismatch",
    )
    guard = data["arbitrage_guard_case"]
    require(
        max(0, guard["purchase_rub"] - guard["eligible_leftover_recovery_rub"])
        == guard["expected_net_cost_rub"],
        "arbitrage floor mismatch",
    )


def budget_points(lower: int, upper: int, intervals: int) -> list[int]:
    return [lower + i * (upper - lower) // intervals for i in range(intervals)] + [
        upper
    ]


def validate_budget() -> None:
    data = load(M3_FILES[5])
    expected = data["expected"]
    require(
        budget_points(150000, 450000, 6) == expected["default_points_rub"],
        "default budget axis mismatch",
    )
    custom = expected["custom_case"]
    budget = custom["budget_b_rub"]
    lower = budget * 65 // 100
    upper = (budget * 150 + 99) // 100
    require(
        (lower, upper) == (custom["lower_rub"], custom["upper_rub"]),
        "custom budget bounds mismatch",
    )
    require(
        budget_points(lower, upper, custom["interval_count_c"]) == custom["points_rub"],
        "custom budget points mismatch",
    )
    rows = expected["full_points"]
    require(
        [row["budget_rub"] for row in rows] == expected["default_points_rub"],
        "budget rows were removed or moved",
    )
    require(
        all(
            row["cost_rub"] is None or row["cost_rub"] <= row["budget_rub"]
            for row in rows
        ),
        "budget hard constraint violated",
    )
    unique = {row["solution_id"] for row in rows if row["solution_id"] is not None}
    require(
        len(rows) == expected["row_count"]
        and len(unique) == expected["unique_solution_count"],
        "budget row/solution counts mismatch",
    )


def weight(s: float) -> float:
    return 3.0 * (7.0 / 3.0) ** (s / 5.0)


def validate_weight() -> None:
    data = load(M3_FILES[6])
    expected = data["expected"]
    for point in expected["weights"]:
        actual = weight(point["s"])
        require(
            math.isclose(actual, point["actual_weight"], rel_tol=0, abs_tol=1e-12),
            f"weight mismatch at {point['s']}",
        )
        require(
            round(actual, 2) == point["display_weight"],
            f"display weight mismatch at {point['s']}",
        )
    structures = data["structures"]
    costs = data["tie_costs_rub"]
    selected: list[tuple[float, dict[str, Any]]] = []
    for index in range(101):
        s = round(-5.0 + index / 10, 1)
        actual_weight = weight(s)
        winner = min(
            structures,
            key=lambda row: (
                -(row["ergonomics"] - actual_weight * 100 * row["recoil_modifier"]),
                costs[row["solution_id"]],
                row["solution_id"],
            ),
        )
        selected.append((s, winner))
    start_ergo = selected[0][1]["ergonomics"]
    boundary = next(
        (s, row) for s, row in selected if start_ergo - row["ergonomics"] >= 5
    )
    signed = expected["first_five_ergo_boundary"]
    require(
        boundary[0] == signed["s"]
        and boundary[1]["solution_id"] == signed["to_solution_id"],
        "five-ergo boundary mismatch",
    )
    require(
        math.isclose(
            weight(boundary[0]), signed["actual_weight"], rel_tol=0, abs_tol=1e-12
        ),
        "boundary weight mismatch",
    )
    require(expected["logical_grid_point_count"] == 101, "logical grid count mismatch")
    gap = data["feasible_unknown_gap_case"]["expected"]
    require(
        gap["partial"] and not gap["boundaries_proven"] and gap["boundary"] is None,
        "unproven gap became a boundary",
    )
    conflict = data["monotonicity_conflict_case"]["expected"]
    require(
        conflict["stop_search"]
        and conflict["partial"]
        and not conflict["boundaries_proven"],
        "monotonicity conflict did not stop",
    )


def validate_head() -> None:
    data = load(M3_FILES[7])
    substitute = data["substitute"]
    require(
        [row["item_id"] for row in substitute["candidates"]]
        == substitute["expected_stable_order"],
        "substitute order mismatch",
    )
    require(
        substitute["candidates"][1]["local_score_delta"]
        > substitute["candidates"][0]["local_score_delta"],
        "local-best rejection case missing",
    )
    require(
        not substitute["candidates"][1]["accepted"]
        and substitute["candidates"][1]["reason_codes"] == ["item_conflict"],
        "full-tree conflict missing",
    )
    head = data["head"]
    require(
        [row["candidate_id"] for row in head["candidates"]]
        == head["expected_stable_order"],
        "head order mismatch",
    )
    require(
        len(head["allowed_recursive_chain"]) == 2 and head["candidates"][0]["accepted"],
        "recursive accepted chain missing",
    )
    require(
        all(
            row["reason_codes"] and row["conflict_paths"]
            for row in head["candidates"]
            if not row["accepted"]
        ),
        "head rejection evidence incomplete",
    )
    require(head["separate_from_weapon_tree"], "head tree was not isolated")


def validate_lifecycle() -> None:
    data = load(M3_FILES[8])
    expected = data["expected"]
    require(
        data["contexts"]["original"] == data["contexts"]["same"],
        "same context case differs",
    )
    require(
        data["contexts"]["new_generation"]["economy_generation"]
        != data["contexts"]["original"]["economy_generation"],
        "generation-change case missing",
    )
    manual = expected["manual_tree_with_flag"]
    require(
        manual["actual_cost_rub"] - manual["budget_max_rub"]
        == manual["excess_rub"]
        == 1,
        "violation excess mismatch",
    )
    require(
        not manual["valid"] and manual["violation_codes"] == ["budget_exceeded"],
        "violation save flags mismatch",
    )
    require(
        expected["ordinary_optimize_over_budget"]["published_result_count"] == 0,
        "ordinary over-budget result published",
    )
    require(
        expected["ordinary_cancel"]["published_result_count"] == 0,
        "cancelled ordinary result published",
    )
    sensitivity = expected["sensitivity_cancel"]
    require(
        sensitivity["partial"] and sensitivity["optimality"] == "not_proven",
        "partial sensitivity flags mismatch",
    )
    require(
        all(
            row["status"] == "OPTIMAL" and row["independently_validated"]
            for row in sensitivity["retained_points"]
        ),
        "unproven sensitivity point retained",
    )
    require(
        all(
            not row["independently_validated"]
            for row in sensitivity["discarded_points"]
        ),
        "validated point incorrectly discarded",
    )


def validate_manifest() -> None:
    manifest = load("manifest.json")
    entries = {entry["path"]: entry for entry in manifest["fixtures"]}
    for name in M3_FILES:
        require(name in entries, f"manifest entry missing: {name}")
        actual = hashlib.sha256(git_text_bytes(GOLDEN / name)).hexdigest()
        require(entries[name]["sha256"] == actual, f"manifest hash mismatch: {name}")
        require(entries[name]["oracle"].startswith("hand_"), f"non-hand oracle: {name}")


def main() -> None:
    validators = (
        validate_core,
        validate_hydration,
        validate_incremental,
        validate_flea,
        validate_joint,
        validate_budget,
        validate_weight,
        validate_head,
        validate_lifecycle,
        validate_manifest,
    )
    for validator in validators:
        validator()
    print(
        f"PASS: {len(M3_FILES)} M3 golden fixtures and manifest hashes independently recomputed"
    )


if __name__ == "__main__":
    main()
