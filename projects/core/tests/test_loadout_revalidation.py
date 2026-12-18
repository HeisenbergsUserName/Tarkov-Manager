from __future__ import annotations

from collections.abc import Callable
from dataclasses import FrozenInstanceError, replace
from typing import Any, cast

import pytest

from tarkov_optimizer_cli.catalog_publisher import CatalogItemDTO, CatalogSlotDTO, CatalogTextDTO
from tarkov_optimizer_cli.economy import BarterOffer, BarterRequirement, EconomyGraph, TraderCashOffer
from tarkov_optimizer_cli.economy_evidence import PublishedEconomyEvidence
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.loadout_economy import LoadoutEconomyProjection
from tarkov_optimizer_cli.loadout_procurement import ProcurementBatch, ProcurementNodeReference
from tarkov_optimizer_cli.loadout_revalidation import (
    AttributeBound,
    BudgetBasis,
    FixedBatchProof,
    IncrementalBudgetFacts,
    LoadoutRevalidationRequest,
    RevalidationInputError,
    revalidate_fixed_loadout,
)
from tarkov_optimizer_cli.loadout_tree import (
    MAX_SCALED_INTEGER,
    InstallationEdge,
    InstallationTree,
    ScaledAttributes,
    build_installation_tree,
)
from tarkov_optimizer_cli.loadout_validation import CatalogConflictExtension, LoadoutCatalogProjection


def _context(*, generation: str = "economy-1", catalog: str = "catalog-1") -> ComputationContext:
    return ComputationContext(9, "pve", catalog, generation, None, "loadout-v1", ())


def _item(item_id: str, *, slots: tuple[CatalogSlotDTO, ...] = ()) -> CatalogItemDTO:
    return CatalogItemDTO(
        item_id=item_id,
        width=1,
        height=1,
        stack_max_size=1,
        texts=(CatalogTextDTO("en", item_id),),
        item_types=("gun",) if item_id == "gun-root" else (),
        slots=slots,
    )


def _catalog(*, revision: str = "catalog-1", allow_muzzle: bool = True) -> LoadoutCatalogProjection:
    muzzle_allowed = ("muzzle",) if allow_muzzle else ("other",)
    items = (
        _item(
            "gun-root",
            slots=(
                CatalogSlotDTO("optic", True, ("optic",), ()),
                CatalogSlotDTO("muzzle", True, muzzle_allowed, ()),
            ),
        ),
        _item("optic"),
        _item("muzzle"),
        _item("other"),
    )
    extension = CatalogConflictExtension(
        "signed-conflicts-v1", category_conflicts_complete=True, slot_conflicts_complete=True
    )
    return LoadoutCatalogProjection.from_catalog_items(
        revision,
        items,
        disabled_item_ids=(),
        conflict_extension=extension,
        loadout_attributes_complete=True,
        attribute_source_id="signed-attributes-v1",
    )


def _tree() -> InstallationTree:
    return build_installation_tree(
        "gun-root",
        (
            InstallationEdge(
                "root",
                "optic-ref",
                "optic",
                "optic",
                attributes=ScaledAttributes(1000, (("ergonomics", -5_000),)),
            ),
            InstallationEdge(
                "root",
                "muzzle-ref",
                "muzzle",
                "muzzle",
                attributes=ScaledAttributes(1000, (("recoil", -10_000),)),
            ),
        ),
        root_ref="root",
        root_attributes=ScaledAttributes(1000, (("ergonomics", 50_000), ("recoil", 100_000))),
    )


def _economy(*, buy_limit: int = 2, context: ComputationContext | None = None) -> LoadoutEconomyProjection:
    selected = context or _context()
    graph = EconomyGraph(
        "pve",
        trader_cash_offers=(TraderCashOffer("pve", "token", "trader:shared", "mechanic", 10_000, buy_limit=buy_limit),),
        barters=(
            BarterOffer("pve", "optic", "barter:optic", "mechanic", 1, (BarterRequirement("token", 1),)),
            BarterOffer("pve", "muzzle", "barter:muzzle", "mechanic", 1, (BarterRequirement("token", 1),)),
        ),
    )
    evidence = PublishedEconomyEvidence(
        selected.economy_generation,
        selected.catalog_revision,
        "pve",
        "2026-09-28T00:00:00Z",
        (),
        (),
        (),
    )
    return LoadoutEconomyProjection._from_parts_for_test(graph, selected, None, evidence)


