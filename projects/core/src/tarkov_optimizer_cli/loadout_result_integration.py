"""Adapters between the application delivery contract and immutable Loadout storage."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

from tarkov_optimizer_cli.economy import GameMode
from tarkov_optimizer_cli.economy_repository import ComputationContext, ContextScalar
from tarkov_optimizer_cli.loadout_lifecycle import ResultSource
from tarkov_optimizer_cli.loadout_ports import (
    DeliveryCandidate,
    DeliveryReceipt,
    ExportReceipt,
    FrozenJsonObject,
    LoadoutPortError,
    PersistenceReceipt,
    PortErrorCategory,
    RevalidationOutcome,
    SolverStatus,
)
from tarkov_optimizer_cli.loadout_repository import (
    LoadoutNodeRecord,
    LoadoutResultRepository,
    ProcurementBatchRecord,
    SensitivityPointRecord,
    SensitivityRunDraft,
)
from tarkov_optimizer_cli.loadout_requests import ExportFormat, LoadoutCommand, OutputOptions, SaveRequest
from tarkov_optimizer_cli.loadout_result_mapper import LoadoutPersistenceRequest
from tarkov_optimizer_cli.result_export import ResultExportFormat
from tarkov_optimizer_cli.result_facade import LoadoutResultFacade

_PERSISTABLE_COMMAND_SOURCES = {
    LoadoutCommand.OPTIMIZE: ResultSource.OPTIMIZE,
    LoadoutCommand.PRESET: ResultSource.OPTIMIZE,
    LoadoutCommand.REPRICE: ResultSource.REPRICE,
    LoadoutCommand.SUBSTITUTE: ResultSource.SUBSTITUTE,
    LoadoutCommand.SENSITIVITY: ResultSource.OPTIMIZE,
}


class CanonicalLoadoutPersistenceProjector:
    """Decode the reviewed canonical storage fragment without recomputation."""

    def project(self, candidate: DeliveryCandidate, request: SaveRequest) -> LoadoutPersistenceRequest:
        return self._project(candidate, request)

    def _project(self, candidate: DeliveryCandidate, request: SaveRequest) -> LoadoutPersistenceRequest:
        if not isinstance(candidate, DeliveryCandidate) or not isinstance(request, SaveRequest):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_persistence_input_invalid")
        source = _PERSISTABLE_COMMAND_SOURCES.get(candidate.command)
        if source is None:
            raise LoadoutPortError(PortErrorCategory.VALIDATION, "loadout_command_not_persistable")
        if candidate.status not in (SolverStatus.OPTIMAL, SolverStatus.FEASIBLE):
            raise LoadoutPortError(PortErrorCategory.CONFLICT, "loadout_status_not_persistable")
        if candidate.partial or candidate.incomplete_reasons:
            raise LoadoutPortError(PortErrorCategory.CONFLICT, "loadout_incomplete_save_unsupported")

        domain = candidate.domain.to_dict()
        storage = _mapping(domain.get("storage"), "storage")
        if candidate.command is LoadoutCommand.REPRICE and domain.get("manualTree") is True:
            source = ResultSource.MANUAL_EDIT
        declared_source = _source(storage.get("source"))
        if declared_source is not source:
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_result_source_mismatch")
        context = _context(candidate.context.to_dict(), candidate.context_identity)
        persistence = LoadoutPersistenceRequest(
            command=candidate.command,
            status=candidate.status,
            context=context,
            request=candidate.request.to_dict(),
            solution_id=_text(storage.get("solutionId"), "solutionId"),
            structure_id=_text(storage.get("structureId"), "structureId"),
            domain=domain,
            batches=_batches(storage.get("procurementBatches")),
            nodes=_nodes(storage.get("nodes")),
            source=source,
            budget_max_rub=_optional_integer(storage.get("budgetMaxRUB"), "budgetMaxRUB"),
            actual_cost_rub=_integer(storage.get("actualCostRUB"), "actualCostRUB"),
            complete_tree=_boolean(storage.get("completeTree"), "completeTree"),
            allow_violation_save=_boolean(storage.get("allowViolationSave", False), "allowViolationSave"),
            elapsed_ms=candidate.elapsed_ms,
            partial=False,
            incomplete_reasons=(),
            warnings=candidate.warnings,
            diagnostics=candidate.diagnostics,
            exports=(),
            plan_id=_optional_text(storage.get("planId"), "planId"),
            parent_result_id=_optional_text(storage.get("parentResultId"), "parentResultId"),
            idempotency_key=request.idempotency_key,
        )
        return persistence


class LoadoutResultPersistenceAdapter:
    """Concrete T13 implementation of T11's lower-level persistence port."""

    def __init__(
        self,
        facade: LoadoutResultFacade,
        projector: CanonicalLoadoutPersistenceProjector | None = None,
    ) -> None:
        self._facade = facade
        self._projector = projector or CanonicalLoadoutPersistenceProjector()

    def save(self, candidate: DeliveryCandidate, request: SaveRequest) -> PersistenceReceipt:
        persistence = self._projector.project(candidate, request)
        opened = self._facade.save(persistence)
        state = opened.result.persistence
        if not state.requested or not state.saved:
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_persistence_receipt_invalid")
        return PersistenceReceipt(True, True, state.result_id, state.parent_result_id)


