from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType
from typing import cast

import pytest

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy import GameMode
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.loadout_lifecycle import OpenStatus, ResultSource
from tarkov_optimizer_cli.loadout_ports import ApplicationDiagnostic, SolverStatus
from tarkov_optimizer_cli.loadout_repository import (
    LoadoutNodeRecord,
    LoadoutResultRepository,
    ProcurementBatchRecord,
    StoredLoadoutResult,
)
from tarkov_optimizer_cli.loadout_requests import LoadoutCommand
from tarkov_optimizer_cli.loadout_result_mapper import LoadoutPersistenceRequest, LoadoutResultMapper
from tarkov_optimizer_cli.migrations import SCHEMA_VERSION
from tarkov_optimizer_cli.result_export import ResultExportFormat
from tarkov_optimizer_cli.result_facade import LoadoutResultFacade
from tarkov_optimizer_cli.result_repository import ResultRepository
from tarkov_optimizer_cli.result_service import ResultQueryService
from tarkov_optimizer_cli.stored_loadout_hydrator import StoredLoadoutHydrator


def _database(path: Path) -> DatabaseManager:
    manager = DatabaseManager(path)
    manager.initialize()
    with manager.write_session() as connection:
        connection.execute(
            "INSERT INTO catalog_revisions(revision_id,migration_legacy_hash,content_sha256,"
            "numeric_content_sha256,m2_eligible,source_label,created_at,active) VALUES "
            "('cat','legacy','content','numeric',1,'fixture','2026-01-01',1)"
        )
        for item_id in ("gun", "mod"):
            connection.execute(
                "INSERT INTO catalog_items(revision_id,item_id,content_sha256,source_path,raw_json,width,height,"
                "stack_max_size) VALUES ('cat',?,?,?,'{}',1,1,1)",
                (item_id, f"{item_id}-hash", f"{item_id}.json"),
            )
        for mode in ("pve", "pvp"):
            for generation in ("eco-1", "eco-2"):
                connection.execute(
                    "INSERT INTO economy_generations(generation_id,catalog_revision_id,mode,content_sha256,"
                    "source_fetched_at,source_label,published_at,active) VALUES "
                    "(?, 'cat', ?, ?, '2026-01-01', 'fixture', '2026-01-01', ?)",
                    (f"{generation}-{mode}", mode, f"{generation}-{mode}-hash", int(generation == "eco-1")),
                )
        connection.commit()
    return manager


def _context(*, mode: str = "pve", generation: str = "eco-1-pve", profile: str | None = None) -> ComputationContext:
    return ComputationContext(
        SCHEMA_VERSION,
        cast(GameMode, mode),
        "cat",
        generation,
        profile,
        "loadout-v1",
        (("priceMode", "smart"),),
    )


def _request(
    *,
    context: ComputationContext | None = None,
    source: ResultSource = ResultSource.OPTIMIZE,
    parent_result_id: str | None = None,
    structure_id: str = "structure-1",
    actual_cost_rub: int = 100,
    allow_violation_save: bool = False,
    plan_id: str | None = None,
) -> LoadoutPersistenceRequest:
    root_id = "1" * 64
    child_id = "2" * 64
    command = {
        ResultSource.REPRICE: LoadoutCommand.REPRICE,
        ResultSource.SUBSTITUTE: LoadoutCommand.SUBSTITUTE,
        ResultSource.DERIVE: LoadoutCommand.SUBSTITUTE,
    }.get(source, LoadoutCommand.OPTIMIZE)
    return LoadoutPersistenceRequest(
        command=command,
        status=SolverStatus.OPTIMAL,
        context=context or _context(),
        request={"rootItemId": "gun", "budgetRUB": 150},
        solution_id="a" * 64,
        structure_id=structure_id,
        domain={"score": 12, "selected": ["gun", "mod"]},
        batches=(ProcurementBatchRecord("route-gun", "route", 1, actual_cost_rub, 0, {"routeId": "cash"}),),
        nodes=(
            LoadoutNodeRecord(root_id, "gun", "root:gun", 0, procurement_batch_id="route-gun"),
            LoadoutNodeRecord(child_id, "mod", "root:gun/0:slot:mod:0", 0, root_id, "slot"),
        ),
        source=source,
        budget_max_rub=150,
        actual_cost_rub=actual_cost_rub,
        complete_tree=True,
        allow_violation_save=allow_violation_save,
        elapsed_ms=25,
        warnings=("second", "first", "first"),
        diagnostics=(ApplicationDiagnostic("proof_complete"),),
        plan_id=plan_id,
        parent_result_id=parent_result_id,
    )


