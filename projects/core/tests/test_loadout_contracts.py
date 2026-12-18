from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import cast

import pytest

from tarkov_optimizer_cli.loadout_ports import (
    ApplicationDiagnostic,
    CanonicalResult,
    DeliveryCandidate,
    DeliveryReceipt,
    ExportReceipt,
    FrozenJsonObject,
    FrozenJsonValue,
    LoadoutPortError,
    OperationModel,
    PersistenceReceipt,
    PortErrorCategory,
    RevalidationOutcome,
    SolverOutcome,
    SolverStatus,
)
from tarkov_optimizer_cli.loadout_requests import (
    AttributeConstraint,
    ExportFormat,
    ExportRequest,
    FleaPriceBasis,
    HeadRequest,
    LoadoutCommand,
    LoadoutConstraints,
    OptimizeRequest,
    OptimizeSpec,
    OutputOptions,
    PresetSpec,
    RecoveryPolicy,
    SaveRequest,
    SensitivityAnalysis,
    SensitivityRequest,
    request_command,
)
from tarkov_optimizer_cli.loadout_snapshot import SnapshotCapabilityProfile, SnapshotSelector


def _json() -> FrozenJsonObject:
    return FrozenJsonObject.from_mapping({"ok": True})


@pytest.mark.parametrize(
    "factory",
    [
        lambda: FrozenJsonObject((("z", 1), ("a", 2))),
        lambda: FrozenJsonObject((("a", 1), ("a", 2))),
        lambda: FrozenJsonObject(((cast(str, 1), 1),)),
        lambda: FrozenJsonObject.from_mapping(cast(Mapping[str, object], [])),
        lambda: FrozenJsonObject.from_mapping(cast(dict[str, object], {cast(str, 1): "x"})),
        lambda: FrozenJsonObject.from_mapping({"number": float("nan")}),
        lambda: FrozenJsonObject.from_mapping({"unsupported": object()}),
        lambda: FrozenJsonObject((("bad", cast(FrozenJsonValue, [1])),)),
        lambda: ApplicationDiagnostic(" "),
        lambda: ApplicationDiagnostic("code", cast(FrozenJsonObject, {})),
        lambda: LoadoutPortError(cast(PortErrorCategory, "validation"), "code"),
        lambda: LoadoutPortError(PortErrorCategory.VALIDATION, " "),
        lambda: OperationModel(cast(LoadoutCommand, "optimize"), "context", _json()),
        lambda: OperationModel(LoadoutCommand.OPTIMIZE, " ", _json()),
        lambda: OperationModel(LoadoutCommand.OPTIMIZE, "context", cast(FrozenJsonObject, {})),
    ],
)
def test_json_diagnostic_and_model_contracts_fail_closed(factory: Callable[[], object]) -> None:
    with pytest.raises(ValueError):
        factory()


@pytest.mark.parametrize(
    "factory",
    [
        lambda: SolverOutcome(cast(SolverStatus, "OPTIMAL"), _json(), 1, True, True, True),
        lambda: SolverOutcome(SolverStatus.FEASIBLE, cast(FrozenJsonObject, {}), 1, False, True, True),
        lambda: SolverOutcome(SolverStatus.FEASIBLE, _json(), True, False, True, True),
        lambda: SolverOutcome(SolverStatus.FEASIBLE, _json(), float("inf"), False, True, True),
        lambda: SolverOutcome(SolverStatus.FEASIBLE, _json(), 1, cast(bool, 1), True, True),
        lambda: SolverOutcome(SolverStatus.FEASIBLE, None, 1, False, True, True),
        lambda: SolverOutcome(SolverStatus.OPTIMAL, _json(), 1, False, True, True),
        lambda: SolverOutcome(SolverStatus.CANCELLED, None, None, False, True, True, partial=True),
        lambda: SolverOutcome(
            SolverStatus.CANCELLED,
            _json(),
            None,
            False,
            True,
            True,
            partial=True,
            incomplete_reasons=(),
        ),
        lambda: SolverOutcome(
            SolverStatus.FEASIBLE,
            _json(),
            1,
            False,
            True,
            True,
            diagnostics=(cast(ApplicationDiagnostic, "bad"),),
        ),
    ],
)
def test_solver_outcome_contract_rejects_invalid_status_proof_or_payload(factory: Callable[[], object]) -> None:
    with pytest.raises(ValueError):
        factory()