class LoadoutResultDeliveryAdapter:
    """Concrete all-or-none T11 delivery port over T13 storage and exports."""

    def __init__(
        self,
        facade: LoadoutResultFacade,
        projector: CanonicalLoadoutPersistenceProjector | None = None,
    ) -> None:
        self._facade = facade
        self._projector = projector or CanonicalLoadoutPersistenceProjector()

    def deliver(self, candidate: DeliveryCandidate, output: OutputOptions) -> DeliveryReceipt:
        if not isinstance(candidate, DeliveryCandidate) or not isinstance(output, OutputOptions):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_delivery_input_invalid")
        if not output.requested:
            return DeliveryReceipt(PersistenceReceipt(False, False), ())
        if output.save is None:  # pragma: no cover - OutputOptions enforces this invariant
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_delivery_save_required")
        persistence = self._projector.project(candidate, output.save)
        exports = tuple((Path(row.target), ResultExportFormat(row.format.value)) for row in output.exports)
        opened, published = self._facade.save_and_export(persistence, exports)
        state = opened.result.persistence
        if not state.requested or not state.saved:
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_persistence_receipt_invalid")
        receipts = tuple(
            ExportReceipt(
                ExportFormat(row.format.value),
                row.file_name,
                row.byte_count,
                row.sha256,
            )
            for row in published
        )
        return DeliveryReceipt(
            PersistenceReceipt(True, True, state.result_id, state.parent_result_id),
            receipts,
        )


@dataclass(frozen=True, slots=True)
class RevalidatedSensitivitySelection:
    """Typed proof that one published sensitivity point was independently revalidated."""

    point: SensitivityPointRecord
    revalidation: RevalidationOutcome

    def __post_init__(self) -> None:
        if not isinstance(self.point, SensitivityPointRecord) or not isinstance(self.revalidation, RevalidationOutcome):
            raise ValueError("sensitivity selection evidence has the wrong type")