def _facade(manager: DatabaseManager) -> LoadoutResultFacade:
    loadouts = LoadoutResultRepository(manager, clock=lambda: "2026-01-01T00:00:00+00:00")
    return LoadoutResultFacade(loadouts, ResultQueryService(ResultRepository(manager), loadouts))


def test_save_open_derive_present_and_export_one_frozen_result(tmp_path: Path) -> None:
    manager = _database(tmp_path / "db.sqlite3")
    facade = _facade(manager)
    initial_request = _request()
    original = facade.save(initial_request)
    repeated = facade.save(
        replace(
            initial_request,
            request={"budgetRUB": 150, "rootItemId": "gun"},
            domain={"selected": ["gun", "mod"], "score": 12},
            batches=tuple(reversed(initial_request.batches)),
            nodes=tuple(reversed(initial_request.nodes)),
            warnings=("first", "second"),
        )
    )

    assert original.result.persistence.result_id == repeated.result.persistence.result_id
    assert original.lifecycle_view.status is OpenStatus.CURRENT_VALID
    assert original.result.warnings == ("first", "second")
    mutable_attempt = cast(dict[str, object], original.result.domain)
    with pytest.raises(TypeError):
        mutable_attempt["score"] = 0

    newer = _context(generation="eco-2-pve")
    stale = facade.open(original.result.persistence.result_id, target_context=newer)
    assert stale.lifecycle_view.status is OpenStatus.STALE_READ_ONLY
    assert stale.lifecycle_view.requires_revalidation is True

    with manager.write_session() as connection:
        connection.execute("UPDATE economy_generations SET active=0 WHERE mode='pve'")
        connection.execute("UPDATE economy_generations SET active=1 WHERE generation_id='eco-2-pve'")
        connection.commit()

    child_request = replace(
        _request(
            context=newer,
            source=ResultSource.REPRICE,
            parent_result_id=original.result.persistence.result_id,
            actual_cost_rub=90,
        ),
        solution_id="b" * 64,
    )
    child = facade.save(child_request)
    assert child.result.persistence.parent_result_id == original.result.persistence.result_id
    assert child.result.lifecycle.structure_id == original.result.lifecycle.structure_id
    assert facade.open(original.result.persistence.result_id, target_context=_context()).result.domain["score"] == 12

    substitute = facade.save(
        replace(
            _request(
                context=newer,
                source=ResultSource.SUBSTITUTE,
                parent_result_id=child.result.persistence.result_id,
                structure_id="structure-2",
                actual_cost_rub=95,
            ),
            solution_id="c" * 64,
        )
    )
    assert substitute.result.persistence.parent_result_id == child.result.persistence.result_id
    assert substitute.result.lifecycle.structure_id == "structure-2"

    presentation = facade.present(child.result.persistence.result_id)
    projected = json.loads(presentation.json_text)
    assert projected["summary"]["resultId"] == child.result.persistence.result_id
    assert projected["result"]["payload"]["domain"]["score"] == 12
    assert child.result.persistence.result_id in presentation.human_text
    assert child.result.persistence.result_id in presentation.markdown_text

    target = tmp_path / "child.json"
    receipt = facade.export(child.result.persistence.result_id, target, output_format=ResultExportFormat.JSON)
    assert receipt.byte_count == len(target.read_bytes())
    assert json.loads(target.read_text(encoding="utf-8"))["summary"]["resultId"] == child.result.persistence.result_id


