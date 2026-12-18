from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import MappingProxyType
from typing import cast

import pytest

from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.loadout_presenter import LoadoutResultPresenter
from tarkov_optimizer_cli.result_export import ResultExportFormat, export_result
from tarkov_optimizer_cli.result_service import ResultSummary, ResultView


def _view() -> ResultView:
    return ResultView(
        ResultSummary("a" * 64, "loadout", 12, None, "2026-01-01"),
        MappingProxyType({"kind": "loadout", "payload": MappingProxyType({"score": 5})}),
    )


@pytest.mark.parametrize(
    ("output_format", "name"),
    [(ResultExportFormat.JSON, "result.json"), (ResultExportFormat.MARKDOWN, "result.md")],
)
def test_export_is_complete_deterministic_and_does_not_mutate_view(
    tmp_path: Path, output_format: ResultExportFormat, name: str
) -> None:
    view = _view()
    target = tmp_path / name

    receipt = export_result(view, target, output_format=output_format)
    content = target.read_bytes()

    assert receipt.result_id == "a" * 64
    assert receipt.file_name == name
    assert receipt.byte_count == len(content)
    assert receipt.sha256 == hashlib.sha256(content).hexdigest()
    assert receipt.to_dict()["fileName"] == name
    assert dict(cast(Mapping[str, object], view.result["payload"])) == {"score": 5}
    if output_format is ResultExportFormat.JSON:
        assert json.loads(content)["result"]["payload"] == {"score": 5}
    else:
        assert b"Frozen domain result" in content
        assert b'"score": 5' in content


def test_existing_target_is_never_overwritten(tmp_path: Path) -> None:
    target = tmp_path / "result.json"
    target.write_text("keep", encoding="utf-8")

    with pytest.raises(AppError) as error:
        export_result(_view(), target, output_format=ResultExportFormat.JSON)

    assert error.value.code == "target_exists"
    assert target.read_text(encoding="utf-8") == "keep"
    assert list(tmp_path.glob("*.tmp")) == []


def test_concurrent_export_creates_exactly_one_complete_target(tmp_path: Path) -> None:
    target = tmp_path / "result.json"

    def attempt() -> str:
        try:
            export_result(_view(), target, output_format=ResultExportFormat.JSON)
        except AppError as error:
            return error.code
        return "saved"

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = tuple(executor.map(lambda _: attempt(), range(2)))

    assert sorted(outcomes) == ["saved", "target_exists"]
    assert json.loads(target.read_text(encoding="utf-8"))["summary"]["resultId"] == "a" * 64
    assert list(tmp_path.glob(".result.json.*.tmp")) == []


@pytest.mark.parametrize(
    ("target_name", "output_format", "code"),
    [
        ("result.md", ResultExportFormat.JSON, "result_export_suffix_mismatch"),
        ("result.json", cast(ResultExportFormat, "json"), "result_export_format_invalid"),
    ],
)
def test_invalid_export_contract_is_rejected(
    tmp_path: Path, target_name: str, output_format: ResultExportFormat, code: str
) -> None:
    with pytest.raises(AppError) as error:
        export_result(_view(), tmp_path / target_name, output_format=output_format)
    assert error.value.code == code


def test_missing_parent_and_unverified_view_are_rejected(tmp_path: Path) -> None:
    with pytest.raises(AppError) as parent_error:
        export_result(_view(), tmp_path / "missing" / "result.json", output_format=ResultExportFormat.JSON)
    assert parent_error.value.code == "result_export_parent_missing"

    with pytest.raises(AppError) as view_error:
        export_result(cast(ResultView, object()), tmp_path / "result.json", output_format=ResultExportFormat.JSON)
    assert view_error.value.code == "result_export_view_invalid"

    with pytest.raises(AppError) as target_error:
        export_result(_view(), cast(Path, "result.json"), output_format=ResultExportFormat.JSON)
    assert target_error.value.code == "result_export_target_invalid"

    with pytest.raises(AppError) as presenter_error:
        LoadoutResultPresenter().present(cast(ResultView, object()))
    assert presenter_error.value.code == "result_presenter_view_invalid"


def test_filesystem_failure_removes_temporary_and_leaves_no_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "result.json"

    def fail_link(_source: Path | str, _target: Path | str) -> None:
        raise OSError("injected")

    monkeypatch.setattr(os, "link", fail_link)
    with pytest.raises(AppError) as error:
        export_result(_view(), target, output_format=ResultExportFormat.JSON)

    assert error.value.code == "result_export_failed"
    assert not target.exists()
    assert list(tmp_path.glob(".result.json.*.tmp")) == []