def _paths(tree: InstallationTree) -> dict[str, str]:
    return {row.item_id: row.path for row in tree.instances}


def _preset_ledger(
    tree: InstallationTree, *, complete: bool = True
) -> tuple[tuple[ProcurementBatch, ...], tuple[ProcurementNodeReference, ...], tuple[FixedBatchProof, ...]]:
    paths = _paths(tree)
    batch = ProcurementBatch("batch:preset", "default_preset", "preset-1", 20_000, 5_000, 15_000, ())
    refs = (
        ProcurementNodeReference(paths["optic"], "optic", "supply:optic", batch.batch_id),
        ProcurementNodeReference(paths["muzzle"], "muzzle", "supply:muzzle", batch.batch_id),
    )
    proof = FixedBatchProof(
        batch.batch_id,
        _context().identity,
        procurement_proof_complete=complete,
        capacity_usage=(("trader:shared", 1),),
        capacity_usage_complete=True,
    )
    return (batch,), refs, (proof,)


def _route_ledger(
    tree: InstallationTree, economy: LoadoutEconomyProjection
) -> tuple[tuple[ProcurementBatch, ...], tuple[ProcurementNodeReference, ...], tuple[FixedBatchProof, ...]]:
    paths = _paths(tree)
    batches: list[ProcurementBatch] = []
    refs: list[ProcurementNodeReference] = []
    proofs: list[FixedBatchProof] = []
    for item_id in ("optic", "muzzle"):
        projection = economy.project_item(item_id, 1)
        route = projection.player.best
        batch_id = f"batch:{item_id}"
        assert route.cost_rub is not None
        batches.append(ProcurementBatch(batch_id, "route", item_id, route.cost_rub, 0, route.cost_rub, ()))
        refs.append(ProcurementNodeReference(paths[item_id], item_id, f"supply:{item_id}", batch_id))
        proofs.append(
            FixedBatchProof(
                batch_id,
                economy.context.identity,
                procurement_proof_complete=True,
                capacity_usage=route.capacity_usage,
                capacity_usage_complete=True,
                route_projection=projection,
                route_id=route.route_id,
            )
        )
    return tuple(batches), tuple(refs), tuple(proofs)


def _request(
    *,
    tree: InstallationTree | None = None,
    economy: LoadoutEconomyProjection | None = None,
    source: ComputationContext | None = None,
    target: ComputationContext | None = None,
    budget: int | None = 15_000,
    basis: BudgetBasis = BudgetBasis.FULL,
    incremental: IncrementalBudgetFacts | None = None,
    ledger: tuple[tuple[ProcurementBatch, ...], tuple[ProcurementNodeReference, ...], tuple[FixedBatchProof, ...]]
    | None = None,
    catalog: LoadoutCatalogProjection | None = None,
) -> LoadoutRevalidationRequest:
    selected_tree = tree or _tree()
    selected_target = target or _context()
    selected_economy = economy or _economy(context=selected_target)
    batches, refs, proofs = ledger or _preset_ledger(selected_tree)
    return LoadoutRevalidationRequest(
        selected_tree,
        catalog or _catalog(revision=selected_target.catalog_revision),
        selected_economy,
        source or selected_target,
        selected_target,
        basis,
        batches,
        refs,
        proofs,
        budget,
        (
            AttributeBound("ergonomics", minimum=45_000),
            AttributeBound("recoil", maximum=90_000),
        ),
        incremental,
    )


def _codes(result: object) -> list[str]:
    return [row.code for row in result.diagnostics]  # type: ignore[attr-defined]


def test_full_budget_excludes_root_and_counts_shared_batch_exactly_once() -> None:
    result = revalidate_fixed_loadout(_request())

    assert result.valid is True
    assert result.purchase_cost_rub == 15_000
    assert result.budget_cost_rub == 15_000
    assert result.removed_recovery_net_rub == 0
    assert result.capacity_usage == (("trader:shared", 1, 2),)
    assert result.diagnostics == ()