def test_manual_violation_policy_is_explicit_and_hydrates_invalid_read_only(tmp_path: Path) -> None:
    facade = _facade(_database(tmp_path / "db.sqlite3"))
    denied = _request(source=ResultSource.MANUAL_EDIT, actual_cost_rub=151)
    with pytest.raises(AppError) as error:
        facade.save(denied)
    assert error.value.code == "loadout_save_rejected"

    saved = facade.save(replace(denied, allow_violation_save=True))
    assert saved.lifecycle_view.status is OpenStatus.INVALID_READ_ONLY
    assert saved.result.lifecycle.valid is False
    assert saved.result.lifecycle.violation_codes == ("budget_exceeded",)
    assert saved.result.lifecycle.overage_rub == 1


def test_publish_rolls_back_index_domain_and_children_after_injected_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = _database(tmp_path / "db.sqlite3")
    facade = _facade(manager)

    def fail_nodes(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("injected after index and domain inserts")

    monkeypatch.setattr(LoadoutResultRepository, "_insert_nodes", staticmethod(fail_nodes))
    with pytest.raises(RuntimeError, match="injected"):
        facade.save(_request())

    with manager.read_session() as connection:
        assert connection.execute("SELECT COUNT(*) FROM platform_results").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM loadout_results").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM loadout_procurement_batches").fetchone()[0] == 0


def test_concurrent_publication_is_idempotent_and_keeps_one_index(tmp_path: Path) -> None:
    database_path = tmp_path / "db.sqlite3"
    _database(database_path)

    def publish() -> str:
        return _facade(DatabaseManager(database_path)).save(_request()).result.persistence.result_id

    with ThreadPoolExecutor(max_workers=2) as executor:
        result_ids = tuple(executor.map(lambda _: publish(), range(2)))

    assert result_ids[0] == result_ids[1]
    with DatabaseManager(database_path).read_session() as connection:
        assert connection.execute("SELECT COUNT(*) FROM platform_results").fetchone()[0] == 1
        assert connection.execute("SELECT COUNT(*) FROM loadout_results").fetchone()[0] == 1


def test_parent_profile_scope_and_plan_scope_fail_closed(tmp_path: Path) -> None:
    manager = _database(tmp_path / "db.sqlite3")
    with manager.write_session() as connection:
        connection.execute("INSERT INTO profile_profiles VALUES ('profile','Fixture','2026-01-01')")
        for revision in ("profile-1", "profile-2"):
            connection.execute(
                "INSERT INTO profile_revisions(revision_id,profile_id,mode,content_sha256,player_level,flea_access,"
                "created_at,active,edition) VALUES (?, 'profile', 'pve', ?, 15, 1, '2026-01-01', ?, NULL)",
                (revision, f"{revision}-hash", int(revision == "profile-2")),
            )
        connection.execute(
            "INSERT INTO loadout_plans VALUES "
            "('plan-1','pve','profile-1','gun','manual','{}',?,'2026-01-01','2026-01-01')",
            ("0" * 64,),
        )
        connection.commit()
    facade = _facade(manager)
    parent_context = _context(profile="profile-1")
    parent = facade.save(_request(context=parent_context, plan_id="plan-1"))

    mismatched_profile = _request(
        context=_context(profile="profile-2"),
        source=ResultSource.REPRICE,
        parent_result_id=parent.result.persistence.result_id,
    )
    with pytest.raises(AppError) as profile_error:
        facade.save(mismatched_profile)
    assert profile_error.value.code == "loadout_parent_profile_mismatch"

    with pytest.raises(AppError) as plan_error:
        facade.save(_request(context=_context(profile="profile-2"), plan_id="plan-1"))
    assert plan_error.value.code == "loadout_plan_scope_mismatch"


