from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from pathlib import Path

import pytest

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.market_contracts import MarketAnalysis
from tarkov_optimizer_cli.market_results import (
    MarketExportFormat,
    MarketExportReceipt,
    MarketResultFacade,
    MarketResultRepository,
    MarketSaveReceipt,
    _decode_payload,
    export_market_analysis,
)
from tarkov_optimizer_cli.market_schema import install_market_schema_for_test
from tarkov_optimizer_cli.migrations import SCHEMA_VERSION


def _manager(tmp_path: Path) -> DatabaseManager:
    manager = DatabaseManager(tmp_path / "market-results.sqlite3")
    manager.initialize()
    with manager.write_session() as connection:
        connection.execute(
            "INSERT INTO catalog_revisions("
            "revision_id,migration_legacy_hash,source_manifest_hash,content_sha256,"
            "numeric_content_sha256,m2_eligible,source_label,created_at,active"
            ") VALUES ('cat-market','legacy',NULL,'content','numeric',1,'fixture','now',1)"
        )
        connection.execute(
            "INSERT INTO economy_generations("
            "generation_id,catalog_revision_id,mode,content_sha256,source_fetched_at,"
            "source_label,published_at,active"
            ") VALUES ('eco-market','cat-market','pve','hash','2026-10-05T00:00:00Z','fixture','now',1)"
        )
        connection.commit()
    return manager


def _analysis(*, marker: str = "fixture") -> MarketAnalysis:
    context = ComputationContext(
        SCHEMA_VERSION,
        "pve",
        "cat-market",
        "eco-market",
        None,
        "market-intelligence-v2",
        (("disabledItemsRevision", 0),),
    )
    return MarketAnalysis(
        "market_radar",
        "complete",
        {"mode": "pve", "marker": marker},
        (context,),
        {"mode": "pve", "rows": [], "rowCount": 0},
    )


