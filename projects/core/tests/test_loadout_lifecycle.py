from __future__ import annotations

import json
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any, cast

import pytest

from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.loadout_lifecycle import (
    LifecyclePolicyError,
    LoadoutResult,
    OpenStatus,
    ResultSource,
    SaveDecision,
    SaveStatus,
    create_derived_result,
    decide_initial_save,
    open_result,
)


def golden() -> dict[str, Any]:
    path = Path(__file__).resolve().parents[3] / "docs" / "development" / "golden" / "m3-result-lifecycle.json"
    return cast(dict[str, Any], json.loads(path.read_text(encoding="utf-8")))


def context_from_golden(name: str) -> ComputationContext:
    value = golden()["contexts"][name]
    return ComputationContext(
        9,
        value["mode"].lower(),
        f"catalog-{value['catalog_revision']}",
        f"economy-{value['economy_generation']}",
        f"profile-{value['profile_revision']}",
        "loadout-v1",
        (),
    )


def saved_result(*, budget: int | None = 90_000, cost: int = 80_000) -> LoadoutResult:
    decision = decide_initial_save(
        result_id="result-original",
        source=ResultSource.OPTIMIZE,
        structure_id="structure-original",
        context=context_from_golden("original"),
        budget_max_rub=budget,
        actual_cost_rub=cost,
        complete_tree=True,
    )
    assert decision.result is not None
    return decision.result


def test_ordinary_optimization_never_publishes_over_budget_result_from_golden() -> None:
    expected = golden()["expected"]["ordinary_optimize_over_budget"]
    decision = decide_initial_save(
        result_id="not-published",
        source=ResultSource.OPTIMIZE,
        structure_id="structure-over-budget",
        context=context_from_golden("original"),
        budget_max_rub=90_000,
        actual_cost_rub=90_001,
        complete_tree=True,
    )

    assert decision.status.value == expected["status"]
    assert decision.result is None
    assert decision.published_result_count == expected["published_result_count"] == 0


def test_manual_over_budget_tree_requires_explicit_flag_from_golden() -> None:
    expected = golden()["expected"]["manual_tree_without_flag"]
    decision = decide_initial_save(
        result_id="not-published",
        source=ResultSource.MANUAL_EDIT,
        structure_id="manual-tree",
        context=context_from_golden("original"),
        budget_max_rub=90_000,
        actual_cost_rub=90_001,
        complete_tree=True,
    )

    assert decision.status.value == expected["status"]
    assert decision.reason == expected["reason"]
    assert decision.result is None
    assert decision.published_result_count == 0


def test_explicit_complete_manual_violation_save_matches_golden() -> None:
    expected = golden()["expected"]["manual_tree_with_flag"]
    decision = decide_initial_save(
        result_id="manual-invalid",
        source=ResultSource.MANUAL_EDIT,
        structure_id="manual-tree",
        context=context_from_golden("original"),
        budget_max_rub=expected["budget_max_rub"],
        actual_cost_rub=expected["actual_cost_rub"],
        complete_tree=True,
        allow_violation_save=True,
    )

    assert decision.status is SaveStatus.SAVED
    assert decision.result is not None
    assert decision.result.valid is expected["valid"] is False
    assert list(decision.result.violation_codes) == expected["violation_codes"]
    assert decision.result.overage_rub == expected["excess_rub"] == 1
    assert decision.result.eligible_as_valid_optimizer_input is expected["eligible_as_valid_optimizer_input"] is False


def test_incomplete_manual_tree_cannot_use_violation_flag() -> None:
    decision = decide_initial_save(
        result_id="incomplete",
        source=ResultSource.MANUAL_EDIT,
        structure_id="manual-tree",
        context=context_from_golden("original"),
        budget_max_rub=90_000,
        actual_cost_rub=90_001,
        complete_tree=False,
        allow_violation_save=True,
    )
    assert (decision.status, decision.reason, decision.published_result_count) == (
        SaveStatus.REJECTED,
        "complete_tree_required",
        0,
    )


@pytest.mark.parametrize("source", [ResultSource.OPTIMIZE, ResultSource.MANUAL_EDIT])
def test_at_or_under_budget_complete_tree_saves_valid_result(source: ResultSource) -> None:
    for cost in (90_000, 89_999):
        decision = decide_initial_save(
            result_id=f"saved-{source}-{cost}",
            source=source,
            structure_id="complete-tree",
            context=context_from_golden("original"),
            budget_max_rub=90_000,
            actual_cost_rub=cost,
            complete_tree=True,
            allow_violation_save=True,
        )
        assert decision.status is SaveStatus.SAVED
        assert decision.result is not None and decision.result.valid
        assert decision.result.violation_codes == ()
        assert decision.result.overage_rub == 0