def test_batch_ledger_rejects_duplicate_unreferenced_and_node_cost_double_counting() -> None:
    request = _request()
    duplicate = revalidate_fixed_loadout(replace(request, batches=(*request.batches, request.batches[0])))
    unreferenced = revalidate_fixed_loadout(replace(request, node_references=request.node_references[:1]))
    charged_node = replace(request.node_references[0], node_cost_rub=15_000)
    charged = revalidate_fixed_loadout(replace(request, node_references=(charged_node, *request.node_references[1:])))

    assert "procurement_batch_duplicate" in _codes(duplicate)
    assert "procurement_node_missing" in _codes(unreferenced)
    assert _codes(charged) == ["procurement_node_cost_nonzero"]


def test_full_mode_forbids_a_root_purchase_reference() -> None:
    request = _request()
    root = next(row for row in request.tree.instances if row.parent_path is None)
    root_ref = ProcurementNodeReference(root.path, root.item_id, "supply:root", request.batches[0].batch_id)
    result = revalidate_fixed_loadout(replace(request, node_references=(*request.node_references, root_ref)))

    assert _codes(result) == ["root_procurement_forbidden"]
    assert result.valid is False


def test_incremental_uses_only_added_batches_minus_removed_baseline_recovery() -> None:
    tree = _tree()
    paths = _paths(tree)
    economy = _economy()
    projection = economy.project_item("muzzle", 1)
    route = projection.player.best
    assert route.cost_rub == 10_000
    batch = ProcurementBatch("batch:muzzle", "route", "muzzle", 10_000, 0, 10_000, ())
    ledger = (
        (batch,),
        (ProcurementNodeReference(paths["muzzle"], "muzzle", "supply:muzzle", batch.batch_id),),
        (
            FixedBatchProof(
                batch.batch_id,
                economy.context.identity,
                procurement_proof_complete=True,
                capacity_usage=route.capacity_usage,
                capacity_usage_complete=True,
                route_projection=projection,
                route_id=route.route_id,
            ),
        ),
    )
    facts = IncrementalBudgetFacts(
        "default-preset-1",
        "recovery-quotes-1",
        (paths["gun-root"], paths["optic"]),
        ("removed-instance-1",),
        3_000,
        complete=True,
    )
    exact_request = _request(
        tree=tree,
        economy=economy,
        ledger=ledger,
        basis=BudgetBasis.INCREMENTAL,
        incremental=facts,
        budget=7_000,
    )
    exact = revalidate_fixed_loadout(exact_request)
    one_less = revalidate_fixed_loadout(replace(exact_request, budget_max_rub=6_999))

    assert exact.purchase_cost_rub == 10_000
    assert exact.removed_recovery_net_rub == 3_000
    assert exact.budget_cost_rub == 7_000
    assert exact.valid is True
    assert _codes(one_less) == ["budget_exceeded"]


def test_incremental_missing_or_incomplete_baseline_facts_fail_closed() -> None:
    missing = revalidate_fixed_loadout(_request(basis=BudgetBasis.INCREMENTAL, incremental=None))
    incomplete = revalidate_fixed_loadout(
        _request(
            basis=BudgetBasis.INCREMENTAL,
            incremental=IncrementalBudgetFacts("preset", "quotes", (), (), 0, complete=False),
        )
    )

    assert "incremental_facts_missing" in _codes(missing)
    assert "incremental_facts_incomplete" in _codes(incomplete)
    assert missing.budget_cost_rub is None and incomplete.budget_cost_rub is None


def test_route_batches_validate_player_route_cost_context_and_shared_capacity() -> None:
    economy = _economy(buy_limit=1)
    tree = _tree()
    result = revalidate_fixed_loadout(
        _request(tree=tree, economy=economy, ledger=_route_ledger(tree, economy), budget=20_000)
    )

    assert result.purchase_cost_rub == 20_000
    assert result.capacity_usage == (("trader:shared", 2, 1),)
    assert _codes(result) == ["route_capacity_exceeded"]


def test_missing_public_batch_proof_and_capacity_fact_fail_closed() -> None:
    request = _request()
    incomplete_proof = replace(request.batch_proofs[0], procurement_proof_complete=False)
    missing_capacity = replace(request.batch_proofs[0], capacity_usage_complete=False)

    incomplete = revalidate_fixed_loadout(replace(request, batch_proofs=(incomplete_proof,)))
    capacity = revalidate_fixed_loadout(replace(request, batch_proofs=(missing_capacity,)))

    assert _codes(incomplete) == ["procurement_proof_incomplete"]
    assert _codes(capacity) == ["capacity_proof_incomplete"]
    assert incomplete.purchase_cost_rub is None and capacity.purchase_cost_rub is None


