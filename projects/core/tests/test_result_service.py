from __future__ import annotations

import json
from dataclasses import replace
from types import MappingProxyType
from typing import cast
from unittest.mock import Mock

import pytest

from tarkov_optimizer_cli.economy import GameMode
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.loadout_repository import (
    LoadoutNodeRecord,
    ProcurementBatchRecord,
    SensitivityPointRecord,
    StoredLoadoutResult,
    StoredSensitivityRun,
)
from tarkov_optimizer_cli.result_repository import PlatformResultIndex, ResultRepository
from tarkov_optimizer_cli.result_service import ResultQueryService


def _context(*, mode: str = "pve", profile: str | None = None) -> ComputationContext:
    return ComputationContext(
        12,
        cast(GameMode, mode),
        "catalog",
        f"economy-{mode}",
        profile,
        "loadout-v1",
        (("priceMode", "smart"),),
    )


def _index(
    result_id: str = "a" * 64,
    *,
    module: str = "loadout",
    parent_result_id: str | None = None,
    created_at: str = "2026-01-02",
) -> PlatformResultIndex:
    return PlatformResultIndex(
        result_id,
        module,
        12,
        parent_result_id,
        MappingProxyType({"domainResultId": result_id, "kind": module}),
        created_at,
    )


def _loadout(result_id: str = "a" * 64, *, created_at: str = "2026-01-02") -> StoredLoadoutResult:
    return StoredLoadoutResult(
        result_id,
        _context(),
        "b" * 64,
        MappingProxyType({"rootItemId": "gun"}),
        MappingProxyType({"diagnostics": ("complete",), "score": 12}),
        (ProcurementBatchRecord("cash", "route", 1, 100, 10, MappingProxyType({"merchant": "flea"})),),
        (LoadoutNodeRecord("c" * 64, "gun", "root:gun", 0, procurement_batch_id="cash"),),
        True,
        (),
        None,
        None,
        created_at,
    )


def _service(indexes: tuple[PlatformResultIndex, ...] = ()) -> tuple[ResultQueryService, Mock, Mock]:
    results = Mock(spec=ResultRepository)
    loadouts = Mock()
    results.list.return_value = indexes
    service = ResultQueryService(results, loadouts)
    return service, results, loadouts


def test_list_returns_stable_frozen_summaries_and_json_safe_copies() -> None:
    newest = _index("b" * 64, created_at="2026-01-03")
    oldest = _index("a" * 64, created_at="2026-01-02")
    service, results, loadouts = _service((newest, oldest))
    by_id = {
        newest.result_id: _loadout(newest.result_id, created_at=newest.created_at),
        oldest.result_id: _loadout(oldest.result_id, created_at=oldest.created_at),
    }
    loadouts.get.side_effect = by_id.get

    summaries = service.list(module="loadout", limit=2)

    assert [summary.result_id for summary in summaries] == ["b" * 64, "a" * 64]
    assert json.loads(json.dumps([value.to_dict() for value in summaries]))[0]["module"] == "loadout"
    results.list.assert_called_once_with(module="loadout", limit=2)
    with pytest.raises((AttributeError, TypeError)):
        summaries[0].module = "changed"  # type: ignore[misc]


def test_show_loadout_returns_complete_frozen_result_and_detached_json() -> None:
    index = _index()
    stored = _loadout()
    service, results, loadouts = _service()
    results.get.return_value = index
    loadouts.get.return_value = stored

    view = service.show(index.result_id)
    exported = view.to_dict()

    assert exported["summary"]["resultId"] == index.result_id  # type: ignore[index]
    assert exported["result"]["procurementBatches"][0]["netCostRUB"] == 90  # type: ignore[index]
    assert exported["result"]["context"]["parameters"] == {"priceMode": "smart"}  # type: ignore[index]
    json.dumps(exported, allow_nan=False)
    loadouts.get.assert_called_once_with(index.result_id)
    with pytest.raises(TypeError):
        view.result["valid"] = False  # type: ignore[index]
    with pytest.raises(TypeError):
        view.result["payload"]["score"] = 0  # type: ignore[index]
    exported["result"]["valid"] = False  # type: ignore[index]
    assert view.to_dict()["result"]["valid"] is True  # type: ignore[index]


