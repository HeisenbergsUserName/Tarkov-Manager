from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from dataclasses import FrozenInstanceError, replace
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
    PersistenceReceipt,
    SolverStatus,
)
from tarkov_optimizer_cli.loadout_repository import LoadoutNodeRecord
from tarkov_optimizer_cli.loadout_reprice_command import (
    dispatch_loadout_reprice,
    load_manual_tree_document,
    register_loadout_reprice_parser,
    reprice_request_from_namespace,
)
from tarkov_optimizer_cli.loadout_reprice_service import (
    FixedTreeRevalidationEvidence,
    LoadoutRepriceService,
    ManualTreeContext,
    ManualTreeDocument,
    ManualTreeNode,
    RepriceEvaluation,
    RepriceServiceRequest,
    canonical_loadout_structure_id,
)
from tarkov_optimizer_cli.loadout_requests import (
    ExportFormat,
    ExportRequest,
    LoadoutCommand,
    OutputOptions,
    SaveRequest,
)
from tarkov_optimizer_cli.loadout_result_mapper import LoadoutPersistenceRequest
from tarkov_optimizer_cli.loadout_snapshot import (
    FrozenLoadoutSnapshot,
    SnapshotCapabilityProfile,
    SnapshotSelector,
)
from tarkov_optimizer_cli.loadout_tree import InstallationEdge, ScaledAttributes, build_installation_tree
from tarkov_optimizer_cli.result_export import ResultExportFormat, ResultExportReceipt
from tarkov_optimizer_cli.stored_loadout_hydrator import (
    FrozenLoadoutApplicationResult,
    FrozenLoadoutOpen,
    FrozenPersistenceState,
)

PARENT_ID = "a" * 64
CHILD_ID = "c" * 64
SOLUTION_ID = "b" * 64


def _tree_nodes(child_item_id: str = "optic") -> tuple[str, tuple[LoadoutNodeRecord, ...]]:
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


PARENT_STRUCTURE_ID, PARENT_NODES = _tree_nodes()


def _context(
    *,
    mode: GameMode = "pve",
    generation: str = "eco-2",
    profile: str | None = "profile-1",
) -> ComputationContext:
    return ComputationContext(16, mode, "cat-2", generation, profile, "loadout-v1", ())


def _snapshot(context: ComputationContext) -> FrozenLoadoutSnapshot:
    selector = SnapshotSelector(
        context.mode,
        SnapshotCapabilityProfile.OPTIMIZATION,
        profile_revision_id=context.profile_revision,
    )
    return FrozenLoadoutSnapshot(
        context,
        cast(LoadedLoadoutCatalog, object()),
        cast(LoadoutEconomyProjection, object()),
        "2026-09-29T00:00:00Z",
        SnapshotCapabilityProfile.OPTIMIZATION,
        selector,
    )


def _opened(
    *,
    context: ComputationContext,
    target: ComputationContext,
    result_id: str = PARENT_ID,
    source: ResultSource = ResultSource.OPTIMIZE,
    structure_id: str = PARENT_STRUCTURE_ID,
    nodes: tuple[LoadoutNodeRecord, ...] = PARENT_NODES,
    budget: int | None = 100,
    actual: int = 90,
    parent_result_id: str | None = None,
    valid: bool = True,
) -> FrozenLoadoutOpen:
    violations = () if valid else ("budget_exceeded",)
    overage = 0 if valid or budget is None else actual - budget
    lifecycle = LoadoutResult(
        result_id,
        source,
        structure_id,
        context,
        budget,
        actual,
        valid,
        violations,
        overage,
        parent_result_id,
    )
    application = FrozenLoadoutApplicationResult(
        1,
        LoadoutCommand.PRESET,
        SolverStatus.OPTIMAL,
        context,
        {},
        0,
        False,
        (),
        (),
        (),
        FrozenPersistenceState(True, True, result_id, parent_result_id),
        (),
        {"storage": {"structureId": structure_id}},
        lifecycle,
        SOLUTION_ID,
        (),
        nodes,
        None,
        "2026-09-29T00:00:00Z",
    )
    return FrozenLoadoutOpen(application, open_result(lifecycle, target))


