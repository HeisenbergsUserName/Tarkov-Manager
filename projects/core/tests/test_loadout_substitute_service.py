from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from tarkov_optimizer_cli.economy import GameMode
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.errors import EXIT_CONFLICT, AppError
from tarkov_optimizer_cli.loadout_catalog_repository import LoadedLoadoutCatalog
from tarkov_optimizer_cli.loadout_economy import LoadoutEconomyProjection
from tarkov_optimizer_cli.loadout_execution import (
    CancellationReason,
    ExecutionControl,
    ExecutionPhase,
    ProgressSnapshot,
)
from tarkov_optimizer_cli.loadout_lifecycle import LoadoutResult, ResultSource, open_result
from tarkov_optimizer_cli.loadout_ports import (
    ApplicationDiagnostic,
    DeliveryCandidate,
    FrozenJsonObject,
    SolverStatus,
)
from tarkov_optimizer_cli.loadout_repository import LoadoutNodeRecord
from tarkov_optimizer_cli.loadout_reprice_service import FixedTreeRevalidationEvidence
from tarkov_optimizer_cli.loadout_requests import (
    ExportFormat,
    ExportRequest,
    LoadoutCommand,
    OutputOptions,
    SaveRequest,
    SubstituteRequest,
)
from tarkov_optimizer_cli.loadout_result_mapper import LoadoutPersistenceRequest
from tarkov_optimizer_cli.loadout_snapshot import (
    FrozenLoadoutSnapshot,
    SnapshotCapabilityProfile,
    SnapshotSelector,
)
from tarkov_optimizer_cli.loadout_substitute_command import (
    dispatch_loadout_substitute,
    register_loadout_substitute_parser,
    substitute_request_from_namespace,
)
from tarkov_optimizer_cli.loadout_substitute_service import (
    LoadoutSubstituteService,
    SubstituteCandidateView,
    SubstituteEvaluation,
    SubstituteServiceRequest,
)
from tarkov_optimizer_cli.loadout_tree import InstallationEdge, ScaledAttributes, build_installation_tree
from tarkov_optimizer_cli.result_export import ResultExportFormat, ResultExportReceipt
from tarkov_optimizer_cli.stored_loadout_hydrator import (
    FrozenLoadoutApplicationResult,
    FrozenLoadoutOpen,
    FrozenPersistenceState,
)

PARENT_ID = "1" * 64
CHILD_ID = "2" * 64
SOLUTION_ID = "3" * 64


def _tree_nodes(child_item_id: str) -> tuple[str, tuple[LoadoutNodeRecord, ...]]:
    tree = build_installation_tree(
        "gun",
        (InstallationEdge("root", "optic-ref", "optic", child_item_id),),
        root_ref="root",
        root_attributes=ScaledAttributes(1000, ()),
    )
    instance_by_path = {row.path: row for row in tree.instances}
    nodes = tuple(
        LoadoutNodeRecord(
            row.instance_id,
            row.item_id,
            row.path,
            row.occurrence,
            None if row.parent_path is None else instance_by_path[row.parent_path].instance_id,
            row.slot_id,
        )
        for row in tree.instances
    )
    return tree.solution_id, nodes


PARENT_STRUCTURE_ID, PARENT_NODES = _tree_nodes("optic-old")
CHILD_STRUCTURE_ID, CHILD_NODES = _tree_nodes("optic-balanced")


def _tree_nodes_with_remote(
    optic_item_id: str,
    muzzle_item_id: str,
) -> tuple[str, tuple[LoadoutNodeRecord, ...]]:
    tree = build_installation_tree(
        "gun",
        (
            InstallationEdge("root", "optic-ref", "optic", optic_item_id),
            InstallationEdge("root", "muzzle-ref", "muzzle", muzzle_item_id),
        ),
        root_ref="root",
        root_attributes=ScaledAttributes(1000, ()),
    )
    instance_by_path = {row.path: row for row in tree.instances}
    nodes = tuple(
        LoadoutNodeRecord(
            row.instance_id,
            row.item_id,
            row.path,
            row.occurrence,
            None if row.parent_path is None else instance_by_path[row.parent_path].instance_id,
            row.slot_id,
        )
        for row in tree.instances
    )
    return tree.solution_id, nodes


