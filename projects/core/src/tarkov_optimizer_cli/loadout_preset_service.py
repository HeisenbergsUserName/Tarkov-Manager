"""Application orchestration for the official-default-preset lifecycle slice."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Protocol

from tarkov_optimizer_cli.errors import EXIT_CONFLICT, AppError, validation_error
from tarkov_optimizer_cli.loadout_application import (
    APPLICATION_RESULT_SCHEMA_VERSION,
    LoadoutApplicationResult,
    validate_loadout_filters,
)
from tarkov_optimizer_cli.loadout_execution import ExecutionControl, ExecutionPhase
from tarkov_optimizer_cli.loadout_ports import (
    ApplicationDiagnostic,
    DeliveryCandidate,
    DeliveryReceipt,
    FrozenJsonObject,
    LoadoutSnapshotPort,
    PersistenceReceipt,
    ResultDeliveryPort,
    RevalidationOutcome,
    SolverStatus,
)
from tarkov_optimizer_cli.loadout_requests import LoadoutCommand, PresetRequest
from tarkov_optimizer_cli.loadout_snapshot import FrozenLoadoutSnapshot

IGNORED_SUBTREE_LOCK = "loadout_subtree_lock_ignored"


@dataclass(frozen=True, slots=True, order=True)
class PresetRecoveryAllocation:
    """One removed baseline instance and its frozen recovery decision."""

    instance_id: str
    path: str
    source: str
    recovery_rub: int
    advantage_rub: int | None = None
    reason: str | None = None

    def __post_init__(self) -> None:
        for value in (self.instance_id, self.path, self.source):
            _stable(value, "recovery allocation")
        _nonnegative(self.recovery_rub, "recovery_rub")
        if self.source not in {"trader", "flea"}:
            raise ValueError("recovery source must be trader or flea")
        if self.source == "flea" and (self.advantage_rub is None or self.advantage_rub <= 0):
            raise ValueError("flea recovery requires a positive advantage")
        if self.reason is not None:
            _stable(self.reason, "recovery reason")


@dataclass(frozen=True, slots=True)
class PresetLifecycleCandidate:
    """Typed evidence produced by the preset domain/solver adapter."""

    delivery: DeliveryCandidate
    authoritative_preset_id: str
    baseline_instance_ids: tuple[str, ...]
    baseline_item_ids: tuple[str, ...]
    baseline_instance_paths: tuple[str, ...]
    retained_instance_paths: tuple[str, ...]
    final_instance_ids: tuple[str, ...]
    recovery_quote_set_id: str
    recovery_allocations: tuple[PresetRecoveryAllocation, ...]
    incremental_purchase_rub: int | None
    removed_recovery_net_rub: int
    net_upgrade_rub: int | None
    direct_acquisition_status: str
    direct_acquisition_included_in_cost: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.delivery, DeliveryCandidate):
            raise ValueError("delivery must be a DeliveryCandidate")
        _stable(self.authoritative_preset_id, "authoritative_preset_id")
        _stable(self.recovery_quote_set_id, "recovery_quote_set_id")
        _stable(self.direct_acquisition_status, "direct_acquisition_status")
        for field in (
            "baseline_instance_ids",
            "baseline_instance_paths",
            "retained_instance_paths",
            "final_instance_ids",
        ):
            object.__setattr__(self, field, _canonical_ids(getattr(self, field), field))
        if not isinstance(self.baseline_item_ids, tuple):
            raise ValueError("baseline_item_ids must be a tuple")
        object.__setattr__(
            self,
            "baseline_item_ids",
            tuple(_stable(value, "baseline_item_ids") for value in self.baseline_item_ids),
        )
        if len({len(self.baseline_instance_ids), len(self.baseline_item_ids), len(self.baseline_instance_paths)}) != 1:
            raise ValueError("baseline instance identities, items, and paths must have equal cardinality")
        if not isinstance(self.recovery_allocations, tuple) or not all(
            isinstance(row, PresetRecoveryAllocation) for row in self.recovery_allocations
        ):
            raise ValueError("recovery_allocations must be a typed tuple")
        allocations = tuple(sorted(self.recovery_allocations))
        if len({row.instance_id for row in allocations}) != len(allocations):
            raise ValueError("recovery instance IDs must be unique")
        if len({row.path for row in allocations}) != len(allocations):
            raise ValueError("recovery paths must be unique")
        object.__setattr__(self, "recovery_allocations", allocations)
        if self.incremental_purchase_rub is not None:
            _nonnegative(self.incremental_purchase_rub, "incremental_purchase_rub")
        _nonnegative(self.removed_recovery_net_rub, "removed_recovery_net_rub")
        if self.net_upgrade_rub is not None and (
            isinstance(self.net_upgrade_rub, bool) or not isinstance(self.net_upgrade_rub, int)
        ):
            raise ValueError("net_upgrade_rub must be an integer or None")
        if not isinstance(self.direct_acquisition_included_in_cost, bool):
            raise ValueError("direct acquisition inclusion must be boolean")


class PresetEvaluationPort(Protocol):
    """Build and solve one incremental request against an already frozen snapshot."""

    def evaluate(
        self,
        request: PresetRequest,
        snapshot: FrozenLoadoutSnapshot,
        execution: ExecutionControl,
    ) -> PresetLifecycleCandidate: ...


class PresetRevalidationPort(Protocol):
    """Independently rebuild and validate the complete resulting tree."""

    def revalidate(
        self,
        request: PresetRequest,
        snapshot: FrozenLoadoutSnapshot,
        candidate: PresetLifecycleCandidate,
    ) -> RevalidationOutcome: ...


class LoadoutPresetService:
    """Enforce defaultPreset, instance locks, net cost, and pre-delivery revalidation."""

    def __init__(
        self,
        snapshot: LoadoutSnapshotPort,
        evaluator: PresetEvaluationPort,
        revalidator: PresetRevalidationPort,
        delivery: ResultDeliveryPort,
    ) -> None:
        self._snapshot = snapshot
        self._evaluator = evaluator
        self._revalidator = revalidator
        self._delivery = delivery

    def run(self, request: PresetRequest, execution: ExecutionControl) -> LoadoutApplicationResult:
        if not isinstance(request, PresetRequest):
            raise validation_error("loadout_preset_request_invalid", "preset service 需要 PresetRequest。")
        if not isinstance(execution, ExecutionControl):
            raise ValueError("execution must be ExecutionControl")
        _running(execution, ExecutionPhase.VALIDATE)
        _phase(execution, ExecutionPhase.VALIDATE, 0)
        _phase(execution, ExecutionPhase.SNAPSHOT, 1)
        snapshot = self._snapshot.freeze(request.snapshot)
        validate_loadout_filters(request, snapshot)
        _running(execution, ExecutionPhase.SOLVE)
        _phase(execution, ExecutionPhase.SOLVE, 2)
        candidate = self._evaluator.evaluate(request, snapshot, execution)
        _running(execution, ExecutionPhase.REVALIDATE)
        self._validate_candidate(request, snapshot, candidate)
        _phase(execution, ExecutionPhase.REVALIDATE, 3)
        revalidation = self._revalidator.revalidate(request, snapshot, candidate)
        _running(execution, ExecutionPhase.DELIVER)
        if revalidation.context_identity != snapshot.context_identity:
            raise _conflict("loadout_revalidation_scope_mismatch")
        if not revalidation.valid:
            raise _conflict(
                "loadout_revalidation_failed",
                diagnosticCodes=tuple(row.code for row in revalidation.diagnostics),
            )
        self._snapshot.assert_current(snapshot)
        _running(execution, ExecutionPhase.DELIVER)
        warnings = candidate.delivery.warnings
        diagnostics = _diagnostics(candidate.delivery.diagnostics, revalidation.diagnostics)
        # The baseline lists children only. "root" denotes the whole preset.
        ignored = sorted(set(request.specification.locked_subtree_paths) - {"root", *candidate.baseline_instance_paths})
        if ignored:
            warnings = tuple(sorted({*warnings, IGNORED_SUBTREE_LOCK}))
            detail = ApplicationDiagnostic(IGNORED_SUBTREE_LOCK, FrozenJsonObject.from_mapping({"paths": ignored}))
            diagnostics = _diagnostics(diagnostics, (detail,))
        delivery_candidate = replace(candidate.delivery, warnings=warnings, diagnostics=diagnostics)
        _phase(execution, ExecutionPhase.DELIVER, 4)
        _running(execution, ExecutionPhase.DELIVER)
        receipt = self._deliver(delivery_candidate, request)
        _phase(execution, ExecutionPhase.COMPLETE, 5)
        return _application_result(delivery_candidate, receipt)

    def _validate_candidate(
        self,
        request: PresetRequest,
        snapshot: FrozenLoadoutSnapshot,
        candidate: PresetLifecycleCandidate,
    ) -> None:
        if not isinstance(candidate, PresetLifecycleCandidate):
            raise _conflict("loadout_preset_candidate_invalid")
        delivery = candidate.delivery
        if delivery.command is not LoadoutCommand.PRESET:
            raise _conflict("loadout_preset_command_mismatch")
        if delivery.context_identity != snapshot.context_identity:
            raise _conflict("loadout_preset_context_mismatch")
        if delivery.request.to_dict() != request.to_dict():
            raise _conflict("loadout_preset_request_mismatch")
        if delivery.status not in (SolverStatus.OPTIMAL, SolverStatus.FEASIBLE) or delivery.partial:
            raise _conflict("loadout_preset_status_not_publishable")
        spec = request.specification
        if candidate.authoritative_preset_id != spec.preset_id:
            raise _conflict("loadout_default_preset_mismatch")
        baseline_paths = set(candidate.baseline_instance_paths)
        retained_paths = set(candidate.retained_instance_paths)
        if not retained_paths <= baseline_paths:
            raise _conflict("loadout_retained_path_not_in_baseline")
        requested = set(spec.locked_paths)
        for subtree in spec.locked_subtree_paths:
            requested.update(path for path in baseline_paths if path == subtree or path.startswith(f"{subtree}/"))
        if not requested <= baseline_paths:
            raise _conflict("loadout_locked_path_missing")
        if not requested <= retained_paths:
            raise _conflict("loadout_locked_path_replaced")
        if candidate.direct_acquisition_included_in_cost:
            raise _conflict("loadout_preset_acquisition_double_counted")
        purchase = candidate.incremental_purchase_rub
        net = candidate.net_upgrade_rub
        if (purchase is None) != (net is None):
            raise _conflict("loadout_incremental_cost_completeness_mismatch")
        if purchase is None:
            if not spec.constraints.allow_unpriced:
                raise _conflict("loadout_unpriced_purchase_forbidden")
            if spec.constraints.budget_max_rub is not None:
                solution = delivery.domain.to_dict().get("solution")
                known = solution.get("knownNetCostRUB") if isinstance(solution, dict) else None
                if not isinstance(known, int) or isinstance(known, bool):
                    raise _conflict("loadout_unpriced_purchase_evidence_missing")
                if known > spec.constraints.budget_max_rub:
                    raise _conflict("loadout_incremental_budget_exceeded")
            if not delivery.incomplete_reasons:
                raise _conflict("loadout_unpriced_purchase_evidence_missing")
        if purchase is not None and net != purchase - candidate.removed_recovery_net_rub:
            raise _conflict("loadout_incremental_net_cost_mismatch")
        if sum(row.recovery_rub for row in candidate.recovery_allocations) != candidate.removed_recovery_net_rub:
            raise _conflict("loadout_recovery_total_mismatch")
        flea = tuple(row for row in candidate.recovery_allocations if row.source == "flea")
        if len(flea) > spec.recovery.flea_resale_item_limit:
            raise _conflict("loadout_flea_recovery_limit_exceeded")
        budget = spec.constraints.budget_max_rub
        if budget is not None and net is not None and net > budget:
            raise _conflict("loadout_incremental_budget_exceeded")
        if request.output.requested and delivery.incomplete_reasons:
            raise _conflict("loadout_incomplete_save_unsupported")

    def _deliver(self, candidate: DeliveryCandidate, request: PresetRequest) -> DeliveryReceipt:
        if not request.output.requested:
            return DeliveryReceipt(PersistenceReceipt(False, False), ())
        receipt = self._delivery.deliver(candidate, request.output)
        if not isinstance(receipt, DeliveryReceipt):
            raise _conflict("loadout_delivery_receipt_invalid")
        expected = request.output.save is not None
        if receipt.persistence.saved != expected or receipt.persistence.requested != expected:
            raise _conflict("loadout_delivery_receipt_mismatch")
        if len(receipt.exports) != len(request.output.exports):
            raise _conflict("loadout_export_receipt_mismatch")
        return receipt


def _application_result(candidate: DeliveryCandidate, receipt: DeliveryReceipt) -> LoadoutApplicationResult:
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
        receipt.persistence,
        receipt.exports,
        candidate.domain,
    )


def _phase(execution: ExecutionControl, phase: ExecutionPhase, index: int) -> None:
    execution.report(phase, index, 5)


def _running(execution: ExecutionControl, phase: ExecutionPhase) -> None:
    if execution.poll().requested:
        raise _conflict("loadout_cancelled", phaseCode=phase.value)


def _diagnostics(
    left: tuple[ApplicationDiagnostic, ...], right: tuple[ApplicationDiagnostic, ...]
) -> tuple[ApplicationDiagnostic, ...]:
    return tuple(sorted({*left, *right}, key=lambda row: (row.code, repr(row.parameters.items))))


def _conflict(code: str, **details: object) -> AppError:
    return AppError(code, "Loadout preset lifecycle contract rejected the operation.", EXIT_CONFLICT, details)


def _canonical_ids(values: object, field: str) -> tuple[str, ...]:
    if not isinstance(values, tuple):
        raise ValueError(f"{field} must be a tuple")
    checked = tuple(sorted(_stable(value, field) for value in values))
    if len(set(checked)) != len(checked):
        raise ValueError(f"{field} must not contain duplicates")
    return checked


def _stable(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{field} must be a trimmed nonempty string")
    return value


def _nonnegative(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a nonnegative integer")
    return value


__all__ = [
    "IGNORED_SUBTREE_LOCK",
    "LoadoutPresetService",
    "PresetEvaluationPort",
    "PresetLifecycleCandidate",
    "PresetRecoveryAllocation",
    "PresetRevalidationPort",
]
