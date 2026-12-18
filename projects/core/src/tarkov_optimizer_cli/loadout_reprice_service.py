"""Fixed-tree repricing and explicit manual-tree publication service."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Protocol

from tarkov_optimizer_cli.economy_repository import ComputationContext, ContextScalar
from tarkov_optimizer_cli.errors import EXIT_CONFLICT, AppError, validation_error
from tarkov_optimizer_cli.loadout_application import APPLICATION_RESULT_SCHEMA_VERSION, LoadoutApplicationResult
from tarkov_optimizer_cli.loadout_execution import ExecutionControl, ExecutionPhase
from tarkov_optimizer_cli.loadout_lifecycle import ResultSource
from tarkov_optimizer_cli.loadout_ports import (
    ApplicationDiagnostic,
    DeliveryCandidate,
    ExportReceipt,
    LoadoutSnapshotPort,
    PersistenceReceipt,
    SolverStatus,
)
from tarkov_optimizer_cli.loadout_repository import LoadoutNodeRecord, includes_root_procurement
from tarkov_optimizer_cli.loadout_requests import ExportFormat, LoadoutCommand, OutputOptions
from tarkov_optimizer_cli.loadout_result_mapper import LoadoutPersistenceRequest
from tarkov_optimizer_cli.loadout_snapshot import FrozenLoadoutSnapshot, SnapshotSelector
from tarkov_optimizer_cli.result_export import ResultExportFormat, ResultExportReceipt
from tarkov_optimizer_cli.stored_loadout_hydrator import FrozenLoadoutOpen

MANUAL_TREE_SCHEMA = "loadout.manual-tree.v1"


@dataclass(frozen=True, slots=True)
class ManualTreeContext:
    mode: str
    schema_version: int
    catalog_revision: str
    economy_generation: str
    profile_revision: str | None
    rules_version: str
    parameters: tuple[tuple[str, ContextScalar], ...]

    def __post_init__(self) -> None:
        if self.mode not in {"pve", "pvp", "pvps"}:
            raise ValueError("manual tree mode must be pve, pvp, or pvps")
        _nonnegative(self.schema_version, "schema_version")
        for field_name in ("catalog_revision", "economy_generation", "rules_version"):
            _stable(getattr(self, field_name), field_name)
        if self.profile_revision is not None:
            _stable(self.profile_revision, "profile_revision")
        if not isinstance(self.parameters, tuple):
            raise ValueError("manual tree parameters must be a tuple")
        normalized = tuple(sorted(self.parameters, key=lambda row: row[0]))
        if len({key for key, _ in normalized}) != len(normalized):
            raise ValueError("manual tree parameter names must be unique")
        for key, value in normalized:
            _stable(key, "manual tree parameter name")
            if not isinstance(value, (str, int, bool, type(None))):
                raise ValueError("manual tree parameter values must be JSON scalars")
        object.__setattr__(self, "parameters", normalized)

    def matches(self, context: ComputationContext) -> bool:
        return (
            self.mode == context.mode
            and self.schema_version == context.schema_version
            and self.catalog_revision == context.catalog_revision
            and self.economy_generation == context.economy_generation
            and self.profile_revision == context.profile_revision
            and self.rules_version == context.rules_version
            and self.parameters == context.parameters
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "mode": self.mode,
            "schemaVersion": self.schema_version,
            "catalogRevision": self.catalog_revision,
            "economyGeneration": self.economy_generation,
            "profileRevision": self.profile_revision,
            "rulesVersion": self.rules_version,
            "parameters": dict(self.parameters),
        }


@dataclass(frozen=True, slots=True, order=True)
class ManualTreeNode:
    path: str
    item_id: str
    parent_path: str | None
    slot_id: str | None
    occurrence: int = 0

    def __post_init__(self) -> None:
        _stable(self.path, "manual tree path")
        _stable(self.item_id, "manual tree item_id")
        if (self.parent_path is None) != (self.slot_id is None):
            raise ValueError("manual tree parentPath and slotId must both be null only for the root")
        if self.parent_path is not None:
            _stable(self.parent_path, "manual tree parent_path")
            _stable(self.slot_id, "manual tree slot_id")
        _nonnegative(self.occurrence, "manual tree occurrence")

    def to_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "itemId": self.item_id,
            "parentPath": self.parent_path,
            "slotId": self.slot_id,
            "occurrence": self.occurrence,
        }


@dataclass(frozen=True, slots=True)
class ManualTreeDocument:
    context: ManualTreeContext
    root_item_id: str
    nodes: tuple[ManualTreeNode, ...]
    budget_max_rub: int | None = None
    schema: str = MANUAL_TREE_SCHEMA

    def __post_init__(self) -> None:
        if self.schema != MANUAL_TREE_SCHEMA:
            raise ValueError(f"manual tree schema must be {MANUAL_TREE_SCHEMA}")
        if not isinstance(self.context, ManualTreeContext):
            raise ValueError("manual tree context has the wrong type")
        _stable(self.root_item_id, "manual tree root_item_id")
        if self.budget_max_rub is not None:
            _nonnegative(self.budget_max_rub, "manual tree budget_max_rub")
        if (
            not isinstance(self.nodes, tuple)
            or not self.nodes
            or not all(isinstance(row, ManualTreeNode) for row in self.nodes)
        ):
            raise ValueError("manual tree nodes must be a nonempty typed tuple")
        nodes = tuple(sorted(self.nodes))
        if len({row.path for row in nodes}) != len(nodes):
            raise ValueError("manual tree paths must be unique")
        roots = tuple(row for row in nodes if row.parent_path is None)
        if len(roots) != 1 or roots[0].item_id != self.root_item_id:
            raise ValueError("manual tree must contain exactly its declared root")
        paths = {row.path for row in nodes}
        if any(row.parent_path is not None and row.parent_path not in paths for row in nodes):
            raise ValueError("manual tree contains an orphan parentPath")
        node_by_path = {row.path: row for row in nodes}
        root_path = roots[0].path
        for node in nodes:
            current = node
            active: set[str] = set()
            while current.parent_path is not None:
                if current.path in active:
                    raise ValueError("manual tree contains a cycle")
                active.add(current.path)
                current = node_by_path[current.parent_path]
            if current.path != root_path:
                raise ValueError("manual tree must be connected to its declared root")
        object.__setattr__(self, "nodes", nodes)

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": self.schema,
            "context": self.context.to_dict(),
            "rootItemId": self.root_item_id,
            "budgetMaxRUB": self.budget_max_rub,
            "nodes": [row.to_dict() for row in self.nodes],
        }


@dataclass(frozen=True, slots=True)
class RepriceServiceRequest:
    snapshot: SnapshotSelector
    source_result_id: str | None = None
    manual_tree: ManualTreeDocument | None = None
    allow_violation_save: bool = False
    output: OutputOptions = field(default_factory=OutputOptions)

    def __post_init__(self) -> None:
        if not isinstance(self.snapshot, SnapshotSelector):
            raise ValueError("snapshot must be SnapshotSelector")
        if (self.source_result_id is None) == (self.manual_tree is None):
            raise ValueError("exactly one of source_result_id or manual_tree is required")
        if self.source_result_id is not None:
            _stable(self.source_result_id, "source_result_id")
        if self.manual_tree is not None and not isinstance(self.manual_tree, ManualTreeDocument):
            raise ValueError("manual_tree must be ManualTreeDocument")
        if not isinstance(self.allow_violation_save, bool):
            raise ValueError("allow_violation_save must be boolean")
        if self.source_result_id is not None and self.allow_violation_save:
            raise ValueError("allow_violation_save is exclusive to explicit manual trees")
        if not isinstance(self.output, OutputOptions):
            raise ValueError("output must be OutputOptions")

    @property
    def is_manual(self) -> bool:
        return self.manual_tree is not None

    def to_dict(self) -> dict[str, object]:
        source: dict[str, object]
        if self.manual_tree is not None:
            source = {"type": "manual_tree", "tree": self.manual_tree.to_dict()}
        else:
            source = {"type": "result", "resultId": self.source_result_id}
        return {
            "snapshot": self.snapshot.as_dict(),
            "operation": {
                "source": source,
                "allowViolationSave": self.allow_violation_save,
            },
            "output": self.output.to_dict(),
        }


@dataclass(frozen=True, slots=True)
class FixedTreeRevalidationEvidence:
    context_identity: str
    structure_id: str
    complete_tree: bool
    target_valid: bool
    actual_cost_rub: int
    budget_max_rub: int | None
    violation_codes: tuple[str, ...] = ()
    diagnostics: tuple[ApplicationDiagnostic, ...] = ()

    def __post_init__(self) -> None:
        _stable(self.context_identity, "revalidation context_identity")
        _stable(self.structure_id, "revalidation structure_id")
        if not isinstance(self.complete_tree, bool) or not isinstance(self.target_valid, bool):
            raise ValueError("revalidation flags must be booleans")
        _nonnegative(self.actual_cost_rub, "actual_cost_rub")
        if self.budget_max_rub is not None:
            _nonnegative(self.budget_max_rub, "budget_max_rub")
        object.__setattr__(self, "violation_codes", _canonical_ids(self.violation_codes, "violation_codes"))
        if not isinstance(self.diagnostics, tuple) or not all(
            isinstance(row, ApplicationDiagnostic) for row in self.diagnostics
        ):
            raise ValueError("diagnostics must be a typed tuple")
        object.__setattr__(
            self,
            "diagnostics",
            tuple(sorted(self.diagnostics, key=lambda row: (row.code, repr(row.parameters.items)))),
        )


@dataclass(frozen=True, slots=True)
class RepriceEvaluation:
    delivery: DeliveryCandidate
    persistence: LoadoutPersistenceRequest

    def __post_init__(self) -> None:
        if not isinstance(self.delivery, DeliveryCandidate) or not isinstance(
            self.persistence, LoadoutPersistenceRequest
        ):
            raise ValueError("reprice evaluation has the wrong typed payload")


class RepriceEvaluationPort(Protocol):
    def evaluate(
        self,
        request: RepriceServiceRequest,
        snapshot: FrozenLoadoutSnapshot,
        source: FrozenLoadoutOpen | ManualTreeDocument,
        execution: ExecutionControl,
    ) -> RepriceEvaluation: ...


class RepriceRevalidationPort(Protocol):
    def revalidate(
        self,
        request: RepriceServiceRequest,
        snapshot: FrozenLoadoutSnapshot,
        evaluation: RepriceEvaluation,
    ) -> FixedTreeRevalidationEvidence: ...


class LoadoutResultLifecyclePort(Protocol):
    def open(self, result_id: str, *, target_context: ComputationContext) -> FrozenLoadoutOpen: ...

    def save(self, request: LoadoutPersistenceRequest) -> FrozenLoadoutOpen: ...

    def save_and_export(
        self,
        request: LoadoutPersistenceRequest,
        exports: tuple[tuple[Path, ResultExportFormat], ...],
    ) -> tuple[FrozenLoadoutOpen, tuple[ResultExportReceipt, ...]]: ...


class LoadoutRepriceService:
    """Rebuild all fixed-tree economics while preserving immutable ancestry."""

    def __init__(
        self,
        snapshot: LoadoutSnapshotPort,
        lifecycle: LoadoutResultLifecyclePort,
        evaluator: RepriceEvaluationPort,
        revalidator: RepriceRevalidationPort,
    ) -> None:
        self._snapshot = snapshot
        self._lifecycle = lifecycle
        self._evaluator = evaluator
        self._revalidator = revalidator

    def run(self, request: RepriceServiceRequest, execution: ExecutionControl) -> LoadoutApplicationResult:
        if not isinstance(request, RepriceServiceRequest):
            raise validation_error("loadout_reprice_request_invalid", "reprice service 输入无效。")
        if not isinstance(execution, ExecutionControl):
            raise ValueError("execution must be ExecutionControl")
        _running(execution, ExecutionPhase.VALIDATE)
        _phase(execution, ExecutionPhase.VALIDATE, 0)
        _phase(execution, ExecutionPhase.SNAPSHOT, 1)
        snapshot = self._snapshot.freeze(request.snapshot)
        source = self._source(request, snapshot)
        _running(execution, ExecutionPhase.SOLVE)
        _phase(execution, ExecutionPhase.SOLVE, 2)
        evaluation = self._evaluator.evaluate(request, snapshot, source, execution)
        _running(execution, ExecutionPhase.REVALIDATE)
        _phase(execution, ExecutionPhase.REVALIDATE, 3)
        evidence = self._revalidator.revalidate(request, snapshot, evaluation)
        _running(execution, ExecutionPhase.DELIVER)
        self._validate(request, snapshot, source, evaluation, evidence)
        self._snapshot.assert_current(snapshot)
        _running(execution, ExecutionPhase.DELIVER)
        candidate = replace(
            evaluation.delivery,
            diagnostics=_diagnostics(evaluation.delivery.diagnostics, evidence.diagnostics),
        )
        persistence_candidate = replace(evaluation.persistence, diagnostics=candidate.diagnostics)
        _phase(execution, ExecutionPhase.DELIVER, 4)
        _running(execution, ExecutionPhase.DELIVER)
        persistence, exports = self._publish(request, persistence_candidate)
        _phase(execution, ExecutionPhase.COMPLETE, 5)
        return _application_result(candidate, persistence, exports)

    def _source(
        self, request: RepriceServiceRequest, snapshot: FrozenLoadoutSnapshot
    ) -> FrozenLoadoutOpen | ManualTreeDocument:
        if request.manual_tree is not None:
            if not request.manual_tree.context.matches(snapshot.context):
                raise _conflict("loadout_manual_tree_context_mismatch")
            return request.manual_tree
        assert request.source_result_id is not None
        opened = self._lifecycle.open(request.source_result_id, target_context=snapshot.context)
        parent = opened.result.lifecycle
        if not parent.valid:
            raise _conflict("loadout_parent_not_valid")
        if parent.context.mode != snapshot.context.mode:
            raise _conflict("loadout_parent_mode_mismatch")
        if parent.context.profile_revision != snapshot.context.profile_revision:
            raise _conflict("loadout_parent_profile_mismatch")
        return opened

    def _validate(
        self,
        request: RepriceServiceRequest,
        snapshot: FrozenLoadoutSnapshot,
        source: FrozenLoadoutOpen | ManualTreeDocument,
        evaluation: RepriceEvaluation,
        evidence: FixedTreeRevalidationEvidence,
    ) -> None:
        delivery, persistence = evaluation.delivery, evaluation.persistence
        if delivery.command is not LoadoutCommand.REPRICE or persistence.command is not LoadoutCommand.REPRICE:
            raise _conflict("loadout_reprice_command_mismatch")
        if (
            delivery.context_identity != snapshot.context_identity
            or evidence.context_identity != snapshot.context_identity
        ):
            raise _conflict("loadout_reprice_context_mismatch")
        if delivery.request.to_dict() != request.to_dict():
            raise _conflict("loadout_reprice_request_mismatch")
        if _json_ready(persistence.request) != request.to_dict():
            raise _conflict("loadout_reprice_persistence_request_mismatch")
        if delivery.domain.to_dict() != _json_ready(persistence.domain):
            raise _conflict("loadout_reprice_domain_mismatch")
        if delivery.partial or delivery.incomplete_reasons:
            raise _conflict("loadout_incomplete_save_unsupported")
        if delivery.status not in (SolverStatus.OPTIMAL, SolverStatus.FEASIBLE):
            raise _conflict("loadout_reprice_status_not_publishable")
        if (
            persistence.status is not delivery.status
            or persistence.partial != delivery.partial
            or persistence.incomplete_reasons != delivery.incomplete_reasons
            or persistence.warnings != delivery.warnings
            or persistence.diagnostics != delivery.diagnostics
        ):
            raise _conflict("loadout_reprice_projection_mismatch")
        if not evidence.complete_tree or not persistence.complete_tree:
            raise _conflict("loadout_complete_tree_required")
        try:
            persisted_structure_id = canonical_loadout_structure_id(persistence.nodes)
        except ValueError as error:
            raise _conflict("loadout_reprice_structure_nodes_invalid", reason=str(error)) from error
        if (
            persistence.context != snapshot.context
            or persistence.structure_id != evidence.structure_id
            or persistence.structure_id != persisted_structure_id
        ):
            raise _conflict("loadout_reprice_persistence_scope_mismatch")
        if (
            persistence.actual_cost_rub != evidence.actual_cost_rub
            or persistence.budget_max_rub != evidence.budget_max_rub
        ):
            raise _conflict("loadout_reprice_cost_mismatch")

        if isinstance(source, FrozenLoadoutOpen):
            parent = source.result.lifecycle
            try:
                parent_structure_id = canonical_loadout_structure_id(source.result.nodes)
            except ValueError as error:
                raise _conflict("loadout_parent_structure_nodes_invalid", reason=str(error)) from error
            if parent.structure_id != parent_structure_id:
                raise _conflict("loadout_parent_structure_identity_mismatch")
            if persistence.source is not ResultSource.REPRICE:
                raise _conflict("loadout_reprice_source_mismatch")
            if persistence.parent_result_id != parent.result_id:
                raise _conflict("loadout_parent_required")
            if persistence.structure_id != parent.structure_id:
                raise _conflict("loadout_reprice_structure_changed")
            if includes_root_procurement(persistence.nodes) != includes_root_procurement(source.result.nodes):
                raise _conflict("loadout_parent_root_procurement_mismatch")
            if persistence.budget_max_rub != parent.budget_max_rub:
                raise _conflict("loadout_parent_budget_mismatch")
            if persistence.allow_violation_save or not evidence.target_valid:
                raise _conflict("loadout_ordinary_invalid_save_forbidden")
        else:
            if persistence.source is not ResultSource.MANUAL_EDIT or persistence.parent_result_id is not None:
                raise _conflict("loadout_manual_tree_source_mismatch")
            if not _manual_tree_matches_nodes(source, persistence.nodes):
                raise _conflict("loadout_manual_tree_structure_mismatch")
            if persistence.allow_violation_save != request.allow_violation_save:
                raise _conflict("loadout_manual_tree_authorization_mismatch")
            if not evidence.target_valid:
                allowed = (
                    not request.output.requested or request.allow_violation_save
                ) and evidence.violation_codes == ("budget_exceeded",)
                budget = evidence.budget_max_rub
                if not allowed or budget is None or evidence.actual_cost_rub <= budget:
                    raise _conflict("loadout_manual_tree_violation_forbidden")
        if evidence.target_valid and evidence.violation_codes:
            raise _conflict("loadout_revalidation_violation_mismatch")

    def _publish(
        self,
        request: RepriceServiceRequest,
        persistence: LoadoutPersistenceRequest,
    ) -> tuple[PersistenceReceipt, tuple[ExportReceipt, ...]]:
        if not request.output.requested:
            return PersistenceReceipt(False, False), ()
        save = request.output.save
        if save is None:  # pragma: no cover - OutputOptions enforces the invariant
            raise _conflict("loadout_save_required")
        prepared = replace(
            persistence,
            allow_violation_save=request.allow_violation_save,
            idempotency_key=save.idempotency_key,
        )
        if request.output.exports:
            exports = tuple((Path(row.target), ResultExportFormat(row.format.value)) for row in request.output.exports)
            opened, published = self._lifecycle.save_and_export(prepared, exports)
        else:
            opened, published = self._lifecycle.save(prepared), ()
        state = opened.result.persistence
        if not state.saved or state.result_id is None:
            raise _conflict("loadout_persistence_receipt_invalid")
        receipts = tuple(_export_receipt(row) for row in published)
        return PersistenceReceipt(True, True, state.result_id, state.parent_result_id), receipts


def _application_result(
    candidate: DeliveryCandidate,
    persistence: PersistenceReceipt,
    exports: tuple[ExportReceipt, ...],
) -> LoadoutApplicationResult:
    return LoadoutApplicationResult(
        APPLICATION_RESULT_SCHEMA_VERSION,
        candidate.command,
        candidate.status,
        False,
        candidate.request,
        candidate.context,
        candidate.context_identity,
        candidate.elapsed_ms,
        candidate.partial,
        candidate.incomplete_reasons,
        candidate.warnings,
        candidate.diagnostics,
        persistence,
        exports,
        candidate.domain,
    )


def _export_receipt(value: ResultExportReceipt) -> ExportReceipt:
    return ExportReceipt(ExportFormat(value.format.value), value.file_name, value.byte_count, value.sha256)


def _phase(execution: ExecutionControl, phase: ExecutionPhase, index: int) -> None:
    execution.report(phase, index, 5)


def _running(execution: ExecutionControl, phase: ExecutionPhase) -> None:
    if execution.poll().requested:
        raise _conflict("loadout_cancelled", phaseCode=phase.value)


def _diagnostics(
    left: tuple[ApplicationDiagnostic, ...], right: tuple[ApplicationDiagnostic, ...]
) -> tuple[ApplicationDiagnostic, ...]:
    return tuple(sorted({*left, *right}, key=lambda row: (row.code, repr(row.parameters.items))))


def _canonical_ids(values: object, field: str) -> tuple[str, ...]:
    if not isinstance(values, tuple):
        raise ValueError(f"{field} must be a tuple")
    checked = tuple(sorted(_stable(value, field) for value in values))
    if len(set(checked)) != len(checked):
        raise ValueError(f"{field} must not contain duplicates")
    return checked


def _json_ready(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _json_ready(child) for key, child in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_ready(child) for child in value]
    return value


def _conflict(code: str, **details: object) -> AppError:
    return AppError(code, "Loadout fixed-tree lifecycle contract rejected the operation.", EXIT_CONFLICT, details)


def _stable(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{field} must be a trimmed nonempty string")
    return value


def _nonnegative(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a nonnegative integer")
    return value


def canonical_loadout_structure_id(nodes: tuple[LoadoutNodeRecord, ...]) -> str:
    """Recompute the canonical installation-tree identity from durable nodes."""
    if not isinstance(nodes, tuple) or not nodes or not all(isinstance(row, LoadoutNodeRecord) for row in nodes):
        raise ValueError("loadout structure requires a nonempty typed node tuple")
    for row in nodes:
        _stable(row.instance_id, "loadout instance_id")
        _stable(row.item_id, "loadout item_id")
        _stable(row.path_key, "loadout path_key")
        _nonnegative(row.occurrence, "loadout occurrence")
        if (row.parent_instance_id is None) != (row.slot_id is None):
            raise ValueError("loadout parent and slot identities must both be absent only for the root")
        if row.parent_instance_id is not None:
            _stable(row.parent_instance_id, "loadout parent_instance_id")
            _stable(row.slot_id, "loadout slot_id")
    if len({row.instance_id for row in nodes}) != len(nodes):
        raise ValueError("loadout structure instance IDs must be unique")
    if len({row.path_key for row in nodes}) != len(nodes):
        raise ValueError("loadout structure paths must be unique")
    if len({row.item_id for row in nodes}) != len(nodes):
        raise ValueError("final loadout item IDs must be unique")
    node_by_id = {row.instance_id: row for row in nodes}
    roots = tuple(row for row in nodes if row.parent_instance_id is None)
    if len(roots) != 1 or roots[0].slot_id is not None or roots[0].occurrence != 0:
        raise ValueError("loadout structure must have exactly one canonical root")
    root = roots[0]
    if root.path_key != _escape_path_part(root.item_id):
        raise ValueError("loadout root path does not match its item identity")
    occupied_slots: set[tuple[str, str]] = set()
    edges: list[dict[str, object]] = []
    for node in nodes:
        if node.instance_id == root.instance_id:
            continue
        if node.parent_instance_id is None or node.slot_id is None:
            raise ValueError("non-root loadout nodes require parent and slot identities")
        parent = node_by_id.get(node.parent_instance_id)
        if parent is None:
            raise ValueError("loadout structure contains an orphan parent")
        slot_key = (parent.instance_id, node.slot_id)
        if slot_key in occupied_slots:
            raise ValueError("loadout structure contains duplicate parent-slot occupancy")
        occupied_slots.add(slot_key)
        expected_path = (
            f"{parent.path_key}/{_escape_path_part(node.slot_id)}:{_escape_path_part(node.item_id)}@{node.occurrence}"
        )
        if node.path_key != expected_path:
            raise ValueError("loadout node path does not match its parent, slot, item, and occurrence")
        current = node
        active: set[str] = set()
        while current.parent_instance_id is not None:
            if current.instance_id in active:
                raise ValueError("loadout structure contains a cycle")
            active.add(current.instance_id)
            parent_node = node_by_id.get(current.parent_instance_id)
            if parent_node is None:
                raise ValueError("loadout structure contains an orphan parent")
            current = parent_node
        if current.instance_id != root.instance_id:
            raise ValueError("loadout structure is not connected to its root")
        edges.append(
            {
                "childItemId": node.item_id,
                "childPath": node.path_key,
                "occurrence": node.occurrence,
                "parentPath": parent.path_key,
                "slotId": node.slot_id,
            }
        )
    payload = {
        "edges": sorted(edges, key=lambda row: str(row["childPath"])),
        "rootItemId": root.item_id,
        "schemaVersion": 1,
    }
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _escape_path_part(value: str) -> str:
    return value.replace("%", "%25").replace("/", "%2F").replace(":", "%3A").replace("@", "%40")


def _manual_tree_matches_nodes(
    document: ManualTreeDocument,
    nodes: tuple[LoadoutNodeRecord, ...],
) -> bool:
    node_by_id = {row.instance_id: row for row in nodes}
    persisted = tuple(
        sorted(
            (
                row.path_key,
                row.item_id,
                None if row.parent_instance_id is None else node_by_id[row.parent_instance_id].path_key,
                row.slot_id,
                row.occurrence,
            )
            for row in nodes
        )
    )
    declared = tuple(
        sorted((row.path, row.item_id, row.parent_path, row.slot_id, row.occurrence) for row in document.nodes)
    )
    return persisted == declared


__all__ = [
    "MANUAL_TREE_SCHEMA",
    "FixedTreeRevalidationEvidence",
    "LoadoutRepriceService",
    "LoadoutResultLifecyclePort",
    "ManualTreeContext",
    "ManualTreeDocument",
    "ManualTreeNode",
    "RepriceEvaluation",
    "RepriceEvaluationPort",
    "RepriceRevalidationPort",
    "RepriceServiceRequest",
    "canonical_loadout_structure_id",
]