def _context(
    *,
    mode: GameMode = "pve",
    generation: str = "eco-2",
    profile: str | None = "profile-1",
) -> ComputationContext:
    return ComputationContext(16, mode, "cat-2", generation, profile, "loadout-v1", ())


def _snapshot(context: ComputationContext) -> FrozenLoadoutSnapshot:
    return FrozenLoadoutSnapshot(
        context,
        cast(LoadedLoadoutCatalog, object()),
        cast(LoadoutEconomyProjection, object()),
        "2026-09-29T00:00:00Z",
        SnapshotCapabilityProfile.OPTIMIZATION,
        None,
    )


def _opened(
    context: ComputationContext,
    target: ComputationContext,
    *,
    child: bool = False,
    structure: str | None = None,
    nodes: tuple[LoadoutNodeRecord, ...] | None = None,
) -> FrozenLoadoutOpen:
    result_id = CHILD_ID if child else PARENT_ID
    source = ResultSource.SUBSTITUTE if child else ResultSource.OPTIMIZE
    structure = structure or (CHILD_STRUCTURE_ID if child else PARENT_STRUCTURE_ID)
    nodes = nodes or (CHILD_NODES if child else PARENT_NODES)
    parent = PARENT_ID if child else None
    lifecycle = LoadoutResult(result_id, source, structure, context, 100, 90, True, (), 0, parent)
    application = FrozenLoadoutApplicationResult(
        1,
        LoadoutCommand.SUBSTITUTE if child else LoadoutCommand.PRESET,
        SolverStatus.OPTIMAL,
        context,
        {},
        0,
        False,
        (),
        (),
        (),
        FrozenPersistenceState(True, True, result_id, parent),
        (),
        {"storage": {"structureId": structure}},
        lifecycle,
        SOLUTION_ID,
        (),
        nodes,
        None,
        "2026-09-29T00:00:00Z",
    )
    return FrozenLoadoutOpen(application, open_result(lifecycle, target))


def _request(
    context: ComputationContext,
    *,
    apply: str | None = None,
    output: OutputOptions | None = None,
    candidates: tuple[str, ...] = ("optic-wrong-mount", "optic-balanced", "optic-local-best"),
) -> SubstituteServiceRequest:
    selector = SnapshotSelector(
        context.mode,
        SnapshotCapabilityProfile.OPTIMIZATION,
        profile_revision_id=context.profile_revision,
    )
    core = SubstituteRequest(selector, PARENT_ID, "gun/optic:optic-old@0", candidates, output or OutputOptions())
    return SubstituteServiceRequest(core, apply)


def _candidate_views() -> tuple[SubstituteCandidateView, ...]:
    return (
        SubstituteCandidateView(
            "optic-balanced",
            True,
            True,
            True,
            "gun/optic:optic-balanced@0",
            (("gun/optic:optic-old@0", "gun/optic:optic-balanced@0"),),
        ),
        SubstituteCandidateView(
            "optic-local-best",
            False,
            False,
            True,
            rejection_codes=("item_conflict",),
            conflict_paths=("gun/muzzle:muzzle-brake@0", "gun/optic:optic-local-best@0"),
        ),
        SubstituteCandidateView(
            "optic-wrong-mount",
            False,
            False,
            True,
            rejection_codes=("parent_slot_not_allowed",),
            conflict_paths=("gun/optic:optic-wrong-mount@0",),
        ),
    )


