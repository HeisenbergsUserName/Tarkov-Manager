"""Hydrate sealed Loadout rows into one frozen application-result envelope."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import cast

from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.errors import data_error, validation_error
from tarkov_optimizer_cli.loadout_application import APPLICATION_RESULT_SCHEMA_VERSION
from tarkov_optimizer_cli.loadout_lifecycle import (
    LifecyclePolicyError,
    LoadoutResult,
    OpenResultView,
    ResultSource,
    open_result,
)
from tarkov_optimizer_cli.loadout_ports import ApplicationDiagnostic, FrozenJsonObject, SolverStatus
from tarkov_optimizer_cli.loadout_repository import (
    LoadoutNodeRecord,
    ProcurementBatchRecord,
    StoredLoadoutResult,
)
from tarkov_optimizer_cli.loadout_requests import LoadoutCommand
from tarkov_optimizer_cli.loadout_result_mapper import APPLICATION_RESULT_CONTRACT


@dataclass(frozen=True, slots=True)
class FrozenPersistenceState:
    requested: bool
    saved: bool
    result_id: str
    parent_result_id: str | None

    def to_dict(self) -> dict[str, object]:
        return {
            "requested": self.requested,
            "saved": self.saved,
            "resultId": self.result_id,
            "parentResultId": self.parent_result_id,
        }


@dataclass(frozen=True, slots=True)
class FrozenLoadoutApplicationResult:
    """Complete immutable application result reconstructed without recomputation."""

    schema_version: int
    command: LoadoutCommand
    status: SolverStatus
    context: ComputationContext
    request: Mapping[str, object]
    elapsed_ms: int
    partial: bool
    incomplete_reasons: tuple[str, ...]
    warnings: tuple[str, ...]
    diagnostics: tuple[ApplicationDiagnostic, ...]
    persistence: FrozenPersistenceState
    exports: tuple[Mapping[str, object], ...]
    domain: Mapping[str, object]
    lifecycle: LoadoutResult
    solution_id: str
    batches: tuple[ProcurementBatchRecord, ...]
    nodes: tuple[LoadoutNodeRecord, ...]
    plan_id: str | None
    created_at: str

    def to_dict(self) -> dict[str, object]:
        return {
            "schemaVersion": self.schema_version,
            "command": self.command.value,
            "status": self.status.value,
            "networkRequested": False,
            "request": _json_ready(self.request),
            "context": self.context.as_dict(),
            "contextIdentity": self.context.identity,
            "elapsedMs": self.elapsed_ms,
            "partial": self.partial,
            "incompleteReasons": list(self.incomplete_reasons),
            "warnings": list(self.warnings),
            "diagnostics": [row.to_dict() for row in self.diagnostics],
            "persistence": self.persistence.to_dict(),
            "exports": _json_ready(self.exports),
            "domain": _json_ready(self.domain),
            "lifecycle": {
                "source": self.lifecycle.source.value,
                "structureId": self.lifecycle.structure_id,
                "budgetMaxRUB": self.lifecycle.budget_max_rub,
                "actualCostRUB": self.lifecycle.actual_cost_rub,
                "valid": self.lifecycle.valid,
                "violationCodes": list(self.lifecycle.violation_codes),
                "overageRUB": self.lifecycle.overage_rub,
            },
            "solutionId": self.solution_id,
            "procurementBatches": [_batch_dict(batch) for batch in self.batches],
            "nodes": [_node_dict(node) for node in self.nodes],
            "planId": self.plan_id,
            "createdAt": self.created_at,
        }


@dataclass(frozen=True, slots=True)
class FrozenLoadoutOpen:
    result: FrozenLoadoutApplicationResult
    lifecycle_view: OpenResultView

    def to_dict(self) -> dict[str, object]:
        return {
            **self.result.to_dict(),
            "open": {
                "status": self.lifecycle_view.status.value,
                "readOnly": self.lifecycle_view.read_only,
                "stale": self.lifecycle_view.stale,
                "mayClaimCurrentValid": self.lifecycle_view.may_claim_current_valid,
                "requiresRevalidation": self.lifecycle_view.requires_revalidation,
            },
        }


class StoredLoadoutHydrator:
    """Validate the persisted envelope and reconstruct its frozen DTO."""

    def hydrate(
        self,
        stored: StoredLoadoutResult,
        *,
        target_context: ComputationContext,
    ) -> FrozenLoadoutOpen:
        if not isinstance(stored, StoredLoadoutResult):
            raise validation_error("stored_loadout_invalid", "只能 hydration 已验证的 StoredLoadoutResult。")
        if not isinstance(target_context, ComputationContext):
            raise validation_error("loadout_target_context_invalid", "打开结果必须显式提供目标 ComputationContext。")
        payload = stored.payload
        if payload.get("contract") != APPLICATION_RESULT_CONTRACT:
            raise data_error(
                "loadout_application_contract_unsupported",
                "该结果缺少完整 application-result 合同；仍可通过通用 result show 只读查看。",
            )
        lifecycle_data = _mapping(payload.get("lifecycle"), "lifecycle")
        try:
            source = ResultSource(_text(lifecycle_data.get("source"), "source"))
        except ValueError as error:
            raise data_error("loadout_application_payload_corrupt", "结果 lifecycle source 无效。") from error
        complete_tree = _boolean(lifecycle_data.get("completeTree"), "completeTree")
        allow_violation_save = _boolean(lifecycle_data.get("allowViolationSave"), "allowViolationSave")
        if not complete_tree:
            raise data_error("loadout_application_payload_corrupt", "已保存结果必须包含完整树。")
        try:
            lifecycle = LoadoutResult(
                result_id=stored.result_id,
                source=source,
                structure_id=_text(lifecycle_data.get("structureId"), "structureId"),
                context=stored.context,
                budget_max_rub=_optional_integer(lifecycle_data.get("budgetMaxRUB"), "budgetMaxRUB"),
                actual_cost_rub=_integer(lifecycle_data.get("actualCostRUB"), "actualCostRUB"),
                valid=stored.valid,
                violation_codes=stored.violation_codes,
                overage_rub=_integer(lifecycle_data.get("overageRUB"), "overageRUB"),
                parent_result_id=stored.parent_result_id,
            )
        except LifecyclePolicyError as error:
            raise data_error(
                "loadout_application_payload_corrupt",
                "结果 lifecycle 与领域记录不一致。",
                reason=error.code,
            ) from error
        if not lifecycle.valid and not allow_violation_save:
            raise data_error("loadout_application_payload_corrupt", "无效手工结果缺少显式违规保存授权。")
        network_requested = payload.get("networkRequested")
        if network_requested is not False:
            raise data_error("loadout_application_payload_corrupt", "保存结果不得声明隐式联网。")
        partial = _boolean(payload.get("partial"), "partial")
        incomplete_reasons = _strings(payload.get("incompleteReasons"), "incompleteReasons")
        if partial or incomplete_reasons:
            raise data_error("loadout_application_payload_corrupt", "普通 Loadout 保存结果必须完整。")
        application = FrozenLoadoutApplicationResult(
            schema_version=_application_schema_version(payload.get("schemaVersion")),
            command=_command(payload.get("command")),
            status=_status(payload.get("status")),
            context=stored.context,
            request=stored.request,
            elapsed_ms=_integer(payload.get("elapsedMs"), "elapsedMs"),
            partial=False,
            incomplete_reasons=(),
            warnings=_strings(payload.get("warnings"), "warnings", canonical=True),
            diagnostics=_diagnostics(payload.get("diagnostics")),
            persistence=FrozenPersistenceState(True, True, stored.result_id, stored.parent_result_id),
            exports=_mappings(payload.get("exports"), "exports"),
            domain=_mapping(payload.get("domain"), "domain"),
            lifecycle=lifecycle,
            solution_id=stored.solution_id,
            batches=stored.batches,
            nodes=stored.nodes,
            plan_id=stored.plan_id,
            created_at=stored.created_at,
        )
        return FrozenLoadoutOpen(application, open_result(lifecycle, target_context))


def _batch_dict(batch: ProcurementBatchRecord) -> dict[str, object]:
    return {
        "batchId": batch.batch_id,
        "sourceKind": batch.source_kind,
        "quantity": batch.quantity,
        "grossCostRUB": batch.gross_cost_rub,
        "recoveryRUB": batch.recovery_rub,
        "netCostRUB": batch.net_cost_rub,
        "evidence": _json_ready(batch.evidence),
    }


def _application_schema_version(value: object) -> int:
    if value != APPLICATION_RESULT_SCHEMA_VERSION:
        raise data_error("loadout_application_payload_corrupt", "结果 application schema version 无效。")
    return APPLICATION_RESULT_SCHEMA_VERSION


def _command(value: object) -> LoadoutCommand:
    try:
        return LoadoutCommand(_text(value, "command"))
    except ValueError as error:
        raise data_error("loadout_application_payload_corrupt", "结果 command 无效。") from error


def _status(value: object) -> SolverStatus:
    try:
        status = SolverStatus(_text(value, "status"))
    except ValueError as error:
        raise data_error("loadout_application_payload_corrupt", "结果 status 无效。") from error
    if status not in (SolverStatus.OPTIMAL, SolverStatus.FEASIBLE):
        raise data_error("loadout_application_payload_corrupt", "结果 status 不可持久化。")
    return status


def _diagnostics(value: object) -> tuple[ApplicationDiagnostic, ...]:
    if not isinstance(value, (list, tuple)):
        raise data_error("loadout_application_payload_corrupt", "结果 diagnostics 无效。")
    diagnostics: list[ApplicationDiagnostic] = []
    for raw in value:
        row = _mapping(raw, "diagnostic")
        diagnostics.append(
            ApplicationDiagnostic(
                _text(row.get("code"), "diagnostic code"),
                FrozenJsonObject.from_mapping(_mapping(row.get("parameters"), "diagnostic parameters")),
            )
        )
    return tuple(sorted(diagnostics, key=lambda row: (row.code, repr(row.parameters.items))))


def _node_dict(node: LoadoutNodeRecord) -> dict[str, object]:
    return {
        "instanceId": node.instance_id,
        "itemId": node.item_id,
        "pathKey": node.path_key,
        "occurrence": node.occurrence,
        "parentInstanceId": node.parent_instance_id,
        "slotId": node.slot_id,
        "procurementBatchId": node.procurement_batch_id,
    }


def _mapping(value: object, field: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise data_error("loadout_application_payload_corrupt", f"{field} 必须是 object。")
    return cast(Mapping[str, object], _freeze_json(value))


def _mappings(value: object, field: str) -> tuple[Mapping[str, object], ...]:
    if not isinstance(value, tuple):
        raise data_error("loadout_application_payload_corrupt", f"{field} 必须是 array。")
    return tuple(_mapping(child, field) for child in value)


def _strings(value: object, field: str, *, canonical: bool = False) -> tuple[str, ...]:
    if not isinstance(value, tuple) or any(not isinstance(child, str) for child in value):
        raise data_error("loadout_application_payload_corrupt", f"{field} 必须是文本 array。")
    result = cast(tuple[str, ...], value)
    if canonical and tuple(sorted(set(result))) != result:
        raise data_error("loadout_application_payload_corrupt", f"{field} 不是规范顺序。")
    return result


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise data_error("loadout_application_payload_corrupt", f"{field} 必须是非空文本。")
    return value


def _boolean(value: object, field: str) -> bool:
    if not isinstance(value, bool):
        raise data_error("loadout_application_payload_corrupt", f"{field} 必须是布尔值。")
    return value


def _integer(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise data_error("loadout_application_payload_corrupt", f"{field} 必须是非负整数。")
    return value


def _optional_integer(value: object, field: str) -> int | None:
    return None if value is None else _integer(value, field)


def _freeze_json(value: object) -> object:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze_json(child) for key, child in value.items()})
    if isinstance(value, (tuple, list)):
        return tuple(_freeze_json(child) for child in value)
    return value


def _json_ready(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _json_ready(child) for key, child in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_ready(child) for child in value]
    return value


__all__ = [
    "FrozenLoadoutApplicationResult",
    "FrozenLoadoutOpen",
    "FrozenPersistenceState",
    "StoredLoadoutHydrator",
]
