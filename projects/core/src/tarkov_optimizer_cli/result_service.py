"""Application queries over the platform result index and domain results."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import cast

from tarkov_optimizer_cli.errors import data_error
from tarkov_optimizer_cli.loadout_repository import (
    LoadoutResultRepository,
    StoredLoadoutResult,
    StoredSensitivityRun,
)
from tarkov_optimizer_cli.market_results import MarketResultRepository
from tarkov_optimizer_cli.result_repository import PlatformResultIndex, ResultRepository

_CORE_MODULES = frozenset({"loadout", "loadout_sensitivity"})


@dataclass(frozen=True, slots=True)
class ResultSummary:
    """Stable, presentation-neutral summary of one indexed result."""

    result_id: str
    module: str
    schema_version: int
    parent_result_id: str | None
    created_at: str

    def to_dict(self) -> dict[str, object]:
        """Return a new JSON-safe object suitable for a CLI renderer."""
        return {
            "resultId": self.result_id,
            "module": self.module,
            "schemaVersion": self.schema_version,
            "parentResultId": self.parent_result_id,
            "createdAt": self.created_at,
        }


@dataclass(frozen=True, slots=True)
class ResultView:
    """A frozen domain result reached through its verified platform index."""

    summary: ResultSummary
    result: Mapping[str, object]

    def to_dict(self) -> dict[str, object]:
        """Return a detached JSON-safe representation of the complete result."""
        return {
            "summary": self.summary.to_dict(),
            "result": cast(dict[str, object], _json_ready(self.result)),
        }


class ResultQueryService:
    """Read-only result list/show use cases with fail-closed domain routing."""

    def __init__(
        self,
        results: ResultRepository,
        loadouts: LoadoutResultRepository,
        *,
        markets: MarketResultRepository | None = None,
    ) -> None:
        self._results = results
        self._loadouts = loadouts
        self._markets = markets

    def list(self, *, module: str | None = None, limit: int = 100) -> tuple[ResultSummary, ...]:
        supported = set(_CORE_MODULES)
        if self._markets is not None:
            supported.add("market")
        if module is not None and module not in supported:
            raise data_error("result_module_unsupported", "该结果模块尚未提供领域查询路由。", module=module)
        summaries: list[ResultSummary] = []
        for index in self._results.list(module=module, limit=limit):
            self._verified_result(index)
            summaries.append(_summary(index))
        return tuple(summaries)

    def show(self, result_id: str) -> ResultView:
        index = self._results.get(result_id)
        if index is None:
            raise data_error("result_not_found", "结果不存在。", resultId=result_id)
        result = self._verified_result(index)
        return ResultView(_summary(index), cast(Mapping[str, object], _freeze_json(result)))

    def _verified_result(self, index: PlatformResultIndex) -> dict[str, object]:
        if index.module == "loadout":
            _verify_routing_payload(index)
            stored = self._loadouts.get(index.result_id)
            if stored is None:
                raise data_error("result_domain_missing", "通用索引对应的 Loadout 结果不存在。")
            _verify_loadout_index(index, stored)
            self._verify_parent_chain(stored)
            result = _loadout_object(stored)
        elif index.module == "loadout_sensitivity":
            _verify_routing_payload(index)
            sensitivity = self._loadouts.get_sensitivity(index.result_id)
            if sensitivity is None:
                raise data_error("result_domain_missing", "通用索引对应的敏感性结果不存在。")
            _verify_sensitivity_index(index, sensitivity)
            if sensitivity.result_id is not None:
                parent = self._loadouts.get(sensitivity.result_id)
                if parent is None:
                    raise data_error("result_parent_missing", "敏感性结果引用的 Loadout 结果不存在。")
                if parent.context != sensitivity.context:
                    raise data_error("result_parent_context_mismatch", "敏感性结果与父 Loadout 上下文不一致。")
                self._verify_parent_chain(parent)
            result = _sensitivity_object(sensitivity)
        elif index.module == "market" and self._markets is not None:
            _verify_routing_payload(index)
            market = self._markets.get(index.result_id)
            if market is None:
                raise data_error("result_domain_missing", "通用索引对应的 Market 结果不存在。")
            _verify_market_index(index, market)
            result = dict(market)
        else:
            raise data_error(
                "result_module_unsupported",
                "该结果模块尚未提供领域查询路由。",
                module=index.module,
            )
        return result

    def _verify_parent_chain(self, stored: StoredLoadoutResult) -> None:
        seen = {stored.result_id}
        child = stored
        while child.parent_result_id is not None:
            parent_id = child.parent_result_id
            if parent_id in seen:
                raise data_error("result_parent_cycle", "Loadout 父结果链形成循环。")
            parent = self._loadouts.get(parent_id)
            if parent is None:
                raise data_error("result_parent_missing", "Loadout 父结果不存在。", parentResultId=parent_id)
            if parent.context.mode != child.context.mode:
                raise data_error("result_parent_mode_mismatch", "Loadout 父子结果游戏模式不一致。")
            if parent.context.profile_revision != child.context.profile_revision:
                raise data_error("result_parent_profile_mismatch", "Loadout 父子结果 Profile revision 不一致。")
            seen.add(parent_id)
            child = parent


def verified_loadout_result_view(stored: StoredLoadoutResult) -> ResultView:
    """Project a repository-verified row without opening a second connection."""
    if not isinstance(stored, StoredLoadoutResult):
        raise TypeError("stored must be a StoredLoadoutResult")
    return ResultView(
        ResultSummary(
            stored.result_id,
            "loadout",
            stored.context.schema_version,
            stored.parent_result_id,
            stored.created_at,
        ),
        cast(Mapping[str, object], _freeze_json(_loadout_object(stored))),
    )


def _summary(index: PlatformResultIndex) -> ResultSummary:
    return ResultSummary(
        index.result_id,
        index.module,
        index.schema_version,
        index.parent_result_id,
        index.created_at,
    )


def _verify_routing_payload(index: PlatformResultIndex) -> None:
    expected = {"domainResultId": index.result_id, "kind": index.module}
    if dict(index.payload) != expected:
        raise data_error("result_index_mismatch", "通用结果索引的领域路由信息不一致。")


def _verify_loadout_index(index: PlatformResultIndex, stored: StoredLoadoutResult) -> None:
    if (
        stored.result_id != index.result_id
        or stored.context.schema_version != index.schema_version
        or stored.parent_result_id != index.parent_result_id
        or stored.created_at != index.created_at
    ):
        raise data_error("result_index_mismatch", "通用索引与 Loadout 领域结果不一致。")


def _verify_sensitivity_index(index: PlatformResultIndex, stored: StoredSensitivityRun) -> None:
    if (
        stored.sensitivity_id != index.result_id
        or stored.context.schema_version != index.schema_version
        or stored.result_id != index.parent_result_id
        or stored.created_at != index.created_at
    ):
        raise data_error("result_index_mismatch", "通用索引与敏感性领域结果不一致。")


def _verify_market_index(index: PlatformResultIndex, stored: Mapping[str, object]) -> None:
    if (
        stored.get("analysisId") != index.result_id
        or stored.get("schemaVersion") != index.schema_version
        or index.parent_result_id is not None
    ):
        raise data_error("result_index_mismatch", "通用索引与 Market 领域结果不一致。")


def _loadout_object(stored: StoredLoadoutResult) -> dict[str, object]:
    return {
        "kind": "loadout",
        "resultId": stored.result_id,
        "context": stored.context.as_dict(),
        "contextIdentity": stored.context.identity,
        "solutionId": stored.solution_id,
        "request": _json_ready(stored.request),
        "payload": _json_ready(stored.payload),
        "procurementBatches": [
            {
                "batchId": batch.batch_id,
                "sourceKind": batch.source_kind,
                "quantity": batch.quantity,
                "grossCostRUB": batch.gross_cost_rub,
                "recoveryRUB": batch.recovery_rub,
                "netCostRUB": batch.net_cost_rub,
                "evidence": _json_ready(batch.evidence),
            }
            for batch in stored.batches
        ],
        "nodes": [
            {
                "instanceId": node.instance_id,
                "itemId": node.item_id,
                "pathKey": node.path_key,
                "occurrence": node.occurrence,
                "parentInstanceId": node.parent_instance_id,
                "slotId": node.slot_id,
                "procurementBatchId": node.procurement_batch_id,
            }
            for node in stored.nodes
        ],
        "valid": stored.valid,
        "violationCodes": list(stored.violation_codes),
        "planId": stored.plan_id,
        "parentResultId": stored.parent_result_id,
        "createdAt": stored.created_at,
    }


def _sensitivity_object(stored: StoredSensitivityRun) -> dict[str, object]:
    return {
        "kind": "loadout_sensitivity",
        "sensitivityId": stored.sensitivity_id,
        "context": stored.context.as_dict(),
        "contextIdentity": stored.context.identity,
        "request": _json_ready(stored.request),
        "status": stored.status,
        "boundariesProven": stored.boundaries_proven,
        "points": [
            {
                "axis": point.axis,
                "pointIndex": point.point_index,
                "requestedValue": point.requested_value,
                "solutionId": point.solution_id,
                "proofStatus": point.proof_status,
                "selectable": point.selectable,
                "data": _json_ready(point.data),
            }
            for point in stored.points
        ],
        "resultId": stored.result_id,
        "createdAt": stored.created_at,
    }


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


__all__ = ["ResultQueryService", "ResultSummary", "ResultView", "verified_loadout_result_view"]