def _manual(context: ComputationContext, *, budget: int | None = 100) -> ManualTreeDocument:
    return ManualTreeDocument(
        ManualTreeContext(
            context.mode,
            context.schema_version,
            context.catalog_revision,
            context.economy_generation,
            context.profile_revision,
            context.rules_version,
            context.parameters,
        ),
        "gun",
        (
            ManualTreeNode("gun", "gun", None, None),
            ManualTreeNode("gun/optic:optic@0", "optic", "gun", "optic"),
        ),
        budget,
    )


def _request(
    context: ComputationContext,
    *,
    source_result_id: str | None = PARENT_ID,
    manual: ManualTreeDocument | None = None,
    allow: bool = False,
    output: OutputOptions | None = None,
) -> RepriceServiceRequest:
    selector = SnapshotSelector(
        context.mode,
        SnapshotCapabilityProfile.OPTIMIZATION,
        profile_revision_id=context.profile_revision,
    )
    return RepriceServiceRequest(selector, source_result_id, manual, allow, output or OutputOptions())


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
    def __init__(self, source: FrozenLoadoutOpen) -> None:
        self.source = source
        self.saved: list[LoadoutPersistenceRequest] = []
        self.fail = False
        self.bad_receipt = False

    def open(self, result_id: str, *, target_context: ComputationContext) -> FrozenLoadoutOpen:
        assert result_id == self.source.result.lifecycle.result_id
        return _opened(
            context=self.source.result.context,
            target=target_context,
            result_id=result_id,
            source=self.source.result.lifecycle.source,
            structure_id=self.source.result.lifecycle.structure_id,
            budget=self.source.result.lifecycle.budget_max_rub,
            actual=self.source.result.lifecycle.actual_cost_rub,
            valid=self.source.result.lifecycle.valid,
            nodes=self.source.result.nodes,
        )

    def save(self, request: LoadoutPersistenceRequest) -> FrozenLoadoutOpen:
        if self.fail:
            raise AppError("delivery_rolled_back", "rollback", EXIT_CONFLICT)
        self.saved.append(request)
        opened = self._child(request)
        if self.bad_receipt:
            return replace(
                opened,
                result=replace(
                    opened.result,
                    persistence=FrozenPersistenceState(True, False, CHILD_ID, request.parent_result_id),
                ),
            )
        return opened

    def save_and_export(
        self,
        request: LoadoutPersistenceRequest,
        exports: tuple[tuple[Path, ResultExportFormat], ...],
    ) -> tuple[FrozenLoadoutOpen, tuple[ResultExportReceipt, ...]]:
        opened = self.save(request)
        receipts = tuple(
            ResultExportReceipt(CHILD_ID, output_format, target.name, "d" * 64, 10) for target, output_format in exports
        )
        return opened, receipts

    @staticmethod
    def _child(request: LoadoutPersistenceRequest) -> FrozenLoadoutOpen:
        invalid = (
            request.source is ResultSource.MANUAL_EDIT
            and request.budget_max_rub is not None
            and (request.actual_cost_rub > request.budget_max_rub)
        )
        return _opened(
            context=request.context,
            target=request.context,
            result_id=CHILD_ID,
            source=request.source,
            structure_id=request.structure_id,
            budget=request.budget_max_rub,
            actual=request.actual_cost_rub,
            parent_result_id=request.parent_result_id,
            valid=not invalid,
            nodes=request.nodes,
        )