def test_reprice_and_derive_create_parent_chain_without_mutating_ancestors() -> None:
    expected = golden()["expected"]["fixed_structure_reprice"]
    original = saved_result()
    original_snapshot = original

    repriced = create_derived_result(
        original,
        result_id=expected["result_id"],
        source=ResultSource.REPRICE,
        context=context_from_golden("new_generation"),
        actual_cost_rub=85_000,
    )
    derived = create_derived_result(
        repriced,
        result_id="result-derived",
        source=ResultSource.DERIVE,
        context=context_from_golden("new_generation"),
        actual_cost_rub=89_000,
        structure_id="structure-derived",
    )

    assert repriced.parent_result_id == expected["parent_result_id"] == original.result_id
    assert repriced.structure_id == original.structure_id
    assert repriced.context.economy_generation == f"economy-{expected['economy_generation']}"
    assert derived.parent_result_id == repriced.result_id
    assert derived.structure_id == "structure-derived"
    assert original is original_snapshot
    assert original.context.economy_generation == f"economy-{golden()['contexts']['original']['economy_generation']}"


def test_derived_results_reject_implicit_invalidity_and_bad_parent_usage() -> None:
    original = saved_result()
    with pytest.raises(LifecyclePolicyError, match="preserve structure"):
        create_derived_result(
            original,
            result_id="bad-reprice",
            source=ResultSource.REPRICE,
            context=original.context,
            actual_cost_rub=80_000,
            structure_id="changed",
        )
    with pytest.raises(LifecyclePolicyError, match="explicit structure"):
        create_derived_result(
            original,
            result_id="bad-derive",
            source=ResultSource.DERIVE,
            context=original.context,
            actual_cost_rub=80_000,
        )
    with pytest.raises(LifecyclePolicyError, match="implicit invalid"):
        create_derived_result(
            original,
            result_id="over-budget-reprice",
            source=ResultSource.REPRICE,
            context=original.context,
            actual_cost_rub=90_001,
        )
    invalid = decide_initial_save(
        result_id="invalid-parent",
        source=ResultSource.MANUAL_EDIT,
        structure_id="manual-tree",
        context=original.context,
        budget_max_rub=90_000,
        actual_cost_rub=90_001,
        complete_tree=True,
        allow_violation_save=True,
    ).result
    assert invalid is not None
    with pytest.raises(LifecyclePolicyError, match="invalid results"):
        create_derived_result(
            invalid,
            result_id="invalid-child",
            source=ResultSource.DERIVE,
            context=original.context,
            actual_cost_rub=80_000,
            structure_id="child",
        )


def test_derived_result_cannot_cross_game_mode() -> None:
    original = saved_result()
    cross_mode = ComputationContext(
        original.context.schema_version,
        "pvp",
        original.context.catalog_revision,
        "pvp-generation",
        None,
        original.context.rules_version,
        original.context.parameters,
    )

    with pytest.raises(LifecyclePolicyError) as error:
        create_derived_result(
            original,
            result_id="cross-mode-child",
            source=ResultSource.REPRICE,
            context=cross_mode,
            actual_cost_rub=80_000,
        )

    assert error.value.code == "derived_mode_mismatch"


def test_open_old_context_is_explicitly_stale_read_only_from_golden() -> None:
    expected = golden()["expected"]["open_after_generation_change"]
    original = saved_result()
    view = open_result(original, context_from_golden("new_generation"))

    assert view.status.value == expected["status"]
    assert view.stale and view.read_only
    assert view.may_claim_current_valid is expected["may_claim_current_valid"] is False
    assert view.requires_revalidation is expected["requires_revalidation"] is True
    assert view.result is original


def test_open_current_valid_and_current_invalid_results_have_distinct_views() -> None:
    valid = saved_result()
    current = open_result(valid, context_from_golden("same"))
    assert current.status is OpenStatus.CURRENT_VALID
    assert not current.read_only and current.may_claim_current_valid

    invalid = decide_initial_save(
        result_id="manual-invalid",
        source=ResultSource.MANUAL_EDIT,
        structure_id="manual-tree",
        context=valid.context,
        budget_max_rub=90_000,
        actual_cost_rub=90_001,
        complete_tree=True,
        allow_violation_save=True,
    ).result
    assert invalid is not None
    invalid_view = open_result(invalid, valid.context)
    assert invalid_view.status is OpenStatus.INVALID_READ_ONLY
    assert invalid_view.read_only and not invalid_view.stale
    assert not invalid_view.may_claim_current_valid and not invalid_view.requires_revalidation


def test_results_and_open_views_are_frozen() -> None:
    result = saved_result()
    view = open_result(result, result.context)
    with pytest.raises(FrozenInstanceError):
        result.actual_cost_rub = 1  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        view.stale = True  # type: ignore[misc]