class SensitivityResultPersistenceAdapter:
    """Explicit publication port for approved sensitivity points and selected solutions."""

    def __init__(
        self,
        repository: LoadoutResultRepository,
        facade: LoadoutResultFacade,
        projector: CanonicalLoadoutPersistenceProjector | None = None,
    ) -> None:
        self._repository = repository
        self._facade = facade
        self._projector = projector or CanonicalLoadoutPersistenceProjector()

    def save_run(
        self,
        draft: SensitivityRunDraft,
        *,
        save_partial: bool,
        independently_revalidated_points: tuple[tuple[str, int], ...],
    ) -> PersistenceReceipt:
        if not isinstance(draft, SensitivityRunDraft):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_sensitivity_draft_invalid")
        expected = tuple(sorted((point.axis, point.point_index) for point in draft.points))
        approved = tuple(sorted(independently_revalidated_points))
        if approved != expected or len(set(approved)) != len(approved):
            raise LoadoutPortError(PortErrorCategory.CONFLICT, "loadout_sensitivity_points_not_revalidated")
        is_partial = draft.status == "partial"
        if is_partial and not draft.points:
            raise LoadoutPortError(PortErrorCategory.CONFLICT, "loadout_partial_save_requires_point")
        if is_partial and not save_partial:
            raise LoadoutPortError(PortErrorCategory.CONFLICT, "loadout_partial_save_not_authorized")
        if draft.status not in {"complete", "partial"}:
            raise LoadoutPortError(PortErrorCategory.CONFLICT, "loadout_sensitivity_status_not_persistable")
        stored = self._repository.save_sensitivity(draft)
        return PersistenceReceipt(True, True, stored.sensitivity_id, stored.result_id)

    def save_selected_solution(
        self,
        candidate: DeliveryCandidate,
        request: SaveRequest,
        *,
        save_partial: bool,
        evidence: RevalidatedSensitivitySelection,
    ) -> PersistenceReceipt:
        if candidate.command is not LoadoutCommand.SENSITIVITY:
            raise LoadoutPortError(PortErrorCategory.VALIDATION, "loadout_sensitivity_candidate_required")
        if not isinstance(evidence, RevalidatedSensitivitySelection):
            raise LoadoutPortError(PortErrorCategory.VALIDATION, "loadout_sensitivity_revalidation_required")
        point = evidence.point
        revalidation = evidence.revalidation
        if (
            not point.selectable
            or point.solution_id is None
            or point.proof_status not in {"optimal", "feasible"}
            or not revalidation.valid
            or revalidation.context_identity != candidate.context_identity
        ):
            raise LoadoutPortError(PortErrorCategory.CONFLICT, "loadout_sensitivity_selection_not_revalidated")
        if (candidate.partial or candidate.incomplete_reasons) and not save_partial:
            raise LoadoutPortError(PortErrorCategory.CONFLICT, "loadout_partial_save_not_authorized")
        domain = candidate.domain.to_dict()
        storage = _mapping(domain.get("storage"), "storage")
        if _text(storage.get("solutionId"), "solutionId") != point.solution_id:
            raise LoadoutPortError(PortErrorCategory.CONFLICT, "loadout_sensitivity_selection_mismatch")
        domain["sensitivitySelection"] = {
            "axis": point.axis,
            "pointIndex": point.point_index,
            "requestedValue": point.requested_value,
            "solutionId": point.solution_id,
            "proofStatus": point.proof_status,
            "independentlyRevalidated": True,
            "sourcePartial": candidate.partial,
            "sourceIncompleteReasons": list(candidate.incomplete_reasons),
        }
        selected = replace(
            candidate,
            domain=FrozenJsonObject.from_mapping(domain),
            partial=False,
            incomplete_reasons=(),
            warnings=tuple(
                sorted(
                    {
                        *candidate.warnings,
                        "selected_from_sensitivity",
                        *({"selected_from_partial_sensitivity"} if candidate.partial else set()),
                    }
                )
            ),
        )
        persistence = self._projector.project(selected, request)
        opened = self._facade.save(persistence)
        state = opened.result.persistence
        return PersistenceReceipt(True, True, state.result_id, state.parent_result_id)