@pytest.mark.parametrize(
    "factory",
    [
        lambda: CanonicalResult(" ", _json()),
        lambda: CanonicalResult("kind", cast(FrozenJsonObject, {})),
        lambda: CanonicalResult("kind", _json(), warnings=("dup", "dup")),
        lambda: CanonicalResult("kind", _json(), diagnostics=(cast(ApplicationDiagnostic, "bad"),)),
        lambda: RevalidationOutcome(cast(bool, 1), "context"),
        lambda: RevalidationOutcome(True, " "),
        lambda: RevalidationOutcome(True, "context", (cast(ApplicationDiagnostic, "bad"),)),
        lambda: DeliveryCandidate(
            cast(LoadoutCommand, "optimize"),
            SolverStatus.OPTIMAL,
            _json(),
            _json(),
            "context",
            _json(),
            False,
            (),
        ),
        lambda: DeliveryCandidate(
            LoadoutCommand.OPTIMIZE,
            SolverStatus.OPTIMAL,
            cast(FrozenJsonObject, {}),
            _json(),
            "context",
            _json(),
            False,
            (),
        ),
        lambda: DeliveryCandidate(
            LoadoutCommand.OPTIMIZE,
            SolverStatus.OPTIMAL,
            _json(),
            _json(),
            "context",
            _json(),
            cast(bool, 1),
            (),
        ),
    ],
)
def test_canonical_revalidation_and_delivery_candidate_contracts_fail_closed(
    factory: Callable[[], object],
) -> None:
    with pytest.raises(ValueError):
        factory()


@pytest.mark.parametrize(
    "factory",
    [
        lambda: PersistenceReceipt(cast(bool, 1), False),
        lambda: PersistenceReceipt(False, True, "result"),
        lambda: PersistenceReceipt(True, False, "result"),
        lambda: PersistenceReceipt(True, True, " "),
        lambda: PersistenceReceipt(False, False, parent_result_id=" "),
        lambda: ExportReceipt(cast(ExportFormat, "json"), "file", 1, "a" * 64),
        lambda: ExportReceipt(ExportFormat.JSON, " ", 1, "a" * 64),
        lambda: ExportReceipt(ExportFormat.JSON, "file", -1, "a" * 64),
        lambda: ExportReceipt(ExportFormat.JSON, "file", 1, "A" * 64),
        lambda: DeliveryReceipt(cast(PersistenceReceipt, object())),
        lambda: DeliveryReceipt(PersistenceReceipt(False, False), cast(tuple[ExportReceipt, ...], [])),
        lambda: DeliveryReceipt(PersistenceReceipt(False, False), (cast(ExportReceipt, "bad"),)),
    ],
)
def test_delivery_receipts_reject_inconsistent_or_untyped_evidence(factory: Callable[[], object]) -> None:
    with pytest.raises(ValueError):
        factory()


def test_valid_frozen_json_and_receipts_are_deterministic_and_detached() -> None:
    value = FrozenJsonObject.from_mapping({"b": [2, {"z": 3}], "a": 1.5})
    receipt = DeliveryReceipt(
        PersistenceReceipt(True, True, "result", "parent"),
        (
            ExportReceipt(ExportFormat.MARKDOWN, "b.md", 2, "b" * 64),
            ExportReceipt(ExportFormat.JSON, "a.json", 1, "a" * 64),
        ),
    )

    assert tuple(key for key, _ in value.items) == ("a", "b")
    assert value.to_dict() == {"a": 1.5, "b": [2, {"z": 3}]}
    assert tuple(row.artifact_name for row in receipt.exports) == ("a.json", "b.md")
    assert receipt.persistence.to_dict()["parentResultId"] == "parent"
    outcome = SolverOutcome(
        SolverStatus.FEASIBLE,
        _json(),
        1,
        False,
        True,
        True,
        diagnostics=(
            ApplicationDiagnostic("same", FrozenJsonObject.from_mapping({"value": "text"})),
            ApplicationDiagnostic("same", FrozenJsonObject.from_mapping({"value": 1})),
        ),
    )
    assert len(outcome.diagnostics) == 2