@pytest.mark.parametrize(
    ("field", "value"),
    [("budget_max_rub", True), ("actual_cost_rub", -1), ("complete_tree", 1), ("allow_violation_save", 1)],
)
def test_initial_save_rejects_invalid_scalar_contract(field: str, value: object) -> None:
    values: dict[str, object] = {
        "result_id": "result",
        "source": ResultSource.OPTIMIZE,
        "structure_id": "structure",
        "context": context_from_golden("original"),
        "budget_max_rub": 90_000,
        "actual_cost_rub": 80_000,
        "complete_tree": True,
        "allow_violation_save": False,
    }
    values[field] = value
    with pytest.raises(LifecyclePolicyError):
        decide_initial_save(**values)  # type: ignore[arg-type]


def test_initial_and_derived_source_and_identity_guards_fail_closed() -> None:
    original = saved_result()
    with pytest.raises(LifecyclePolicyError, match="initial save source"):
        decide_initial_save(
            result_id="bad-source",
            source=ResultSource.REPRICE,
            structure_id="structure",
            context=original.context,
            budget_max_rub=None,
            actual_cost_rub=1,
            complete_tree=True,
        )
    with pytest.raises(LifecyclePolicyError, match="derived source"):
        create_derived_result(
            original,
            result_id="bad-source",
            source=ResultSource.OPTIMIZE,
            context=original.context,
            actual_cost_rub=1,
        )
    with pytest.raises(LifecyclePolicyError, match="differ"):
        create_derived_result(
            original,
            result_id=original.result_id,
            source=ResultSource.REPRICE,
            context=original.context,
            actual_cost_rub=1,
        )
    with pytest.raises(LifecyclePolicyError, match="stable string"):
        decide_initial_save(
            result_id=" ",
            source=ResultSource.OPTIMIZE,
            structure_id="structure",
            context=original.context,
            budget_max_rub=None,
            actual_cost_rub=1,
            complete_tree=True,
        )


def test_incomplete_under_budget_tree_is_rejected_and_unbounded_budget_is_valid() -> None:
    context = context_from_golden("original")
    incomplete = decide_initial_save(
        result_id="incomplete",
        source=ResultSource.OPTIMIZE,
        structure_id="structure",
        context=context,
        budget_max_rub=90_000,
        actual_cost_rub=80_000,
        complete_tree=False,
    )
    unbounded = decide_initial_save(
        result_id="unbounded",
        source=ResultSource.OPTIMIZE,
        structure_id="structure",
        context=context,
        budget_max_rub=None,
        actual_cost_rub=1_000_000,
        complete_tree=True,
    )
    assert (incomplete.status, incomplete.reason) == (SaveStatus.REJECTED, "complete_tree_required")
    assert unbounded.result is not None and unbounded.result.valid and unbounded.result.overage_rub == 0


def test_loadout_result_constructor_rejects_impossible_states() -> None:
    context = context_from_golden("original")
    base: dict[str, object] = {
        "result_id": "result",
        "source": ResultSource.OPTIMIZE,
        "structure_id": "structure",
        "context": context,
        "budget_max_rub": 90_000,
        "actual_cost_rub": 80_000,
        "valid": True,
        "violation_codes": (),
        "overage_rub": 0,
    }
    bad_cases = (
        ({"source": "optimize"}, "source must"),
        ({"valid": 1}, "valid must"),
        ({"violation_codes": ("x", "x")}, "unique"),
        ({"actual_cost_rub": 90_001, "overage_rub": 1}, "valid results"),
        ({"valid": False, "violation_codes": (), "actual_cost_rub": 90_001, "overage_rub": 1}, "only supported"),
        (
            {
                "valid": False,
                "source": ResultSource.MANUAL_EDIT,
                "violation_codes": ("budget_exceeded",),
                "actual_cost_rub": 90_001,
                "overage_rub": 2,
            },
            "does not match",
        ),
        (
            {"valid": False, "violation_codes": ("budget_exceeded",), "actual_cost_rub": 90_001, "overage_rub": 1},
            "only an over-budget manual edit",
        ),
        ({"source": ResultSource.REPRICE}, "require a parent"),
        ({"parent_result_id": "parent"}, "cannot have a parent"),
    )
    for changes, match in bad_cases:
        values = base | changes
        with pytest.raises(LifecyclePolicyError, match=match):
            LoadoutResult(**values)  # type: ignore[arg-type]


def test_save_decision_constructor_rejects_inconsistent_publication_state() -> None:
    result = saved_result()
    with pytest.raises(LifecyclePolicyError, match="exactly one"):
        SaveDecision(SaveStatus.SAVED, None, None, 0)
    with pytest.raises(LifecyclePolicyError, match="cannot publish"):
        SaveDecision(SaveStatus.REJECTED, result, "rejected", 1)
