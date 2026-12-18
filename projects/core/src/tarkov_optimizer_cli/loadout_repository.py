"""Immutable SQLite writer and reader for frozen M3 Loadout results."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import cast

from tarkov_optimizer_cli.database import DatabaseManager, utc_now
from tarkov_optimizer_cli.economy import GameMode
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.errors import EXIT_CONFLICT, AppError, data_error, validation_error
from tarkov_optimizer_cli.loadout_sensitivity import WEIGHT_POINT_COUNT
from tarkov_optimizer_cli.result_repository import PlatformResultDraft, ResultRepository

MAX_INT64 = 9_223_372_036_854_775_807


@dataclass(frozen=True, slots=True)
class ProcurementBatchRecord:
    batch_id: str
    source_kind: str
    quantity: int
    gross_cost_rub: int
    recovery_rub: int
    evidence: Mapping[str, object]

    @property
    def net_cost_rub(self) -> int:
        return max(self.gross_cost_rub - self.recovery_rub, 0)


@dataclass(frozen=True, slots=True)
class LoadoutNodeRecord:
    instance_id: str
    item_id: str
    path_key: str
    occurrence: int
    parent_instance_id: str | None = None
    slot_id: str | None = None
    procurement_batch_id: str | None = None


def includes_root_procurement(nodes: tuple[LoadoutNodeRecord, ...]) -> bool:
    return any(node.parent_instance_id is None and node.procurement_batch_id is not None for node in nodes)


@dataclass(frozen=True, slots=True)
class LoadoutResultDraft:
    context: ComputationContext
    solution_id: str
    request: Mapping[str, object]
    payload: Mapping[str, object]
    batches: tuple[ProcurementBatchRecord, ...]
    nodes: tuple[LoadoutNodeRecord, ...]
    valid: bool = True
    violation_codes: tuple[str, ...] = ()
    plan_id: str | None = None
    parent_result_id: str | None = None


@dataclass(frozen=True, slots=True)
class StoredLoadoutResult:
    result_id: str
    context: ComputationContext
    solution_id: str
    request: Mapping[str, object]
    payload: Mapping[str, object]
    batches: tuple[ProcurementBatchRecord, ...]
    nodes: tuple[LoadoutNodeRecord, ...]
    valid: bool
    violation_codes: tuple[str, ...]
    plan_id: str | None
    parent_result_id: str | None
    created_at: str


@dataclass(frozen=True, slots=True)
class LoadoutDeliveryExportRecord:
    format: str
    target_path: str
    sha256: str
    byte_count: int


@dataclass(frozen=True, slots=True)
class StoredLoadoutDeliveryReceipt:
    idempotency_key: str
    result_id: str
    exports: tuple[LoadoutDeliveryExportRecord, ...]
    created_at: str


@dataclass(frozen=True, slots=True)
class SensitivityPointRecord:
    axis: str
    point_index: int
    requested_value: str
    solution_id: str | None
    proof_status: str
    selectable: bool
    data: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class SensitivityRunDraft:
    context: ComputationContext
    request: Mapping[str, object]
    status: str
    boundaries_proven: bool
    points: tuple[SensitivityPointRecord, ...]
    result_id: str | None = None


@dataclass(frozen=True, slots=True)
class StoredSensitivityRun:
    sensitivity_id: str
    context: ComputationContext
    request: Mapping[str, object]
    status: str
    boundaries_proven: bool
    points: tuple[SensitivityPointRecord, ...]
    result_id: str | None
    created_at: str


def canonical_loadout_result_identity(draft: LoadoutResultDraft) -> str:
    """Return the sole canonical identity used by lifecycle and persistence adapters."""
    return _result_identity(_normalize(draft))


class LoadoutResultRepository:
    """The only application writer for immutable ``loadout_results`` rows."""

    def __init__(self, database: DatabaseManager, *, clock: Callable[[], str] = utc_now) -> None:
        self.database = database
        self._clock = clock

    @staticmethod
    def result_identity(draft: LoadoutResultDraft) -> str:
        """Return the exact canonical identity that ``save`` will publish."""
        return canonical_loadout_result_identity(draft)

    @staticmethod
    def sensitivity_identity(draft: SensitivityRunDraft) -> str:
        """Return the exact canonical identity that ``save_sensitivity`` will publish."""
        return _sensitivity_identity(_normalize_sensitivity(draft))

    def save(self, draft: LoadoutResultDraft, *, idempotency_key: str | None = None) -> StoredLoadoutResult:
        """Publish and commit one immutable result."""
        with self.database.write_session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                stored = self.save_in_transaction(connection, draft, idempotency_key=idempotency_key)
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        return stored

    def save_in_transaction(
        self,
        connection: sqlite3.Connection,
        draft: LoadoutResultDraft,
        *,
        idempotency_key: str | None = None,
    ) -> StoredLoadoutResult:
        """Publish inside a caller-owned transaction for atomic multi-effect delivery."""
        if not isinstance(connection, sqlite3.Connection) or not connection.in_transaction:
            raise ValueError("save_in_transaction requires an active SQLite transaction")
        normalized = _normalize(draft)
        _validate_publication_freshness(connection, normalized.context, normalized.request)
        result_id = canonical_loadout_result_identity(normalized)
        checked_idempotency_key = _text(idempotency_key, "idempotency_key") if idempotency_key is not None else None
        created_at = _text(self._clock(), "clock")
        request_json = _canonical_json(normalized.request)
        payload_json = _canonical_json(normalized.payload)
        platform_payload_json = _platform_loadout_payload(result_id, normalized)
        if checked_idempotency_key is not None:
            prior = connection.execute(
                "SELECT result_id FROM loadout_result_idempotency_keys WHERE idempotency_key = ?",
                (checked_idempotency_key,),
            ).fetchone()
            if prior is not None and str(prior["result_id"]) != result_id:
                raise AppError(
                    "loadout_idempotency_conflict",
                    "该幂等键已绑定到不同的 Loadout 结果。",
                    EXIT_CONFLICT,
                )
        if connection.execute("SELECT 1 FROM loadout_results WHERE result_id = ?", (result_id,)).fetchone() is None:
            _validate_result_references(connection, normalized)
            ResultRepository.publish(
                connection,
                PlatformResultDraft(
                    result_id,
                    "loadout",
                    normalized.context.schema_version,
                    normalized.parent_result_id,
                    json.loads(platform_payload_json),
                    created_at,
                ),
            )
            connection.execute(
                "INSERT INTO loadout_results(result_id,plan_id,parent_result_id,mode,"
                "context_schema_version,catalog_revision_id,economy_generation_id,profile_revision_id,"
                "rules_version,parameters_json,computation_context_identity,solution_id,request_json,"
                "request_sha256,valid,violation_codes_json,payload_json,payload_sha256,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    result_id,
                    normalized.plan_id,
                    normalized.parent_result_id,
                    normalized.context.mode,
                    normalized.context.schema_version,
                    normalized.context.catalog_revision,
                    normalized.context.economy_generation,
                    normalized.context.profile_revision,
                    normalized.context.rules_version,
                    _canonical_json(dict(normalized.context.parameters)),
                    normalized.context.identity,
                    normalized.solution_id,
                    request_json,
                    _sha(request_json),
                    int(normalized.valid),
                    _canonical_json(normalized.violation_codes),
                    payload_json,
                    _sha(payload_json),
                    created_at,
                ),
            )
            self._insert_batches(connection, result_id, normalized.batches)
            self._insert_nodes(connection, result_id, normalized.context.catalog_revision, normalized.nodes)
            connection.execute(
                "INSERT INTO loadout_result_seals(result_id,sealed_at) VALUES (?,?)",
                (result_id, created_at),
            )
        if checked_idempotency_key is not None:
            connection.execute(
                "INSERT OR IGNORE INTO loadout_result_idempotency_keys(idempotency_key,result_id,created_at) "
                "VALUES (?,?,?)",
                (checked_idempotency_key, result_id, created_at),
            )
        stored = self.get_from_connection(connection, result_id)
        if stored is None:  # pragma: no cover - row was inserted in this transaction
            raise RuntimeError("saved loadout result disappeared")
        return stored

    def get(self, result_id: str) -> StoredLoadoutResult | None:
        checked_id = _hash_id(result_id, "result_id")
        with self.database.read_session() as connection:
            return self.get_from_connection(connection, checked_id)

    def get_from_connection(self, connection: sqlite3.Connection, result_id: str) -> StoredLoadoutResult | None:
        """Read and verify a result from an existing read or write transaction."""
        checked_id = _hash_id(result_id, "result_id")
        row = connection.execute("SELECT * FROM loadout_results WHERE result_id = ?", (checked_id,)).fetchone()
        if row is None:
            return None
        seal = connection.execute(
            "SELECT sealed_at FROM loadout_result_seals WHERE result_id = ?", (checked_id,)
        ).fetchone()
        if seal is None:
            raise data_error("loadout_result_unsealed", "Loadout 结果尚未完成不可变发布。")
        platform_row = connection.execute(
            "SELECT module,schema_version,parent_result_id,payload_json,created_at "
            "FROM platform_results WHERE result_id = ?",
            (checked_id,),
        ).fetchone()
        batch_rows = connection.execute(
            "SELECT * FROM loadout_procurement_batches WHERE result_id = ? ORDER BY batch_id", (checked_id,)
        ).fetchall()
        node_rows = connection.execute(
            "SELECT * FROM loadout_result_nodes WHERE result_id = ? ORDER BY path_key", (checked_id,)
        ).fetchall()
        stored = _decode(row, batch_rows, node_rows)
        if str(seal["sealed_at"]) != stored.created_at:
            raise data_error("loadout_result_seal_corrupt", "Loadout 结果 seal 与发布时间不一致。")
        _verify_platform_loadout(platform_row, stored)
        _verify_stored_result_references(connection, stored)
        return stored

    def idempotency_result_in_transaction(self, connection: sqlite3.Connection, idempotency_key: str) -> str | None:
        """Resolve a save key while the caller holds the delivery transaction."""
        checked_key = _text(idempotency_key, "idempotency_key")
        row = connection.execute(
            "SELECT result_id FROM loadout_result_idempotency_keys WHERE idempotency_key = ?",
            (checked_key,),
        ).fetchone()
        return None if row is None else str(row["result_id"])

    def delivery_receipt_in_transaction(
        self, connection: sqlite3.Connection, idempotency_key: str
    ) -> StoredLoadoutDeliveryReceipt | None:
        """Read a committed-or-current delivery receipt without leaving the transaction."""
        checked_key = _text(idempotency_key, "idempotency_key")
        row = connection.execute(
            "SELECT result_id,export_count,created_at FROM loadout_delivery_receipts WHERE idempotency_key = ?",
            (checked_key,),
        ).fetchone()
        if row is None:
            return None
        export_rows = connection.execute(
            "SELECT ordinal,format,target_path,sha256,byte_count FROM loadout_delivery_exports "
            "WHERE idempotency_key = ? ORDER BY ordinal",
            (checked_key,),
        ).fetchall()
        if len(export_rows) != int(row["export_count"]) or any(
            int(value["ordinal"]) != index for index, value in enumerate(export_rows)
        ):
            raise data_error("loadout_delivery_receipt_corrupt", "Loadout 交付回执与导出明细不一致。")
        exports = tuple(
            LoadoutDeliveryExportRecord(
                str(value["format"]),
                str(value["target_path"]),
                str(value["sha256"]),
                int(value["byte_count"]),
            )
            for value in export_rows
        )
        return StoredLoadoutDeliveryReceipt(checked_key, str(row["result_id"]), exports, str(row["created_at"]))

    def save_delivery_receipt_in_transaction(
        self,
        connection: sqlite3.Connection,
        idempotency_key: str,
        result_id: str,
        exports: tuple[LoadoutDeliveryExportRecord, ...],
    ) -> StoredLoadoutDeliveryReceipt:
        """Seal one delivery manifest in the same transaction as result publication."""
        if not connection.in_transaction:
            raise ValueError("save_delivery_receipt_in_transaction requires an active transaction")
        checked_key = _text(idempotency_key, "idempotency_key")
        checked_result = _hash_id(result_id, "result_id")
        binding = self.idempotency_result_in_transaction(connection, checked_key)
        if binding != checked_result:
            raise data_error("loadout_delivery_binding_missing", "Loadout 交付回执缺少对应的幂等保存绑定。")
        normalized = tuple(_delivery_export(value) for value in exports)
        created_at = _text(self._clock(), "clock")
        connection.execute(
            "INSERT INTO loadout_delivery_receipts(idempotency_key,result_id,export_count,created_at) VALUES (?,?,?,?)",
            (checked_key, checked_result, len(normalized), created_at),
        )
        connection.executemany(
            "INSERT INTO loadout_delivery_exports(idempotency_key,ordinal,format,target_path,sha256,byte_count) "
            "VALUES (?,?,?,?,?,?)",
            (
                (checked_key, index, row.format, row.target_path, row.sha256, row.byte_count)
                for index, row in enumerate(normalized)
            ),
        )
        return StoredLoadoutDeliveryReceipt(checked_key, checked_result, normalized, created_at)

    def save_sensitivity(self, draft: SensitivityRunDraft) -> StoredSensitivityRun:
        normalized = _normalize_sensitivity(draft)
        sensitivity_id = _sensitivity_identity(normalized)
        created_at = _text(self._clock(), "clock")
        request_json = _canonical_json(normalized.request)
        platform_payload_json = _platform_sensitivity_payload(sensitivity_id, normalized)
        with self.database.write_session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                _validate_publication_freshness(connection, normalized.context, normalized.request)
                if (
                    connection.execute(
                        "SELECT 1 FROM loadout_sensitivity_runs WHERE sensitivity_id = ?", (sensitivity_id,)
                    ).fetchone()
                    is None
                ):
                    _validate_sensitivity_reference(connection, normalized)
                    ResultRepository.publish(
                        connection,
                        PlatformResultDraft(
                            sensitivity_id,
                            "loadout_sensitivity",
                            normalized.context.schema_version,
                            normalized.result_id,
                            json.loads(platform_payload_json),
                            created_at,
                        ),
                    )
                    connection.execute(
                        "INSERT INTO loadout_sensitivity_runs(sensitivity_id,result_id,mode,context_schema_version,"
                        "catalog_revision_id,economy_generation_id,profile_revision_id,rules_version,parameters_json,"
                        "computation_context_identity,request_json,request_sha256,status,boundaries_proven,created_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            sensitivity_id,
                            normalized.result_id,
                            normalized.context.mode,
                            normalized.context.schema_version,
                            normalized.context.catalog_revision,
                            normalized.context.economy_generation,
                            normalized.context.profile_revision,
                            normalized.context.rules_version,
                            _canonical_json(dict(normalized.context.parameters)),
                            normalized.context.identity,
                            request_json,
                            _sha(request_json),
                            normalized.status,
                            int(normalized.boundaries_proven),
                            created_at,
                        ),
                    )
                    connection.executemany(
                        "INSERT INTO loadout_sensitivity_points(sensitivity_id,axis,point_index,requested_value,"
                        "solution_id,proof_status,selectable,point_json) VALUES (?,?,?,?,?,?,?,?)",
                        (
                            (
                                sensitivity_id,
                                point.axis,
                                point.point_index,
                                point.requested_value,
                                point.solution_id,
                                point.proof_status,
                                int(point.selectable),
                                _canonical_json(point.data),
                            )
                            for point in normalized.points
                        ),
                    )
                    connection.execute(
                        "INSERT INTO loadout_sensitivity_seals(sensitivity_id,sealed_at) VALUES (?,?)",
                        (sensitivity_id, created_at),
                    )
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        stored = self.get_sensitivity(sensitivity_id)
        if stored is None:  # pragma: no cover - committed row must be visible
            raise RuntimeError("saved sensitivity run disappeared")
        return stored

    def get_sensitivity(self, sensitivity_id: str) -> StoredSensitivityRun | None:
        checked_id = _hash_id(sensitivity_id, "sensitivity_id")
        with self.database.read_session() as connection:
            row = connection.execute(
                "SELECT * FROM loadout_sensitivity_runs WHERE sensitivity_id = ?", (checked_id,)
            ).fetchone()
            if row is None:
                return None
            seal = connection.execute(
                "SELECT sealed_at FROM loadout_sensitivity_seals WHERE sensitivity_id = ?", (checked_id,)
            ).fetchone()
            if seal is None:
                raise data_error("loadout_sensitivity_unsealed", "敏感性结果尚未完成不可变发布。")
            platform_row = connection.execute(
                "SELECT module,schema_version,parent_result_id,payload_json,created_at "
                "FROM platform_results WHERE result_id = ?",
                (checked_id,),
            ).fetchone()
            point_rows = connection.execute(
                "SELECT * FROM loadout_sensitivity_points WHERE sensitivity_id = ? ORDER BY axis, point_index",
                (checked_id,),
            ).fetchall()
            stored = _decode_sensitivity(row, point_rows)
            if str(seal["sealed_at"]) != stored.created_at:
                raise data_error("loadout_sensitivity_seal_corrupt", "敏感性结果 seal 与发布时间不一致。")
            _verify_platform_sensitivity(platform_row, stored)
            _verify_stored_sensitivity_reference(connection, stored)
        return stored

    @staticmethod
    def _insert_batches(
        connection: sqlite3.Connection, result_id: str, batches: tuple[ProcurementBatchRecord, ...]
    ) -> None:
        connection.executemany(
            "INSERT INTO loadout_procurement_batches(result_id,batch_id,source_kind,quantity,gross_cost_rub,"
            "recovery_rub,net_cost_rub,evidence_json) VALUES (?,?,?,?,?,?,?,?)",
            (
                (
                    result_id,
                    batch.batch_id,
                    batch.source_kind,
                    batch.quantity,
                    batch.gross_cost_rub,
                    batch.recovery_rub,
                    batch.net_cost_rub,
                    _canonical_json(batch.evidence),
                )
                for batch in batches
            ),
        )

    @staticmethod
    def _insert_nodes(
        connection: sqlite3.Connection,
        result_id: str,
        catalog_revision_id: str,
        nodes: tuple[LoadoutNodeRecord, ...],
    ) -> None:
        connection.executemany(
            "INSERT INTO loadout_result_nodes(result_id,catalog_revision_id,instance_id,parent_instance_id,"
            "slot_id,item_id,path_key,occurrence,procurement_batch_id) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                (
                    result_id,
                    catalog_revision_id,
                    node.instance_id,
                    node.parent_instance_id,
                    node.slot_id,
                    node.item_id,
                    node.path_key,
                    node.occurrence,
                    node.procurement_batch_id,
                )
                for node in sorted(nodes, key=lambda value: (value.path_key.count("/"), value.path_key))
            ),
        )


def _validate_result_references(connection: sqlite3.Connection, draft: LoadoutResultDraft) -> None:
    context = draft.context
    _validate_context_schema(connection, context)
    _validate_profile_scope(connection, context)
    if draft.parent_result_id is not None:
        parent = connection.execute(
            "SELECT mode,profile_revision_id FROM loadout_results WHERE result_id = ?",
            (draft.parent_result_id,),
        ).fetchone()
        if parent is None:
            raise validation_error("loadout_parent_missing", "父 Loadout 结果不存在。")
        if str(parent["mode"]) != context.mode:
            raise validation_error("loadout_parent_mode_mismatch", "父子 Loadout 结果不能跨游戏模式。")
        if parent["profile_revision_id"] != context.profile_revision:
            raise validation_error("loadout_parent_profile_mismatch", "父子 Loadout 结果不能跨 Profile revision。")
        if (
            connection.execute(
                "SELECT 1 FROM loadout_result_seals WHERE result_id = ?", (draft.parent_result_id,)
            ).fetchone()
            is None
        ):
            raise validation_error("loadout_parent_unsealed", "父 Loadout 结果尚未完成不可变发布。")
    if draft.plan_id is not None:
        plan = connection.execute(
            "SELECT mode,profile_revision_id FROM loadout_plans WHERE plan_id = ?",
            (draft.plan_id,),
        ).fetchone()
        if plan is None:
            raise validation_error("loadout_plan_missing", "Loadout plan 不存在。")
        if str(plan[0]) != context.mode or plan[1] != context.profile_revision:
            raise validation_error("loadout_plan_scope_mismatch", "Loadout plan 与结果上下文范围不一致。")


def _validate_publication_freshness(
    connection: sqlite3.Connection,
    context: ComputationContext,
    request: Mapping[str, object],
) -> None:
    """Recheck mutable snapshot pointers while holding the publication write transaction."""
    catalog = connection.execute(
        "SELECT 1 FROM catalog_revisions WHERE revision_id = ? AND active = 1",
        (context.catalog_revision,),
    ).fetchone()
    economy = connection.execute(
        "SELECT 1 FROM economy_generations WHERE generation_id = ? AND catalog_revision_id = ? "
        "AND mode = ? AND active = 1",
        (context.economy_generation, context.catalog_revision, context.mode),
    ).fetchone()
    if catalog is None or economy is None:
        raise _snapshot_drift(context)

    parameters = dict(context.parameters)
    for name, key in (
        ("disabledItemsRevision", "disabled_item_ids"),
        ("loadoutDisabledRevision", "loadout_disabled_item_ids"),
    ):
        if name not in parameters:
            continue
        row = connection.execute("SELECT revision FROM platform_settings WHERE key = ?", (key,)).fetchone()
        current_revision = 0 if row is None else int(row[0])
        if parameters[name] != current_revision:
            raise _snapshot_drift(context)

    raw_snapshot = request.get("snapshot")
    if not isinstance(raw_snapshot, Mapping):
        return
    profile_id = raw_snapshot.get("profileId")
    if profile_id is None:
        return
    profile = connection.execute(
        "SELECT 1 FROM profile_revisions WHERE revision_id = ? AND profile_id = ? AND mode = ? AND active = 1",
        (context.profile_revision, profile_id, context.mode),
    ).fetchone()
    if profile is None:
        raise _snapshot_drift(context)


def _snapshot_drift(context: ComputationContext) -> AppError:
    return AppError(
        "loadout_snapshot_drift",
        "Loadout 计算期间 active context 已改变。",
        EXIT_CONFLICT,
        {"frozenContextIdentity": context.identity},
    )


def _validate_sensitivity_reference(connection: sqlite3.Connection, draft: SensitivityRunDraft) -> None:
    _validate_context_schema(connection, draft.context)
    _validate_profile_scope(connection, draft.context)
    if draft.result_id is None:
        return
    result = connection.execute(
        "SELECT computation_context_identity FROM loadout_results WHERE result_id = ?",
        (draft.result_id,),
    ).fetchone()
    if result is None:
        raise validation_error("sensitivity_result_missing", "敏感性引用的 Loadout 结果不存在。")
    if str(result[0]) != draft.context.identity:
        raise validation_error("sensitivity_context_mismatch", "敏感性与引用结果的计算上下文不一致。")


def _verify_stored_result_references(connection: sqlite3.Connection, stored: StoredLoadoutResult) -> None:
    if stored.parent_result_id is not None:
        parent = connection.execute(
            "SELECT mode,profile_revision_id FROM loadout_results WHERE result_id = ?",
            (stored.parent_result_id,),
        ).fetchone()
        if parent is None:
            raise data_error("loadout_parent_missing", "父 Loadout 结果不存在。")
        if str(parent["mode"]) != stored.context.mode:
            raise data_error("loadout_parent_mode_mismatch", "父子 Loadout 结果游戏模式不一致。")
        if parent["profile_revision_id"] != stored.context.profile_revision:
            raise data_error("loadout_parent_profile_mismatch", "父子 Loadout 结果 Profile revision 不一致。")
        if (
            connection.execute(
                "SELECT 1 FROM loadout_result_seals WHERE result_id = ?", (stored.parent_result_id,)
            ).fetchone()
            is None
        ):
            raise data_error("loadout_parent_unsealed", "父 Loadout 结果尚未完成不可变发布。")
    if stored.plan_id is not None:
        plan = connection.execute(
            "SELECT mode,profile_revision_id FROM loadout_plans WHERE plan_id = ?", (stored.plan_id,)
        ).fetchone()
        if plan is None:
            raise data_error("loadout_plan_missing", "Loadout plan 不存在。")
        if str(plan["mode"]) != stored.context.mode or plan["profile_revision_id"] != stored.context.profile_revision:
            raise data_error("loadout_plan_scope_mismatch", "Loadout plan 与结果上下文范围不一致。")
    if stored.context.profile_revision is not None:
        profile = connection.execute(
            "SELECT mode FROM profile_revisions WHERE revision_id = ?", (stored.context.profile_revision,)
        ).fetchone()
        if profile is None or str(profile["mode"]) != stored.context.mode:
            raise data_error("loadout_profile_scope_mismatch", "Profile revision 不属于结果的游戏模式。")


def _verify_stored_sensitivity_reference(connection: sqlite3.Connection, stored: StoredSensitivityRun) -> None:
    if stored.context.profile_revision is not None:
        profile = connection.execute(
            "SELECT mode FROM profile_revisions WHERE revision_id = ?", (stored.context.profile_revision,)
        ).fetchone()
        if profile is None or str(profile["mode"]) != stored.context.mode:
            raise data_error("loadout_profile_scope_mismatch", "Profile revision 不属于敏感性结果的游戏模式。")
    if stored.result_id is None:
        return
    result = connection.execute(
        "SELECT computation_context_identity FROM loadout_results WHERE result_id = ?", (stored.result_id,)
    ).fetchone()
    if result is None:
        raise data_error("sensitivity_result_missing", "敏感性引用的 Loadout 结果不存在。")
    if str(result["computation_context_identity"]) != stored.context.identity:
        raise data_error("sensitivity_context_mismatch", "敏感性与引用结果的计算上下文不一致。")


def _validate_profile_scope(connection: sqlite3.Connection, context: ComputationContext) -> None:
    if context.profile_revision is None:
        return
    profile = connection.execute(
        "SELECT mode FROM profile_revisions WHERE revision_id = ?",
        (context.profile_revision,),
    ).fetchone()
    if profile is None or str(profile[0]) != context.mode:
        raise validation_error(
            "loadout_profile_scope_mismatch",
            "Profile revision 不属于结果的游戏模式。",
        )


def _validate_context_schema(connection: sqlite3.Connection, context: ComputationContext) -> None:
    database_schema = int(connection.execute("PRAGMA user_version").fetchone()[0])
    if context.schema_version != database_schema:
        raise validation_error(
            "loadout_schema_context_mismatch",
            "Loadout 计算上下文的 schema 版本与数据库不一致。",
            contextSchemaVersion=context.schema_version,
            databaseSchemaVersion=database_schema,
        )


def _platform_loadout_payload(result_id: str, draft: LoadoutResultDraft) -> str:
    # The platform row is a routing index, not a second source of domain truth.
    # Keeping only the stable domain reference avoids two independently encoded
    # copies of a frozen result while still making generic result dispatch safe.
    return _canonical_json(
        {
            "domainResultId": result_id,
            "kind": "loadout",
        }
    )


def _platform_sensitivity_payload(sensitivity_id: str, draft: SensitivityRunDraft) -> str:
    return _canonical_json(
        {
            "domainResultId": sensitivity_id,
            "kind": "loadout_sensitivity",
        }
    )


def _verify_platform_loadout(row: sqlite3.Row | None, stored: StoredLoadoutResult) -> None:
    if row is None:
        raise data_error("loadout_platform_result_missing", "Loadout 通用结果索引缺失。")
    expected = _platform_loadout_payload(
        stored.result_id,
        LoadoutResultDraft(
            stored.context,
            stored.solution_id,
            stored.request,
            stored.payload,
            stored.batches,
            stored.nodes,
            stored.valid,
            stored.violation_codes,
            stored.plan_id,
            stored.parent_result_id,
        ),
    )
    if (
        str(row["module"]) != "loadout"
        or int(row["schema_version"]) != stored.context.schema_version
        or row["parent_result_id"] != stored.parent_result_id
        or str(row["payload_json"]) != expected
        or str(row["created_at"]) != stored.created_at
    ):
        raise data_error("loadout_platform_result_corrupt", "Loadout 通用结果索引与领域结果不一致。")


def _verify_platform_sensitivity(row: sqlite3.Row | None, stored: StoredSensitivityRun) -> None:
    if row is None:
        raise data_error("sensitivity_platform_result_missing", "敏感性通用结果索引缺失。")
    expected = _platform_sensitivity_payload(
        stored.sensitivity_id,
        SensitivityRunDraft(
            stored.context,
            stored.request,
            stored.status,
            stored.boundaries_proven,
            stored.points,
            stored.result_id,
        ),
    )
    if (
        str(row["module"]) != "loadout_sensitivity"
        or int(row["schema_version"]) != stored.context.schema_version
        or row["parent_result_id"] != stored.result_id
        or str(row["payload_json"]) != expected
        or str(row["created_at"]) != stored.created_at
    ):
        raise data_error("sensitivity_platform_result_corrupt", "敏感性通用结果索引与领域结果不一致。")


def _normalize(draft: LoadoutResultDraft) -> LoadoutResultDraft:
    solution_id = _hash_id(draft.solution_id, "solution_id")
    if not isinstance(draft.valid, bool):
        raise validation_error("loadout_result_valid_invalid", "valid 必须是布尔值。")
    violation_codes = tuple(sorted({_text(code, "violation_code") for code in draft.violation_codes}))
    if draft.valid == bool(violation_codes):
        raise validation_error(
            "loadout_result_violations_invalid", "有效结果不得有违规码；无效结果必须至少有一个违规码。"
        )
    batches = tuple(sorted((_batch(batch) for batch in draft.batches), key=lambda value: value.batch_id))
    if len({batch.batch_id for batch in batches}) != len(batches):
        raise validation_error("loadout_batch_duplicate", "采购批次 ID 必须唯一。")
    nodes = tuple(sorted((_node(node) for node in draft.nodes), key=lambda value: value.path_key))
    if not nodes or len({node.instance_id for node in nodes}) != len(nodes):
        raise validation_error("loadout_node_identity_invalid", "结果必须有节点且实例 ID 必须唯一。")
    if len({node.path_key for node in nodes}) != len(nodes):
        raise validation_error("loadout_node_path_duplicate", "安装路径必须唯一。")
    batch_ids = {batch.batch_id for batch in batches}
    if any(node.procurement_batch_id is not None and node.procurement_batch_id not in batch_ids for node in nodes):
        raise validation_error("loadout_node_batch_missing", "节点引用了不存在的采购批次。")
    node_ids = {node.instance_id for node in nodes}
    roots = tuple(node for node in nodes if node.parent_instance_id is None)
    if len(roots) != 1 or roots[0].slot_id is not None:
        raise validation_error("loadout_root_invalid", "结果树必须且只能有一个无插槽根节点。")
    if any(node.parent_instance_id is not None and node.parent_instance_id not in node_ids for node in nodes):
        raise validation_error("loadout_parent_missing", "节点引用了不存在的父实例。")
    return LoadoutResultDraft(
        draft.context,
        solution_id,
        _json_object(draft.request, "request"),
        _json_object(draft.payload, "payload"),
        batches,
        nodes,
        draft.valid,
        violation_codes,
        _optional_text(draft.plan_id, "plan_id"),
        _optional_hash(draft.parent_result_id, "parent_result_id"),
    )


def _normalize_sensitivity(draft: SensitivityRunDraft) -> SensitivityRunDraft:
    status = _text(draft.status, "status")
    if status not in {"complete", "partial", "cancelled", "failed"}:
        raise validation_error("sensitivity_status_invalid", "敏感性状态值无效。")
    if not isinstance(draft.boundaries_proven, bool):
        raise validation_error("sensitivity_boundaries_invalid", "boundaries_proven 必须是布尔值。")
    if draft.boundaries_proven and status != "complete":
        raise validation_error("sensitivity_boundaries_invalid", "只有完整运行可声明全部分界已证明。")
    points = tuple(
        sorted((_sensitivity_point(point) for point in draft.points), key=lambda point: (point.axis, point.point_index))
    )
    keys = {(point.axis, point.point_index) for point in points}
    if len(keys) != len(points):
        raise validation_error("sensitivity_point_duplicate", "敏感性轴上的点必须唯一。")
    if status == "complete" and any(point.proof_status in {"feasible", "unknown", "cancelled"} for point in points):
        raise validation_error("sensitivity_proof_incomplete", "完整运行不能包含未证明或已取消的点。")
    return SensitivityRunDraft(
        draft.context,
        _json_object(draft.request, "request"),
        status,
        draft.boundaries_proven,
        points,
        _optional_hash(draft.result_id, "result_id"),
    )


def _sensitivity_point(value: SensitivityPointRecord) -> SensitivityPointRecord:
    axis = _text(value.axis, "axis")
    if axis not in {"budget", "recoil_weight"}:
        raise validation_error("sensitivity_axis_invalid", "敏感性轴只允许 budget 或 recoil_weight。")
    # Immutable stored runs may contain negative point keys. New grid ordinals start at zero.
    minimum, maximum = (-50, WEIGHT_POINT_COUNT - 1) if axis == "recoil_weight" else (0, 2_147_483_647)
    point_index = _integer(value.point_index, "point_index", minimum, maximum)
    proof_status = _text(value.proof_status, "proof_status")
    if proof_status not in {"optimal", "feasible", "infeasible", "unknown", "cancelled"}:
        raise validation_error("sensitivity_proof_invalid", "敏感性证明状态无效。")
    solution_id = _optional_hash(value.solution_id, "solution_id")
    has_solution = proof_status in {"optimal", "feasible"}
    if has_solution != (solution_id is not None):
        raise validation_error("sensitivity_solution_invalid", "证明状态与 solution_id 不一致。")
    if not isinstance(value.selectable, bool) or (value.selectable and not has_solution):
        raise validation_error("sensitivity_selectable_invalid", "只有带合法方案的点可以选择。")
    return SensitivityPointRecord(
        axis,
        point_index,
        _text(value.requested_value, "requested_value"),
        solution_id,
        proof_status,
        value.selectable,
        _json_object(value.data, "point data"),
    )


def _sensitivity_identity(draft: SensitivityRunDraft) -> str:
    return _sha(
        _canonical_json(
            {
                "context": draft.context.identity,
                "request": draft.request,
                "status": draft.status,
                "boundariesProven": draft.boundaries_proven,
                "resultId": draft.result_id,
                "points": [
                    {
                        "axis": point.axis,
                        "pointIndex": point.point_index,
                        "requestedValue": point.requested_value,
                        "solutionId": point.solution_id,
                        "proofStatus": point.proof_status,
                        "selectable": point.selectable,
                        "data": point.data,
                    }
                    for point in draft.points
                ],
            }
        )
    )


def _batch(value: ProcurementBatchRecord) -> ProcurementBatchRecord:
    source_kind = _text(value.source_kind, "source_kind")
    if source_kind not in {"route", "default_preset"}:
        raise validation_error("loadout_batch_source_invalid", "source_kind 只允许 route 或 default_preset。")
    return ProcurementBatchRecord(
        _text(value.batch_id, "batch_id"),
        source_kind,
        _integer(value.quantity, "quantity", 1, 2_147_483_647),
        _integer(value.gross_cost_rub, "gross_cost_rub", 0, MAX_INT64),
        _integer(value.recovery_rub, "recovery_rub", 0, MAX_INT64),
        _json_object(value.evidence, "evidence"),
    )


def _node(value: LoadoutNodeRecord) -> LoadoutNodeRecord:
    parent = _optional_hash(value.parent_instance_id, "parent_instance_id")
    slot = _optional_text(value.slot_id, "slot_id")
    if (parent is None) != (slot is None):
        raise validation_error("loadout_node_parent_invalid", "父实例与插槽必须同时存在或同时为空。")
    return LoadoutNodeRecord(
        _hash_id(value.instance_id, "instance_id"),
        _text(value.item_id, "item_id"),
        _text(value.path_key, "path_key"),
        _integer(value.occurrence, "occurrence", 0, 2_147_483_647),
        parent,
        slot,
        _optional_text(value.procurement_batch_id, "procurement_batch_id"),
    )


def _delivery_export(value: LoadoutDeliveryExportRecord) -> LoadoutDeliveryExportRecord:
    if not isinstance(value, LoadoutDeliveryExportRecord):
        raise validation_error("loadout_delivery_export_invalid", "Loadout 交付导出回执类型无效。")
    output_format = _text(value.format, "format")
    if output_format not in {"json", "markdown"}:
        raise validation_error("loadout_delivery_export_invalid", "Loadout 交付导出格式无效。")
    target_path = _text(value.target_path, "target_path")
    sha256 = _hash_id(value.sha256, "sha256")
    byte_count = _integer(value.byte_count, "byte_count", 0, MAX_INT64)
    return LoadoutDeliveryExportRecord(output_format, target_path, sha256, byte_count)


def _result_identity(draft: LoadoutResultDraft) -> str:
    value = {
        "context": draft.context.identity,
        "solutionId": draft.solution_id,
        "request": _identity_request(draft.request),
        "payload": _identity_payload(draft.payload),
        "valid": draft.valid,
        "violationCodes": draft.violation_codes,
        "planId": draft.plan_id,
        "parentResultId": draft.parent_result_id,
        "batches": [
            {
                "batchId": batch.batch_id,
                "sourceKind": batch.source_kind,
                "quantity": batch.quantity,
                "grossCostRUB": batch.gross_cost_rub,
                "recoveryRUB": batch.recovery_rub,
                "netCostRUB": batch.net_cost_rub,
                "evidence": batch.evidence,
            }
            for batch in draft.batches
        ],
        "nodes": [
            {
                "instanceId": node.instance_id,
                "parentInstanceId": node.parent_instance_id,
                "slotId": node.slot_id,
                "itemId": node.item_id,
                "pathKey": node.path_key,
                "occurrence": node.occurrence,
                "procurementBatchId": node.procurement_batch_id,
            }
            for node in draft.nodes
        ],
    }
    return _sha(_canonical_json(value))


def _identity_payload(payload: Mapping[str, object]) -> Mapping[str, object]:
    """Remove runtime delivery metadata while preserving the sealed stored payload."""
    return {str(key): child for key, child in payload.items() if key not in {"elapsedMs", "exports"}}


def _identity_request(request: Mapping[str, object]) -> Mapping[str, object]:
    """Exclude save/export controls while retaining the sealed audit request."""
    return {str(key): child for key, child in request.items() if key != "output"}


def _decode(row: sqlite3.Row, batch_rows: list[sqlite3.Row], node_rows: list[sqlite3.Row]) -> StoredLoadoutResult:
    request = _stored_object(row["request_json"], row["request_sha256"], "request")
    payload = _stored_object(row["payload_json"], row["payload_sha256"], "payload")
    try:
        violations_value = json.loads(row["violation_codes_json"])
    except (json.JSONDecodeError, TypeError) as error:  # pragma: no cover - DB CHECK blocks ordinary writes
        raise data_error("loadout_result_corrupt", "结果违规码损坏。") from error
    if not isinstance(violations_value, list) or any(not isinstance(value, str) for value in violations_value):
        raise data_error("loadout_result_corrupt", "结果违规码损坏。")
    parameters = _stored_object(row["parameters_json"], _sha(str(row["parameters_json"])), "context parameters")
    context = ComputationContext(
        schema_version=int(row["context_schema_version"]),
        mode=cast(GameMode, str(row["mode"])),
        catalog_revision=str(row["catalog_revision_id"]),
        economy_generation=str(row["economy_generation_id"]),
        profile_revision=None if row["profile_revision_id"] is None else str(row["profile_revision_id"]),
        rules_version=str(row["rules_version"]),
        parameters=tuple(sorted((key, _context_scalar(value)) for key, value in parameters.items())),
    )
    if context.identity != row["computation_context_identity"]:
        raise data_error("loadout_result_corrupt", "结果计算上下文身份不匹配。")
    batches = tuple(
        ProcurementBatchRecord(
            str(value["batch_id"]),
            str(value["source_kind"]),
            int(value["quantity"]),
            int(value["gross_cost_rub"]),
            int(value["recovery_rub"]),
            _stored_object(value["evidence_json"], _sha(str(value["evidence_json"])), "batch evidence"),
        )
        for value in batch_rows
    )
    nodes = tuple(
        LoadoutNodeRecord(
            str(value["instance_id"]),
            str(value["item_id"]),
            str(value["path_key"]),
            int(value["occurrence"]),
            None if value["parent_instance_id"] is None else str(value["parent_instance_id"]),
            None if value["slot_id"] is None else str(value["slot_id"]),
            None if value["procurement_batch_id"] is None else str(value["procurement_batch_id"]),
        )
        for value in node_rows
    )
    stored = StoredLoadoutResult(
        str(row["result_id"]),
        context,
        str(row["solution_id"]),
        request,
        payload,
        batches,
        nodes,
        bool(row["valid"]),
        tuple(violations_value),
        None if row["plan_id"] is None else str(row["plan_id"]),
        None if row["parent_result_id"] is None else str(row["parent_result_id"]),
        str(row["created_at"]),
    )
    check = LoadoutResultDraft(
        stored.context,
        stored.solution_id,
        stored.request,
        stored.payload,
        stored.batches,
        stored.nodes,
        stored.valid,
        stored.violation_codes,
        stored.plan_id,
        stored.parent_result_id,
    )
    if canonical_loadout_result_identity(check) != stored.result_id:
        raise data_error("loadout_result_corrupt", "结果身份与内容不匹配。")
    return stored


def _decode_sensitivity(row: sqlite3.Row, point_rows: list[sqlite3.Row]) -> StoredSensitivityRun:
    request = _stored_object(row["request_json"], row["request_sha256"], "sensitivity request")
    parameters = _stored_object(row["parameters_json"], _sha(str(row["parameters_json"])), "context parameters")
    context = ComputationContext(
        schema_version=int(row["context_schema_version"]),
        mode=cast(GameMode, str(row["mode"])),
        catalog_revision=str(row["catalog_revision_id"]),
        economy_generation=str(row["economy_generation_id"]),
        profile_revision=None if row["profile_revision_id"] is None else str(row["profile_revision_id"]),
        rules_version=str(row["rules_version"]),
        parameters=tuple(sorted((key, _context_scalar(value)) for key, value in parameters.items())),
    )
    if context.identity != row["computation_context_identity"]:
        raise data_error("loadout_sensitivity_corrupt", "敏感性计算上下文身份不匹配。")
    points = tuple(
        SensitivityPointRecord(
            str(value["axis"]),
            int(value["point_index"]),
            str(value["requested_value"]),
            None if value["solution_id"] is None else str(value["solution_id"]),
            str(value["proof_status"]),
            bool(value["selectable"]),
            _stored_object(value["point_json"], _sha(str(value["point_json"])), "sensitivity point"),
        )
        for value in point_rows
    )
    stored = StoredSensitivityRun(
        str(row["sensitivity_id"]),
        context,
        request,
        str(row["status"]),
        bool(row["boundaries_proven"]),
        points,
        None if row["result_id"] is None else str(row["result_id"]),
        str(row["created_at"]),
    )
    check = SensitivityRunDraft(
        stored.context,
        stored.request,
        stored.status,
        stored.boundaries_proven,
        stored.points,
        stored.result_id,
    )
    if _sensitivity_identity(_normalize_sensitivity(check)) != stored.sensitivity_id:
        raise data_error("loadout_sensitivity_corrupt", "敏感性身份与内容不匹配。")
    return stored


def _stored_object(raw: object, expected_hash: object, field: str) -> Mapping[str, object]:
    if not isinstance(raw, str) or not isinstance(expected_hash, str) or _sha(raw) != expected_hash:
        raise data_error("loadout_result_corrupt", f"{field} 内容哈希不匹配。")
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as error:
        raise data_error("loadout_result_corrupt", f"{field} JSON 损坏。") from error
    if not isinstance(value, dict) or _canonical_json(value) != raw:
        raise data_error("loadout_result_corrupt", f"{field} JSON 不是规范对象。")
    return cast(Mapping[str, object], _freeze_json(value))


def _json_object(value: object, field: str) -> Mapping[str, object]:
    encoded = _canonical_json(value)
    decoded = json.loads(encoded)
    if not isinstance(decoded, dict):
        raise validation_error("loadout_json_invalid", f"{field} 必须是 JSON 对象。", field=field)
    return cast(Mapping[str, object], _freeze_json(decoded))


def _canonical_json(value: object) -> str:
    try:
        return json.dumps(
            _json_ready(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
    except (TypeError, ValueError) as error:
        raise validation_error("loadout_json_invalid", "Loadout 结果只接受可确定编码的 JSON。") from error


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _hash_id(value: object, field: str) -> str:
    checked = _text(value, field)
    if len(checked) != 64 or any(character not in "0123456789abcdef" for character in checked):
        raise validation_error("loadout_hash_invalid", f"{field} 必须是小写 SHA-256。", field=field)
    return checked


def _optional_hash(value: object, field: str) -> str | None:
    return None if value is None else _hash_id(value, field)


def _optional_text(value: object, field: str) -> str | None:
    return None if value is None else _text(value, field)


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise validation_error("loadout_text_invalid", f"{field} 必须是已去空白的非空字符串。", field=field)
    return value


def _integer(value: object, field: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise validation_error(
            "loadout_integer_invalid", f"{field} 必须是 {minimum} 到 {maximum} 的整数。", field=field
        )
    return value


def _context_scalar(value: object) -> str | int | bool | None:
    if value is None or isinstance(value, (str, bool)) or (isinstance(value, int) and not isinstance(value, bool)):
        return value
    raise data_error("loadout_result_corrupt", "结果计算参数必须是标量。")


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