class _Evaluator:
    def __init__(self) -> None:
        self.cost = 90
        self.mutate: Callable[[RepriceEvaluation], RepriceEvaluation] | None = None
        self.cancel_after = False

    def evaluate(
        self,
        request: RepriceServiceRequest,
        snapshot: FrozenLoadoutSnapshot,
        source: FrozenLoadoutOpen | ManualTreeDocument,
        execution: ExecutionControl,
    ) -> RepriceEvaluation:
        assert execution.poll().requested is False
        if isinstance(source, FrozenLoadoutOpen):
            structure_id = source.result.lifecycle.structure_id
            nodes = source.result.nodes
            budget = source.result.lifecycle.budget_max_rub
            result_source = ResultSource.REPRICE
            parent_id = source.result.lifecycle.result_id
        else:
            structure_id = PARENT_STRUCTURE_ID
            nodes = PARENT_NODES
            budget = source.budget_max_rub
            result_source = ResultSource.MANUAL_EDIT
            parent_id = None
        domain = {
            "contract": "loadout.reprice.v1",
            "storage": {
                "source": result_source.value,
                "structureId": structure_id,
                "actualCostRUB": self.cost,
                "completeTree": True,
                "parentResultId": parent_id,
            },
        }
        delivery = DeliveryCandidate(
            LoadoutCommand.REPRICE,
            SolverStatus.OPTIMAL,
            FrozenJsonObject.from_mapping(request.to_dict()),
            FrozenJsonObject.from_mapping(snapshot.context.as_dict()),
            snapshot.context_identity,
            FrozenJsonObject.from_mapping(domain),
            False,
            (),
        )
        persistence = LoadoutPersistenceRequest(
            LoadoutCommand.REPRICE,
            SolverStatus.OPTIMAL,
            snapshot.context,
            request.to_dict(),
            SOLUTION_ID,
            structure_id,
            domain,
            (),
            nodes,
            result_source,
            budget,
            self.cost,
            True,
            request.allow_violation_save,
            parent_result_id=parent_id,
        )
        result = RepriceEvaluation(delivery, persistence)
        if self.cancel_after:
            execution.stop_token.request_stop(CancellationReason.EXPLICIT)
        return result if self.mutate is None else self.mutate(result)


class _Revalidator:
    def __init__(self, context: ComputationContext) -> None:
        self.context = context
        self.target_valid = True
        self.violation_codes: tuple[str, ...] = ()
        self.cost = 90
        self.mutate: Callable[[FixedTreeRevalidationEvidence], FixedTreeRevalidationEvidence] | None = None
        self.cancel_execution: ExecutionControl | None = None

    def revalidate(
        self,
        request: RepriceServiceRequest,
        snapshot: FrozenLoadoutSnapshot,
        evaluation: RepriceEvaluation,
    ) -> FixedTreeRevalidationEvidence:
        result = FixedTreeRevalidationEvidence(
            self.context.identity,
            evaluation.persistence.structure_id,
            True,
            self.target_valid,
            self.cost,
            evaluation.persistence.budget_max_rub,
            self.violation_codes,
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
    request: RepriceServiceRequest,
    *,
    parent_context: ComputationContext | None = None,
) -> tuple[LoadoutRepriceService, _SnapshotPort, _Lifecycle, _Evaluator, _Revalidator]:
    target = _snapshot(
        _context(mode=cast(GameMode, request.snapshot.mode), profile=request.snapshot.profile_revision_id)
    )
    old_context = parent_context or _context(generation="eco-1")
    source = _opened(context=old_context, target=target.context)
    snapshot = _SnapshotPort(target)
    lifecycle = _Lifecycle(source)
    evaluator = _Evaluator()
    revalidator = _Revalidator(target.context)
    return (
        LoadoutRepriceService(snapshot, lifecycle, evaluator, revalidator),
        snapshot,
        lifecycle,
        evaluator,
        revalidator,
    )


def test_stale_result_reprices_to_immutable_child_without_mutating_parent() -> None:
    target = _context(generation="eco-2")
    request = _request(target, output=OutputOptions(SaveRequest("reprice-1")))
    service, _, lifecycle, _, _ = _fixture(request, parent_context=_context(generation="eco-1"))
    original = lifecycle.source.result.to_dict()

    result = service.run(request, ExecutionControl.start())

    assert result.persistence == PersistenceReceipt(True, True, CHILD_ID, PARENT_ID)
    assert lifecycle.saved[0].source is ResultSource.REPRICE
    assert lifecycle.saved[0].parent_result_id == PARENT_ID
    assert lifecycle.saved[0].structure_id == PARENT_STRUCTURE_ID
    assert lifecycle.saved[0].context.economy_generation == "eco-2"
    assert lifecycle.saved[0].diagnostics[0].code == "full_tree_revalidated"
    assert lifecycle.source.result.to_dict() == original
    with pytest.raises(FrozenInstanceError):
        lifecycle.source.result.lifecycle.actual_cost_rub = 0  # type: ignore[misc]