class _SnapshotPort:
    def __init__(self, snapshot: FrozenLoadoutSnapshot) -> None:
        self.snapshot = snapshot
        self.drift = False
        self.cancel_execution: ExecutionControl | None = None

    def freeze(self, selector: SnapshotSelector) -> FrozenLoadoutSnapshot:
        assert selector.mode == self.snapshot.context.mode
        return self.snapshot

    def assert_current(self, snapshot: FrozenLoadoutSnapshot) -> None:
        assert snapshot is self.snapshot
        if self.cancel_execution is not None:
            self.cancel_execution.stop_token.request_stop(CancellationReason.EXPLICIT)
        if self.drift:
            raise AppError("loadout_snapshot_drift", "drift", EXIT_CONFLICT)


class _Lifecycle:
    def __init__(self, parent_context: ComputationContext, target_context: ComputationContext) -> None:
        self.parent_context = parent_context
        self.target_context = target_context
        self.saved: list[LoadoutPersistenceRequest] = []
        self.fail = False
        self.parent_structure = PARENT_STRUCTURE_ID
        self.parent_nodes = PARENT_NODES

    def open(self, result_id: str, *, target_context: ComputationContext) -> FrozenLoadoutOpen:
        assert result_id == PARENT_ID
        return _opened(
            self.parent_context,
            target_context,
            structure=self.parent_structure,
            nodes=self.parent_nodes,
        )

    def save(self, request: LoadoutPersistenceRequest) -> FrozenLoadoutOpen:
        if self.fail:
            raise AppError("delivery_rolled_back", "rollback", EXIT_CONFLICT)
        self.saved.append(request)
        return _opened(
            request.context,
            request.context,
            child=True,
            structure=request.structure_id,
            nodes=request.nodes,
        )

    def save_and_export(
        self,
        request: LoadoutPersistenceRequest,
        exports: tuple[tuple[Path, ResultExportFormat], ...],
    ) -> tuple[FrozenLoadoutOpen, tuple[ResultExportReceipt, ...]]:
        opened = self.save(request)
        receipts = tuple(
            ResultExportReceipt(CHILD_ID, output_format, path.name, "e" * 64, 12) for path, output_format in exports
        )
        return opened, receipts


class _Evaluator:
    def __init__(self) -> None:
        self.mutate: Callable[[SubstituteEvaluation], SubstituteEvaluation] | None = None
        self.cancel_after = False

    def evaluate(
        self,
        request: SubstituteServiceRequest,
        snapshot: FrozenLoadoutSnapshot,
        source: FrozenLoadoutOpen,
        execution: ExecutionControl,
    ) -> SubstituteEvaluation:
        assert source.result.lifecycle.result_id == PARENT_ID
        assert execution.poll().requested is False
        domain = {"contract": "loadout.substitute.v1", "storage": {"completeTree": True}}
        delivery = DeliveryCandidate(
            LoadoutCommand.SUBSTITUTE,
            SolverStatus.OPTIMAL,
            FrozenJsonObject.from_mapping(request.to_dict()),
            FrozenJsonObject.from_mapping(snapshot.context.as_dict()),
            snapshot.context_identity,
            FrozenJsonObject.from_mapping(domain),
            False,
            (),
        )
        if request.apply_candidate_id is None:
            result = SubstituteEvaluation(_candidate_views(), delivery)
            if self.cancel_after:
                execution.stop_token.request_stop(CancellationReason.EXPLICIT)
            return result if self.mutate is None else self.mutate(result)
        persistence = LoadoutPersistenceRequest(
            LoadoutCommand.SUBSTITUTE,
            SolverStatus.OPTIMAL,
            snapshot.context,
            request.to_dict(),
            SOLUTION_ID,
            CHILD_STRUCTURE_ID,
            domain,
            (),
            CHILD_NODES,
            ResultSource.SUBSTITUTE,
            100,
            90,
            True,
            parent_result_id=PARENT_ID,
        )
        result = SubstituteEvaluation(_candidate_views(), delivery, request.apply_candidate_id, persistence)
        if self.cancel_after:
            execution.stop_token.request_stop(CancellationReason.EXPLICIT)
        return result if self.mutate is None else self.mutate(result)