def test_catalog_budget_attributes_and_context_freshness_are_one_gate() -> None:
    target = _context(generation="economy-2")
    economy = _economy(context=target)
    tree = _tree()
    batches, refs, proofs = _preset_ledger(tree)
    proofs = (replace(proofs[0], context_identity=target.identity),)
    result = revalidate_fixed_loadout(
        _request(
            tree=tree,
            economy=economy,
            source=_context(generation="economy-1"),
            target=target,
            ledger=(batches, refs, proofs),
            catalog=_catalog(revision=target.catalog_revision, allow_muzzle=False),
            budget=14_999,
        )
    )

    assert result.context_fresh is False
    assert result.read_only is True
    assert result.may_claim_current_valid is False
    assert "source_context_stale" in _codes(result)
    assert "parent_slot_not_allowed" in _codes(result)
    assert "budget_exceeded" in _codes(result)


def test_unknown_capacity_identity_and_projection_mismatch_fail_closed() -> None:
    request = _request()
    unknown = replace(request.batch_proofs[0], capacity_usage=(("capacity:unknown", 1),))
    context = replace(request.batch_proofs[0], context_identity="wrong-context")

    unknown_result = revalidate_fixed_loadout(replace(request, batch_proofs=(unknown,)))
    context_result = revalidate_fixed_loadout(replace(request, batch_proofs=(context,)))

    assert _codes(unknown_result) == ["route_capacity_limit_missing"]
    assert _codes(context_result) == ["batch_context_mismatch"]


def test_result_is_deterministic_frozen_and_inputs_are_strict() -> None:
    request = _request()
    reverse = replace(
        request,
        node_references=tuple(reversed(request.node_references)),
        batch_proofs=tuple(reversed(request.batch_proofs)),
    )
    first = revalidate_fixed_loadout(request)
    second = revalidate_fixed_loadout(reverse)

    assert first == second
    with pytest.raises(FrozenInstanceError):
        first.valid = False  # type: ignore[misc]
    with pytest.raises(RevalidationInputError) as caught:
        AttributeBound(" bad", minimum=0)
    assert caught.value.code == "stable_id_invalid"


@pytest.mark.parametrize(
    ("factory", "code"),
    [
        (lambda: AttributeBound("x"), "attribute_bound_empty"),
        (lambda: AttributeBound("x", minimum=2, maximum=1), "attribute_bound_inverted"),
        (lambda: AttributeBound("x", minimum=0, scale=0), "integer_invalid"),
        (
            lambda: FixedBatchProof("b", "c", cast(bool, 1), (), True),
            "proof_flag_invalid",
        ),
        (
            lambda: FixedBatchProof("b", "c", True, (("cap", 1), ("cap", 2)), True),
            "capacity_usage_duplicate",
        ),
        (
            lambda: FixedBatchProof("b", "c", True, (), True, route_id="route"),
            "route_proof_incomplete",
        ),
        (
            lambda: IncrementalBudgetFacts("p", "q", ("same", "same"), (), 0, True),
            "incremental_identity_duplicate",
        ),
        (
            lambda: IncrementalBudgetFacts("p", "q", (), (), 0, cast(bool, 1)),
            "incremental_complete_invalid",
        ),
    ],
)
def test_value_objects_reject_ambiguous_or_unbounded_facts(factory: Callable[[], object], code: str) -> None:
    with pytest.raises(RevalidationInputError) as caught:
        factory()
    assert caught.value.code == code


def test_request_rejects_wrong_types_duplicate_attributes_and_invalid_budget() -> None:
    request = _request()
    invalid_requests: tuple[tuple[Callable[[], LoadoutRevalidationRequest], str], ...] = (
        (lambda: replace(request, tree=cast(InstallationTree, object())), "tree_invalid"),
        (lambda: replace(request, budget_basis=cast(BudgetBasis, "full")), "budget_basis_invalid"),
        (lambda: replace(request, batches=cast(tuple[ProcurementBatch, ...], [])), "batches_invalid"),
        (lambda: replace(request, budget_max_rub=-1), "integer_invalid"),
        (
            lambda: replace(
                request,
                attribute_bounds=(AttributeBound("x", minimum=0), AttributeBound("x", maximum=1)),
            ),
            "attribute_bound_duplicate",
        ),
    )
    for factory, code in invalid_requests:
        with pytest.raises(RevalidationInputError) as caught:
            factory()
        assert caught.value.code == code


