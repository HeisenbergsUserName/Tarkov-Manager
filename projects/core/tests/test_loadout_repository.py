from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier

import pytest

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.loadout_repository import (
    LoadoutNodeRecord,
    LoadoutResultDraft,
    LoadoutResultRepository,
    ProcurementBatchRecord,
    SensitivityPointRecord,
    SensitivityRunDraft,
)
from tarkov_optimizer_cli.migrations import SCHEMA_VERSION


def _database(path: Path) -> DatabaseManager:
    manager = DatabaseManager(path)
    manager.initialize()
    with manager.write_session() as connection:
        connection.execute(
            "INSERT INTO catalog_revisions(revision_id,migration_legacy_hash,content_sha256,"
            "numeric_content_sha256,m2_eligible,source_label,created_at,active) VALUES "
            "('cat','legacy','content','numeric',1,'fixture','2026-01-01',1)"
        )
        connection.execute(
            "INSERT INTO catalog_items(revision_id,item_id,content_sha256,source_path,raw_json,width,height,"
            "stack_max_size) VALUES ('cat','gun','gun-hash','gun.json','{}',1,1,1)"
        )
        connection.execute(
            "INSERT INTO catalog_items(revision_id,item_id,content_sha256,source_path,raw_json,width,height,"
            "stack_max_size) VALUES ('cat','mod','mod-hash','mod.json','{}',1,1,1)"
        )
        connection.execute(
            "INSERT INTO economy_generations(generation_id,catalog_revision_id,mode,content_sha256,"
            "source_fetched_at,source_label,published_at,active) VALUES "
            "('eco','cat','pve','eco-hash','2026-01-01','fixture','2026-01-01',1)"
        )
        connection.commit()
    return manager


def _context() -> ComputationContext:
    return ComputationContext(SCHEMA_VERSION, "pve", "cat", "eco", None, "loadout-v1", (("priceMode", "smart"),))


def _draft(*, valid: bool = True, violations: tuple[str, ...] = ()) -> LoadoutResultDraft:
    root_id = "1" * 64
    child_id = "2" * 64
    return LoadoutResultDraft(
        _context(),
        "a" * 64,
        {"rootItemId": "gun", "budgetRUB": 100},
        {"score": 12, "diagnostics": ["complete"]},
        (ProcurementBatchRecord("route-gun", "route", 1, 100, 0, {"routeId": "cash"}),),
        (
            LoadoutNodeRecord(root_id, "gun", "root:gun", 0, procurement_batch_id="route-gun"),
            LoadoutNodeRecord(child_id, "mod", "root:gun/0:slot:mod:0", 0, root_id, "slot"),
        ),
        valid,
        violations,
    )


def test_save_is_idempotent_and_round_trips_frozen_context_and_batches(tmp_path: Path) -> None:
    manager = _database(tmp_path / "db.sqlite3")
    repository = LoadoutResultRepository(manager, clock=lambda: "2026-01-01")

    first = repository.save(_draft())
    second = repository.save(_draft())

    assert first == second
    assert repository.result_identity(_draft()) == first.result_id
    assert first.result_id == second.result_id
    assert first.context == _context()
    assert first.batches[0].net_cost_rub == 100
    assert first.nodes[1].parent_instance_id == "1" * 64
    with pytest.raises(TypeError):
        first.payload["score"] = 99  # type: ignore[index]
    with manager.read_session() as connection:
        platform = connection.execute(
            "SELECT module,schema_version,parent_result_id,payload_json FROM platform_results WHERE result_id = ?",
            (first.result_id,),
        ).fetchone()
    assert (platform["module"], platform["schema_version"], platform["parent_result_id"]) == (
        "loadout",
        SCHEMA_VERSION,
        None,
    )
    assert json.loads(str(platform["payload_json"])) == {
        "domainResultId": first.result_id,
        "kind": "loadout",
    }


def test_input_order_and_json_key_order_do_not_change_result_identity(tmp_path: Path) -> None:
    repository = LoadoutResultRepository(_database(tmp_path / "db.sqlite3"))
    original = _draft()
    reordered = LoadoutResultDraft(
        original.context,
        original.solution_id,
        {"budgetRUB": 100, "rootItemId": "gun"},
        {"diagnostics": ["complete"], "score": 12},
        tuple(reversed(original.batches)),
        tuple(reversed(original.nodes)),
    )

    assert repository.save(original).result_id == repository.save(reordered).result_id


@pytest.mark.parametrize(
    ("draft", "code"),
    [
        (_draft(valid=True, violations=("budget_exceeded",)), "loadout_result_violations_invalid"),
        (_draft(valid=False), "loadout_result_violations_invalid"),
    ],
)
def test_validity_and_violation_codes_must_agree(tmp_path: Path, draft: LoadoutResultDraft, code: str) -> None:
    repository = LoadoutResultRepository(_database(tmp_path / "db.sqlite3"))
    with pytest.raises(AppError) as error:
        repository.save(draft)
    assert error.value.code == code