class _Revalidator:
    def __init__(self, context: ComputationContext) -> None:
        self.valid = True
        self.context = context
        self.structure_id = CHILD_STRUCTURE_ID
        self.mutate: Callable[[FixedTreeRevalidationEvidence], FixedTreeRevalidationEvidence] | None = None
        self.cancel_execution: ExecutionControl | None = None

    def revalidate(
        self,
        request: SubstituteServiceRequest,
        snapshot: FrozenLoadoutSnapshot,
        evaluation: SubstituteEvaluation,
    ) -> FixedTreeRevalidationEvidence:
        assert request.apply_candidate_id == evaluation.applied_candidate_id
        result = FixedTreeRevalidationEvidence(
            self.context.identity,
            self.structure_id,
            True,
            self.valid,
            90,
            100,
            (),
            (ApplicationDiagnostic("full_tree_revalidated"),),
        )
        if self.cancel_execution is not None:
            self.cancel_execution.stop_token.request_stop(CancellationReason.EXPLICIT)
        return result if self.mutate is None else self.mutate(result)


class _CancelOnFinalDelivery:
    def __init__(self) -> None:
        self.execution: ExecutionControl | None = None

    def emit(self, progress: ProgressSnapshot) -> None:
        if progress.phase is ExecutionPhase.DELIVER and progress.completed_units == 4:
            assert self.execution is not None
            self.execution.stop_token.request_stop(CancellationReason.EXPLICIT)


def _fixture(
    request: SubstituteServiceRequest,
    *,
    parent_context: ComputationContext | None = None,
) -> tuple[LoadoutSubstituteService, _SnapshotPort, _Lifecycle, _Evaluator, _Revalidator]:
    target = _context(
        mode=cast(GameMode, request.request.snapshot.mode), profile=request.request.snapshot.profile_revision_id
    )
    snapshot = _SnapshotPort(_snapshot(target))
    lifecycle = _Lifecycle(parent_context or _context(generation="eco-1"), target)
    evaluator = _Evaluator()
    revalidator = _Revalidator(target)
    return (
        LoadoutSubstituteService(snapshot, lifecycle, evaluator, revalidator),
        snapshot,
        lifecycle,
        evaluator,
        revalidator,
    )


def test_substitute_golden_uses_complete_tree_and_reports_remote_conflict_stably() -> None:
    request = _request(_context())
    service, _, lifecycle, _, _ = _fixture(request)

    result = service.run(request, ExecutionControl.start())

    assert [row.candidate_item_id for row in result.candidates] == [
        "optic-balanced",
        "optic-local-best",
        "optic-wrong-mount",
    ]
    remote = result.candidates[1]
    assert remote.selectable is False
    assert remote.rejection_codes == ("item_conflict",)
    assert "gun/muzzle:muzzle-brake@0" in remote.conflict_paths
    assert all(row.full_tree_simulated for row in result.candidates)
    assert result.application.persistence.saved is False
    assert lifecycle.saved == []


def test_applied_substitute_revalidates_and_saves_immutable_child() -> None:
    output = OutputOptions(SaveRequest("sub-1"), (ExportRequest(ExportFormat.JSON, "substitute.json"),))
    request = _request(_context(), apply="optic-balanced", output=output)
    service, _, lifecycle, _, _ = _fixture(request)

    result = service.run(request, ExecutionControl.start())

    assert result.applied_candidate_id == "optic-balanced"
    assert result.application.persistence.result_id == CHILD_ID
    assert result.application.persistence.parent_result_id == PARENT_ID
    assert result.application.exports[0].artifact_name == "substitute.json"
    assert lifecycle.saved[0].source is ResultSource.SUBSTITUTE
    assert lifecycle.saved[0].parent_result_id == PARENT_ID
    assert lifecycle.saved[0].structure_id == CHILD_STRUCTURE_ID
    assert lifecycle.saved[0].diagnostics[0].code == "full_tree_revalidated"
    assert result.application.diagnostics[0].code == "full_tree_revalidated"
    assert result.application.domain.to_dict() == lifecycle.saved[0].domain
    assert result.application.domain.to_dict()["appliedCandidateId"] == "optic-balanced"