@pytest.mark.parametrize(
    ("target", "code"),
    [
        (_context(mode="pvp"), "loadout_parent_mode_mismatch"),
        (_context(profile="profile-2"), "loadout_parent_profile_mismatch"),
    ],
)
def test_result_mode_and_profile_isolation_fail_before_evaluation(
    target: ComputationContext,
    code: str,
) -> None:
    request = _request(target)
    service, _, lifecycle, _, _ = _fixture(request, parent_context=_context())
    with pytest.raises(AppError) as caught:
        service.run(request, ExecutionControl.start())
    assert caught.value.code == code
    assert lifecycle.saved == []


def test_ordinary_invalid_reprice_and_context_drift_never_publish() -> None:
    target = _context()
    request = _request(target, output=OutputOptions(SaveRequest("save")))
    service, snapshot, lifecycle, _, revalidator = _fixture(request)
    revalidator.target_valid = False
    revalidator.violation_codes = ("budget_exceeded",)
    with pytest.raises(AppError) as invalid:
        service.run(request, ExecutionControl.start())
    assert invalid.value.code == "loadout_ordinary_invalid_save_forbidden"
    assert lifecycle.saved == []

    revalidator.target_valid = True
    revalidator.violation_codes = ()
    snapshot.drift = True
    with pytest.raises(AppError) as stale:
        service.run(request, ExecutionControl.start())
    assert stale.value.code == "loadout_snapshot_drift"
    assert lifecycle.saved == []


def test_only_explicit_manual_tree_may_save_budget_violation() -> None:
    context = _context()
    manual = _manual(context)
    denied = _request(context, source_result_id=None, manual=manual, output=OutputOptions(SaveRequest("manual")))
    service, _, lifecycle, evaluator, revalidator = _fixture(denied)
    evaluator.cost = revalidator.cost = 101
    revalidator.target_valid = False
    revalidator.violation_codes = ("budget_exceeded",)
    with pytest.raises(AppError) as caught:
        service.run(denied, ExecutionControl.start())
    assert caught.value.code == "loadout_manual_tree_violation_forbidden"
    assert lifecycle.saved == []

    allowed = replace(denied, allow_violation_save=True)
    result = service.run(allowed, ExecutionControl.start())
    assert result.persistence.saved is True
    assert lifecycle.saved[0].source is ResultSource.MANUAL_EDIT
    assert lifecycle.saved[0].allow_violation_save is True
    assert lifecycle.saved[0].parent_result_id is None


def test_manual_reprice_persistence_must_match_declared_tree_nodes() -> None:
    context = _context()
    request = _request(
        context, source_result_id=None, manual=_manual(context), output=OutputOptions(SaveRequest("save"))
    )
    service, _, lifecycle, evaluator, _ = _fixture(request)
    changed_structure, changed_nodes = _tree_nodes("optic-other")
    evaluator.mutate = lambda row: replace(
        row,
        persistence=replace(row.persistence, structure_id=changed_structure, nodes=changed_nodes),
    )
    with pytest.raises(AppError) as mismatch:
        service.run(request, ExecutionControl.start())
    assert mismatch.value.code == "loadout_manual_tree_structure_mismatch"
    assert lifecycle.saved == []