@pytest.mark.parametrize(
    ("field", "expected"),
    [
        ("catalog", "catalog_projection_invalid"),
        ("economy", "economy_projection_invalid"),
        ("source_context", "context_invalid"),
        ("target_context", "context_invalid"),
        ("node_references", "node_references_invalid"),
        ("batch_proofs", "batch_proofs_invalid"),
        ("attribute_bounds", "attribute_bounds_invalid"),
        ("include_root", "root_procurement_invalid"),
    ],
)
def test_public_projection_revalidation_rejects_untyped_boundaries(field: str, expected: str) -> None:
    with pytest.raises(RevalidationInputError) as error:
        replace(_request(), **{field: cast(Any, None)})
    assert error.value.code == expected


def test_reused_public_data_cannot_cross_revisions_or_skip_batch_evidence() -> None:
    tree = _tree()
    economy = _economy()
    batches, refs, proofs = _route_ledger(tree, economy)
    request = _request(tree=tree, economy=economy, ledger=(batches, refs, proofs), budget=20_000)
    assert revalidate_fixed_loadout(request).valid
    foreign = _context(generation="different", catalog="different")
    crossed = revalidate_fixed_loadout(replace(request, target_context=foreign))
    assert not crossed.valid
    assert {
        "catalog_context_mismatch",
        "economy_context_mismatch",
        "batch_context_mismatch",
        "route_context_mismatch",
    } <= set(_codes(crossed))
    assert "batch_proof_orphan" in _codes(revalidate_fixed_loadout(replace(request, batches=batches[1:])))
    assert "procurement_batch_unreferenced" in _codes(
        revalidate_fixed_loadout(replace(request, node_references=refs[1:]))
    )
    assert "procurement_node_orphan" in _codes(
        revalidate_fixed_loadout(replace(request, node_references=(replace(refs[0], path="unknown"), refs[1])))
    )
    assert revalidate_fixed_loadout(request).valid


def test_malformed_batches_proofs_and_references_fail_closed() -> None:
    request = _request()
    invalid_batch = replace(request.batches[0], purchase_cost_rub=-1)
    unsupported = replace(request.batches[0], source_kind="mystery")
    wrong_amount = replace(request.batches[0], net_cost_rub=14_999)
    duplicate_proof = revalidate_fixed_loadout(
        replace(request, batch_proofs=(*request.batch_proofs, request.batch_proofs[0]))
    )
    missing_proof = revalidate_fixed_loadout(replace(request, batch_proofs=()))
    orphan_proof = replace(request.batch_proofs[0], batch_id="batch:orphan")
    orphan = revalidate_fixed_loadout(replace(request, batch_proofs=(*request.batch_proofs, orphan_proof)))
    bad_ref = replace(request.node_references[0], path="missing/path", procurement_batch_id="missing-batch")
    reused = replace(request.node_references[1], supplied_instance_id=request.node_references[0].supplied_instance_id)

    assert "procurement_batch_invalid" in _codes(revalidate_fixed_loadout(replace(request, batches=(invalid_batch,))))
    assert "procurement_source_unsupported" in _codes(
        revalidate_fixed_loadout(replace(request, batches=(unsupported,)))
    )
    assert "procurement_batch_amount_mismatch" in _codes(
        revalidate_fixed_loadout(replace(request, batches=(wrong_amount,)))
    )
    assert "batch_proof_duplicate" in _codes(duplicate_proof)
    assert "batch_proof_missing" in _codes(missing_proof)
    assert "batch_proof_orphan" in _codes(orphan)
    bad_ref_result = revalidate_fixed_loadout(replace(request, node_references=(bad_ref, *request.node_references[1:])))
    assert {"procurement_node_orphan", "procurement_batch_reference_missing"} <= set(_codes(bad_ref_result))
    assert "supplied_instance_reused" in _codes(
        revalidate_fixed_loadout(replace(request, node_references=(request.node_references[0], reused)))
    )