def test_substitute_allows_stale_economy_but_rejects_cross_mode_or_profile() -> None:
    request = _request(_context(generation="eco-2"))
    service, _, _, _, _ = _fixture(request, parent_context=_context(generation="eco-1"))
    assert service.run(request, ExecutionControl.start()).application.status is SolverStatus.OPTIMAL

    cases = (
        (_context(mode="pvp"), "loadout_parent_mode_mismatch"),
        (_context(profile="profile-2"), "loadout_parent_profile_mismatch"),
    )
    for target, code in cases:
        isolated = _request(target)
        service, _, lifecycle, _, _ = _fixture(isolated, parent_context=_context())
        with pytest.raises(AppError) as caught:
            service.run(isolated, ExecutionControl.start())
        assert caught.value.code == code
        assert lifecycle.saved == []


def test_rejected_apply_invalid_tree_stale_context_and_rollback_never_publish() -> None:
    output = OutputOptions(SaveRequest("sub"))
    rejected = _request(_context(), apply="optic-local-best", output=output)
    service, _, lifecycle, _, _ = _fixture(rejected)
    with pytest.raises(AppError) as candidate_error:
        service.run(rejected, ExecutionControl.start())
    assert candidate_error.value.code == "loadout_substitute_candidate_not_selectable"
    assert lifecycle.saved == []

    accepted = _request(_context(), apply="optic-balanced", output=output)
    service, snapshot, lifecycle, _, revalidator = _fixture(accepted)
    revalidator.valid = False
    with pytest.raises(AppError) as invalid:
        service.run(accepted, ExecutionControl.start())
    assert invalid.value.code == "loadout_substitute_revalidation_failed"
    assert lifecycle.saved == []

    revalidator.valid = True
    snapshot.drift = True
    with pytest.raises(AppError) as stale:
        service.run(accepted, ExecutionControl.start())
    assert stale.value.code == "loadout_snapshot_drift"
    assert lifecycle.saved == []

    snapshot.drift = False
    lifecycle.fail = True
    with pytest.raises(AppError) as rollback:
        service.run(accepted, ExecutionControl.start())
    assert rollback.value.code == "delivery_rolled_back"
    assert lifecycle.saved == []


def test_substitute_cancellation_after_each_external_stage_never_publishes() -> None:
    request = _request(_context(), apply="optic-balanced", output=OutputOptions(SaveRequest("save")))
    for stage in ("evaluation", "revalidation", "snapshot", "delivery"):
        service, snapshot, lifecycle, evaluator, revalidator = _fixture(request)
        sink = _CancelOnFinalDelivery() if stage == "delivery" else None
        execution = ExecutionControl.start(progress_sink=sink)
        if sink is not None:
            sink.execution = execution
        if stage == "evaluation":
            evaluator.cancel_after = True
        elif stage == "revalidation":
            revalidator.cancel_execution = execution
        elif stage == "snapshot":
            snapshot.cancel_execution = execution
        with pytest.raises(AppError) as cancelled:
            service.run(request, execution)
        assert cancelled.value.code == "loadout_cancelled"
        assert lifecycle.saved == []


def test_substitute_rejects_undeclared_remote_tree_changes() -> None:
    request = _request(_context(), apply="optic-balanced", output=OutputOptions(SaveRequest("save")))
    service, _, lifecycle, evaluator, revalidator = _fixture(request)
    parent_structure, parent_nodes = _tree_nodes_with_remote("optic-old", "muzzle-old")
    child_structure, child_nodes = _tree_nodes_with_remote("optic-balanced", "muzzle-other")
    lifecycle.parent_structure = parent_structure
    lifecycle.parent_nodes = parent_nodes
    evaluator.mutate = lambda row: replace(
        row,
        persistence=(
            replace(row.persistence, structure_id=child_structure, nodes=child_nodes)
            if row.persistence is not None
            else None
        ),
    )
    revalidator.structure_id = child_structure
    with pytest.raises(AppError) as mismatch:
        service.run(request, ExecutionControl.start())
    assert mismatch.value.code == "loadout_substitute_path_change_mismatch"
    assert lifecycle.saved == []