def test_reprice_node_parent_manual_and_receipt_contracts_fail_closed() -> None:
    result_request = _request(_context(), output=OutputOptions(SaveRequest("save")))
    service, _, lifecycle, evaluator, _ = _fixture(result_request)
    evaluator.mutate = lambda row: replace(row, persistence=replace(row.persistence, nodes=()))
    with pytest.raises(AppError) as invalid_nodes:
        service.run(result_request, ExecutionControl.start())
    assert invalid_nodes.value.code == "loadout_reprice_structure_nodes_invalid"
    assert lifecycle.saved == []

    service, _, lifecycle, evaluator, _ = _fixture(result_request)
    lifecycle.source = _opened(context=_context(), target=_context(), structure_id="wrong")
    evaluator.mutate = lambda row: replace(
        row,
        persistence=replace(row.persistence, structure_id=PARENT_STRUCTURE_ID),
    )
    with pytest.raises(AppError) as parent_identity:
        service.run(result_request, ExecutionControl.start())
    assert parent_identity.value.code == "loadout_parent_structure_identity_mismatch"

    service, _, lifecycle, evaluator, _ = _fixture(result_request)
    changed_structure, changed_nodes = _tree_nodes("optic-other")
    evaluator.mutate = lambda row: replace(
        row,
        persistence=replace(row.persistence, structure_id=changed_structure, nodes=changed_nodes),
    )
    with pytest.raises(AppError) as changed:
        service.run(result_request, ExecutionControl.start())
    assert changed.value.code == "loadout_reprice_structure_changed"

    manual_request = _request(_context(), source_result_id=None, manual=_manual(_context()))
    service, _, lifecycle, evaluator, _ = _fixture(manual_request)
    evaluator.mutate = lambda row: replace(
        row,
        persistence=replace(row.persistence, source=ResultSource.REPRICE),
    )
    with pytest.raises(AppError) as source:
        service.run(manual_request, ExecutionControl.start())
    assert source.value.code == "loadout_manual_tree_source_mismatch"

    service, _, lifecycle, evaluator, _ = _fixture(manual_request)
    evaluator.mutate = lambda row: replace(
        row,
        persistence=replace(row.persistence, allow_violation_save=True),
    )
    with pytest.raises(AppError) as authorization:
        service.run(manual_request, ExecutionControl.start())
    assert authorization.value.code == "loadout_manual_tree_authorization_mismatch"

    service, _, lifecycle, _, _ = _fixture(result_request)
    lifecycle.bad_receipt = True
    with pytest.raises(AppError) as receipt:
        service.run(result_request, ExecutionControl.start())
    assert receipt.value.code == "loadout_persistence_receipt_invalid"


def test_manual_tree_context_mismatch_and_nonbudget_violation_fail_closed() -> None:
    context = _context()
    wrong = replace(_manual(context), context=replace(_manual(context).context, economy_generation="eco-old"))
    request = _request(context, source_result_id=None, manual=wrong, allow=True)
    service, _, _, _, _ = _fixture(request)
    with pytest.raises(AppError) as mismatch:
        service.run(request, ExecutionControl.start())
    assert mismatch.value.code == "loadout_manual_tree_context_mismatch"

    valid_request = replace(request, manual_tree=_manual(context))
    service, _, lifecycle, evaluator, revalidator = _fixture(valid_request)
    evaluator.cost = revalidator.cost = 101
    revalidator.target_valid = False
    revalidator.violation_codes = ("item_conflict",)
    with pytest.raises(AppError) as forbidden:
        service.run(valid_request, ExecutionControl.start())
    assert forbidden.value.code == "loadout_manual_tree_violation_forbidden"
    assert lifecycle.saved == []


def test_reprice_cancellation_after_each_external_stage_never_publishes() -> None:
    request = _request(_context(), output=OutputOptions(SaveRequest("save")))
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


def test_reprice_atomic_export_and_rollback_propagate_without_false_receipt() -> None:
    context = _context()
    output = OutputOptions(SaveRequest("export"), (ExportRequest(ExportFormat.JSON, "repriced.json"),))
    request = _request(context, output=output)
    service, _, lifecycle, _, _ = _fixture(request)
    result = service.run(request, ExecutionControl.start())
    assert result.exports[0].artifact_name == "repriced.json"
    assert result.exports[0].sha256 == "d" * 64

    lifecycle.saved.clear()
    lifecycle.fail = True
    with pytest.raises(AppError) as rollback:
        service.run(request, ExecutionControl.start())
    assert rollback.value.code == "delivery_rolled_back"
    assert lifecycle.saved == []


def _manual_json(context: ComputationContext) -> dict[str, object]:
    return _manual(context).to_dict()


