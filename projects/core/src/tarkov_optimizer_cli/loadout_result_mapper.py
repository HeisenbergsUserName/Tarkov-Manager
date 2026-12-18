"""Typed adapter from a complete Loadout application result to immutable storage."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import cast

from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.errors import validation_error
from tarkov_optimizer_cli.loadout_application import APPLICATION_RESULT_SCHEMA_VERSION
from tarkov_optimizer_cli.loadout_lifecycle import (
    LifecyclePolicyError,
    LoadoutResult,
    ResultSource,
    SaveStatus,
    create_derived_result,
    decide_initial_save,
)
from tarkov_optimizer_cli.loadout_ports import ApplicationDiagnostic, SolverStatus
from tarkov_optimizer_cli.loadout_repository import (
    LoadoutNodeRecord,
    LoadoutResultDraft,
    ProcurementBatchRecord,
    canonical_loadout_result_identity,
)
from tarkov_optimizer_cli.loadout_requests import LoadoutCommand

APPLICATION_RESULT_CONTRACT = "loadout.application-result.v1"
_INITIAL_SOURCES = frozenset({ResultSource.OPTIMIZE, ResultSource.MANUAL_EDIT})
_DERIVED_SOURCES = frozenset({ResultSource.REPRICE, ResultSource.DERIVE, ResultSource.SUBSTITUTE})
_PROVISIONAL_RESULT_ID = "0" * 64


@dataclass(frozen=True, slots=True)
class LoadoutPersistenceRequest:
    """Complete explicit result supplied by the command that produced it."""

    command: LoadoutCommand
    status: SolverStatus
    context: ComputationContext
    request: Mapping[str, object]
    solution_id: str
    structure_id: str
    domain: Mapping[str, object]
    batches: tuple[ProcurementBatchRecord, ...]
    nodes: tuple[LoadoutNodeRecord, ...]
    source: ResultSource
    budget_max_rub: int | None
    actual_cost_rub: int
    complete_tree: bool
    allow_violation_save: bool = False
    elapsed_ms: int = 0
    partial: bool = False
    incomplete_reasons: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    diagnostics: tuple[ApplicationDiagnostic, ...] = ()
    exports: tuple[Mapping[str, object], ...] = ()
    plan_id: str | None = None
    parent_result_id: str | None = None
    idempotency_key: str | None = None


@dataclass(frozen=True, slots=True)
class PreparedLoadoutPublication:
    """Canonical domain draft and the lifecycle decision bound to its identity."""

    draft: LoadoutResultDraft
    lifecycle: LoadoutResult

    @property
    def result_id(self) -> str:
        return self.lifecycle.result_id


class LoadoutResultMapper:
    """Enforce lifecycle policy before producing the repository's canonical draft."""

    def prepare(
        self,
        request: LoadoutPersistenceRequest,
        *,
        parent: LoadoutResult | None = None,
    ) -> PreparedLoadoutPublication:
        normalized = _normalize_request(request)
        try:
            lifecycle = _lifecycle_result(normalized, parent)
        except LifecyclePolicyError as error:
            raise validation_error(
                "loadout_lifecycle_rejected",
                "Loadout 结果不符合生命周期合同。",
                reason=error.code,
            ) from error
        payload = _payload(normalized, lifecycle)
        draft = LoadoutResultDraft(
            context=normalized.context,
            solution_id=normalized.solution_id,
            request=normalized.request,
            payload=payload,
            batches=normalized.batches,
            nodes=normalized.nodes,
            valid=lifecycle.valid,
            violation_codes=lifecycle.violation_codes,
            plan_id=normalized.plan_id,
            parent_result_id=lifecycle.parent_result_id,
        )
        result_id = canonical_loadout_result_identity(draft)
        return PreparedLoadoutPublication(draft, replace(lifecycle, result_id=result_id))