def test_substitute_parent_nodes_domain_and_binding_contracts_fail_closed() -> None:
    request = _request(_context(), apply="optic-balanced", output=OutputOptions(SaveRequest("save")))

    service, _, lifecycle, evaluator, _ = _fixture(request)
    evaluator.mutate = lambda row: replace(
        row,
        persistence=replace(row.persistence, nodes=()) if row.persistence is not None else None,
    )
    with pytest.raises(AppError) as nodes:
        service.run(request, ExecutionControl.start())
    assert nodes.value.code == "loadout_substitute_structure_nodes_invalid"

    service, _, lifecycle, _, _ = _fixture(request)
    lifecycle.parent_structure = "wrong"
    with pytest.raises(AppError) as parent:
        service.run(request, ExecutionControl.start())
    assert parent.value.code == "loadout_parent_structure_identity_mismatch"

    service, _, lifecycle, evaluator, _ = _fixture(request)
    evaluator.mutate = lambda row: replace(
        row,
        persistence=replace(row.persistence, source=ResultSource.REPRICE) if row.persistence is not None else None,
    )
    with pytest.raises(AppError) as source:
        service.run(request, ExecutionControl.start())
    assert source.value.code == "loadout_substitute_source_mismatch"

    service, _, lifecycle, evaluator, _ = _fixture(request)
    evaluator.mutate = lambda row: replace(
        row,
        persistence=replace(row.persistence, parent_result_id=None) if row.persistence is not None else None,
    )
    with pytest.raises(AppError) as missing_parent:
        service.run(request, ExecutionControl.start())
    assert missing_parent.value.code == "loadout_parent_required"

    conflicting_domain = {
        "contract": "loadout.substitute.v1",
        "storage": {"completeTree": True},
        "substituteCandidates": [],
    }
    service, _, lifecycle, evaluator, _ = _fixture(request)
    evaluator.mutate = lambda row: replace(
        row,
        delivery=replace(row.delivery, domain=FrozenJsonObject.from_mapping(conflicting_domain)),
        persistence=(replace(row.persistence, domain=conflicting_domain) if row.persistence is not None else None),
    )
    with pytest.raises(AppError) as domain:
        service.run(request, ExecutionControl.start())
    assert domain.value.code == "loadout_substitute_domain_mismatch"

    root_target = replace(request, request=replace(request.request, target_path="gun"))
    service, _, lifecycle, _, _ = _fixture(root_target)
    with pytest.raises(AppError) as target:
        service.run(root_target, ExecutionControl.start())
    assert target.value.code == "loadout_substitute_target_path_mismatch"

    service, _, lifecycle, evaluator, _ = _fixture(request)
    evaluator.mutate = lambda row: replace(
        row,
        candidates=(
            replace(
                row.candidates[0],
                path_changes=(
                    ("gun/optic:optic-old@0", "gun/optic:optic-balanced@0"),
                    ("missing", "missing-new"),
                ),
            ),
            *row.candidates[1:],
        ),
    )
    with pytest.raises(AppError) as paths:
        service.run(request, ExecutionControl.start())
    assert paths.value.code == "loadout_substitute_path_change_mismatch"


def test_substitute_command_fragment_maps_enumerate_and_apply_argv() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    register_loadout_substitute_parser(commands)
    args = parser.parse_args(
        [
            "substitute",
            "--result",
            PARENT_ID,
            "--target-path",
            "gun/optic:optic-old@0",
            "--candidate",
            "optic-local-best",
            "--candidate",
            "optic-balanced",
            "--candidate",
            "optic-wrong-mount",
            "--apply",
            "optic-balanced",
            "--mode",
            "pve",
            "--profile-revision",
            "profile-1",
        ]
    )
    request = substitute_request_from_namespace(args)
    service, *_ = _fixture(request)

    payload = dispatch_loadout_substitute(args, service, ExecutionControl.start())

    assert payload["command"] == "substitute"
    domain = cast(dict[str, object], payload["domain"])
    rows = cast(list[dict[str, object]], domain["substituteCandidates"])
    assert [row["candidateItemId"] for row in rows] == ["optic-balanced", "optic-local-best", "optic-wrong-mount"]
    assert domain["appliedCandidateId"] == "optic-balanced"