def test_tampered_seal_and_index_timestamp_are_detected(tmp_path: Path) -> None:
    manager = _database(tmp_path / "db.sqlite3")
    stored = _facade(manager).save(_request()).result
    result_id = stored.persistence.result_id
    with sqlite3.connect(manager.path) as connection:
        connection.execute("DROP TRIGGER loadout_result_seals_immutable_update")
        connection.execute("UPDATE loadout_result_seals SET sealed_at='tampered' WHERE result_id=?", (result_id,))

    with pytest.raises(AppError) as seal_error:
        LoadoutResultRepository(manager).get(result_id)
    assert seal_error.value.code == "loadout_result_seal_corrupt"

    second_manager = _database(tmp_path / "other.sqlite3")
    second = _facade(second_manager).save(_request()).result.persistence.result_id
    with second_manager.write_session() as connection:
        connection.execute("DROP TRIGGER platform_results_immutable_update")
        connection.execute("UPDATE platform_results SET created_at='tampered' WHERE result_id=?", (second,))
        connection.commit()
    with pytest.raises(AppError) as index_error:
        LoadoutResultRepository(second_manager).get(second)
    assert index_error.value.code == "loadout_platform_result_corrupt"


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda value: cast(LoadoutPersistenceRequest, object()), "loadout_persistence_request_invalid"),
        (lambda value: replace(value, context=cast(ComputationContext, object())), "loadout_context_invalid"),
        (lambda value: replace(value, source=cast(ResultSource, "bad")), "loadout_result_source_invalid"),
        (lambda value: replace(value, partial=True), "loadout_partial_save_unsupported"),
        (lambda value: replace(value, incomplete_reasons=("pending",)), "loadout_incomplete_save_unsupported"),
        (lambda value: replace(value, complete_tree=cast(bool, 1)), "loadout_save_flag_invalid"),
        (lambda value: replace(value, command=cast(LoadoutCommand, "bad")), "loadout_command_invalid"),
        (lambda value: replace(value, solution_id="bad"), "loadout_hash_invalid"),
        (lambda value: replace(value, actual_cost_rub=-1), "loadout_integer_invalid"),
        (lambda value: replace(value, domain={"bad": object()}), "loadout_json_invalid"),
        (lambda value: replace(value, domain=cast(Mapping[str, object], [])), "loadout_json_invalid"),
    ],
)
def test_mapper_rejects_incomplete_or_noncanonical_application_input(
    mutate: Callable[[LoadoutPersistenceRequest], LoadoutPersistenceRequest], code: str
) -> None:
    candidate = mutate(_request())
    with pytest.raises(AppError) as error:
        LoadoutResultMapper().prepare(candidate)
    assert error.value.code == code


def test_mapper_rejects_invalid_parent_and_derived_policies(tmp_path: Path) -> None:
    parent = _facade(_database(tmp_path / "db.sqlite3")).save(_request()).result.lifecycle
    mapper = LoadoutResultMapper()
    base = _request(source=ResultSource.REPRICE, parent_result_id=parent.result_id)
    cases = (
        (replace(_request(), parent_result_id=parent.result_id), None, "loadout_initial_parent_forbidden"),
        (base, None, "loadout_parent_required"),
        (replace(base, complete_tree=False), parent, "loadout_complete_tree_required"),
        (replace(base, allow_violation_save=True), parent, "loadout_derived_violation_forbidden"),
        (replace(base, budget_max_rub=149), parent, "loadout_parent_budget_mismatch"),
        (
            replace(base, context=_context(mode="pvp", generation="eco-1-pvp")),
            parent,
            "loadout_lifecycle_rejected",
        ),
        (replace(base, structure_id="changed"), parent, "loadout_lifecycle_rejected"),
    )
    for candidate, supplied_parent, code in cases:
        with pytest.raises(AppError) as error:
            mapper.prepare(candidate, parent=supplied_parent)
        assert error.value.code == code


def test_facade_requires_explicit_parent_and_from_database_builds_public_adapter(tmp_path: Path) -> None:
    manager = _database(tmp_path / "db.sqlite3")
    facade = LoadoutResultFacade.from_database(manager)
    saved = facade.save(replace(_request(), exports=({"format": "json", "sha256": "abc"},)))
    persistence = cast(dict[str, object], saved.to_dict()["persistence"])
    assert persistence["saved"] is True
    assert saved.result.to_dict()["exports"] == [{"format": "json", "sha256": "abc"}]

    with pytest.raises(AppError) as error:
        facade.save(_request(source=ResultSource.SUBSTITUTE))
    assert error.value.code == "loadout_parent_required"


def _thaw(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _thaw(child) for key, child in value.items()}
    if isinstance(value, tuple):
        return [_thaw(child) for child in value]
    return value


