from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.errors import AppError, validation_error
from tarkov_optimizer_cli.loadout_execution import (
    CancellationReason,
    ExecutionControl,
    MonotonicDeadline,
    NullProgressSink,
    ProgressSnapshot,
    StopToken,
)
from tarkov_optimizer_cli.loadout_model import LoadoutModelMode, ProductionLoadoutModel
from tarkov_optimizer_cli.loadout_ports import (
    ApplicationDiagnostic,
    DeliveryCandidate,
    FrozenJsonObject,
    LoadoutPortError,
    OperationModel,
    RevalidationOutcome,
    SolverStatus,
)
from tarkov_optimizer_cli.loadout_repository import (
    LoadoutResultDraft,
    LoadoutResultRepository,
    SensitivityPointRecord,
    SensitivityRunDraft,
    StoredLoadoutResult,
)
from tarkov_optimizer_cli.loadout_requests import (
    ExportFormat,
    ExportRequest,
    LoadoutCommand,
    OutputOptions,
    SaveRequest,
)
from tarkov_optimizer_cli.loadout_result_integration import (
    CanonicalLoadoutPersistenceProjector,
    LoadoutResultDeliveryAdapter,
    LoadoutResultPersistenceAdapter,
    RevalidatedSensitivitySelection,
    SensitivityResultPersistenceAdapter,
)
from tarkov_optimizer_cli.loadout_solver_adapter import ProductionSolverAdapter
from tarkov_optimizer_cli.loadout_solver_integration import (
    ProductionApplicationSolverAdapter,
    ProductionOperationModel,
    ProductionSolveKind,
)
from tarkov_optimizer_cli.loadout_solver_port import ProductionSolveConstraints, SensitivitySolvePoint
from tarkov_optimizer_cli.migrations import SCHEMA_VERSION
from tarkov_optimizer_cli.result_export import ResultExportReceipt, StagedResultExport
from tarkov_optimizer_cli.result_facade import LoadoutResultFacade
from tarkov_optimizer_cli.result_repository import ResultRepository
from tarkov_optimizer_cli.result_service import ResultQueryService


def _production_model() -> ProductionLoadoutModel:
    return ProductionLoadoutModel(
        schema_version=SCHEMA_VERSION,
        mode=LoadoutModelMode.FULL,
        catalog_revision_id="cat",
        root_item_id="gun",
        root_category_ids=("weapon",),
        root_ergonomics_milli=50_000,
        root_recoil_percentage_milli=0,
        root_conflicting_item_ids=(),
        root_conflicting_category_ids=(),
        root_conflicting_slot_ids=(),
        slots=(),
        candidates=(),
        baseline_instances=(),
        capacity_limits=(),
        candidate_complete=True,
        procurement_complete=True,
        incomplete_reasons=(),
    )


def test_production_solver_binds_to_application_port_without_forking_proof_state() -> None:
    operation = ProductionOperationModel(
        LoadoutCommand.OPTIMIZE,
        "context-id",
        FrozenJsonObject.from_mapping({"modelKind": "production"}),
        _production_model(),
        ProductionSolveKind.FULL,
        3_000,
        ProductionSolveConstraints(),
    )
    outcome = ProductionApplicationSolverAdapter(ProductionSolverAdapter()).solve(
        operation,
        deadline=MonotonicDeadline.start(10),
        stop_token=StopToken(),
        progress_sink=NullProgressSink(),
    )

    assert outcome.status is SolverStatus.OPTIMAL
    assert outcome.all_stages_optimal is True
    assert outcome.candidate_complete is True
    assert outcome.procurement_complete is True
    assert outcome.payload is not None
    assert outcome.payload.to_dict()["selectedItemIds"] == []

    with pytest.raises(LoadoutPortError, match="loadout_production_model_required"):
        ProductionApplicationSolverAdapter(ProductionSolverAdapter()).solve(
            OperationModel(LoadoutCommand.OPTIMIZE, "context-id", FrozenJsonObject()),
            deadline=ExecutionControl.start().deadline,
            stop_token=StopToken(),
            progress_sink=NullProgressSink(),
        )


class _ProgressCapture:
    def __init__(self) -> None:
        self.events: list[ProgressSnapshot] = []

    def emit(self, progress: ProgressSnapshot) -> None:
        self.events.append(progress)