def test_substitute_value_objects_reject_local_only_or_ambiguous_candidates() -> None:
    with pytest.raises(ValueError, match="complete-tree"):
        SubstituteCandidateView("candidate", True, False, False, rejection_codes=("attributes_unknown",))
    with pytest.raises(ValueError, match="diagnostics"):
        SubstituteCandidateView("candidate", True, False, True)
    with pytest.raises(ValueError, match="structural"):
        SubstituteCandidateView("candidate", False, True, True)
    with pytest.raises(ValueError, match="replacement path"):
        SubstituteCandidateView("candidate", True, True, True)
    with pytest.raises(ValueError, match="requires --apply"):
        _request(_context(), output=OutputOptions(SaveRequest("save")))
    with pytest.raises(ValueError, match="included"):
        _request(_context(), apply="missing", candidates=("optic-balanced",))


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (
            lambda row: replace(row, delivery=replace(row.delivery, command=LoadoutCommand.OPTIMIZE)),
            "loadout_substitute_command_mismatch",
        ),
        (
            lambda row: replace(row, delivery=replace(row.delivery, context_identity="wrong")),
            "loadout_substitute_context_mismatch",
        ),
        (
            lambda row: replace(row, delivery=replace(row.delivery, request=FrozenJsonObject.from_mapping({}))),
            "loadout_substitute_request_mismatch",
        ),
        (
            lambda row: replace(row, delivery=replace(row.delivery, incomplete_reasons=("partial",))),
            "loadout_substitute_incomplete",
        ),
        (
            lambda row: replace(row, delivery=replace(row.delivery, status=SolverStatus.INFEASIBLE)),
            "loadout_substitute_status_not_publishable",
        ),
        (
            lambda row: replace(
                row,
                candidates=(replace(row.candidates[0], candidate_item_id="other"), *row.candidates[1:]),
            ),
            "loadout_substitute_candidate_set_mismatch",
        ),
        (
            lambda row: replace(row, applied_candidate_id="optic-local-best"),
            "loadout_substitute_apply_mismatch",
        ),
        (
            lambda row: replace(
                row,
                candidates=(
                    replace(
                        row.candidates[0],
                        replacement_path="gun/optic:optic-other@0",
                        path_changes=(("gun/optic:optic-old@0", "gun/optic:optic-other@0"),),
                    ),
                    *row.candidates[1:],
                ),
            ),
            "loadout_substitute_candidate_node_mismatch",
        ),
        (
            lambda row: replace(row, persistence=replace(row.persistence, request={}) if row.persistence else None),
            "loadout_substitute_persistence_request_mismatch",
        ),
        (
            lambda row: replace(
                row,
                persistence=(
                    replace(row.persistence, status=SolverStatus.FEASIBLE) if row.persistence is not None else None
                ),
            ),
            "loadout_substitute_projection_mismatch",
        ),
    ],
)
def test_substitute_enumeration_adapter_edges_never_publish(
    mutate: Callable[[SubstituteEvaluation], SubstituteEvaluation],
    code: str,
) -> None:
    request = _request(_context(), apply="optic-balanced", output=OutputOptions(SaveRequest("save")))
    service, _, lifecycle, evaluator, _ = _fixture(request)
    evaluator.mutate = mutate
    with pytest.raises(AppError) as caught:
        service.run(request, ExecutionControl.start())
    assert caught.value.code == code
    assert lifecycle.saved == []


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda row: replace(row, context_identity="wrong"), "loadout_substitute_revalidation_scope_mismatch"),
        (lambda row: replace(row, complete_tree=False), "loadout_substitute_revalidation_failed"),
        (lambda row: replace(row, structure_id="structure-parent"), "loadout_substitute_structure_mismatch"),
        (lambda row: replace(row, budget_max_rub=101), "loadout_parent_budget_mismatch"),
        (lambda row: replace(row, actual_cost_rub=91), "loadout_substitute_cost_mismatch"),
        (
            lambda row: replace(row, violation_codes=("budget_exceeded",)),
            "loadout_substitute_violation_forbidden",
        ),
    ],
)
def test_substitute_revalidation_edges_never_publish(
    mutate: Callable[[FixedTreeRevalidationEvidence], FixedTreeRevalidationEvidence],
    code: str,
) -> None:
    request = _request(_context(), apply="optic-balanced", output=OutputOptions(SaveRequest("save")))
    service, _, lifecycle, _, revalidator = _fixture(request)
    revalidator.mutate = mutate
    with pytest.raises(AppError) as caught:
        service.run(request, ExecutionControl.start())
    assert caught.value.code == code
    assert lifecycle.saved == []