def test_reprice_command_fragment_and_manual_tree_schema(tmp_path: Path) -> None:
    context = _context()
    tree_file = tmp_path / "tree.json"
    tree_file.write_text(json.dumps(_manual_json(context)), encoding="utf-8")
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    register_loadout_reprice_parser(commands)
    args = parser.parse_args(
        [
            "reprice",
            "--tree",
            str(tree_file),
            "--mode",
            "pve",
            "--profile-revision",
            "profile-1",
        ]
    )
    request = reprice_request_from_namespace(args)
    service, _, _, _, _ = _fixture(request)

    payload = dispatch_loadout_reprice(args, service, ExecutionControl.start())

    assert payload["command"] == "reprice"
    assert request.manual_tree == load_manual_tree_document(tree_file)
    assert request.to_dict()["operation"]["source"]["type"] == "manual_tree"  # type: ignore[index]


def test_manual_tree_decoder_rejects_unknown_fields_invalid_json_and_orphans(tmp_path: Path) -> None:
    context = _context()
    bad_fields = _manual_json(context)
    bad_fields["unknown"] = True
    invalid_paths = (
        ("unknown.json", json.dumps(bad_fields)),
        ("invalid.json", "{"),
    )
    for name, payload in invalid_paths:
        target = tmp_path / name
        target.write_text(payload, encoding="utf-8")
        with pytest.raises(AppError):
            load_manual_tree_document(target)

    with pytest.raises(ValueError, match="orphan"):
        ManualTreeDocument(
            _manual(context).context,
            "gun",
            (
                ManualTreeNode("gun", "gun", None, None),
                ManualTreeNode("gun/x", "x", "missing", "slot"),
            ),
        )
    with pytest.raises(ValueError, match="exactly one"):
        _request(context, manual=_manual(context), allow=True)

    with pytest.raises(ValueError, match="cycle"):
        ManualTreeDocument(
            _manual(context).context,
            "gun",
            (
                ManualTreeNode("gun", "gun", None, None),
                ManualTreeNode("cycle-a", "a", "cycle-b", "a"),
                ManualTreeNode("cycle-b", "b", "cycle-a", "b"),
            ),
        )