def test_incremental_paths_and_route_proof_details_are_revalidated() -> None:
    tree = _tree()
    economy = _economy()
    batches, refs, proofs = _route_ledger(tree, economy)
    bad_facts = IncrementalBudgetFacts("p", "q", ("missing/path",), (), 0, True)
    path_result = revalidate_fixed_loadout(
        _request(
            tree=tree,
            economy=economy,
            ledger=(batches, refs, proofs),
            basis=BudgetBasis.INCREMENTAL,
            incremental=bad_facts,
            budget=None,
        )
    )
    assert {"kept_path_orphan", "incremental_root_not_kept"} <= set(_codes(path_result))

    first_batch, first_proof = batches[0], proofs[0]
    proof_missing = replace(first_proof, route_projection=None, route_id=None)
    scope_projection = economy.project_item("muzzle", 1)
    scope_mismatch = replace(
        first_proof,
        route_projection=scope_projection,
        route_id=scope_projection.player.best.route_id,
    )
    cost_mismatch_batch = replace(
        first_batch,
        purchase_cost_rub=first_batch.purchase_cost_rub + 1,
        net_cost_rub=first_batch.net_cost_rub + 1,
    )
    capacity_mismatch = replace(first_proof, capacity_usage=())
    route_projection = first_proof.route_projection
    assert route_projection is not None
    best_route = route_projection.player.best
    assert best_route is not None
    unavailable_route = replace(best_route, available=False)
    unavailable_projection = replace(
        route_projection,
        player=replace(route_projection.player, best=unavailable_route),
    )
    unavailable = replace(first_proof, route_projection=unavailable_projection)

    def with_first_proof(proof: FixedBatchProof) -> LoadoutRevalidationRequest:
        return _request(
            tree=tree,
            economy=economy,
            ledger=(batches, refs, (proof, *proofs[1:])),
            budget=20_000,
        )

    assert "route_proof_missing" in _codes(revalidate_fixed_loadout(with_first_proof(proof_missing)))
    assert "route_batch_scope_mismatch" in _codes(revalidate_fixed_loadout(with_first_proof(scope_mismatch)))
    assert "route_capacity_proof_mismatch" in _codes(revalidate_fixed_loadout(with_first_proof(capacity_mismatch)))
    assert "route_proof_incomplete" in _codes(revalidate_fixed_loadout(with_first_proof(unavailable)))
    assert "route_batch_cost_mismatch" in _codes(
        revalidate_fixed_loadout(
            _request(
                tree=tree,
                economy=economy,
                ledger=((cost_mismatch_batch, *batches[1:]), refs, proofs),
                budget=20_000,
            )
        )
    )
    preset_route = replace(
        _request().batch_proofs[0],
        route_projection=first_proof.route_projection,
        route_id=first_proof.route_id,
    )
    assert "preset_route_projection_forbidden" in _codes(
        revalidate_fixed_loadout(replace(_request(), batch_proofs=(preset_route,)))
    )


def test_attribute_diagnostics_and_cost_overflow_are_explicit() -> None:
    request = _request()
    attributes = revalidate_fixed_loadout(
        replace(
            request,
            attribute_bounds=(
                AttributeBound("ergonomics", minimum=45_001),
                AttributeBound("recoil", maximum=89_999),
                AttributeBound("missing", minimum=0),
                AttributeBound("scale", minimum=0, scale=10),
            ),
        )
    )
    assert {
        "attribute_below_minimum",
        "attribute_above_maximum",
        "attribute_fact_missing",
        "attribute_scale_mismatch",
    } <= set(_codes(attributes))

    paths = _paths(request.tree)
    huge_batches: tuple[ProcurementBatch, ...] = (
        ProcurementBatch("huge:1", "route", "optic", MAX_SCALED_INTEGER, 0, MAX_SCALED_INTEGER, ()),
        ProcurementBatch("huge:2", "route", "muzzle", MAX_SCALED_INTEGER, 0, MAX_SCALED_INTEGER, ()),
    )
    huge_refs = (
        ProcurementNodeReference(paths["optic"], "optic", "i1", "huge:1"),
        ProcurementNodeReference(paths["muzzle"], "muzzle", "i2", "huge:2"),
    )
    huge_proofs = (
        FixedBatchProof("huge:1", request.target_context.identity, True, (), True),
        FixedBatchProof("huge:2", request.target_context.identity, True, (), True),
    )
    huge_batches = tuple(replace(row, source_kind="default_preset") for row in huge_batches)
    overflow = revalidate_fixed_loadout(
        replace(request, batches=huge_batches, node_references=huge_refs, batch_proofs=huge_proofs)
    )
    assert "procurement_cost_overflow" in _codes(overflow)