def test_solver_bridge_covers_incremental_sensitivity_incomplete_and_cancelled_states() -> None:
    adapter = ProductionApplicationSolverAdapter(ProductionSolverAdapter())
    incremental = ProductionOperationModel(
        LoadoutCommand.PRESET,
        "context-id",
        FrozenJsonObject(),
        replace(_production_model(), mode=LoadoutModelMode.INCREMENTAL),
        ProductionSolveKind.INCREMENTAL,
        1_000,
        ProductionSolveConstraints(),
    )
    capture = _ProgressCapture()
    incremental_outcome = adapter.solve(
        incremental,
        deadline=MonotonicDeadline.start(10),
        stop_token=StopToken(),
        progress_sink=capture,
    )
    assert incremental_outcome.status is SolverStatus.OPTIMAL
    assert {row.message for row in capture.events} >= {"solver.model", "solver.proof"}

    sensitivity = ProductionOperationModel(
        LoadoutCommand.SENSITIVITY,
        "context-id",
        FrozenJsonObject(),
        _production_model(),
        ProductionSolveKind.SENSITIVITY_POINT,
        0,
        ProductionSolveConstraints(allow_joint_preset=True),
        SensitivitySolvePoint(2_000, 1_000, True),
    )
    assert (
        adapter.solve(
            sensitivity,
            deadline=MonotonicDeadline.start(10),
            stop_token=StopToken(),
            progress_sink=NullProgressSink(),
        ).status
        is SolverStatus.OPTIMAL
    )

    incomplete = replace(
        operation_for(LoadoutCommand.OPTIMIZE, ProductionSolveKind.FULL, _production_model()),
        production_model=replace(
            _production_model(),
            candidate_complete=False,
            procurement_complete=False,
            incomplete_reasons=("bounded_projection",),
        ),
    )
    feasible = adapter.solve(
        incomplete,
        deadline=MonotonicDeadline.start(10),
        stop_token=StopToken(),
        progress_sink=NullProgressSink(),
    )
    assert feasible.status is SolverStatus.FEASIBLE
    assert feasible.incomplete_reasons == (
        "candidate_set_incomplete",
        "procurement_set_incomplete",
        "solver_not_proven",
    )

    stop = StopToken()
    stop.request_stop(CancellationReason.EXPLICIT)
    cancelled = adapter.solve(
        operation_for(LoadoutCommand.OPTIMIZE, ProductionSolveKind.FULL, _production_model()),
        deadline=MonotonicDeadline.start(10),
        stop_token=stop,
        progress_sink=NullProgressSink(),
    )
    assert cancelled.status is SolverStatus.CANCELLED
    assert cancelled.payload is None


def operation_for(
    command: LoadoutCommand,
    kind: ProductionSolveKind,
    model: ProductionLoadoutModel,
) -> ProductionOperationModel:
    return ProductionOperationModel(
        command,
        "context-id",
        FrozenJsonObject(),
        model,
        kind,
        1_000,
        ProductionSolveConstraints(),
    )


@pytest.mark.parametrize(
    "factory",
    [
        lambda: operation_for(LoadoutCommand.PRESET, ProductionSolveKind.FULL, _production_model()),
        lambda: operation_for(
            LoadoutCommand.OPTIMIZE,
            ProductionSolveKind.INCREMENTAL,
            replace(_production_model(), mode=LoadoutModelMode.INCREMENTAL),
        ),
        lambda: operation_for(LoadoutCommand.OPTIMIZE, ProductionSolveKind.SENSITIVITY_POINT, _production_model()),
        lambda: ProductionOperationModel(
            LoadoutCommand.OPTIMIZE,
            "context-id",
            FrozenJsonObject(),
            _production_model(),
            ProductionSolveKind.FULL,
            True,
            ProductionSolveConstraints(),
        ),
    ],
)
def test_production_invocation_rejects_cross_command_or_invalid_shapes(factory: Callable[[], object]) -> None:
    with pytest.raises(ValueError):
        factory()


def _database(path: Path) -> DatabaseManager:
    manager = DatabaseManager(path)
    manager.initialize()
    with manager.write_session() as connection:
        connection.execute(
            "INSERT INTO catalog_revisions(revision_id,migration_legacy_hash,content_sha256,"
            "numeric_content_sha256,m2_eligible,source_label,created_at,active) "
            "VALUES ('cat','legacy','content','numeric',1,'fixture','2026-01-01',1)"
        )
        connection.execute(
            "INSERT INTO catalog_items(revision_id,item_id,content_sha256,source_path,raw_json,width,height,"
            "stack_max_size) VALUES ('cat','gun','gun-hash','gun.json','{}',1,1,1)"
        )
        connection.execute(
            "INSERT INTO economy_generations(generation_id,catalog_revision_id,mode,content_sha256,"
            "source_fetched_at,source_label,published_at,active) "
            "VALUES ('eco','cat','pve','eco-hash','2026-01-01','fixture','2026-01-01',1)"
        )
        connection.commit()
    return manager