def test_substitute_value_object_and_input_guards() -> None:
    accepted = _candidate_views()[0]
    with pytest.raises(ValueError, match="flags"):
        replace(accepted, selectable=cast(bool, 1))
    with pytest.raises(ValueError, match="tuple"):
        replace(accepted, path_changes=cast(tuple[tuple[str, str], ...], []))
    with pytest.raises(ValueError, match="unique source"):
        replace(accepted, path_changes=(("old", "new"), ("old", "newer")))
    with pytest.raises(ValueError, match="unique destination"):
        replace(accepted, path_changes=(("old", "new"), ("older", "new")))
    with pytest.raises(ValueError, match="duplicates"):
        replace(accepted, conflict_paths=("path", "path"))
    with pytest.raises(ValueError, match="request must"):
        SubstituteServiceRequest(cast(SubstituteRequest, object()))

    request = _request(_context())
    delivery = (
        _Evaluator()
        .evaluate(
            request,
            _snapshot(_context()),
            _opened(_context(), _context()),
            ExecutionControl.start(),
        )
        .delivery
    )
    with pytest.raises(ValueError, match="typed candidates"):
        SubstituteEvaluation((), delivery)
    with pytest.raises(ValueError, match="IDs must be unique"):
        SubstituteEvaluation((accepted, accepted), delivery)
    with pytest.raises(ValueError, match="DeliveryCandidate"):
        SubstituteEvaluation((accepted,), cast(DeliveryCandidate, object()))
    with pytest.raises(ValueError, match="enumeration cannot"):
        SubstituteEvaluation(
            (accepted,),
            delivery,
            persistence=cast(LoadoutPersistenceRequest, object()),
        )
    with pytest.raises(ValueError, match="requires persistence"):
        SubstituteEvaluation((accepted,), delivery, "optic-balanced")

    service, _, _, _, _ = _fixture(request)
    with pytest.raises(AppError) as bad_request:
        service.run(cast(SubstituteServiceRequest, object()), ExecutionControl.start())
    assert bad_request.value.code == "loadout_substitute_request_invalid"
    with pytest.raises(ValueError, match="ExecutionControl"):
        service.run(request, cast(ExecutionControl, object()))


def test_substitute_command_rejects_inline_output_options() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    register_loadout_substitute_parser(commands)
    base = [
        "substitute",
        "--result",
        PARENT_ID,
        "--target-path",
        "gun/optic:optic-old@0",
        "--apply",
        "optic-balanced",
        "--mode",
        "pve",
    ]
    mapped = substitute_request_from_namespace(parser.parse_args(base))
    assert not mapped.request.output.requested
    for flag in ("--save-key", "--export-json", "--export-markdown"):
        with pytest.raises(SystemExit):
            parser.parse_args([*base, flag, "removed"])
    with pytest.raises(SystemExit):
        parser.parse_args(["substitute", "--result", PARENT_ID, "--target-path", " ", "--mode", "pve"])
