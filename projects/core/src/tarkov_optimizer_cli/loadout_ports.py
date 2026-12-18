"""Typed, implementation-independent ports for the Loadout application kernel."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite
from typing import Protocol, cast

from tarkov_optimizer_cli.loadout_execution import MonotonicDeadline, ProgressSink, StopToken
from tarkov_optimizer_cli.loadout_requests import (
    ExportFormat,
    ExportRequest,
    LoadoutApplicationRequest,
    LoadoutCommand,
    OutputOptions,
    SaveRequest,
)
from tarkov_optimizer_cli.loadout_snapshot import FrozenLoadoutSnapshot, SnapshotSelector

type JsonScalar = str | int | float | bool | None
type JsonValue = JsonScalar | list[JsonValue] | dict[str, JsonValue]
type FrozenJsonValue = JsonScalar | tuple[FrozenJsonValue, ...] | FrozenJsonObject


@dataclass(frozen=True, slots=True)
class FrozenJsonObject:
    """Canonical immutable JSON object used across independently-owned branches."""

    items: tuple[tuple[str, FrozenJsonValue], ...] = ()

    def __post_init__(self) -> None:
        keys = tuple(key for key, _ in self.items)
        if keys != tuple(sorted(keys)) or len(set(keys)) != len(keys):
            raise ValueError("frozen JSON object keys must be unique and sorted")
        for key, value in self.items:
            if not isinstance(key, str):
                raise ValueError("JSON object keys must be strings")
            _validate_frozen_json(value)

    @classmethod
    def from_mapping(cls, value: Mapping[str, object]) -> FrozenJsonObject:
        if not isinstance(value, Mapping):
            raise ValueError("JSON object must be a mapping")
        if not all(isinstance(key, str) for key in value):
            raise ValueError("JSON object keys must be strings")
        return cls(tuple((key, _freeze_json(value[key])) for key in sorted(value)))

    def to_dict(self) -> dict[str, JsonValue]:
        return {key: _thaw_json(value) for key, value in self.items}


class PortErrorCategory(StrEnum):
    VALIDATION = "validation"
    DATA_UNAVAILABLE = "data_unavailable"
    EXTERNAL = "external"
    CONFLICT = "conflict"
    INTERNAL = "internal"


@dataclass(frozen=True, slots=True)
class ApplicationDiagnostic:
    code: str
    parameters: FrozenJsonObject = FrozenJsonObject()

    def __post_init__(self) -> None:
        _stable(self.code, "diagnostic code")
        if not isinstance(self.parameters, FrozenJsonObject):
            raise ValueError("diagnostic parameters must be FrozenJsonObject")

    def to_dict(self) -> dict[str, JsonValue]:
        return {"code": self.code, "parameters": self.parameters.to_dict()}


class LoadoutPortError(Exception):
    """Expected adapter failure carrying only stable, safe public details."""

    def __init__(
        self,
        category: PortErrorCategory,
        code: str,
        *,
        parameters: FrozenJsonObject | None = None,
    ) -> None:
        if not isinstance(category, PortErrorCategory):
            raise ValueError("category must be a PortErrorCategory")
        self.category = category
        self.code = _stable(code, "port error code")
        self.parameters = parameters or FrozenJsonObject()
        super().__init__(self.code)


@dataclass(frozen=True, slots=True)
class OperationModel:
    command: LoadoutCommand
    context_identity: str
    payload: FrozenJsonObject

    def __post_init__(self) -> None:
        if not isinstance(self.command, LoadoutCommand):
            raise ValueError("model command must be a LoadoutCommand")
        _stable(self.context_identity, "model context identity")
        if not isinstance(self.payload, FrozenJsonObject):
            raise ValueError("model payload must be FrozenJsonObject")


class SolverStatus(StrEnum):
    OPTIMAL = "OPTIMAL"
    FEASIBLE = "FEASIBLE"
    INFEASIBLE = "INFEASIBLE"
    UNKNOWN = "UNKNOWN"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True, slots=True)
class SolverOutcome:
    status: SolverStatus
    payload: FrozenJsonObject | None
    best_bound: int | float | None
    all_stages_optimal: bool
    candidate_complete: bool
    procurement_complete: bool
    partial: bool = False
    incomplete_reasons: tuple[str, ...] = ()
    diagnostics: tuple[ApplicationDiagnostic, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.status, SolverStatus):
            raise ValueError("solver status must be SolverStatus")
        if self.payload is not None and not isinstance(self.payload, FrozenJsonObject):
            raise ValueError("solver payload must be FrozenJsonObject when present")
        if self.best_bound is not None:
            if isinstance(self.best_bound, bool) or not isinstance(self.best_bound, (int, float)):
                raise ValueError("best_bound must be numeric")
            if isinstance(self.best_bound, float) and not isfinite(self.best_bound):
                raise ValueError("best_bound must be finite")
        for value in (self.all_stages_optimal, self.candidate_complete, self.procurement_complete, self.partial):
            if not isinstance(value, bool):
                raise ValueError("solver proof and partial flags must be booleans")
        if self.status in (SolverStatus.OPTIMAL, SolverStatus.FEASIBLE) and self.payload is None:
            raise ValueError("solution status requires a payload")
        if self.status is SolverStatus.OPTIMAL and not self.all_stages_optimal:
            raise ValueError("OPTIMAL requires all_stages_optimal")
        if self.partial and self.payload is None:
            raise ValueError("partial solver outcome requires a payload")
        reasons = _codes(self.incomplete_reasons, "incomplete reasons")
        if not isinstance(self.diagnostics, tuple) or not all(
            isinstance(row, ApplicationDiagnostic) for row in self.diagnostics
        ):
            raise ValueError("diagnostics must contain ApplicationDiagnostic")
        diagnostics = tuple(sorted(self.diagnostics, key=lambda row: (row.code, repr(row.parameters.items))))
        if self.partial and not reasons:
            raise ValueError("partial solver outcome requires an incomplete reason")
        object.__setattr__(self, "incomplete_reasons", reasons)
        object.__setattr__(self, "diagnostics", diagnostics)


@dataclass(frozen=True, slots=True)
class CanonicalResult:
    result_kind: str
    payload: FrozenJsonObject
    warnings: tuple[str, ...] = ()
    incomplete_reasons: tuple[str, ...] = ()
    diagnostics: tuple[ApplicationDiagnostic, ...] = ()

    def __post_init__(self) -> None:
        _stable(self.result_kind, "result_kind")
        if not isinstance(self.payload, FrozenJsonObject):
            raise ValueError("canonical payload must be FrozenJsonObject")
        object.__setattr__(self, "warnings", _codes(self.warnings, "warnings"))
        object.__setattr__(self, "incomplete_reasons", _codes(self.incomplete_reasons, "incomplete reasons"))
        if not isinstance(self.diagnostics, tuple) or not all(
            isinstance(row, ApplicationDiagnostic) for row in self.diagnostics
        ):
            raise ValueError("diagnostics must contain ApplicationDiagnostic")
        diagnostics = tuple(sorted(self.diagnostics, key=lambda row: (row.code, repr(row.parameters.items))))
        object.__setattr__(self, "diagnostics", diagnostics)


@dataclass(frozen=True, slots=True)
class RevalidationOutcome:
    valid: bool
    context_identity: str
    diagnostics: tuple[ApplicationDiagnostic, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.valid, bool):
            raise ValueError("revalidation valid flag must be boolean")
        _stable(self.context_identity, "revalidation context identity")
        if not isinstance(self.diagnostics, tuple) or not all(
            isinstance(row, ApplicationDiagnostic) for row in self.diagnostics
        ):
            raise ValueError("diagnostics must contain ApplicationDiagnostic")
        diagnostics = tuple(sorted(self.diagnostics, key=lambda row: (row.code, repr(row.parameters.items))))
        object.__setattr__(self, "diagnostics", diagnostics)


@dataclass(frozen=True, slots=True)
class DeliveryCandidate:
    command: LoadoutCommand
    status: SolverStatus
    request: FrozenJsonObject
    context: FrozenJsonObject
    context_identity: str
    domain: FrozenJsonObject
    partial: bool
    incomplete_reasons: tuple[str, ...]
    elapsed_ms: int = 0
    warnings: tuple[str, ...] = ()
    diagnostics: tuple[ApplicationDiagnostic, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.command, LoadoutCommand) or not isinstance(self.status, SolverStatus):
            raise ValueError("delivery command/status have the wrong type")
        for value in (self.request, self.context, self.domain):
            if not isinstance(value, FrozenJsonObject):
                raise ValueError("delivery JSON fields must be FrozenJsonObject")
        _stable(self.context_identity, "delivery context identity")
        if not isinstance(self.partial, bool):
            raise ValueError("delivery partial flag must be boolean")
        if isinstance(self.elapsed_ms, bool) or not isinstance(self.elapsed_ms, int) or self.elapsed_ms < 0:
            raise ValueError("delivery elapsed_ms must be a nonnegative integer")
        object.__setattr__(self, "incomplete_reasons", _codes(self.incomplete_reasons, "incomplete reasons"))
        object.__setattr__(self, "warnings", _codes(self.warnings, "warnings"))
        if not isinstance(self.diagnostics, tuple) or not all(
            isinstance(row, ApplicationDiagnostic) for row in self.diagnostics
        ):
            raise ValueError("delivery diagnostics must contain ApplicationDiagnostic")
        object.__setattr__(
            self,
            "diagnostics",
            tuple(sorted(self.diagnostics, key=lambda row: (row.code, repr(row.parameters.items)))),
        )


@dataclass(frozen=True, slots=True)
class PersistenceReceipt:
    requested: bool
    saved: bool
    result_id: str | None = None
    parent_result_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.requested, bool) or not isinstance(self.saved, bool):
            raise ValueError("persistence flags must be booleans")
        if self.saved and not self.requested:
            raise ValueError("saved persistence must have been requested")
        if self.saved != (self.result_id is not None):
            raise ValueError("result_id must be present exactly when saved")
        if self.result_id is not None:
            _stable(self.result_id, "result_id")
        if self.parent_result_id is not None:
            _stable(self.parent_result_id, "parent_result_id")

    def to_dict(self) -> dict[str, JsonValue]:
        return {
            "requested": self.requested,
            "saved": self.saved,
            "resultId": self.result_id,
            "parentResultId": self.parent_result_id,
        }


@dataclass(frozen=True, slots=True, order=True)
class ExportReceipt:
    format: ExportFormat
    artifact_name: str
    byte_count: int
    sha256: str

    def __post_init__(self) -> None:
        if not isinstance(self.format, ExportFormat):
            raise ValueError("receipt format must be ExportFormat")
        _stable(self.artifact_name, "artifact_name")
        if isinstance(self.byte_count, bool) or not isinstance(self.byte_count, int) or self.byte_count < 0:
            raise ValueError("byte_count must be a nonnegative integer")
        if len(self.sha256) != 64 or any(character not in "0123456789abcdef" for character in self.sha256):
            raise ValueError("sha256 must be a lowercase hexadecimal digest")

    def to_dict(self) -> dict[str, JsonValue]:
        return {
            "format": self.format.value,
            "artifactName": self.artifact_name,
            "byteCount": self.byte_count,
            "sha256": self.sha256,
        }


@dataclass(frozen=True, slots=True)
class DeliveryReceipt:
    persistence: PersistenceReceipt
    exports: tuple[ExportReceipt, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.persistence, PersistenceReceipt):
            raise ValueError("persistence receipt has the wrong type")
        if not isinstance(self.exports, tuple) or not all(isinstance(row, ExportReceipt) for row in self.exports):
            raise ValueError("export receipts must be a typed tuple")
        object.__setattr__(self, "exports", tuple(sorted(self.exports)))


class LoadoutSnapshotPort(Protocol):
    def freeze(self, selector: SnapshotSelector) -> FrozenLoadoutSnapshot: ...

    def assert_current(self, snapshot: FrozenLoadoutSnapshot) -> None: ...


class RequestValidatorPort(Protocol):
    def validate(self, request: LoadoutApplicationRequest) -> None: ...


class LoadoutModelPort(Protocol):
    def build(self, request: LoadoutApplicationRequest, snapshot: FrozenLoadoutSnapshot) -> OperationModel: ...


class LoadoutSolverPort(Protocol):
    def solve(
        self,
        model: OperationModel,
        *,
        deadline: MonotonicDeadline,
        stop_token: StopToken,
        progress_sink: ProgressSink,
    ) -> SolverOutcome: ...


class CanonicalResultPort(Protocol):
    def build(
        self,
        request: LoadoutApplicationRequest,
        snapshot: FrozenLoadoutSnapshot,
        outcome: SolverOutcome,
    ) -> CanonicalResult: ...


class RevalidationPort(Protocol):
    def revalidate(
        self,
        request: LoadoutApplicationRequest,
        snapshot: FrozenLoadoutSnapshot,
        result: CanonicalResult,
    ) -> RevalidationOutcome: ...


class ResultPersistencePort(Protocol):
    def save(self, candidate: DeliveryCandidate, request: SaveRequest) -> PersistenceReceipt: ...


class ResultExportPort(Protocol):
    def export(self, candidate: DeliveryCandidate, request: ExportRequest) -> ExportReceipt: ...


class ResultDeliveryPort(Protocol):
    """Atomically deliver all requested effects or leave none published."""

    def deliver(self, candidate: DeliveryCandidate, output: OutputOptions) -> DeliveryReceipt: ...


def _freeze_json(value: object) -> FrozenJsonValue:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not isfinite(value):
            raise ValueError("JSON numbers must be finite")
        return value
    if isinstance(value, Mapping):
        return FrozenJsonObject.from_mapping(cast(Mapping[str, object], value))
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_json(child) for child in value)
    raise ValueError(f"value of type {type(value).__name__} is not JSON-safe")


def _validate_frozen_json(value: FrozenJsonValue) -> None:
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float):
        if not isfinite(value):
            raise ValueError("JSON numbers must be finite")
        return
    if isinstance(value, FrozenJsonObject):
        return
    if isinstance(value, tuple):
        for child in value:
            _validate_frozen_json(child)
        return
    raise ValueError("frozen JSON value has an unsupported type")


def _thaw_json(value: FrozenJsonValue) -> JsonValue:
    if isinstance(value, FrozenJsonObject):
        return value.to_dict()
    if isinstance(value, tuple):
        return [_thaw_json(child) for child in value]
    return value


def _stable(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{field_name} must be a trimmed nonempty string")
    return value


def _codes(values: object, field_name: str) -> tuple[str, ...]:
    if not isinstance(values, tuple):
        raise ValueError(f"{field_name} must be a tuple")
    normalized = tuple(sorted(_stable(value, field_name) for value in values))
    if len(set(normalized)) != len(normalized):
        raise ValueError(f"{field_name} must not contain duplicates")
    return normalized


__all__ = [
    "ApplicationDiagnostic",
    "CanonicalResult",
    "CanonicalResultPort",
    "DeliveryCandidate",
    "DeliveryReceipt",
    "ExportReceipt",
    "FrozenJsonObject",
    "JsonScalar",
    "JsonValue",
    "LoadoutModelPort",
    "LoadoutPortError",
    "LoadoutSnapshotPort",
    "LoadoutSolverPort",
    "OperationModel",
    "PersistenceReceipt",
    "PortErrorCategory",
    "RequestValidatorPort",
    "ResultDeliveryPort",
    "ResultExportPort",
    "ResultPersistencePort",
    "RevalidationOutcome",
    "RevalidationPort",
    "SolverOutcome",
    "SolverStatus",
]