def _context() -> ComputationContext:
    return ComputationContext(
        SCHEMA_VERSION,
        "pve",
        "cat",
        "eco",
        None,
        "loadout-v1",
        (("priceMode", "smart"),),
    )


def _candidate(*, score: int = 12, command: LoadoutCommand = LoadoutCommand.OPTIMIZE) -> DeliveryCandidate:
    context = _context()
    return DeliveryCandidate(
        command,
        SolverStatus.OPTIMAL,
        FrozenJsonObject.from_mapping({"snapshot": {"mode": "pve"}, "operation": {"rootItemId": "gun"}}),
        FrozenJsonObject.from_mapping(context.as_dict()),
        context.identity,
        FrozenJsonObject.from_mapping(
            {
                "score": score,
                "storage": {
                    "solutionId": "a" * 64,
                    "structureId": "structure-1",
                    "source": "optimize",
                    "budgetMaxRUB": 150,
                    "actualCostRUB": 100,
                    "completeTree": True,
                    "allowViolationSave": False,
                    "procurementBatches": [
                        {
                            "batchId": "route-gun",
                            "sourceKind": "route",
                            "quantity": 1,
                            "grossCostRUB": 100,
                            "recoveryRUB": 0,
                            "evidence": {"routeId": "cash"},
                        }
                    ],
                    "nodes": [
                        {
                            "instanceId": "1" * 64,
                            "itemId": "gun",
                            "pathKey": "root:gun",
                            "occurrence": 0,
                            "parentInstanceId": None,
                            "slotId": None,
                            "procurementBatchId": "route-gun",
                        }
                    ],
                },
            }
        ),
        False,
        (),
        25,
        ("verified",),
        (ApplicationDiagnostic("proof_complete"),),
    )


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda row: replace(row, command=LoadoutCommand.HEAD), "loadout_command_not_persistable"),
        (lambda row: replace(row, status=SolverStatus.INFEASIBLE), "loadout_status_not_persistable"),
        (lambda row: replace(row, partial=True), "loadout_incomplete_save_unsupported"),
        (lambda row: replace(row, incomplete_reasons=("not_proven",)), "loadout_incomplete_save_unsupported"),
        (lambda row: replace(row, context_identity="wrong"), "loadout_context_projection_mismatch"),
        (lambda row: replace(row, domain=FrozenJsonObject.from_mapping({"score": 1})), "loadout_storage_invalid"),
    ],
)
def test_persistence_projector_fails_closed_for_cross_branch_contract_drift(
    mutate: Callable[[DeliveryCandidate], DeliveryCandidate],
    code: str,
    tmp_path: Path,
) -> None:
    adapter = LoadoutResultPersistenceAdapter(LoadoutResultFacade.from_database(_database(tmp_path / "db.sqlite3")))
    with pytest.raises(LoadoutPortError, match=code):
        adapter.save(mutate(_candidate()), SaveRequest("fail-closed"))


def test_persistence_projector_rejects_source_and_context_parameter_tampering(tmp_path: Path) -> None:
    adapter = LoadoutResultPersistenceAdapter(LoadoutResultFacade.from_database(_database(tmp_path / "db.sqlite3")))
    payload = _candidate().domain.to_dict()
    storage = cast(dict[str, object], payload["storage"])
    storage["source"] = "reprice"
    with pytest.raises(LoadoutPortError, match="loadout_result_source_mismatch"):
        adapter.save(
            replace(_candidate(), domain=FrozenJsonObject.from_mapping(payload)),
            SaveRequest("bad-source"),
        )

    context = _context().as_dict()
    context["parameters"] = {"bad": []}
    with pytest.raises(LoadoutPortError, match="loadout_context_projection_invalid"):
        adapter.save(
            replace(_candidate(), context=FrozenJsonObject.from_mapping(context)),
            SaveRequest("bad-context"),
        )