def test_manual_tree_context_binds_schema_and_parameters() -> None:
    context = ComputationContext(16, "pve", "cat-2", "eco-2", "profile-1", "loadout-v1", (("x", 1),))
    for changed in (
        replace(_manual(context).context, schema_version=17),
        replace(_manual(context).context, parameters=(("x", 2),)),
    ):
        request = _request(context, source_result_id=None, manual=replace(_manual(context), context=changed))
        service, snapshot, lifecycle, _, _ = _fixture(request)
        snapshot.snapshot = _snapshot(context)
        with pytest.raises(AppError) as mismatch:
            service.run(request, ExecutionControl.start())
        assert mismatch.value.code == "loadout_manual_tree_context_mismatch"
        assert lifecycle.saved == []


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (
            lambda row: replace(row, delivery=replace(row.delivery, command=LoadoutCommand.OPTIMIZE)),
            "loadout_reprice_command_mismatch",
        ),
        (
            lambda row: replace(row, delivery=replace(row.delivery, context_identity="wrong")),
            "loadout_reprice_context_mismatch",
        ),
        (
            lambda row: replace(row, delivery=replace(row.delivery, request=FrozenJsonObject.from_mapping({}))),
            "loadout_reprice_request_mismatch",
        ),
        (
            lambda row: replace(row, delivery=replace(row.delivery, domain=FrozenJsonObject.from_mapping({}))),
            "loadout_reprice_domain_mismatch",
        ),
        (
            lambda row: replace(row, persistence=replace(row.persistence, request={})),
            "loadout_reprice_persistence_request_mismatch",
        ),
        (
            lambda row: replace(row, persistence=replace(row.persistence, status=SolverStatus.FEASIBLE)),
            "loadout_reprice_projection_mismatch",
        ),
        (
            lambda row: replace(row, delivery=replace(row.delivery, incomplete_reasons=("partial",))),
            "loadout_incomplete_save_unsupported",
        ),
        (
            lambda row: replace(row, persistence=replace(row.persistence, complete_tree=False)),
            "loadout_complete_tree_required",
        ),
        (
            lambda row: replace(row, persistence=replace(row.persistence, structure_id="changed")),
            "loadout_reprice_persistence_scope_mismatch",
        ),
        (
            lambda row: replace(row, persistence=replace(row.persistence, nodes=_tree_nodes("optic-new")[1])),
            "loadout_reprice_persistence_scope_mismatch",
        ),
        (
            lambda row: replace(row, persistence=replace(row.persistence, actual_cost_rub=91)),
            "loadout_reprice_cost_mismatch",
        ),
        (
            lambda row: replace(row, persistence=replace(row.persistence, source=ResultSource.SUBSTITUTE)),
            "loadout_reprice_source_mismatch",
        ),
        (
            lambda row: replace(row, persistence=replace(row.persistence, parent_result_id=None)),
            "loadout_parent_required",
        ),
        (
            lambda row: replace(row, persistence=replace(row.persistence, budget_max_rub=101)),
            "loadout_parent_budget_mismatch",
        ),
        (
            lambda row: replace(row, persistence=replace(row.persistence, allow_violation_save=True)),
            "loadout_ordinary_invalid_save_forbidden",
        ),
        (
            lambda row: replace(row, delivery=replace(row.delivery, status=SolverStatus.INFEASIBLE)),
            "loadout_reprice_status_not_publishable",
        ),
    ],
)
def test_reprice_adapter_contract_edges_never_publish(
    mutate: Callable[[RepriceEvaluation], RepriceEvaluation],
    code: str,
) -> None:
    request = _request(_context(), output=OutputOptions(SaveRequest("save")))
    service, _, lifecycle, evaluator, _ = _fixture(request)
    evaluator.mutate = mutate
    with pytest.raises(AppError) as caught:
        service.run(request, ExecutionControl.start())
    assert caught.value.code == code
    assert lifecycle.saved == []


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda row: replace(row, context_identity="wrong"), "loadout_reprice_context_mismatch"),
        (lambda row: replace(row, complete_tree=False), "loadout_complete_tree_required"),
        (lambda row: replace(row, structure_id="changed"), "loadout_reprice_persistence_scope_mismatch"),
        (lambda row: replace(row, actual_cost_rub=91), "loadout_reprice_cost_mismatch"),
        (
            lambda row: replace(row, target_valid=True, violation_codes=("budget_exceeded",)),
            "loadout_revalidation_violation_mismatch",
        ),
    ],
)
def test_reprice_revalidation_evidence_edges_never_publish(
    mutate: Callable[[FixedTreeRevalidationEvidence], FixedTreeRevalidationEvidence],
    code: str,
) -> None:
    request = _request(_context(), output=OutputOptions(SaveRequest("save")))
    service, _, lifecycle, _, revalidator = _fixture(request)
    revalidator.mutate = mutate
    with pytest.raises(AppError) as caught:
        service.run(request, ExecutionControl.start())
    assert caught.value.code == code
    assert lifecycle.saved == []