def test_show_sensitivity_routes_to_complete_domain_result() -> None:
    parent_id = "f" * 64
    index = _index(module="loadout_sensitivity", parent_result_id=parent_id)
    stored = StoredSensitivityRun(
        index.result_id,
        _context(),
        MappingProxyType({"axis": "budget"}),
        "complete",
        True,
        (SensitivityPointRecord("budget", 0, "100", "b" * 64, "optimal", True, MappingProxyType({"score": 12})),),
        parent_id,
        "2026-01-02",
    )
    service, results, loadouts = _service()
    results.get.return_value = index
    loadouts.get_sensitivity.return_value = stored
    loadouts.get.return_value = _loadout(parent_id)

    exported = service.show(index.result_id).to_dict()

    assert exported["result"]["kind"] == "loadout_sensitivity"  # type: ignore[index]
    assert exported["result"]["points"][0]["proofStatus"] == "optimal"  # type: ignore[index]
    loadouts.get_sensitivity.assert_called_once_with(index.result_id)


def test_list_fails_closed_for_unknown_module_even_when_empty() -> None:
    service, results, _ = _service()

    with pytest.raises(AppError) as error:
        service.list(module="future_module")

    assert error.value.code == "result_module_unsupported"
    results.list.assert_not_called()


@pytest.mark.parametrize(
    ("parent", "code"),
    [
        (None, "result_parent_missing"),
        (replace(_loadout("f" * 64), context=_context(mode="pvp")), "result_parent_mode_mismatch"),
        (replace(_loadout("f" * 64), context=_context(profile="other")), "result_parent_profile_mismatch"),
        (replace(_loadout("f" * 64), parent_result_id="a" * 64), "result_parent_cycle"),
    ],
)
def test_show_loadout_fails_closed_for_broken_parent_chain(parent: StoredLoadoutResult | None, code: str) -> None:
    parent_id = "f" * 64
    index = _index(parent_result_id=parent_id)
    child = replace(_loadout(), parent_result_id=parent_id)
    service, results, loadouts = _service()
    results.get.return_value = index
    loadouts.get.side_effect = lambda result_id: child if result_id == child.result_id else parent

    with pytest.raises(AppError) as error:
        service.show(child.result_id)

    assert error.value.code == code


@pytest.mark.parametrize(
    ("parent", "code"),
    [
        (None, "result_parent_missing"),
        (replace(_loadout("f" * 64), context=_context(mode="pvp")), "result_parent_context_mismatch"),
    ],
)
def test_show_sensitivity_fails_closed_for_missing_or_mismatched_parent(
    parent: StoredLoadoutResult | None, code: str
) -> None:
    parent_id = "f" * 64
    index = _index(module="loadout_sensitivity", parent_result_id=parent_id)
    sensitivity = StoredSensitivityRun(index.result_id, _context(), {}, "complete", True, (), parent_id, "2026-01-02")
    service, results, loadouts = _service()
    results.get.return_value = index
    loadouts.get_sensitivity.return_value = sensitivity
    loadouts.get.return_value = parent

    with pytest.raises(AppError) as error:
        service.show(index.result_id)

    assert error.value.code == code


@pytest.mark.parametrize(
    ("index", "domain", "code"),
    [
        (None, None, "result_not_found"),
        (_index(module="future_module"), None, "result_module_unsupported"),
        (_index(), None, "result_domain_missing"),
        (
            replace(_index(), payload=MappingProxyType({"domainResultId": "f" * 64, "kind": "loadout"})),
            _loadout(),
            "result_index_mismatch",
        ),
        (_index(), _loadout("d" * 64), "result_index_mismatch"),
    ],
)
def test_show_fails_closed_for_missing_unknown_or_inconsistent_data(
    index: PlatformResultIndex | None,
    domain: StoredLoadoutResult | None,
    code: str,
) -> None:
    service, results, loadouts = _service()
    results.get.return_value = index
    loadouts.get.return_value = domain

    with pytest.raises(AppError) as error:
        service.show("a" * 64)

    assert error.value.code == code