def test_application_candidate_persists_reopens_and_enforces_idempotency(tmp_path: Path) -> None:
    manager = _database(tmp_path / "db.sqlite3")
    facade = LoadoutResultFacade.from_database(manager)
    adapter = LoadoutResultPersistenceAdapter(facade)

    first = adapter.save(_candidate(), SaveRequest("save-optimize-1"))
    repeated = adapter.save(_candidate(), SaveRequest("save-optimize-1"))

    assert first == repeated
    assert first.result_id is not None
    opened = facade.open(first.result_id, target_context=_context())
    assert opened.result.schema_version == 1
    assert opened.result.command is LoadoutCommand.OPTIMIZE
    assert opened.result.status is SolverStatus.OPTIMAL
    assert opened.result.domain["score"] == 12
    assert opened.result.diagnostics[0].code == "proof_complete"
    with manager.read_session() as connection:
        assert connection.execute("SELECT COUNT(*) FROM loadout_result_idempotency_keys").fetchone()[0] == 1

    with pytest.raises(AppError) as conflict:
        adapter.save(_candidate(score=13), SaveRequest("save-optimize-1"))
    assert conflict.value.code == "loadout_idempotency_conflict"

    with pytest.raises(LoadoutPortError, match="loadout_command_not_persistable"):
        adapter.save(_candidate(command=LoadoutCommand.HEAD), SaveRequest("save-head"))


def test_schema_v15_idempotency_rows_are_immutable(tmp_path: Path) -> None:
    manager = _database(tmp_path / "db.sqlite3")
    receipt = LoadoutResultPersistenceAdapter(LoadoutResultFacade.from_database(manager)).save(
        _candidate(), SaveRequest("immutable-key")
    )
    assert receipt.result_id is not None
    with (
        manager.write_session() as connection,
        pytest.raises(sqlite3.IntegrityError, match="loadout_result_idempotency_immutable"),
    ):
        connection.execute(
            "UPDATE loadout_result_idempotency_keys SET created_at='changed' WHERE idempotency_key='immutable-key'"
        )


def test_persistence_identity_excludes_output_effects_and_domain_round_trips(tmp_path: Path) -> None:
    manager = _database(tmp_path / "db.sqlite3")
    facade = LoadoutResultFacade.from_database(manager)
    adapter = LoadoutResultPersistenceAdapter(facade)
    original = _candidate()

    def with_output(key: str, target: str) -> DeliveryCandidate:
        request = original.request.to_dict()
        request["output"] = {
            "save": {"requested": True, "idempotencyKey": key},
            "exports": [{"format": "json", "target": target, "overwrite": False}],
        }
        return replace(original, request=FrozenJsonObject.from_mapping(request))

    first = adapter.save(with_output("key-a", "one.json"), SaveRequest("key-a"))
    second = adapter.save(with_output("key-b", "two.json"), SaveRequest("key-b"))

    assert first.result_id == second.result_id
    assert first.result_id is not None
    opened = facade.open(first.result_id, target_context=_context())
    assert FrozenJsonObject.from_mapping(opened.result.domain).to_dict() == original.domain.to_dict()
    output = cast(dict[str, object], opened.result.request["output"])
    save = cast(dict[str, object], output["save"])
    assert save["idempotencyKey"] == "key-a"

    elapsed_retry = adapter.save(replace(with_output("key-a", "one.json"), elapsed_ms=26), SaveRequest("key-a"))
    assert elapsed_retry.result_id == first.result_id