@pytest.mark.parametrize(
    "factory",
    [
        lambda: SaveRequest(" "),
        lambda: ExportRequest(cast(ExportFormat, "json"), "target"),
        lambda: ExportRequest(ExportFormat.JSON, " "),
        lambda: ExportRequest(ExportFormat.JSON, "bad\x00target"),
        lambda: OutputOptions(cast(SaveRequest, "bad")),
        lambda: OutputOptions(exports=cast(tuple[ExportRequest, ...], [])),
        lambda: OutputOptions(exports=(cast(ExportRequest, "bad"),)),
        lambda: OutputOptions(exports=(ExportRequest(ExportFormat.JSON, "result.json"),)),
        lambda: AttributeConstraint("attribute"),
        lambda: AttributeConstraint(" ", 0),
        lambda: AttributeConstraint("attribute", True),
        lambda: AttributeConstraint("attribute", 2, 1),
        lambda: LoadoutConstraints(budget_max_rub=-1),
        lambda: LoadoutConstraints(required_item_ids=("x",), excluded_item_ids=("x",)),
        lambda: LoadoutConstraints(required_category_ids=("x",), excluded_category_ids=("x",)),
        lambda: LoadoutConstraints(attribute_constraints=cast(tuple[AttributeConstraint, ...], [])),
        lambda: LoadoutConstraints(attribute_constraints=(cast(AttributeConstraint, "bad"),)),
        lambda: LoadoutConstraints(attribute_constraints=(AttributeConstraint("x", 0), AttributeConstraint("x", 1))),
        lambda: LoadoutConstraints(allow_unpriced=cast(bool, 1)),
        lambda: LoadoutConstraints(required_item_ids=cast(tuple[str, ...], [])),
        lambda: LoadoutConstraints(required_item_ids=("x", "x")),
    ],
)
def test_request_value_objects_reject_invalid_or_ambiguous_values(factory: Callable[[], object]) -> None:
    with pytest.raises(ValueError):
        factory()


@pytest.mark.parametrize(
    "factory",
    [
        lambda: OptimizeSpec(" "),
        lambda: OptimizeSpec("root", cast(LoadoutConstraints, object())),
        lambda: OptimizeSpec("root", recoil_weight_milli=True),
        lambda: OptimizeSpec("root", objective_version=" "),
        lambda: RecoveryPolicy(flea_resale_item_limit=-1),
        lambda: RecoveryPolicy(flea_price_basis=cast(FleaPriceBasis, "latest_market")),
        lambda: RecoveryPolicy(deduct_flea_fee=cast(bool, 1)),
        lambda: RecoveryPolicy(deduct_flea_fee=False),
        lambda: PresetSpec(" ", "preset"),
        lambda: PresetSpec("root", " "),
        lambda: PresetSpec("root", "preset", constraints=cast(LoadoutConstraints, object())),
        lambda: PresetSpec("root", "preset", recoil_weight_milli=-1),
        lambda: PresetSpec("root", "preset", locked_paths=("x", "x")),
        lambda: PresetSpec("root", "preset", recovery=cast(RecoveryPolicy, object())),
        lambda: PresetSpec("root", "preset", objective_version=" "),
        lambda: SensitivityAnalysis(budget_enabled=cast(bool, 1)),
        lambda: SensitivityAnalysis(budget_enabled=False, recoil_weight_enabled=False),
        lambda: SensitivityAnalysis(budget_boundary_count=0),
        lambda: SensitivityAnalysis(log_min_tenths=-49),
    ],
)
def test_operation_specs_reject_invalid_contract_values(factory: Callable[[], object]) -> None:
    with pytest.raises(ValueError):
        factory()


def test_request_union_rejects_wrong_nested_types_and_unknown_request() -> None:
    optimization = SnapshotSelector("pve", SnapshotCapabilityProfile.OPTIMIZATION)
    with pytest.raises(ValueError, match="snapshot"):
        OptimizeRequest(cast(SnapshotSelector, object()), OptimizeSpec("root"))
    with pytest.raises(ValueError, match="output"):
        OptimizeRequest(optimization, OptimizeSpec("root"), cast(OutputOptions, object()))
    with pytest.raises(ValueError, match="specification"):
        SensitivityRequest(optimization, cast(OptimizeSpec, object()))
    with pytest.raises(ValueError, match="analysis"):
        SensitivityRequest(optimization, OptimizeSpec("root"), cast(SensitivityAnalysis, object()))
    with pytest.raises(TypeError, match="unsupported"):
        request_command(cast(HeadRequest, object()))