def _lifecycle_result(request: LoadoutPersistenceRequest, parent: LoadoutResult | None) -> LoadoutResult:
    if request.source in _INITIAL_SOURCES:
        if parent is not None or request.parent_result_id is not None:
            raise validation_error("loadout_initial_parent_forbidden", "初始 Loadout 结果不能指定父结果。")
        decision = decide_initial_save(
            result_id=_PROVISIONAL_RESULT_ID,
            source=request.source,
            structure_id=request.structure_id,
            context=request.context,
            budget_max_rub=request.budget_max_rub,
            actual_cost_rub=request.actual_cost_rub,
            complete_tree=request.complete_tree,
            allow_violation_save=request.allow_violation_save,
        )
        if decision.status is not SaveStatus.SAVED or decision.result is None:
            code = "loadout_save_infeasible" if decision.status is SaveStatus.INFEASIBLE else "loadout_save_rejected"
            raise validation_error(code, "Loadout 结果不符合保存策略。", reason=decision.reason)
        return decision.result
    if request.source not in _DERIVED_SOURCES:
        raise validation_error("loadout_result_source_invalid", "Loadout 结果来源无效。")
    if parent is None or request.parent_result_id != parent.result_id:
        raise validation_error("loadout_parent_required", "派生 Loadout 结果必须显式指定已打开的父结果。")
    if not request.complete_tree:
        raise validation_error("loadout_complete_tree_required", "派生 Loadout 结果必须包含完整树。")
    if request.allow_violation_save:
        raise validation_error("loadout_derived_violation_forbidden", "派生结果不能隐式保存违规树。")
    if request.budget_max_rub != parent.budget_max_rub:
        raise validation_error("loadout_parent_budget_mismatch", "派生结果不能静默改变父结果预算。")
    return create_derived_result(
        parent,
        result_id=_PROVISIONAL_RESULT_ID,
        source=request.source,
        context=request.context,
        actual_cost_rub=request.actual_cost_rub,
        structure_id=request.structure_id,
    )


def _payload(request: LoadoutPersistenceRequest, lifecycle: LoadoutResult) -> Mapping[str, object]:
    return _json_object(
        {
            "contract": APPLICATION_RESULT_CONTRACT,
            "schemaVersion": APPLICATION_RESULT_SCHEMA_VERSION,
            "command": request.command.value,
            "status": request.status.value,
            "networkRequested": False,
            "elapsedMs": request.elapsed_ms,
            "partial": request.partial,
            "incompleteReasons": request.incomplete_reasons,
            "warnings": request.warnings,
            "diagnostics": [row.to_dict() for row in request.diagnostics],
            "exports": request.exports,
            "domain": request.domain,
            "lifecycle": {
                "source": lifecycle.source.value,
                "structureId": lifecycle.structure_id,
                "budgetMaxRUB": lifecycle.budget_max_rub,
                "actualCostRUB": lifecycle.actual_cost_rub,
                "completeTree": request.complete_tree,
                "allowViolationSave": request.allow_violation_save,
                "overageRUB": lifecycle.overage_rub,
            },
        },
        "application result",
    )


