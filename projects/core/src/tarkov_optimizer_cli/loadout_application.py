"""Solver-independent orchestration for all Loadout application use cases."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath
from types import MappingProxyType
from typing import TypeVar, cast

from tarkov_optimizer_cli.errors import (
    EXIT_CONFLICT,
    EXIT_DATA_UNAVAILABLE,
    EXIT_EXTERNAL,
    EXIT_VALIDATION,
    AppError,
)
from tarkov_optimizer_cli.loadout_execution import APPLICATION_PHASE_SEQUENCE, ExecutionControl, ExecutionPhase
from tarkov_optimizer_cli.loadout_ports import (
    ApplicationDiagnostic,
    CanonicalResultPort,
    DeliveryCandidate,
    DeliveryReceipt,
    ExportReceipt,
    FrozenJsonObject,
    JsonValue,
    LoadoutModelPort,
    LoadoutPortError,
    LoadoutSnapshotPort,
    LoadoutSolverPort,
    PersistenceReceipt,
    PortErrorCategory,
    RequestValidatorPort,
    ResultDeliveryPort,
    RevalidationPort,
    SolverOutcome,
    SolverStatus,
)
from tarkov_optimizer_cli.loadout_requests import (
    HeadRequest,
    LoadoutApplicationRequest,
    LoadoutCommand,
    OptimizeRequest,
    OutputOptions,
    PresetRequest,
    RepriceRequest,
    SensitivityRequest,
    SubstituteRequest,
    request_command,
)
from tarkov_optimizer_cli.loadout_snapshot import FrozenLoadoutSnapshot
from tarkov_optimizer_cli.loadout_validation import loadout_filter_scope

APPLICATION_RESULT_SCHEMA_VERSION = 1

_EXIT_CODES = {
    PortErrorCategory.VALIDATION: 2,
    PortErrorCategory.DATA_UNAVAILABLE: 3,
    PortErrorCategory.EXTERNAL: 4,
    PortErrorCategory.CONFLICT: 5,
    PortErrorCategory.INTERNAL: 10,
}


@dataclass(frozen=True, slots=True)
class OperationBinding:
    validator: RequestValidatorPort
    model: LoadoutModelPort
    solver: LoadoutSolverPort
    canonical: CanonicalResultPort
    revalidator: RevalidationPort
    supports_partial: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.supports_partial, bool):
            raise ValueError("supports_partial must be a boolean")


class LoadoutApplicationError(Exception):
    """Stable application error with safe parameters and no adapter internals."""

    def __init__(
        self,
        category: PortErrorCategory,
        code: str,
        phase: ExecutionPhase,
        parameters: FrozenJsonObject | None = None,
    ) -> None:
        if not isinstance(category, PortErrorCategory):
            raise ValueError("category must be PortErrorCategory")
        if not isinstance(code, str) or not code.strip() or code != code.strip():
            raise ValueError("application error code must be a trimmed nonempty string")
        if not isinstance(phase, ExecutionPhase):
            raise ValueError("application error phase must be ExecutionPhase")
        self.category = category
        self.code = code
        self.phase = phase
        self.parameters = _safe_parameters(parameters or FrozenJsonObject())
        super().__init__(code)

    def command_message(self, fallback: str) -> str:
        if self.code == "loadout_filter_out_of_scope":
            params = self.parameters.to_dict()
            return f"{params['option']}（{params['label']}）超出枪械配装候选范围，请检查 ID。"
        return fallback

    @property
    def exit_code(self) -> int:
        return _EXIT_CODES[self.category]

    def to_dict(self) -> dict[str, JsonValue]:
        return {
            "error": {
                "category": self.category.value,
                "code": self.code,
                "phaseCode": self.phase.value,
                "parameters": self.parameters.to_dict(),
                "retryable": self.category in (PortErrorCategory.EXTERNAL, PortErrorCategory.CONFLICT),
            }
        }


@dataclass(frozen=True, slots=True)
class LoadoutApplicationResult:
    schema_version: int
    command: LoadoutCommand
    status: SolverStatus
    network_requested: bool
    request: FrozenJsonObject
    context: FrozenJsonObject
    context_identity: str
    elapsed_ms: int
    partial: bool
    incomplete_reasons: tuple[str, ...]
    warnings: tuple[str, ...]
    diagnostics: tuple[ApplicationDiagnostic, ...]
    persistence: PersistenceReceipt
    exports: tuple[ExportReceipt, ...]
    domain: FrozenJsonObject

    def __post_init__(self) -> None:
        if self.schema_version != APPLICATION_RESULT_SCHEMA_VERSION:
            raise ValueError("unsupported application result schema version")
        if not isinstance(self.command, LoadoutCommand) or not isinstance(self.status, SolverStatus):
            raise ValueError("application command/status have the wrong type")
        if self.network_requested is not False:
            raise ValueError("Loadout application results cannot claim a network request")
        for value in (self.request, self.context, self.domain):
            if not isinstance(value, FrozenJsonObject):
                raise ValueError("application JSON fields must be FrozenJsonObject")
        if not isinstance(self.context_identity, str) or not self.context_identity:
            raise ValueError("context_identity must be a nonempty string")
        if isinstance(self.elapsed_ms, bool) or not isinstance(self.elapsed_ms, int) or self.elapsed_ms < 0:
            raise ValueError("elapsed_ms must be a nonnegative integer")
        if not isinstance(self.partial, bool):
            raise ValueError("partial must be a boolean")
        if not isinstance(self.persistence, PersistenceReceipt):
            raise ValueError("persistence must be a PersistenceReceipt")
        if not isinstance(self.exports, tuple) or not all(isinstance(row, ExportReceipt) for row in self.exports):
            raise ValueError("exports must be a tuple of ExportReceipt")
        incomplete_reasons = _result_codes(self.incomplete_reasons, "incomplete_reasons")
        warnings = _result_codes(self.warnings, "warnings")
        if not isinstance(self.diagnostics, tuple) or not all(
            isinstance(row, ApplicationDiagnostic) for row in self.diagnostics
        ):
            raise ValueError("diagnostics must be a tuple of ApplicationDiagnostic")
        diagnostics = tuple(sorted(self.diagnostics, key=lambda row: (row.code, repr(row.parameters.items))))
        object.__setattr__(self, "incomplete_reasons", incomplete_reasons)
        object.__setattr__(self, "warnings", warnings)
        object.__setattr__(self, "diagnostics", diagnostics)
        object.__setattr__(self, "exports", tuple(sorted(self.exports)))

    def to_dict(self) -> dict[str, JsonValue]:
        export_rows: list[JsonValue] = []
        for receipt in self.exports:
            export_rows.append(cast(JsonValue, receipt.to_dict()))
        return {
            "schemaVersion": self.schema_version,
            "command": self.command.value,
            "status": self.status.value,
            "networkRequested": self.network_requested,
            "request": self.request.to_dict(),
            "context": self.context.to_dict(),
            "contextIdentity": self.context_identity,
            "elapsedMs": self.elapsed_ms,
            "partial": self.partial,
            "incompleteReasons": list(self.incomplete_reasons),
            "warnings": list(self.warnings),
            "diagnostics": [row.to_dict() for row in self.diagnostics],
            "persistence": self.persistence.to_dict(),
            "exports": export_rows,
            "domain": self.domain.to_dict(),
        }


@dataclass(frozen=True, slots=True)
class SubstituteApplicationResult(LoadoutApplicationResult):
    pass


@dataclass(frozen=True, slots=True)
class SensitivityApplicationResult(LoadoutApplicationResult):
    pass


@dataclass(frozen=True, slots=True)
class HeadApplicationResult(LoadoutApplicationResult):
    pass


_ResultT = TypeVar("_ResultT", bound=LoadoutApplicationResult)


class LoadoutApplicationService:
    """Run the fixed validate-to-delivery pipeline over injected typed ports."""

    def __init__(
        self,
        snapshot: LoadoutSnapshotPort,
        bindings: Mapping[LoadoutCommand, OperationBinding],
        delivery: ResultDeliveryPort,
    ) -> None:
        expected = frozenset(LoadoutCommand)
        if frozenset(bindings) != expected:
            raise ValueError("bindings must contain exactly the six Loadout commands")
        copied = dict(bindings)
        for command, binding in copied.items():
            if not isinstance(command, LoadoutCommand) or not isinstance(binding, OperationBinding):
                raise ValueError("bindings must map LoadoutCommand to OperationBinding")
            if binding.supports_partial != (command is LoadoutCommand.SENSITIVITY):
                raise ValueError("only sensitivity declares supportsPartial")
        self._snapshot = snapshot
        self._bindings = MappingProxyType(copied)
        self._delivery = delivery

    def optimize(self, request: OptimizeRequest, execution: ExecutionControl) -> LoadoutApplicationResult:
        return self._run(request, execution, LoadoutApplicationResult)

    def preset(self, request: PresetRequest, execution: ExecutionControl) -> LoadoutApplicationResult:
        return self._run(request, execution, LoadoutApplicationResult)

    def reprice(self, request: RepriceRequest, execution: ExecutionControl) -> LoadoutApplicationResult:
        return self._run(request, execution, LoadoutApplicationResult)

    def substitute(self, request: SubstituteRequest, execution: ExecutionControl) -> SubstituteApplicationResult:
        return self._run(request, execution, SubstituteApplicationResult)

    def sensitivity(self, request: SensitivityRequest, execution: ExecutionControl) -> SensitivityApplicationResult:
        return self._run(request, execution, SensitivityApplicationResult)

    def head(self, request: HeadRequest, execution: ExecutionControl) -> HeadApplicationResult:
        return self._run(request, execution, HeadApplicationResult)

    def _run(
        self,
        request: LoadoutApplicationRequest,
        execution: ExecutionControl,
        result_type: type[_ResultT],
    ) -> _ResultT:
        if not isinstance(execution, ExecutionControl):
            raise ValueError("execution must be ExecutionControl")
        command = request_command(request)
        binding = self._bindings[command]
        phase = ExecutionPhase.VALIDATE
        outcome: SolverOutcome | None = None
        try:
            self._require_running(execution, phase)
            self._report(execution, phase)
            binding.validator.validate(request)

            phase = ExecutionPhase.SNAPSHOT
            self._require_running(execution, phase)
            self._report(execution, phase)
            snapshot = self._snapshot.freeze(request.snapshot)

            phase = ExecutionPhase.MODEL
            self._require_running(execution, phase)
            self._report(execution, phase)
            if isinstance(request, (OptimizeRequest, PresetRequest, SensitivityRequest)):
                validate_loadout_filters(request, snapshot)
            model = binding.model.build(request, snapshot)
            if model.command is not command or model.context_identity != snapshot.context_identity:
                raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_model_scope_mismatch")

            phase = ExecutionPhase.SOLVE
            self._require_running(execution, phase)
            self._report(execution, phase)
            outcome = binding.solver.solve(
                model,
                deadline=execution.deadline,
                stop_token=execution.stop_token,
                progress_sink=execution.progress_sink,
            )
            self._validate_outcome(command, binding, outcome, execution, phase)

            phase = ExecutionPhase.CANONICALIZE
            self._require_running(execution, phase, allow_stopped=outcome.partial)
            self._report(execution, phase)
            canonical = binding.canonical.build(request, snapshot, outcome)

            phase = ExecutionPhase.REVALIDATE
            self._require_running(execution, phase, allow_stopped=outcome.partial)
            self._report(execution, phase)
            revalidated = binding.revalidator.revalidate(request, snapshot, canonical)
            if revalidated.context_identity != snapshot.context_identity:
                raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_revalidation_scope_mismatch")
            if not revalidated.valid:
                raise LoadoutPortError(
                    PortErrorCategory.CONFLICT,
                    "loadout_revalidation_failed",
                    parameters=FrozenJsonObject.from_mapping(
                        {"diagnosticCodes": [row.code for row in revalidated.diagnostics]}
                    ),
                )
            self._snapshot.assert_current(snapshot)

            phase = ExecutionPhase.DELIVER
            self._require_running(execution, phase, allow_stopped=outcome.partial)
            self._report(execution, phase)
            request_json = FrozenJsonObject.from_mapping(request.to_dict())
            context_json = FrozenJsonObject.from_mapping(snapshot.context.as_dict())
            incomplete = _merge_codes(
                outcome.incomplete_reasons,
                canonical.incomplete_reasons,
                _proof_incomplete_reasons(outcome),
            )
            diagnostics = _merge_diagnostics(outcome.diagnostics, canonical.diagnostics, revalidated.diagnostics)
            elapsed_ms = execution.deadline.elapsed_milliseconds()
            candidate = DeliveryCandidate(
                command,
                outcome.status,
                request_json,
                context_json,
                snapshot.context_identity,
                canonical.payload,
                outcome.partial,
                incomplete,
                elapsed_ms,
                canonical.warnings,
                diagnostics,
            )
            receipt = self._deliver(candidate, request.output)

            phase = ExecutionPhase.COMPLETE
            self._report(execution, phase)
            return result_type(
                APPLICATION_RESULT_SCHEMA_VERSION,
                command,
                outcome.status,
                False,
                request_json,
                context_json,
                snapshot.context_identity,
                elapsed_ms,
                outcome.partial,
                incomplete,
                canonical.warnings,
                diagnostics,
                receipt.persistence,
                receipt.exports,
                canonical.payload,
            )
        except LoadoutApplicationError:
            raise
        except LoadoutPortError as error:
            raise LoadoutApplicationError(error.category, error.code, phase, error.parameters) from error
        except AppError as error:
            raise _mapped_app_error(error, phase) from error
        except KeyboardInterrupt as error:
            execution.cancel_from_keyboard_interrupt()
            raise _cancellation_error(execution, phase) from error
        except Exception as error:
            raise LoadoutApplicationError(PortErrorCategory.INTERNAL, "loadout_application_internal", phase) from error

    @staticmethod
    def _validate_outcome(
        command: LoadoutCommand,
        binding: OperationBinding,
        outcome: SolverOutcome,
        execution: ExecutionControl,
        phase: ExecutionPhase,
    ) -> None:
        if not isinstance(outcome, SolverOutcome):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_solver_outcome_invalid")
        stopped = execution.poll()
        allowed_partial = binding.supports_partial and outcome.partial and outcome.payload is not None
        if outcome.partial and not binding.supports_partial:
            raise LoadoutPortError(PortErrorCategory.CONFLICT, "loadout_partial_not_supported")
        if stopped.requested and not allowed_partial:
            raise _cancellation_error(execution, phase)
        if outcome.status is SolverStatus.CANCELLED and not allowed_partial:
            raise LoadoutPortError(PortErrorCategory.CONFLICT, "loadout_cancelled")
        if outcome.status is SolverStatus.UNKNOWN and not allowed_partial:
            raise LoadoutPortError(
                PortErrorCategory.EXTERNAL,
                "loadout_solver_unknown",
                parameters=FrozenJsonObject.from_mapping(
                    {
                        "candidateComplete": outcome.candidate_complete,
                        "procurementComplete": outcome.procurement_complete,
                        "incompleteReasons": list(
                            _merge_codes(outcome.incomplete_reasons, _proof_incomplete_reasons(outcome))
                        ),
                        "diagnosticCodes": sorted({row.code for row in outcome.diagnostics}),
                    }
                ),
            )
        if outcome.partial and command is not LoadoutCommand.SENSITIVITY:
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_partial_command_mismatch")

    @staticmethod
    def _require_running(
        execution: ExecutionControl,
        phase: ExecutionPhase,
        *,
        allow_stopped: bool = False,
    ) -> None:
        if execution.poll().requested and not allow_stopped:
            raise _cancellation_error(execution, phase)

    @staticmethod
    def _report(execution: ExecutionControl, phase: ExecutionPhase) -> None:
        index = APPLICATION_PHASE_SEQUENCE.index(phase)
        execution.report(phase, index, len(APPLICATION_PHASE_SEQUENCE) - 1)

    def _deliver(self, candidate: DeliveryCandidate, output: OutputOptions) -> DeliveryReceipt:
        if not output.requested:
            return DeliveryReceipt(PersistenceReceipt(False, False), ())
        receipt = self._delivery.deliver(candidate, output)
        if not isinstance(receipt, DeliveryReceipt):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_delivery_receipt_invalid")
        expected_save = output.save is not None
        if receipt.persistence.requested != expected_save or receipt.persistence.saved != expected_save:
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_persistence_receipt_mismatch")
        if len(receipt.exports) != len(output.exports):
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_export_receipt_mismatch")
        expected_formats = tuple(sorted(row.format.value for row in output.exports))
        actual_formats = tuple(sorted(row.format.value for row in receipt.exports))
        if actual_formats != expected_formats:
            raise LoadoutPortError(PortErrorCategory.INTERNAL, "loadout_export_receipt_mismatch")
        return receipt


def validate_loadout_filters(
    request: OptimizeRequest | PresetRequest | SensitivityRequest,
    snapshot: FrozenLoadoutSnapshot,
) -> None:
    constraints = request.specification.constraints
    filters = (
        ("require", "item", "必须包含", constraints.required_item_ids),
        ("exclude", "item", "排除物品", constraints.excluded_item_ids),
        ("require", "category", "必选类别", constraints.required_category_ids),
        ("exclude", "category", "排除类别", constraints.excluded_category_ids),
    )
    if not any(values for _, _, _, values in filters):
        return
    scope = loadout_filter_scope(snapshot.catalog.projection.items)
    for action, kind, label, values in filters:
        allowed = scope.filter_item_ids if kind == "item" else scope.category_ids
        invalid = sorted(set(values) - allowed)
        if invalid:
            verb = action + "d" if isinstance(request, SensitivityRequest) else action
            raise LoadoutApplicationError(
                PortErrorCategory.VALIDATION,
                "loadout_filter_out_of_scope",
                ExecutionPhase.MODEL,
                parameters=FrozenJsonObject.from_mapping(
                    {"option": f"--{verb}-{kind}", "label": label, "invalidIds": invalid},
                ),
            )


def _cancellation_error(execution: ExecutionControl, phase: ExecutionPhase) -> LoadoutApplicationError:
    status = execution.poll()
    reason = "explicit" if status.reason is None else status.reason.value
    code = "loadout_deadline_exceeded" if reason == "deadline_exceeded" else "loadout_cancelled"
    return LoadoutApplicationError(
        PortErrorCategory.CONFLICT,
        code,
        phase,
        FrozenJsonObject.from_mapping({"reason": reason}),
    )


def _mapped_app_error(error: AppError, phase: ExecutionPhase) -> LoadoutApplicationError:
    category = {
        EXIT_VALIDATION: PortErrorCategory.VALIDATION,
        EXIT_DATA_UNAVAILABLE: PortErrorCategory.DATA_UNAVAILABLE,
        EXIT_EXTERNAL: PortErrorCategory.EXTERNAL,
        EXIT_CONFLICT: PortErrorCategory.CONFLICT,
    }.get(error.exit_code, PortErrorCategory.INTERNAL)
    rendered = error.as_dict()
    error_payload = cast(dict[str, object], rendered["error"])
    details = cast(Mapping[str, object], error_payload["details"])
    return LoadoutApplicationError(category, error.code, phase, FrozenJsonObject.from_mapping(details))


def _proof_incomplete_reasons(outcome: SolverOutcome) -> tuple[str, ...]:
    reasons: list[str] = []
    if not outcome.all_stages_optimal:
        reasons.append("optimality_not_proven")
    if not outcome.candidate_complete:
        reasons.append("candidate_set_incomplete")
    if not outcome.procurement_complete:
        reasons.append("procurement_incomplete")
    return tuple(reasons)


def _merge_codes(*groups: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(sorted({code for group in groups for code in group}))


def _result_codes(values: object, field_name: str) -> tuple[str, ...]:
    if not isinstance(values, tuple):
        raise ValueError(f"{field_name} must be a tuple")
    if any(not isinstance(value, str) or not value.strip() or value != value.strip() for value in values):
        raise ValueError(f"{field_name} must contain unique trimmed nonempty strings")
    normalized = tuple(sorted(cast(tuple[str, ...], values)))
    if len(set(normalized)) != len(normalized):
        raise ValueError(f"{field_name} must contain unique trimmed nonempty strings")
    return normalized


def _merge_diagnostics(*groups: tuple[ApplicationDiagnostic, ...]) -> tuple[ApplicationDiagnostic, ...]:
    unique: dict[tuple[str, str], ApplicationDiagnostic] = {}
    for diagnostic in (row for group in groups for row in group):
        key = diagnostic.code, repr(diagnostic.parameters.items)
        unique[key] = diagnostic
    return tuple(unique[key] for key in sorted(unique))


def _safe_parameters(parameters: FrozenJsonObject) -> FrozenJsonObject:
    return FrozenJsonObject.from_mapping(cast(Mapping[str, object], _safe_value(parameters.to_dict())))


def _safe_value(value: object) -> object:
    if isinstance(value, str):
        windows = PureWindowsPath(value)
        posix = PurePosixPath(value)
        if windows.is_absolute():
            return windows.name or "<absolute-path>"
        if posix.is_absolute():
            return posix.name or "<absolute-path>"
        return value
    if isinstance(value, dict):
        return {str(key): _safe_value(child) for key, child in value.items()}
    if isinstance(value, list):
        return [_safe_value(child) for child in value]
    return value


__all__ = [
    "APPLICATION_RESULT_SCHEMA_VERSION",
    "HeadApplicationResult",
    "LoadoutApplicationError",
    "LoadoutApplicationResult",
    "LoadoutApplicationService",
    "OperationBinding",
    "SensitivityApplicationResult",
    "SubstituteApplicationResult",
    "validate_loadout_filters",
]