def test_missing_batch_parent_and_multiple_roots_fail_before_writing(tmp_path: Path) -> None:
    repository = LoadoutResultRepository(_database(tmp_path / "db.sqlite3"))
    base = _draft()
    missing_batch = LoadoutResultDraft(
        base.context,
        base.solution_id,
        base.request,
        base.payload,
        base.batches,
        (LoadoutNodeRecord("3" * 64, "gun", "root:gun", 0, procurement_batch_id="missing"),),
    )
    missing_parent = LoadoutResultDraft(
        base.context,
        base.solution_id,
        base.request,
        base.payload,
        base.batches,
        (LoadoutNodeRecord("3" * 64, "mod", "root:gun/child", 0, "4" * 64, "slot"),),
    )
    multiple_roots = LoadoutResultDraft(
        base.context,
        base.solution_id,
        base.request,
        base.payload,
        base.batches,
        (
            LoadoutNodeRecord("3" * 64, "gun", "root:gun", 0),
            LoadoutNodeRecord("4" * 64, "mod", "root:mod", 0),
        ),
    )

    expected = (
        (missing_batch, "loadout_node_batch_missing"),
        (missing_parent, "loadout_root_invalid"),
        (multiple_roots, "loadout_root_invalid"),
    )
    for draft, code in expected:
        with pytest.raises(AppError) as error:
            repository.save(draft)
        assert error.value.code == code


def test_tampered_payload_is_detected_on_read(tmp_path: Path) -> None:
    manager = _database(tmp_path / "db.sqlite3")
    repository = LoadoutResultRepository(manager)
    stored = repository.save(_draft())
    with sqlite3.connect(manager.path) as connection:
        connection.execute("DROP TRIGGER loadout_results_immutable_update")
        connection.execute("UPDATE loadout_results SET payload_json='{}' WHERE result_id=?", (stored.result_id,))

    with pytest.raises(AppError) as error:
        repository.get(stored.result_id)
    assert error.value.code == "loadout_result_corrupt"


def test_platform_result_and_domain_rows_publish_or_rollback_together(tmp_path: Path) -> None:
    manager = _database(tmp_path / "db.sqlite3")
    repository = LoadoutResultRepository(manager)
    bad = replace(
        _draft(),
        nodes=(LoadoutNodeRecord("3" * 64, "missing-item", "root:missing", 0),),
    )

    with pytest.raises(sqlite3.IntegrityError):
        repository.save(bad)

    with manager.read_session() as connection:
        assert connection.execute("SELECT COUNT(*) FROM platform_results").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM loadout_results").fetchone()[0] == 0


def test_tampered_platform_result_is_detected_on_read(tmp_path: Path) -> None:
    manager = _database(tmp_path / "db.sqlite3")
    repository = LoadoutResultRepository(manager)
    stored = repository.save(_draft())
    with manager.write_session() as connection:
        connection.execute("DROP TRIGGER platform_results_immutable_update")
        connection.execute("UPDATE platform_results SET payload_json='{}' WHERE result_id=?", (stored.result_id,))
        connection.commit()

    with pytest.raises(AppError) as error:
        repository.get(stored.result_id)
    assert error.value.code == "loadout_platform_result_corrupt"


def test_platform_result_is_immutable_after_atomic_publication(tmp_path: Path) -> None:
    manager = _database(tmp_path / "db.sqlite3")
    stored = LoadoutResultRepository(manager).save(_draft())

    with (
        manager.write_session() as connection,
        pytest.raises(sqlite3.IntegrityError, match="platform_result_immutable"),
    ):
        connection.execute("UPDATE platform_results SET payload_json='{}' WHERE result_id=?", (stored.result_id,))


def test_sealed_result_and_sensitivity_reject_late_child_inserts(tmp_path: Path) -> None:
    manager = _database(tmp_path / "db.sqlite3")
    repository = LoadoutResultRepository(manager)
    result = repository.save(_draft())
    sensitivity = repository.save_sensitivity(
        SensitivityRunDraft(
            _context(),
            {"axis": "budget"},
            "complete",
            True,
            (SensitivityPointRecord("budget", 0, "100", "a" * 64, "optimal", True, {}),),
        )
    )

    with sqlite3.connect(manager.path) as connection:
        with pytest.raises(sqlite3.IntegrityError, match="loadout_result_immutable"):
            connection.execute(
                "INSERT INTO loadout_procurement_batches VALUES (?,?,?,?,?,?,?,?)",
                (result.result_id, "late", "route", 1, 1, 0, 1, "{}"),
            )
        with pytest.raises(sqlite3.IntegrityError, match="loadout_sensitivity_immutable"):
            connection.execute(
                "INSERT INTO loadout_sensitivity_points VALUES (?,?,?,?,?,?,?,?)",
                (sensitivity.sensitivity_id, "budget", 1, "101", "a" * 64, "optimal", 1, "{}"),
            )