def test_delivery_save_and_exports_are_all_or_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manager = _database(tmp_path / "db.sqlite3")
    adapter = LoadoutResultDeliveryAdapter(LoadoutResultFacade.from_database(manager))
    json_target = tmp_path / "result.json"
    markdown_target = tmp_path / "result.md"
    output = OutputOptions(
        SaveRequest("atomic-success"),
        (
            ExportRequest(ExportFormat.JSON, str(json_target)),
            ExportRequest(ExportFormat.MARKDOWN, str(markdown_target)),
        ),
    )

    receipt = adapter.deliver(_candidate(), output)
    assert receipt.persistence.saved
    assert json_target.is_file() and markdown_target.is_file()
    assert {row.artifact_name for row in receipt.exports} == {"result.json", "result.md"}
    assert adapter.deliver(_candidate(), output) == receipt
    with (
        manager.write_session() as connection,
        pytest.raises(sqlite3.IntegrityError, match="loadout_delivery_receipt_immutable"),
    ):
        connection.execute("UPDATE loadout_delivery_receipts SET export_count=0 WHERE idempotency_key='atomic-success'")

    changed_target = tmp_path / "changed.json"
    with pytest.raises(AppError) as replay_conflict:
        adapter.deliver(
            _candidate(),
            OutputOptions(
                SaveRequest("atomic-success"),
                (ExportRequest(ExportFormat.JSON, str(changed_target)),),
            ),
        )
    assert replay_conflict.value.code == "loadout_delivery_idempotency_conflict"
    assert not changed_target.exists()

    json_receipt = next(row for row in receipt.exports if row.format is ExportFormat.JSON)
    json_target.write_bytes(b"x" * json_receipt.byte_count)
    with pytest.raises(AppError) as artifact_conflict:
        adapter.deliver(_candidate(), output)
    assert artifact_conflict.value.code == "loadout_delivery_artifact_conflict"

    failed_json = tmp_path / "failed.json"
    failed_markdown = tmp_path / "failed.md"
    failed_output = OutputOptions(
        SaveRequest("atomic-failure"),
        (
            ExportRequest(ExportFormat.JSON, str(failed_json)),
            ExportRequest(ExportFormat.MARKDOWN, str(failed_markdown)),
        ),
    )
    original_publish = StagedResultExport.publish
    calls = 0

    def fail_second(artifact: StagedResultExport) -> ResultExportReceipt:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise validation_error("injected_export_failure", "injected")
        return original_publish(artifact)

    monkeypatch.setattr(StagedResultExport, "publish", fail_second)
    with pytest.raises(AppError) as failure:
        adapter.deliver(_candidate(score=13), failed_output)
    assert failure.value.code == "injected_export_failure"

    assert not failed_json.exists() and not failed_markdown.exists()
    with manager.read_session() as connection:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM loadout_result_idempotency_keys WHERE idempotency_key='atomic-failure'"
            ).fetchone()[0]
            == 0
        )


def test_delivery_existing_target_rolls_back_database_publication(tmp_path: Path) -> None:
    manager = _database(tmp_path / "db.sqlite3")
    adapter = LoadoutResultDeliveryAdapter(LoadoutResultFacade.from_database(manager))
    target = tmp_path / "occupied.json"
    target.write_text("keep", encoding="utf-8")

    with pytest.raises(AppError) as failure:
        adapter.deliver(
            _candidate(score=14),
            OutputOptions(
                SaveRequest("occupied-target"),
                (ExportRequest(ExportFormat.JSON, str(target)),),
            ),
        )
    assert failure.value.code == "target_exists"

    assert target.read_text(encoding="utf-8") == "keep"
    with manager.read_session() as connection:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM loadout_result_idempotency_keys WHERE idempotency_key='occupied-target'"
            ).fetchone()[0]
            == 0
        )


