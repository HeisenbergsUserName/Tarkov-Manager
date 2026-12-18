"""Public save/open/derive/export facade for immutable Loadout application results."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.errors import EXIT_CONFLICT, AppError, data_error
from tarkov_optimizer_cli.loadout_lifecycle import ResultSource
from tarkov_optimizer_cli.loadout_presenter import LoadoutResultPresenter, ResultPresentation
from tarkov_optimizer_cli.loadout_repository import (
    LoadoutDeliveryExportRecord,
    LoadoutResultRepository,
    StoredLoadoutDeliveryReceipt,
    StoredLoadoutResult,
)
from tarkov_optimizer_cli.loadout_result_mapper import (
    LoadoutPersistenceRequest,
    LoadoutResultMapper,
    PreparedLoadoutPublication,
)
from tarkov_optimizer_cli.result_export import (
    ResultExportFormat,
    ResultExportReceipt,
    StagedResultExport,
    export_result,
    stage_result_export,
    verify_result_export,
)
from tarkov_optimizer_cli.result_repository import ResultRepository
from tarkov_optimizer_cli.result_service import ResultQueryService, verified_loadout_result_view
from tarkov_optimizer_cli.stored_loadout_hydrator import FrozenLoadoutOpen, StoredLoadoutHydrator

_DERIVED_SOURCES = frozenset({ResultSource.REPRICE, ResultSource.DERIVE, ResultSource.SUBSTITUTE})


class LoadoutResultFacade:
    """One explicit boundary for result persistence and immutable projections."""

    def __init__(
        self,
        loadouts: LoadoutResultRepository,
        queries: ResultQueryService,
        *,
        mapper: LoadoutResultMapper | None = None,
        hydrator: StoredLoadoutHydrator | None = None,
        presenter: LoadoutResultPresenter | None = None,
    ) -> None:
        self._loadouts = loadouts
        self._queries = queries
        self._mapper = mapper or LoadoutResultMapper()
        self._hydrator = hydrator or StoredLoadoutHydrator()
        self._presenter = presenter or LoadoutResultPresenter()

    @classmethod
    def from_database(cls, database: DatabaseManager) -> LoadoutResultFacade:
        loadouts = LoadoutResultRepository(database)
        queries = ResultQueryService(ResultRepository(database), loadouts)
        return cls(loadouts, queries)

    def save(self, request: LoadoutPersistenceRequest) -> FrozenLoadoutOpen:
        """Persist the complete result supplied by its producing command."""
        prepared = self._prepare(request)
        stored = self._loadouts.save(prepared.draft, idempotency_key=request.idempotency_key)
        if stored.result_id != prepared.result_id:
            raise data_error("loadout_identity_mismatch", "保存结果身份与规范身份不一致。")
        self._queries.show(stored.result_id)
        return self._hydrator.hydrate(stored, target_context=request.context)

    def save_and_export(
        self,
        request: LoadoutPersistenceRequest,
        exports: tuple[tuple[Path, ResultExportFormat], ...],
    ) -> tuple[FrozenLoadoutOpen, tuple[ResultExportReceipt, ...]]:
        """Publish DB state and new export files as one compensating transaction."""
        prepared = self._prepare(request)
        if request.idempotency_key is None:
            raise ValueError("save_and_export requires an idempotency key")
        idempotency_key = request.idempotency_key
        normalized_exports = tuple((target.resolve(strict=False), output_format) for target, output_format in exports)
        staged: list[StagedResultExport] = []
        receipts: list[ResultExportReceipt] = []
        with self._loadouts.database.write_session() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                prior_result_id = self._loadouts.idempotency_result_in_transaction(connection, idempotency_key)
                replay = self._loadouts.delivery_receipt_in_transaction(connection, idempotency_key)
                if replay is not None:
                    stored, receipts = self._replay_delivery(
                        connection,
                        replay,
                        prepared.result_id,
                        normalized_exports,
                    )
                else:
                    if prior_result_id is not None and normalized_exports:
                        raise _delivery_idempotency_conflict()
                    stored = self._loadouts.save_in_transaction(
                        connection,
                        prepared.draft,
                        idempotency_key=idempotency_key,
                    )
                    if stored.result_id != prepared.result_id:
                        raise data_error("loadout_identity_mismatch", "保存结果身份与规范身份不一致。")
                    view = verified_loadout_result_view(stored)
                    for target, output_format in normalized_exports:
                        staged.append(stage_result_export(view, target, output_format=output_format))
                    for artifact in staged:
                        receipts.append(artifact.publish())
                    self._loadouts.save_delivery_receipt_in_transaction(
                        connection,
                        idempotency_key,
                        stored.result_id,
                        tuple(
                            LoadoutDeliveryExportRecord(
                                receipt.format.value,
                                str(target),
                                receipt.sha256,
                                receipt.byte_count,
                            )
                            for (target, _), receipt in zip(normalized_exports, receipts, strict=True)
                        ),
                    )
                connection.commit()
            except BaseException:
                connection.rollback()
                for artifact in reversed(staged):
                    artifact.rollback()
                raise
            finally:
                for artifact in staged:
                    artifact.close()
        return (
            self._hydrator.hydrate(stored, target_context=request.context),
            tuple(receipts),
        )

    def _replay_delivery(
        self,
        connection: sqlite3.Connection,
        replay: StoredLoadoutDeliveryReceipt,
        expected_result_id: str,
        exports: tuple[tuple[Path, ResultExportFormat], ...],
    ) -> tuple[StoredLoadoutResult, list[ResultExportReceipt]]:
        expected_effects = tuple((output_format.value, str(target)) for target, output_format in exports)
        actual_effects = tuple((row.format, row.target_path) for row in replay.exports)
        if replay.result_id != expected_result_id or actual_effects != expected_effects:
            raise _delivery_idempotency_conflict()
        stored = self._loadouts.get_from_connection(connection, replay.result_id)
        if stored is None:
            raise data_error("loadout_delivery_result_missing", "Loadout 交付回执引用的结果不存在。")
        receipts = [
            ResultExportReceipt(
                replay.result_id,
                ResultExportFormat(row.format),
                Path(row.target_path).name,
                row.sha256,
                row.byte_count,
            )
            for row in replay.exports
        ]
        for (target, _), receipt in zip(exports, receipts, strict=True):
            verify_result_export(target, receipt)
        return stored, receipts

    def _prepare(self, request: LoadoutPersistenceRequest) -> PreparedLoadoutPublication:
        parent = None
        if request.source in _DERIVED_SOURCES:
            if request.parent_result_id is None:
                raise data_error("loadout_parent_required", "派生结果必须指定 parentResultId。")
            parent_stored = self._verified_stored(request.parent_result_id)
            parent = self._hydrator.hydrate(parent_stored, target_context=request.context).result.lifecycle
        return self._mapper.prepare(request, parent=parent)

    def open(self, result_id: str, *, target_context: ComputationContext) -> FrozenLoadoutOpen:
        """Open a verified frozen result and explicitly classify context staleness."""
        stored = self._verified_stored(result_id)
        return self._hydrator.hydrate(stored, target_context=target_context)

    def present(self, result_id: str) -> ResultPresentation:
        """Return human/JSON/Markdown projections from the same verified view."""
        return self._presenter.present(self._queries.show(result_id))

    def export(
        self,
        result_id: str,
        target: Path,
        *,
        output_format: ResultExportFormat,
    ) -> ResultExportReceipt:
        """Atomically export a verified saved result without overwriting a target."""
        return export_result(self._queries.show(result_id), target, output_format=output_format)

    def _verified_stored(self, result_id: str) -> StoredLoadoutResult:
        view = self._queries.show(result_id)
        if view.summary.module != "loadout":
            raise data_error("result_module_mismatch", "该结果不是 Loadout 结果。")
        stored = self._loadouts.get(result_id)
        if stored is None:  # pragma: no cover - query verification already established existence
            raise data_error("result_domain_missing", "Loadout 领域结果不存在。")
        return stored


def _delivery_idempotency_conflict() -> AppError:
    return AppError(
        "loadout_delivery_idempotency_conflict",
        "该幂等键已绑定到不同的 Loadout 交付副作用。",
        EXIT_CONFLICT,
    )


__all__ = ["LoadoutResultFacade"]