def test_schema_fragment_is_unnumbered_and_saved_result_is_immutable_and_indexed(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    with manager.read_session() as connection:
        assert int(connection.execute("PRAGMA user_version").fetchone()[0]) == SCHEMA_VERSION

    repository = MarketResultRepository(manager)
    analysis = _analysis()
    first = repository.save(analysis, idempotency_key="save-1", created_at="2026-10-05T00:00:00Z")
    replay = repository.save(analysis, idempotency_key="save-1", created_at="2026-10-05T00:00:00Z")

    assert first.result_id == analysis.identity
    assert first.replayed is False
    assert replay.replayed is True
    stored = repository.get(first.result_id)
    assert stored is not None and stored["analysisId"] == analysis.identity
    with manager.read_session() as connection:
        index = connection.execute(
            "SELECT module,payload_json FROM platform_results WHERE result_id=?", (analysis.identity,)
        ).fetchone()
        assert index is not None and index["module"] == "market"
        assert json.loads(index["payload_json"]) == {"domainResultId": analysis.identity, "kind": "market"}
    with manager.write_session() as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute("UPDATE market_analyses SET created_at='changed' WHERE result_id=?", (analysis.identity,))
    with manager.write_session() as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute("DELETE FROM market_analysis_contexts WHERE result_id=?", (analysis.identity,))


def test_save_conflicts_missing_schema_and_invalid_result_ids_fail_closed(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    repository = MarketResultRepository(manager)
    repository.save(_analysis(), idempotency_key="same-key")

    with pytest.raises(AppError) as conflict:
        repository.save(_analysis(marker="different"), idempotency_key="same-key")
    assert conflict.value.code == "market_idempotency_conflict"
    with pytest.raises(AppError) as invalid:
        repository.get("BAD")
    assert invalid.value.code == "market_result_id_invalid"
    assert repository.get("f" * 64) is None

    plain = DatabaseManager(tmp_path / "plain.sqlite3")
    plain.initialize()
    with plain.write_session() as connection, connection:
        connection.execute("DROP TABLE market_analysis_contexts")
    with pytest.raises(AppError) as absent:
        MarketResultRepository(plain).save(_analysis(), idempotency_key="missing-schema")
    assert absent.value.code == "market_schema_incomplete"


def test_reader_rejects_platform_index_drift(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    analysis = _analysis()
    MarketResultRepository(manager).save(analysis, idempotency_key="save")
    with manager.write_session() as connection:
        connection.execute("DROP TRIGGER platform_results_immutable_update")
        connection.execute(
            "UPDATE platform_results SET payload_json='{}' WHERE result_id=?",
            (analysis.identity,),
        )
        connection.commit()

    with pytest.raises(AppError) as caught:
        MarketResultRepository(manager).get(analysis.identity)

    assert caught.value.code == "market_result_index_mismatch"


def test_explicit_exports_are_utf8_sealed_and_never_overwrite(tmp_path: Path) -> None:
    analysis = _analysis(marker="中文")
    json_path = tmp_path / "market.json"
    markdown_path = tmp_path / "market.md"

    json_receipt = export_market_analysis(analysis, json_path, output_format=MarketExportFormat.JSON)
    markdown_receipt = export_market_analysis(
        analysis,
        markdown_path,
        output_format=MarketExportFormat.MARKDOWN,
    )

    assert json_receipt.analysis_id == analysis.identity
    assert json_receipt.byte_count == len(json_path.read_bytes())
    assert json.loads(json_path.read_text(encoding="utf-8"))["request"]["marker"] == "中文"
    assert f"Analysis ID: `{analysis.identity}`" in markdown_path.read_text(encoding="utf-8")
    assert markdown_receipt.format is MarketExportFormat.MARKDOWN
    with pytest.raises(AppError) as exists:
        export_market_analysis(analysis, json_path, output_format=MarketExportFormat.JSON)
    assert exists.value.code == "target_exists"
    with pytest.raises(AppError) as suffix:
        export_market_analysis(analysis, tmp_path / "wrong.txt", output_format=MarketExportFormat.JSON)
    assert suffix.value.code == "market_export_suffix_mismatch"
    with pytest.raises(AppError) as parent:
        export_market_analysis(analysis, tmp_path / "missing" / "out.json", output_format=MarketExportFormat.JSON)
    assert parent.value.code == "market_export_parent_missing"


def test_delivery_rolls_back_database_and_files_when_second_publish_fails(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    analysis = _analysis()
    target = tmp_path / "duplicate.json"

    with pytest.raises(AppError) as caught:
        MarketResultFacade(manager).deliver(
            analysis,
            idempotency_key="atomic-save",
            exports=((MarketExportFormat.JSON, target), (MarketExportFormat.JSON, target)),
        )

    assert caught.value.code == "target_exists"
    assert not target.exists()
    assert MarketResultRepository(manager).get(analysis.identity) is None


def test_delivery_rolls_back_database_and_files_when_publish_is_interrupted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = _manager(tmp_path)
    analysis = _analysis()
    first_target = tmp_path / "first.json"
    second_target = tmp_path / "second.json"
    real_link = os.link
    publish_count = 0

    def interrupt_second_publish(source: Path, target: Path) -> None:
        nonlocal publish_count
        publish_count += 1
        if publish_count == 2:
            raise KeyboardInterrupt
        real_link(source, target)

    monkeypatch.setattr("tarkov_optimizer_cli.market_results.os.link", interrupt_second_publish)

    with pytest.raises(KeyboardInterrupt):
        MarketResultFacade(manager).deliver(
            analysis,
            idempotency_key="interrupted-save",
            exports=(
                (MarketExportFormat.JSON, first_target),
                (MarketExportFormat.JSON, second_target),
            ),
        )

    assert not first_target.exists()
    assert not second_target.exists()
    assert MarketResultRepository(manager).get(analysis.identity) is None


def test_delivery_supports_noop_export_only_and_save_plus_export(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    analysis = _analysis()
    facade = MarketResultFacade(manager)

    assert facade.deliver(analysis).to_dict() == {"save": None, "exports": []}
    export_only = facade.deliver(
        analysis,
        exports=((MarketExportFormat.JSON, tmp_path / "only.json"),),
    )
    assert export_only.save is None and len(export_only.exports) == 1
    combined = facade.deliver(
        analysis,
        idempotency_key="combined",
        exports=((MarketExportFormat.MARKDOWN, tmp_path / "combined.md"),),
        created_at="2026-10-05T00:00:00Z",
    )
    assert combined.save is not None and combined.save.replayed is False
    assert MarketResultRepository(manager).get(analysis.identity) is not None


def test_receipts_and_same_identity_with_new_key_are_deterministic(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    analysis = _analysis()
    repository = MarketResultRepository(manager)

    first = repository.save(analysis, idempotency_key="first")
    second = repository.save(analysis, idempotency_key="second")

    assert second.replayed is True
    assert MarketSaveReceipt(analysis.identity, analysis.identity, False).to_dict()["replayed"] is False
    export = MarketExportReceipt(analysis.identity, MarketExportFormat.JSON, "out.json", "a" * 64, 10)
    assert export.to_dict()["format"] == "json"
    assert first.result_id == second.result_id


def test_reader_rejects_each_payload_corruption_class(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    analysis = _analysis()
    repository = MarketResultRepository(manager)
    repository.save(analysis, idempotency_key="save")
    with manager.write_session() as connection:
        connection.execute("DROP TRIGGER market_analyses_no_update")
        connection.execute(
            "UPDATE market_analyses SET payload_sha256=? WHERE result_id=?",
            ("0" * 64, analysis.identity),
        )
        connection.commit()
    with pytest.raises(AppError) as seal:
        repository.get(analysis.identity)
    assert seal.value.code == "market_result_corrupt"

    for raw in ("{", "[]"):
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        with pytest.raises(AppError) as corrupt:
            _decode_payload(raw, digest)
        assert corrupt.value.code == "market_result_corrupt"

    payload = analysis.to_dict()
    payload["analysisId"] = "f" * 64
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    with manager.write_session() as connection:
        connection.execute(
            "UPDATE market_analyses SET payload_json=?,payload_sha256=? WHERE result_id=?",
            (raw, hashlib.sha256(raw.encode("utf-8")).hexdigest(), analysis.identity),
        )
        connection.commit()
    with pytest.raises(AppError) as identity:
        repository.get(analysis.identity)
    assert identity.value.code == "market_result_corrupt"


def test_export_validation_and_io_failures_are_structured(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    analysis = _analysis()
    with pytest.raises(AppError) as invalid_analysis:
        export_market_analysis(None, tmp_path / "bad.json", output_format=MarketExportFormat.JSON)  # type: ignore[arg-type]
    assert invalid_analysis.value.code == "market_export_analysis_invalid"
    with pytest.raises(AppError) as invalid_request:
        export_market_analysis(analysis, "bad.json", output_format=MarketExportFormat.JSON)  # type: ignore[arg-type]
    assert invalid_request.value.code == "market_export_request_invalid"

    monkeypatch.setattr(
        "tarkov_optimizer_cli.market_results.os.link", lambda *_args: (_ for _ in ()).throw(OSError("link"))
    )
    with pytest.raises(AppError) as link:
        export_market_analysis(analysis, tmp_path / "link.json", output_format=MarketExportFormat.JSON)
    assert link.value.code == "market_export_failed"

    monkeypatch.undo()
    monkeypatch.setattr(
        "tarkov_optimizer_cli.market_results.tempfile.mkstemp",
        lambda **_kwargs: (_ for _ in ()).throw(OSError("temp")),
    )
    with pytest.raises(AppError) as temporary:
        export_market_analysis(analysis, tmp_path / "temp.json", output_format=MarketExportFormat.JSON)
    assert temporary.value.code == "market_export_failed"


def test_blank_save_key_rolls_back_transaction(tmp_path: Path) -> None:
    manager = _manager(tmp_path)

    with pytest.raises(AppError) as caught:
        MarketResultRepository(manager).save(_analysis(), idempotency_key=" ")

    assert caught.value.code == "market_result_text_invalid"


def test_schema_test_installer_rejects_non_connection() -> None:
    with pytest.raises(TypeError, match=r"sqlite3\.Connection"):
        install_market_schema_for_test(object())  # type: ignore[arg-type]