def test_manual_tree_and_reprice_value_object_guards() -> None:
    context = _context()
    manual = _manual(context)
    with pytest.raises(ValueError, match="mode"):
        replace(manual.context, mode="arena")
    with pytest.raises(ValueError, match="tuple"):
        replace(manual.context, parameters=cast(tuple[tuple[str, str | int | bool | None], ...], []))
    with pytest.raises(ValueError, match="unique"):
        replace(manual.context, parameters=(("x", 1), ("x", 2)))
    with pytest.raises(ValueError, match="scalars"):
        replace(
            manual.context,
            parameters=cast(tuple[tuple[str, str | int | bool | None], ...], (("x", []),)),
        )
    with pytest.raises(ValueError, match="trimmed"):
        replace(manual.context, rules_version=" ")
    with pytest.raises(ValueError, match="both be null"):
        ManualTreeNode("gun/x", "x", "gun", None)
    with pytest.raises(ValueError, match="nonnegative"):
        ManualTreeNode("gun", "gun", None, None, -1)
    with pytest.raises(ValueError, match="schema"):
        replace(manual, schema="wrong")
    with pytest.raises(ValueError, match="wrong type"):
        replace(manual, context=cast(ManualTreeContext, object()))
    with pytest.raises(ValueError, match="nonempty typed tuple"):
        replace(manual, nodes=())
    with pytest.raises(ValueError, match="paths must be unique"):
        replace(manual, nodes=(*manual.nodes, ManualTreeNode("gun", "other", None, None)))
    duplicate_item = replace(
        manual,
        nodes=(*manual.nodes, ManualTreeNode("gun/other", "optic", "gun", "other", 1)),
    )
    assert [row.item_id for row in duplicate_item.nodes].count("optic") == 2
    with pytest.raises(ValueError, match="declared root"):
        replace(manual, root_item_id="other")
    with pytest.raises(ValueError, match="boolean"):
        replace(_request(context), allow_violation_save=cast(bool, 1))
    with pytest.raises(ValueError, match="exclusive"):
        replace(_request(context), allow_violation_save=True)
    with pytest.raises(ValueError, match="typed tuple"):
        FixedTreeRevalidationEvidence(
            "ctx",
            "tree",
            True,
            True,
            1,
            None,
            diagnostics=cast(tuple[ApplicationDiagnostic, ...], (object(),)),
        )
    with pytest.raises(ValueError, match="wrong typed payload"):
        RepriceEvaluation(cast(DeliveryCandidate, object()), cast(LoadoutPersistenceRequest, object()))


def test_canonical_structure_identity_rejects_malformed_persisted_nodes() -> None:
    root, child = PARENT_NODES
    invalid_nodes = (
        (),
        (root, replace(child, parent_instance_id=None)),
        (root, replace(child, instance_id=root.instance_id)),
        (root, replace(child, path_key=root.path_key)),
        (root, replace(child, item_id=root.item_id)),
        (replace(root, occurrence=1), child),
        (replace(root, path_key="wrong"), child),
        (root, replace(child, parent_instance_id="missing")),
        (root, replace(child, path_key="wrong")),
        (
            root,
            child,
            LoadoutNodeRecord("extra", "other", "gun/optic:other@1", 1, root.instance_id, "optic"),
        ),
    )
    for nodes in invalid_nodes:
        with pytest.raises(ValueError):
            canonical_loadout_structure_id(nodes)


def test_reprice_input_parent_and_command_decoder_failures(tmp_path: Path) -> None:
    context = _context()
    request = _request(context)
    service, _, lifecycle, _, _ = _fixture(request)
    lifecycle.source = _opened(
        context=context,
        target=context,
        source=ResultSource.MANUAL_EDIT,
        valid=False,
        actual=101,
    )
    with pytest.raises(AppError) as parent:
        service.run(request, ExecutionControl.start())
    assert parent.value.code == "loadout_parent_not_valid"
    with pytest.raises(AppError) as bad_request:
        service.run(cast(RepriceServiceRequest, object()), ExecutionControl.start())
    assert bad_request.value.code == "loadout_reprice_request_invalid"
    with pytest.raises(ValueError, match="ExecutionControl"):
        service.run(request, cast(ExecutionControl, object()))

    invalid_documents: tuple[object, ...] = (
        [],
        {"schema": "loadout.manual-tree.v1"},
        {**_manual_json(context), "nodes": {}},
        {**_manual_json(context), "rootItemId": " "},
        {**_manual_json(context), "budgetMaxRUB": True},
        {
            **_manual_json(context),
            "context": {**_manual_json(context)["context"], "parameters": {"bad": []}},  # type: ignore[dict-item]
        },
    )
    for index, payload in enumerate(invalid_documents):
        target = tmp_path / f"invalid-{index}.json"
        target.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(AppError):
            load_manual_tree_document(target)

    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    register_loadout_reprice_parser(commands)
    base = ["reprice", "--result", PARENT_ID, "--mode", "pve"]
    mapped = reprice_request_from_namespace(parser.parse_args(base))
    assert not mapped.output.requested
    for flag in ("--save-key", "--export-json", "--export-markdown"):
        with pytest.raises(SystemExit):
            parser.parse_args([*base, flag, "removed"])
    with pytest.raises(SystemExit):
        parser.parse_args(["reprice", "--result", " ", "--mode", "pve"])