def test_repository_rejects_parent_plan_and_sensitivity_context_scope_mismatch(tmp_path: Path) -> None:
    manager = _database(tmp_path / "db.sqlite3")
    repository = LoadoutResultRepository(manager)
    parent = repository.save(_draft())
    with manager.write_session() as connection:
        connection.execute(
            "INSERT INTO economy_generations(generation_id,catalog_revision_id,mode,content_sha256,"
            "source_fetched_at,source_label,published_at,active) VALUES "
            "('eco-pvp','cat','pvp','eco-pvp-hash','2026-01-01','fixture','2026-01-01',1)"
        )
        connection.execute(
            "INSERT INTO loadout_plans(plan_id,mode,profile_revision_id,root_item_id,plan_kind,request_json,"
            "request_sha256,created_at,updated_at) VALUES ('plan-pvp','pvp',NULL,'gun','from_zero','{}',?,"
            "'2026-01-01','2026-01-01')",
            ("f" * 64,),
        )
        connection.commit()
    pvp_context = ComputationContext(SCHEMA_VERSION, "pvp", "cat", "eco-pvp", None, "loadout-v1", ())

    with pytest.raises(AppError) as parent_error:
        repository.save(replace(_draft(), context=pvp_context, parent_result_id=parent.result_id))
    assert parent_error.value.code == "loadout_parent_mode_mismatch"

    with pytest.raises(AppError) as plan_error:
        repository.save(replace(_draft(), plan_id="plan-pvp"))
    assert plan_error.value.code == "loadout_plan_scope_mismatch"

    mismatched_context = replace(_context(), rules_version="loadout-v2")
    with pytest.raises(AppError) as sensitivity_error:
        repository.save_sensitivity(
            SensitivityRunDraft(
                mismatched_context,
                {},
                "complete",
                True,
                (SensitivityPointRecord("budget", 0, "1", "a" * 64, "optimal", True, {}),),
                result_id=parent.result_id,
            )
        )
    assert sensitivity_error.value.code == "sensitivity_context_mismatch"


def test_standalone_sensitivity_rejects_profile_from_another_mode(tmp_path: Path) -> None:
    manager = _database(tmp_path / "db.sqlite3")
    repository = LoadoutResultRepository(manager)
    with manager.write_session() as connection:
        connection.execute(
            "INSERT INTO profile_profiles(profile_id,display_name,created_at) VALUES ('player','Fixture','now')"
        )
        connection.execute(
            "INSERT INTO profile_revisions(revision_id,profile_id,mode,content_sha256,player_level,flea_access,"
            "edition,created_at,active) VALUES ('pvp-profile','player','pvp','hash',1,0,'standard','now',1)"
        )
        connection.commit()
    context = replace(_context(), profile_revision="pvp-profile")

    with pytest.raises(AppError) as error:
        repository.save_sensitivity(
            SensitivityRunDraft(
                context,
                {},
                "complete",
                True,
                (SensitivityPointRecord("budget", 0, "1", "a" * 64, "optimal", True, {}),),
            )
        )

    assert error.value.code == "loadout_profile_scope_mismatch"


def test_unknown_result_and_invalid_hash_are_distinct(tmp_path: Path) -> None:
    repository = LoadoutResultRepository(_database(tmp_path / "db.sqlite3"))
    assert repository.get("0" * 64) is None
    with pytest.raises(AppError) as error:
        repository.get("not-a-hash")
    assert error.value.code == "loadout_hash_invalid"


def test_weight_tenths_round_trip_in_slider_order(tmp_path: Path) -> None:
    repository = LoadoutResultRepository(_database(tmp_path / "db.sqlite3"))
    points = tuple(
        SensitivityPointRecord("recoil_weight", i, f"{(i - 100) / 10:.1f}", "b" * 64, "optimal", True, {})
        for i in range(201)
    )
    draft = SensitivityRunDraft(_context(), {"axis": "weight"}, "complete", True, points)
    saved = repository.save_sensitivity(draft)
    assert saved.points == points
    assert repository.get_sensitivity(saved.sensitivity_id) == saved