def test_delivery_save_failure_publishes_no_export(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manager = _database(tmp_path / "db.sqlite3")
    repository = LoadoutResultRepository(manager)
    facade = LoadoutResultFacade(repository, ResultQueryService(ResultRepository(manager), repository))
    adapter = LoadoutResultDeliveryAdapter(facade)
    target = tmp_path / "never-published.json"

    def fail_save(
        _connection: sqlite3.Connection,
        _draft: LoadoutResultDraft,
        *,
        idempotency_key: str | None = None,
    ) -> StoredLoadoutResult:
        del idempotency_key
        raise validation_error("injected_save_failure", "injected")

    monkeypatch.setattr(repository, "save_in_transaction", fail_save)
    with pytest.raises(AppError) as failure:
        adapter.deliver(
            _candidate(score=15),
            OutputOptions(
                SaveRequest("save-failure"),
                (ExportRequest(ExportFormat.JSON, str(target)),),
            ),
        )
    assert failure.value.code == "injected_save_failure"
    assert not target.exists()


def test_delivery_adapter_fail_closed_edges_and_prior_save_binding(tmp_path: Path) -> None:
    manager = _database(tmp_path / "db.sqlite3")
    facade = LoadoutResultFacade.from_database(manager)
    delivery = LoadoutResultDeliveryAdapter(facade)

    assert not delivery.deliver(_candidate(), OutputOptions()).persistence.requested
    with pytest.raises(LoadoutPortError, match="loadout_delivery_input_invalid"):
        delivery.deliver(cast(DeliveryCandidate, object()), OutputOptions())

    LoadoutResultPersistenceAdapter(facade).save(_candidate(), SaveRequest("prior-save"))
    with pytest.raises(AppError) as conflict:
        delivery.deliver(
            _candidate(),
            OutputOptions(
                SaveRequest("prior-save"),
                (ExportRequest(ExportFormat.JSON, str(tmp_path / "late.json")),),
            ),
        )
    assert conflict.value.code == "loadout_delivery_idempotency_conflict"

    persistence = CanonicalLoadoutPersistenceProjector().project(_candidate(), SaveRequest("unused"))
    with pytest.raises(ValueError, match="requires an idempotency key"):
        facade.save_and_export(replace(persistence, idempotency_key=None), ())


def test_sensitivity_publication_requires_partial_authority_and_revalidated_points(tmp_path: Path) -> None:
    manager = _database(tmp_path / "db.sqlite3")
    facade = LoadoutResultFacade.from_database(manager)
    adapter = SensitivityResultPersistenceAdapter(LoadoutResultRepository(manager), facade)
    point = SensitivityPointRecord("budget", 0, "100", None, "infeasible", False, {"checked": True})
    draft = SensitivityRunDraft(_context(), {"axis": "budget"}, "partial", False, (point,))

    with pytest.raises(LoadoutPortError, match="loadout_partial_save_not_authorized"):
        adapter.save_run(
            draft,
            save_partial=False,
            independently_revalidated_points=(("budget", 0),),
        )
    with pytest.raises(LoadoutPortError, match="loadout_sensitivity_points_not_revalidated"):
        adapter.save_run(draft, save_partial=True, independently_revalidated_points=())
    with pytest.raises(LoadoutPortError, match="loadout_partial_save_requires_point"):
        adapter.save_run(
            replace(draft, points=()),
            save_partial=True,
            independently_revalidated_points=(),
        )
    with pytest.raises(LoadoutPortError, match="loadout_sensitivity_status_not_persistable"):
        adapter.save_run(
            replace(draft, status="cancelled"),
            save_partial=True,
            independently_revalidated_points=(("budget", 0),),
        )

    receipt = adapter.save_run(
        draft,
        save_partial=True,
        independently_revalidated_points=(("budget", 0),),
    )
    assert receipt.saved and receipt.result_id is not None

    selected = replace(
        _candidate(command=LoadoutCommand.SENSITIVITY),
        partial=True,
        incomplete_reasons=("deadline_exceeded",),
    )
    selected_point = SensitivityPointRecord("budget", 0, "100", "a" * 64, "optimal", True, {"checked": True})
    evidence = RevalidatedSensitivitySelection(
        selected_point,
        RevalidationOutcome(True, selected.context_identity),
    )
    with pytest.raises(ValueError, match="wrong type"):
        RevalidatedSensitivitySelection(cast(SensitivityPointRecord, object()), evidence.revalidation)
    with pytest.raises(LoadoutPortError, match="loadout_sensitivity_candidate_required"):
        adapter.save_selected_solution(
            _candidate(),
            SaveRequest("selected-wrong-command"),
            save_partial=True,
            evidence=evidence,
        )
    with pytest.raises(LoadoutPortError, match="loadout_sensitivity_revalidation_required"):
        adapter.save_selected_solution(
            selected,
            SaveRequest("selected-no-evidence"),
            save_partial=True,
            evidence=cast(RevalidatedSensitivitySelection, object()),
        )
    invalid_evidence = RevalidatedSensitivitySelection(
        selected_point,
        RevalidationOutcome(False, selected.context_identity),
    )
    with pytest.raises(LoadoutPortError, match="loadout_sensitivity_selection_not_revalidated"):
        adapter.save_selected_solution(
            selected,
            SaveRequest("selected-invalid-evidence"),
            save_partial=True,
            evidence=invalid_evidence,
        )
    mismatch_evidence = RevalidatedSensitivitySelection(
        replace(selected_point, solution_id="b" * 64),
        evidence.revalidation,
    )
    with pytest.raises(LoadoutPortError, match="loadout_sensitivity_selection_mismatch"):
        adapter.save_selected_solution(
            selected,
            SaveRequest("selected-mismatch"),
            save_partial=True,
            evidence=mismatch_evidence,
        )
    with pytest.raises(LoadoutPortError, match="loadout_partial_save_not_authorized"):
        adapter.save_selected_solution(
            selected,
            SaveRequest("selected-denied"),
            save_partial=False,
            evidence=evidence,
        )
    saved = adapter.save_selected_solution(
        selected,
        SaveRequest("selected-approved"),
        save_partial=True,
        evidence=evidence,
    )
    assert saved.saved and saved.result_id is not None
    opened = facade.open(saved.result_id, target_context=_context())
    selection = cast(dict[str, object], opened.result.domain["sensitivitySelection"])
    assert selection["independentlyRevalidated"] is True
    assert selection["sourcePartial"] is True
    assert "selected_from_partial_sensitivity" in opened.result.warnings