def _freeze_for_storage(value: object) -> object:
    if isinstance(value, dict):
        return MappingProxyType({str(key): _freeze_for_storage(child) for key, child in value.items()})
    if isinstance(value, list):
        return tuple(_freeze_for_storage(child) for child in value)
    return value


@pytest.fixture(scope="module")
def stored_application(tmp_path_factory: pytest.TempPathFactory) -> StoredLoadoutResult:
    manager = _database(tmp_path_factory.mktemp("stored-application") / "db.sqlite3")
    result_id = _facade(manager).save(_request()).result.persistence.result_id
    stored = LoadoutResultRepository(manager).get(result_id)
    assert stored is not None
    return stored


@pytest.mark.parametrize(
    ("path", "value", "code"),
    [
        (("contract",), "old", "loadout_application_contract_unsupported"),
        (("lifecycle", "source"), "unknown", "loadout_application_payload_corrupt"),
        (("lifecycle", "completeTree"), False, "loadout_application_payload_corrupt"),
        (("lifecycle", "allowViolationSave"), "yes", "loadout_application_payload_corrupt"),
        (("lifecycle", "overageRUB"), 1, "loadout_application_payload_corrupt"),
        (("networkRequested",), True, "loadout_application_payload_corrupt"),
        (("partial",), True, "loadout_application_payload_corrupt"),
        (("incompleteReasons",), ["pending"], "loadout_application_payload_corrupt"),
        (("warnings",), ["z", "a"], "loadout_application_payload_corrupt"),
        (("warnings",), [1], "loadout_application_payload_corrupt"),
        (("schemaVersion",), 14, "loadout_application_payload_corrupt"),
        (("diagnostics",), {}, "loadout_application_payload_corrupt"),
        (("exports",), {}, "loadout_application_payload_corrupt"),
        (("exports",), [1], "loadout_application_payload_corrupt"),
        (("command",), " ", "loadout_application_payload_corrupt"),
        (("elapsedMs",), True, "loadout_application_payload_corrupt"),
        (("lifecycle", "budgetMaxRUB"), -1, "loadout_application_payload_corrupt"),
    ],
)
def test_hydrator_fails_closed_for_tampered_application_payload(
    stored_application: StoredLoadoutResult, path: tuple[str, ...], value: object, code: str
) -> None:
    payload = cast(dict[str, object], _thaw(stored_application.payload))
    target = payload
    for key in path[:-1]:
        target = cast(dict[str, object], target[key])
    target[path[-1]] = value

    with pytest.raises(AppError) as error:
        StoredLoadoutHydrator().hydrate(
            replace(
                stored_application,
                payload=cast(Mapping[str, object], _freeze_for_storage(payload)),
            ),
            target_context=_context(),
        )
    assert error.value.code == code


def test_hydrator_rejects_invalid_arguments_and_revoked_manual_authorization(tmp_path: Path) -> None:
    manager = _database(tmp_path / "db.sqlite3")
    facade = _facade(manager)
    invalid = facade.save(
        replace(_request(source=ResultSource.MANUAL_EDIT, actual_cost_rub=151), allow_violation_save=True)
    )
    stored = LoadoutResultRepository(manager).get(invalid.result.persistence.result_id)
    assert stored is not None
    hydrator = StoredLoadoutHydrator()

    with pytest.raises(AppError) as stored_error:
        hydrator.hydrate(cast(StoredLoadoutResult, object()), target_context=_context())
    assert stored_error.value.code == "stored_loadout_invalid"
    with pytest.raises(AppError) as context_error:
        hydrator.hydrate(stored, target_context=cast(ComputationContext, object()))
    assert context_error.value.code == "loadout_target_context_invalid"

    payload = cast(dict[str, object], _thaw(stored.payload))
    cast(dict[str, object], payload["lifecycle"])["allowViolationSave"] = False
    with pytest.raises(AppError) as authorization_error:
        hydrator.hydrate(
            replace(stored, payload=cast(Mapping[str, object], _freeze_for_storage(payload))),
            target_context=_context(),
        )
    assert authorization_error.value.code == "loadout_application_payload_corrupt"