def _context(value: Mapping[str, object], expected_identity: str) -> ComputationContext:
    try:
        raw_parameters = _mapping(value.get("parameters"), "parameters")
        parameters: list[tuple[str, ContextScalar]] = []
        for key, raw in raw_parameters.items():
            if not isinstance(key, str) or not isinstance(raw, (str, int, bool, type(None))):
                raise ValueError("invalid context parameter")
            parameters.append((key, raw))
        context = ComputationContext(
            _integer(value.get("schemaVersion"), "schemaVersion"),
            cast(GameMode, _mode(value.get("mode"))),
            _text(value.get("catalogRevision"), "catalogRevision"),
            _text(value.get("economyGeneration"), "economyGeneration"),
            _optional_text(value.get("profileRevision"), "profileRevision"),
            _text(value.get("rulesVersion"), "rulesVersion"),
            tuple(sorted(parameters)),
        )
    except (TypeError, ValueError) as error:
        raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_context_projection_invalid") from error
    if context.identity != expected_identity:
        raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_context_projection_mismatch")
    return context


def _batches(value: object) -> tuple[ProcurementBatchRecord, ...]:
    rows = _sequence(value, "procurementBatches")
    batches = tuple(
        ProcurementBatchRecord(
            _text(row.get("batchId"), "batchId"),
            _text(row.get("sourceKind"), "sourceKind"),
            _integer(row.get("quantity"), "quantity"),
            _integer(row.get("grossCostRUB"), "grossCostRUB"),
            _integer(row.get("recoveryRUB"), "recoveryRUB"),
            _mapping(row.get("evidence"), "evidence"),
        )
        for row in rows
    )
    return tuple(sorted(batches, key=lambda row: row.batch_id))


def _nodes(value: object) -> tuple[LoadoutNodeRecord, ...]:
    rows = _sequence(value, "nodes")
    nodes = tuple(
        LoadoutNodeRecord(
            _text(row.get("instanceId"), "instanceId"),
            _text(row.get("itemId"), "itemId"),
            _text(row.get("pathKey"), "pathKey"),
            _integer(row.get("occurrence"), "occurrence"),
            _optional_text(row.get("parentInstanceId"), "parentInstanceId"),
            _optional_text(row.get("slotId"), "slotId"),
            _optional_text(row.get("procurementBatchId"), "procurementBatchId"),
        )
        for row in rows
    )
    return tuple(sorted(nodes, key=lambda row: (row.path_key, row.instance_id)))


def _sequence(value: object, field: str) -> tuple[Mapping[str, object], ...]:
    if not isinstance(value, list):
        raise LoadoutPortError(PortErrorCategory.INTERNAL, f"loadout_{field}_invalid")
    return tuple(_mapping(row, field) for row in value)


def _mapping(value: object, field: str) -> dict[str, object]:
    if not isinstance(value, Mapping) or not all(isinstance(key, str) for key in value):
        raise LoadoutPortError(PortErrorCategory.INTERNAL, f"loadout_{field}_invalid")
    return {str(key): child for key, child in value.items()}


def _source(value: object) -> ResultSource:
    try:
        return ResultSource(_text(value, "source"))
    except ValueError as error:
        raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_source_invalid") from error


def _mode(value: object) -> str:
    mode = _text(value, "mode")
    if mode not in {"pve", "pvp", "pvps"}:
        raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_mode_invalid")
    return mode


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise LoadoutPortError(PortErrorCategory.INTERNAL, f"loadout_{field}_invalid")
    return value


def _optional_text(value: object, field: str) -> str | None:
    return None if value is None else _text(value, field)


def _integer(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise LoadoutPortError(PortErrorCategory.INTERNAL, f"loadout_{field}_invalid")
    return value


def _optional_integer(value: object, field: str) -> int | None:
    return None if value is None else _integer(value, field)


def _boolean(value: object, field: str) -> bool:
    if not isinstance(value, bool):
        raise LoadoutPortError(PortErrorCategory.INTERNAL, f"loadout_{field}_invalid")
    return value


__all__ = [
    "CanonicalLoadoutPersistenceProjector",
    "LoadoutResultDeliveryAdapter",
    "LoadoutResultPersistenceAdapter",
    "RevalidatedSensitivitySelection",
    "SensitivityResultPersistenceAdapter",
]