def _normalize_request(value: LoadoutPersistenceRequest) -> LoadoutPersistenceRequest:
    if not isinstance(value, LoadoutPersistenceRequest):
        raise validation_error(
            "loadout_persistence_request_invalid", "保存输入必须是完整的 Loadout application result。"
        )
    if not isinstance(value.context, ComputationContext):
        raise validation_error("loadout_context_invalid", "保存输入必须包含 ComputationContext。")
    if not isinstance(value.source, ResultSource):
        raise validation_error("loadout_result_source_invalid", "Loadout 结果来源无效。")
    if not isinstance(value.command, LoadoutCommand):
        raise validation_error("loadout_command_invalid", "Loadout application command 无效。")
    if not isinstance(value.status, SolverStatus) or value.status not in (SolverStatus.OPTIMAL, SolverStatus.FEASIBLE):
        raise validation_error("loadout_status_not_persistable", "只有可行的 Loadout application result 可以保存。")
    if value.partial:
        raise validation_error("loadout_partial_save_unsupported", "普通 Loadout 结果不能保存 partial。")
    if value.incomplete_reasons:
        raise validation_error("loadout_incomplete_save_unsupported", "完整 Loadout 结果不能携带 incompleteReasons。")
    if not isinstance(value.complete_tree, bool) or not isinstance(value.allow_violation_save, bool):
        raise validation_error("loadout_save_flag_invalid", "完整树和违规保存标记必须是布尔值。")
    return LoadoutPersistenceRequest(
        command=value.command,
        status=value.status,
        context=value.context,
        request=_json_object(value.request, "request"),
        solution_id=_hash_id(value.solution_id, "solution_id"),
        structure_id=_stable(value.structure_id, "structure_id"),
        domain=_json_object(value.domain, "domain"),
        batches=tuple(value.batches),
        nodes=tuple(value.nodes),
        source=value.source,
        budget_max_rub=_optional_nonnegative(value.budget_max_rub, "budget_max_rub"),
        actual_cost_rub=_nonnegative(value.actual_cost_rub, "actual_cost_rub"),
        complete_tree=value.complete_tree,
        allow_violation_save=value.allow_violation_save,
        elapsed_ms=_nonnegative(value.elapsed_ms, "elapsed_ms"),
        partial=False,
        incomplete_reasons=(),
        warnings=_stable_set(value.warnings, "warning"),
        diagnostics=_diagnostics(value.diagnostics),
        exports=_json_objects(value.exports, "exports"),
        plan_id=_optional_stable(value.plan_id, "plan_id"),
        parent_result_id=_optional_hash(value.parent_result_id, "parent_result_id"),
        idempotency_key=_optional_stable(value.idempotency_key, "idempotency_key"),
    )


def _diagnostics(values: object) -> tuple[ApplicationDiagnostic, ...]:
    if not isinstance(values, tuple) or not all(isinstance(row, ApplicationDiagnostic) for row in values):
        raise validation_error("loadout_diagnostics_invalid", "diagnostics 必须是 typed tuple。")
    return tuple(sorted(values, key=lambda row: (row.code, repr(row.parameters.items))))


def _json_objects(values: tuple[Mapping[str, object], ...], field: str) -> tuple[Mapping[str, object], ...]:
    normalized = tuple(_json_object(value, field) for value in values)
    return tuple(sorted(normalized, key=_canonical_json))


def _stable_set(values: tuple[str, ...], field: str) -> tuple[str, ...]:
    return tuple(sorted({_stable(value, field) for value in values}))


def _json_object(value: object, field: str) -> Mapping[str, object]:
    try:
        encoded = _canonical_json(value)
        decoded = json.loads(encoded)
    except (TypeError, ValueError) as error:
        raise validation_error("loadout_json_invalid", f"{field} 必须是确定编码的 JSON object。") from error
    if not isinstance(decoded, dict):
        raise validation_error("loadout_json_invalid", f"{field} 必须是 JSON object。")
    return cast(Mapping[str, object], _freeze_json(decoded))


def _canonical_json(value: object) -> str:
    return json.dumps(_json_ready(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _stable(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise validation_error("loadout_text_invalid", f"{field} 必须是无首尾空白的非空文本。")
    return value


def _hash_id(value: object, field: str) -> str:
    checked = _stable(value, field)
    if len(checked) != 64 or any(character not in "0123456789abcdef" for character in checked):
        raise validation_error("loadout_hash_invalid", f"{field} 必须是小写 SHA-256。")
    return checked


def _optional_hash(value: object, field: str) -> str | None:
    return None if value is None else _hash_id(value, field)


def _optional_stable(value: object, field: str) -> str | None:
    return None if value is None else _stable(value, field)


def _nonnegative(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise validation_error("loadout_integer_invalid", f"{field} 必须是非负整数。")
    return value


def _optional_nonnegative(value: object, field: str) -> int | None:
    return None if value is None else _nonnegative(value, field)


def _freeze_json(value: object) -> object:
    if isinstance(value, dict):
        return MappingProxyType({str(key): _freeze_json(child) for key, child in value.items()})
    if isinstance(value, list):
        return tuple(_freeze_json(child) for child in value)
    return value


def _json_ready(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _json_ready(child) for key, child in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_ready(child) for child in value]
    return value


__all__ = [
    "APPLICATION_RESULT_CONTRACT",
    "LoadoutPersistenceRequest",
    "LoadoutResultMapper",
    "PreparedLoadoutPublication",
]
