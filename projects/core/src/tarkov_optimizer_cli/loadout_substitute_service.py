"""Complete-tree substitute enumeration and immutable child-result service."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol, cast

from tarkov_optimizer_cli.errors import EXIT_CONFLICT, AppError, validation_error
from tarkov_optimizer_cli.loadout_application import (
    APPLICATION_RESULT_SCHEMA_VERSION,
    SubstituteApplicationResult,
)
from tarkov_optimizer_cli.loadout_execution import ExecutionControl, ExecutionPhase
from tarkov_optimizer_cli.loadout_lifecycle import ResultSource
from tarkov_optimizer_cli.loadout_ports import (
    ApplicationDiagnostic,
    DeliveryCandidate,
    ExportReceipt,
    FrozenJsonObject,
    LoadoutSnapshotPort,
    PersistenceReceipt,
    SolverStatus,
)
from tarkov_optimizer_cli.loadout_repository import LoadoutNodeRecord, includes_root_procurement
from tarkov_optimizer_cli.loadout_reprice_service import (
    FixedTreeRevalidationEvidence,
    LoadoutResultLifecyclePort,
    canonical_loadout_structure_id,
)
from tarkov_optimizer_cli.loadout_requests import ExportFormat, LoadoutCommand, SubstituteRequest
from tarkov_optimizer_cli.loadout_result_mapper import LoadoutPersistenceRequest
from tarkov_optimizer_cli.loadout_snapshot import FrozenLoadoutSnapshot
from tarkov_optimizer_cli.result_export import ResultExportFormat, ResultExportReceipt
from tarkov_optimizer_cli.stored_loadout_hydrator import FrozenLoadoutOpen


@dataclass(frozen=True, slots=True, order=True)
class SubstituteCandidateView:
    candidate_item_id: str
    structural_compatible: bool
    selectable: bool
    full_tree_simulated: bool
    replacement_path: str | None = None
    path_changes: tuple[tuple[str, str], ...] = ()
    rejection_codes: tuple[str, ...] = ()
    conflict_paths: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _stable(self.candidate_item_id, "candidate_item_id")
        if not all(
            isinstance(value, bool) for value in (self.structural_compatible, self.selectable, self.full_tree_simulated)
        ):
            raise ValueError("substitute candidate flags must be booleans")
        if self.replacement_path is not None:
            _stable(self.replacement_path, "replacement_path")
        if not isinstance(self.path_changes, tuple):
            raise ValueError("path_changes must be a tuple")
        changes = tuple(
            sorted((_stable(left, "old path"), _stable(right, "new path")) for left, right in self.path_changes)
        )
        if len({left for left, _ in changes}) != len(changes):
            raise ValueError("path_changes must have unique source paths")
        if len({right for _, right in changes}) != len(changes):
            raise ValueError("path_changes must have unique destination paths")
        object.__setattr__(self, "path_changes", changes)
        object.__setattr__(self, "rejection_codes", _canonical_ids(self.rejection_codes, "rejection_codes"))
        object.__setattr__(self, "conflict_paths", _canonical_ids(self.conflict_paths, "conflict_paths"))
        if self.selectable and (not self.structural_compatible or self.rejection_codes):
            raise ValueError("selectable substitute cannot carry structural rejection")
        if self.selectable and (self.replacement_path is None or not self.path_changes):
            raise ValueError("selectable substitute requires a replacement path and path changes")
        if not self.selectable and not self.rejection_codes:
            raise ValueError("rejected substitute requires stable diagnostics")
        if not self.full_tree_simulated:
            raise ValueError("substitute candidates require complete-tree simulation")

    def to_dict(self) -> dict[str, object]:
        return {
            "candidateItemId": self.candidate_item_id,
            "structuralCompatible": self.structural_compatible,
            "selectable": self.selectable,
            "fullTreeSimulated": self.full_tree_simulated,
            "replacementPath": self.replacement_path,
            "pathChanges": [{"from": left, "to": right} for left, right in self.path_changes],
            "rejectionCodes": list(self.rejection_codes),
            "conflictPaths": list(self.conflict_paths),
        }


@dataclass(frozen=True, slots=True)
class SubstituteServiceRequest:
    request: SubstituteRequest
    apply_candidate_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.request, SubstituteRequest):
            raise ValueError("request must be SubstituteRequest")
        if self.apply_candidate_id is not None:
            _stable(self.apply_candidate_id, "apply_candidate_id")
            if self.request.candidate_item_ids and self.apply_candidate_id not in self.request.candidate_item_ids:
                raise ValueError("applied candidate must be included in candidate_item_ids")
        if self.request.output.requested and self.apply_candidate_id is None:
            raise ValueError("substitute save/export requires --apply")

    def to_dict(self) -> dict[str, object]:
        value = self.request.to_dict()
        operation = value["operation"]
        if not isinstance(operation, dict):  # pragma: no cover - typed request owns this shape
            raise RuntimeError("SubstituteRequest operation projection is invalid")
        operation["applyCandidateId"] = self.apply_candidate_id
        return value


@dataclass(frozen=True, slots=True)
class SubstituteEvaluation:
    candidates: tuple[SubstituteCandidateView, ...]
    delivery: DeliveryCandidate
    applied_candidate_id: str | None = None
    persistence: LoadoutPersistenceRequest | None = None

    def __post_init__(self) -> None:
        if (
            not isinstance(self.candidates, tuple)
            or not self.candidates
            or not all(isinstance(row, SubstituteCandidateView) for row in self.candidates)
        ):
            raise ValueError("substitute evaluation requires typed candidates")
        candidates = tuple(sorted(self.candidates))
        if len({row.candidate_item_id for row in candidates}) != len(candidates):
            raise ValueError("substitute candidate IDs must be unique")
        object.__setattr__(self, "candidates", candidates)
        if not isinstance(self.delivery, DeliveryCandidate):
            raise ValueError("delivery must be DeliveryCandidate")
        if self.applied_candidate_id is None:
            if self.persistence is not None:
                raise ValueError("enumeration cannot carry persistence")
        else:
            _stable(self.applied_candidate_id, "applied_candidate_id")
            if not isinstance(self.persistence, LoadoutPersistenceRequest):
                raise ValueError("applied substitute requires persistence")


@dataclass(frozen=True, slots=True)
class SubstituteServiceResult:
    application: SubstituteApplicationResult
    candidates: tuple[SubstituteCandidateView, ...]
    applied_candidate_id: str | None

    def to_dict(self) -> dict[str, object]:
        return cast(dict[str, object], self.application.to_dict())


class SubstituteEvaluationPort(Protocol):
    def evaluate(
        self,
        request: SubstituteServiceRequest,
        snapshot: FrozenLoadoutSnapshot,
        source: FrozenLoadoutOpen,
        execution: ExecutionControl,
    ) -> SubstituteEvaluation: ...


class SubstituteRevalidationPort(Protocol):
    def revalidate(
        self,
        request: SubstituteServiceRequest,
        snapshot: FrozenLoadoutSnapshot,
        evaluation: SubstituteEvaluation,
    ) -> FixedTreeRevalidationEvidence: ...


class LoadoutSubstituteService:
    """Reject local-only substitutes and publish only a fully revalidated child."""

    def __init__(
        self,
        snapshot: LoadoutSnapshotPort,
        lifecycle: LoadoutResultLifecyclePort,
        evaluator: SubstituteEvaluationPort,
        revalidator: SubstituteRevalidationPort,
    ) -> None:
        self._snapshot = snapshot
        self._lifecycle = lifecycle
        self._evaluator = evaluator
        self._revalidator = revalidator

    def run(self, request: SubstituteServiceRequest, execution: ExecutionControl) -> SubstituteServiceResult:
        if not isinstance(request, SubstituteServiceRequest):
            raise validation_error("loadout_substitute_request_invalid", "substitute service 输入无效。")
        if not isinstance(execution, ExecutionControl):
            raise ValueError("execution must be ExecutionControl")
        _running(execution, ExecutionPhase.VALIDATE)
        _phase(execution, ExecutionPhase.VALIDATE, 0)
        _phase(execution, ExecutionPhase.SNAPSHOT, 1)
        snapshot = self._snapshot.freeze(request.request.snapshot)
        source = self._lifecycle.open(request.request.source_result_id, target_context=snapshot.context)
        parent = source.result.lifecycle
        if not parent.valid:
            raise _conflict("loadout_parent_not_valid")
        if parent.context.mode != snapshot.context.mode:
            raise _conflict("loadout_parent_mode_mismatch")
        if parent.context.profile_revision != snapshot.context.profile_revision:
            raise _conflict("loadout_parent_profile_mismatch")
        try:
            parent_structure_id = canonical_loadout_structure_id(source.result.nodes)
        except ValueError as error:
            raise _conflict("loadout_substitute_structure_nodes_invalid", reason=str(error)) from error
        if parent.structure_id != parent_structure_id:
            raise _conflict("loadout_parent_structure_identity_mismatch")
        if request.request.target_path not in {row.path_key for row in source.result.nodes}:
            raise _conflict("loadout_substitute_target_path_missing")
        _running(execution, ExecutionPhase.SOLVE)
        _phase(execution, ExecutionPhase.SOLVE, 2)
        evaluation = self._evaluator.evaluate(request, snapshot, source, execution)
        _running(
            execution,
            ExecutionPhase.REVALIDATE if request.apply_candidate_id is not None else ExecutionPhase.DELIVER,
        )
        self._validate_enumeration(request, snapshot, evaluation)

        evidence: FixedTreeRevalidationEvidence | None = None
        if request.apply_candidate_id is not None:
            _phase(execution, ExecutionPhase.REVALIDATE, 3)
            evidence = self._revalidator.revalidate(request, snapshot, evaluation)
            _running(execution, ExecutionPhase.DELIVER)
            self._validate_application(request, snapshot, source, evaluation, evidence)
        self._snapshot.assert_current(snapshot)
        _running(execution, ExecutionPhase.DELIVER)
        candidate = evaluation.delivery
        if evidence is not None:
            candidate = replace(
                candidate,
                diagnostics=_diagnostics(candidate.diagnostics, evidence.diagnostics),
            )
        domain = _substitute_domain(candidate.domain, evaluation.candidates, evaluation.applied_candidate_id)
        candidate = replace(candidate, domain=domain)
        persistence_candidate = (
            None
            if evaluation.persistence is None
            else replace(
                evaluation.persistence,
                diagnostics=candidate.diagnostics,
                domain=domain.to_dict(),
            )
        )
        _phase(execution, ExecutionPhase.DELIVER, 4)
        _running(execution, ExecutionPhase.DELIVER)
        persistence, exports = self._publish(request, persistence_candidate)
        _phase(execution, ExecutionPhase.COMPLETE, 5)
        application = _application_result(candidate, persistence, exports)
        return SubstituteServiceResult(application, evaluation.candidates, evaluation.applied_candidate_id)

    @staticmethod
    def _validate_enumeration(
        request: SubstituteServiceRequest,
        snapshot: FrozenLoadoutSnapshot,
        evaluation: SubstituteEvaluation,
    ) -> None:
        delivery = evaluation.delivery
        if delivery.command is not LoadoutCommand.SUBSTITUTE:
            raise _conflict("loadout_substitute_command_mismatch")
        if delivery.context_identity != snapshot.context_identity:
            raise _conflict("loadout_substitute_context_mismatch")
        if delivery.request.to_dict() != request.to_dict():
            raise _conflict("loadout_substitute_request_mismatch")
        if delivery.partial or delivery.incomplete_reasons:
            raise _conflict("loadout_substitute_incomplete")
        if delivery.status not in (SolverStatus.OPTIMAL, SolverStatus.FEASIBLE):
            raise _conflict("loadout_substitute_status_not_publishable")
        if request.request.candidate_item_ids:
            returned = tuple(row.candidate_item_id for row in evaluation.candidates)
            if returned != request.request.candidate_item_ids:
                raise _conflict("loadout_substitute_candidate_set_mismatch")
        if any(
            row.selectable
            and (
                row.replacement_path is None
                or (request.request.target_path, row.replacement_path) not in row.path_changes
            )
            for row in evaluation.candidates
        ):
            raise _conflict("loadout_substitute_target_path_mismatch")
        if request.apply_candidate_id is None:
            if evaluation.applied_candidate_id is not None or evaluation.persistence is not None:
                raise _conflict("loadout_substitute_unrequested_apply")
            return
        selected = next(
            (row for row in evaluation.candidates if row.candidate_item_id == request.apply_candidate_id),
            None,
        )
        if selected is None or not selected.selectable:
            raise _conflict("loadout_substitute_candidate_not_selectable")
        if evaluation.applied_candidate_id != request.apply_candidate_id or evaluation.persistence is None:
            raise _conflict("loadout_substitute_apply_mismatch")

    @staticmethod
    def _validate_application(
        request: SubstituteServiceRequest,
        snapshot: FrozenLoadoutSnapshot,
        source: FrozenLoadoutOpen,
        evaluation: SubstituteEvaluation,
        evidence: FixedTreeRevalidationEvidence,
    ) -> None:
        persistence = evaluation.persistence
        if persistence is None:  # pragma: no cover - enumeration validation guarantees it
            raise _conflict("loadout_substitute_persistence_missing")
        parent = source.result.lifecycle
        try:
            persisted_structure_id = canonical_loadout_structure_id(persistence.nodes)
        except ValueError as error:
            raise _conflict("loadout_substitute_structure_nodes_invalid", reason=str(error)) from error
        if evidence.context_identity != snapshot.context_identity or persistence.context != snapshot.context:
            raise _conflict("loadout_substitute_revalidation_scope_mismatch")
        if not evidence.complete_tree or not persistence.complete_tree or not evidence.target_valid:
            raise _conflict(
                "loadout_substitute_revalidation_failed",
                diagnosticCodes=tuple(row.code for row in evidence.diagnostics),
            )
        if persistence.command is not LoadoutCommand.SUBSTITUTE or persistence.source is not ResultSource.SUBSTITUTE:
            raise _conflict("loadout_substitute_source_mismatch")
        if _json_ready(persistence.request) != request.to_dict():
            raise _conflict("loadout_substitute_persistence_request_mismatch")
        if (
            persistence.status is not evaluation.delivery.status
            or persistence.partial != evaluation.delivery.partial
            or persistence.incomplete_reasons != evaluation.delivery.incomplete_reasons
            or persistence.warnings != evaluation.delivery.warnings
            or persistence.diagnostics != evaluation.delivery.diagnostics
        ):
            raise _conflict("loadout_substitute_projection_mismatch")
        if persistence.parent_result_id != parent.result_id:
            raise _conflict("loadout_parent_required")
        if (
            persistence.structure_id != evidence.structure_id
            or persistence.structure_id != persisted_structure_id
            or persistence.structure_id == parent.structure_id
        ):
            raise _conflict("loadout_substitute_structure_mismatch")
        if persistence.budget_max_rub != parent.budget_max_rub or evidence.budget_max_rub != parent.budget_max_rub:
            raise _conflict("loadout_parent_budget_mismatch")
        if includes_root_procurement(persistence.nodes) != includes_root_procurement(source.result.nodes):
            raise _conflict("loadout_parent_root_procurement_mismatch")
        if persistence.actual_cost_rub != evidence.actual_cost_rub:
            raise _conflict("loadout_substitute_cost_mismatch")
        if persistence.allow_violation_save or evidence.violation_codes:
            raise _conflict("loadout_substitute_violation_forbidden")
        if evaluation.delivery.domain.to_dict() != _json_ready(persistence.domain):
            raise _conflict("loadout_substitute_domain_mismatch")
        selected = next(row for row in evaluation.candidates if row.candidate_item_id == request.apply_candidate_id)
        _validate_substitute_binding(request, source, persistence, selected)

    def _publish(
        self,
        request: SubstituteServiceRequest,
        persistence: LoadoutPersistenceRequest | None,
    ) -> tuple[PersistenceReceipt, tuple[ExportReceipt, ...]]:
        if not request.request.output.requested:
            return PersistenceReceipt(False, False), ()
        if persistence is None:
            raise _conflict("loadout_substitute_persistence_missing")
        save = request.request.output.save
        if save is None:  # pragma: no cover - OutputOptions enforces this invariant
            raise _conflict("loadout_save_required")
        prepared = replace(persistence, idempotency_key=save.idempotency_key)
        if request.request.output.exports:
            targets = tuple(
                (Path(row.target), ResultExportFormat(row.format.value)) for row in request.request.output.exports
            )
            opened, published = self._lifecycle.save_and_export(prepared, targets)
        else:
            opened, published = self._lifecycle.save(prepared), ()
        state = opened.result.persistence
        if not state.saved or state.result_id is None or state.parent_result_id != request.request.source_result_id:
            raise _conflict("loadout_persistence_receipt_invalid")
        receipts = tuple(_export_receipt(row) for row in published)
        return PersistenceReceipt(True, True, state.result_id, state.parent_result_id), receipts


def _application_result(
    candidate: DeliveryCandidate,
    persistence: PersistenceReceipt,
    exports: tuple[ExportReceipt, ...],
) -> SubstituteApplicationResult:
    return SubstituteApplicationResult(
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


def _substitute_domain(
    domain: object,
    candidates: tuple[SubstituteCandidateView, ...],
    applied_candidate_id: str | None,
) -> FrozenJsonObject:
    if not isinstance(domain, FrozenJsonObject):
        raise _conflict("loadout_substitute_domain_invalid")
    value = cast(dict[str, object], domain.to_dict())
    expected_candidates = [row.to_dict() for row in candidates]
    for key, expected in (
        ("substituteCandidates", expected_candidates),
        ("appliedCandidateId", applied_candidate_id),
    ):
        if key in value and value[key] != expected:
            raise _conflict("loadout_substitute_domain_mismatch", field=key)
        value[key] = expected
    return FrozenJsonObject.from_mapping(value)


def _validate_substitute_binding(
    request: SubstituteServiceRequest,
    source: FrozenLoadoutOpen,
    persistence: LoadoutPersistenceRequest,
    selected: SubstituteCandidateView,
) -> None:
    target_path = request.request.target_path
    replacement_path = selected.replacement_path
    if replacement_path is None or (target_path, replacement_path) not in selected.path_changes:
        raise _conflict("loadout_substitute_target_path_mismatch")
    source_by_path = {row.path_key: row for row in source.result.nodes}
    persisted_by_path = {row.path_key: row for row in persistence.nodes}
    replacement = persisted_by_path.get(replacement_path)
    if replacement is None or replacement.item_id != selected.candidate_item_id:
        raise _conflict("loadout_substitute_candidate_node_mismatch")
    for old_path, new_path in selected.path_changes:
        if old_path not in source_by_path or new_path not in persisted_by_path:
            raise _conflict("loadout_substitute_path_change_mismatch")
    changed_from = {old_path for old_path, _ in selected.path_changes}
    changed_to = {new_path for _, new_path in selected.path_changes}
    if changed_from != source_by_path.keys() - persisted_by_path.keys():
        raise _conflict("loadout_substitute_path_change_mismatch")
    if changed_to != persisted_by_path.keys() - source_by_path.keys():
        raise _conflict("loadout_substitute_path_change_mismatch")
    source_parent_paths = _parent_paths(source.result.nodes)
    persisted_parent_paths = _parent_paths(persistence.nodes)
    for path in source_by_path.keys() & persisted_by_path.keys():
        source_node = source_by_path[path]
        persisted_node = persisted_by_path[path]
        if (
            source_node.item_id,
            source_parent_paths[path],
            source_node.slot_id,
            source_node.occurrence,
        ) != (
            persisted_node.item_id,
            persisted_parent_paths[path],
            persisted_node.slot_id,
            persisted_node.occurrence,
        ):
            raise _conflict("loadout_substitute_unchanged_node_mismatch")


def _parent_paths(nodes: tuple[LoadoutNodeRecord, ...]) -> dict[str, str | None]:
    by_id = {row.instance_id: row for row in nodes}
    return {
        row.path_key: None if row.parent_instance_id is None else by_id[row.parent_instance_id].path_key
        for row in nodes
    }


def _json_ready(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _json_ready(child) for key, child in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_ready(child) for child in value]
    return value


def _canonical_ids(values: object, field: str) -> tuple[str, ...]:
    if not isinstance(values, tuple):
        raise ValueError(f"{field} must be a tuple")
    checked = tuple(sorted(_stable(value, field) for value in values))
    if len(set(checked)) != len(checked):
        raise ValueError(f"{field} must not contain duplicates")
    return checked


def _conflict(code: str, **details: object) -> AppError:
    return AppError(code, "Loadout substitute lifecycle contract rejected the operation.", EXIT_CONFLICT, details)


def _stable(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{field} must be a trimmed nonempty string")
    return value


__all__ = [
    "LoadoutSubstituteService",
    "SubstituteCandidateView",
    "SubstituteEvaluation",
    "SubstituteEvaluationPort",
    "SubstituteRevalidationPort",
    "SubstituteServiceRequest",
    "SubstituteServiceResult",
]