def test_sensitivity_run_is_immutable_idempotent_and_preserves_repeated_solution_rows(tmp_path: Path) -> None:
    manager = _database(tmp_path / "db.sqlite3")
    repository = LoadoutResultRepository(manager, clock=lambda: "2026-01-02")
    points = (
        SensitivityPointRecord("budget", 0, "150000", "a" * 64, "optimal", True, {"costRUB": 100}),
        SensitivityPointRecord("budget", 1, "200000", "a" * 64, "optimal", True, {"costRUB": 100}),
        SensitivityPointRecord("budget", 2, "250000", None, "infeasible", False, {"reason": "capacity"}),
    )
    draft = SensitivityRunDraft(_context(), {"axis": "budget"}, "complete", True, points)

    first = repository.save_sensitivity(draft)
    second = repository.save_sensitivity(draft)

    assert first == second
    assert repository.sensitivity_identity(draft) == first.sensitivity_id
    assert [point.solution_id for point in first.points] == ["a" * 64, "a" * 64, None]
    assert first.boundaries_proven is True
    with pytest.raises(TypeError):
        first.points[0].data["costRUB"] = 200  # type: ignore[index]
    with manager.read_session() as connection:
        platform = connection.execute(
            "SELECT module,parent_result_id,payload_json FROM platform_results WHERE result_id = ?",
            (first.sensitivity_id,),
        ).fetchone()
    assert (platform["module"], platform["parent_result_id"]) == ("loadout_sensitivity", None)
    assert json.loads(str(platform["payload_json"])) == {
        "domainResultId": first.sensitivity_id,
        "kind": "loadout_sensitivity",
    }


@pytest.mark.parametrize("publication", ["result", "sensitivity"])
def test_publication_transaction_rechecks_snapshot_after_barrier_interleaving(
    tmp_path: Path,
    publication: str,
) -> None:
    manager = _database(tmp_path / f"{publication}.sqlite3")
    repository = LoadoutResultRepository(manager)
    with manager.write_session() as connection:
        connection.execute(
            "INSERT INTO economy_generations(generation_id,catalog_revision_id,mode,content_sha256,"
            "source_fetched_at,source_label,published_at,active) VALUES "
            "('eco-new','cat','pve','eco-new-hash','2026-01-02','fixture','2026-01-02',0)"
        )
        connection.commit()
    sensitivity = SensitivityRunDraft(
        _context(),
        {"axis": "budget"},
        "complete",
        True,
        (SensitivityPointRecord("budget", 0, "100", "a" * 64, "optimal", True, {}),),
    )
    barrier = Barrier(2)

    def publish_after_precheck() -> object:
        with manager.read_session() as connection:
            assert (
                connection.execute(
                    "SELECT generation_id FROM economy_generations WHERE mode='pve' AND active=1"
                ).fetchone()[0]
                == "eco"
            )
        barrier.wait()
        barrier.wait()
        return repository.save(_draft()) if publication == "result" else repository.save_sensitivity(sensitivity)

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(publish_after_precheck)
        barrier.wait()
        with manager.write_session() as connection:
            connection.execute("UPDATE economy_generations SET active=0 WHERE mode='pve'")
            connection.execute("UPDATE economy_generations SET active=1 WHERE generation_id='eco-new'")
            connection.commit()
        barrier.wait()
        with pytest.raises(AppError) as error:
            future.result()

    assert error.value.code == "loadout_snapshot_drift"
    with manager.read_session() as connection:
        assert connection.execute("SELECT COUNT(*) FROM loadout_results").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM loadout_sensitivity_runs").fetchone()[0] == 0


@pytest.mark.parametrize(
    ("draft", "code"),
    [
        (
            SensitivityRunDraft(
                _context(),
                {},
                "partial",
                True,
                (SensitivityPointRecord("budget", 0, "1", "a" * 64, "optimal", True, {}),),
            ),
            "sensitivity_boundaries_invalid",
        ),
        (
            SensitivityRunDraft(
                _context(),
                {},
                "complete",
                False,
                (SensitivityPointRecord("budget", 0, "1", "a" * 64, "feasible", True, {}),),
            ),
            "sensitivity_proof_incomplete",
        ),
        (
            SensitivityRunDraft(
                _context(),
                {},
                "partial",
                False,
                (SensitivityPointRecord("recoil_weight", 201, "10.1", None, "unknown", False, {}),),
            ),
            "loadout_integer_invalid",
        ),
        (
            SensitivityRunDraft(
                _context(),
                {},
                "partial",
                False,
                (SensitivityPointRecord("budget", 0, "1", None, "optimal", False, {}),),
            ),
            "sensitivity_solution_invalid",
        ),
    ],
)
def test_sensitivity_proof_and_partial_rules_fail_closed(tmp_path: Path, draft: SensitivityRunDraft, code: str) -> None:
    repository = LoadoutResultRepository(_database(tmp_path / "db.sqlite3"))
    with pytest.raises(AppError) as error:
        repository.save_sensitivity(draft)
    assert error.value.code == code
