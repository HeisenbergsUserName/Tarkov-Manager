from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast

import pytest

import tarkov_optimizer_cli.loadout_lifecycle_adapters as lifecycle_adapters
import tarkov_optimizer_cli.loadout_optimize_service as optimize_service
from tarkov_optimizer_cli.economy_evidence import PublishedEconomyEvidence, PublishedPriceHistoryPoint
from tarkov_optimizer_cli.errors import AppError
from tarkov_optimizer_cli.loadout_execution import (
    CancellationReason,
    ExecutionControl,
    MonotonicDeadline,
    NullProgressSink,
    StopToken,
)
from tarkov_optimizer_cli.loadout_lifecycle_adapters import (
    ProductionSensitivitySolverAdapter,
    UnroutedCanonicalizer,
    UnroutedModelBuilder,
    UnroutedRevalidator,
    UnroutedSolver,
    UnroutedValidator,
    _best_bound,
    _int,
    _mapping,
    _optional_int,
    _optional_signed_int,
    _required_category_groups,
    _root_item_id,
    _solve_required_categories,
    _strings,
)
from tarkov_optimizer_cli.loadout_model import (
    BaselineModelInstance,
    CapacityLimit,
    CapacityUse,
    LoadoutModelMode,
    ProcurementChoice,
    ProcurementSourceKind,
    ProductionLoadoutModel,
    ProjectedItemProcurement,
)
from tarkov_optimizer_cli.loadout_optimize_service import (
    OptimizeOperationModel,
    _boolean,
    _root_adjusted_invocation,
    _validated_proof,
    _with_root_solution,
)
from tarkov_optimizer_cli.loadout_ports import (
    CanonicalResult,
    FrozenJsonObject,
    LoadoutPortError,
    OperationModel,
    SolverOutcome,
    SolverStatus,
)
from tarkov_optimizer_cli.loadout_production import (
    ProductionBaseline,
    _capacity_usage,
    _flea_recovery,
    _materialize_batches,
    _prune_equivalent_preset_batches,
    _robust_24h_mean,
    _sequence,
    _solver_paths,
    _text,
    _utc,
    _with_joint_preset_choices,
    build_tree_from_records,
    integer,
    mapping,
    optional_integer,
    optional_signed_integer,
    selected_complete_route,
    selected_route,
    strings,
)
from tarkov_optimizer_cli.loadout_production import (
    _capacity_limits as production_capacity_limits,
)
from tarkov_optimizer_cli.loadout_production import (
    _reachable_item_ids as production_reachable_item_ids,
)
from tarkov_optimizer_cli.loadout_production import (
    _selection_available as production_selection_available,
)
from tarkov_optimizer_cli.loadout_production import (
    _selection_routes as production_selection_routes,
)
from tarkov_optimizer_cli.loadout_repository import LoadoutNodeRecord
from tarkov_optimizer_cli.loadout_requests import (
    AttributeConstraint,
    FleaPriceBasis,
    LoadoutApplicationRequest,
    LoadoutCommand,
    LoadoutConstraints,
    OptimizeRequest,
    OptimizeSpec,
    PresetSpec,
    RecoveryPolicy,
    RootProcurementPolicy,
)
from tarkov_optimizer_cli.loadout_snapshot import FrozenLoadoutSnapshot, SnapshotCapabilityProfile, SnapshotSelector
from tarkov_optimizer_cli.loadout_solver_adapter import ProductionSolverAdapter
from tarkov_optimizer_cli.loadout_solver_integration import (
    ProductionApplicationSolverAdapter,
    ProductionOperationModel,
    ProductionSolveKind,
    _application_outcome,
)
from tarkov_optimizer_cli.loadout_solver_port import (
    ProductionSolveConstraints,
    ProductionSolveResult,
    SensitivitySolvePoint,
)
from tarkov_optimizer_cli.loadout_tree import InstallationInstance, ScaledAttributes
from tarkov_optimizer_cli.loadout_validation import ProjectedCatalogItem


def _history_row(
    price: int | None,
    observed_at: datetime,
    *,
    offer_count: int | None = 10,
    item_id: str = "part-a",
    source: str = "flea",
) -> SimpleNamespace:
    return SimpleNamespace(
        item_id=item_id,
        source=source,
        unit_price_rub=price,
        observed_at=observed_at.isoformat().replace("+00:00", "Z"),
        offer_count=offer_count,
    )


def _history_evidence(rows: list[SimpleNamespace]) -> PublishedEconomyEvidence:
    points = tuple(
        PublishedPriceHistoryPoint(row.item_id, row.source, row.observed_at, row.unit_price_rub, None, row.offer_count)
        for row in rows
    )
    return PublishedEconomyEvidence("example", "fixture", "pve", "2026-09-29T00:00:00Z", (), points, ())


def _snapshot_with_history(
    rows: list[SimpleNamespace], *, fetched_at: str = "2026-09-29T00:00:00Z"
) -> FrozenLoadoutSnapshot:
    value = SimpleNamespace(
        source_fetched_at=fetched_at,
        economy=SimpleNamespace(evidence=_history_evidence(rows)),
    )
    return cast(FrozenLoadoutSnapshot, value)


def test_robust_24h_mean_filters_one_thin_outlier_and_rounds_hand_calculated_mean() -> None:
    as_of = datetime(2026, 9, 29, tzinfo=UTC)
    rows = [_history_row(10_000 + index * 10, as_of - timedelta(hours=8 - index)) for index in range(8)]
    rows.insert(4, _history_row(100_000, as_of - timedelta(hours=4, minutes=30), offer_count=1))
    gross, reason = _robust_24h_mean(_snapshot_with_history(rows), "part-a")
    assert (gross, reason) == (10_035, None)

    ignored = [
        _history_row(10_000, as_of, item_id="other"),
        _history_row(10_000, as_of, source="trader_cash"),
        _history_row(None, as_of),
        _history_row(0, as_of),
        SimpleNamespace(
            item_id="part-a",
            source="flea",
            unit_price_rub=10_000,
            observed_at="invalid",
            offer_count=10,
        ),
        _history_row(10_000, as_of - timedelta(hours=25)),
    ]
    assert _robust_24h_mean(_snapshot_with_history([*ignored, *rows]), "part-a") == (10_035, None)


@pytest.mark.parametrize(
    ("snapshot", "expected"),
    [
        (_snapshot_with_history([]), (None, "robust_24h_samples_missing")),
        (_snapshot_with_history([], fetched_at="not-a-time"), (None, "flea_snapshot_time_invalid")),
        (
            _snapshot_with_history([_history_row(10_000, datetime(2026, 9, 28, 23, tzinfo=UTC))]),
            (None, "robust_24h_retained_samples_low"),
        ),
        (
            _snapshot_with_history(
                [
                    _history_row(10_000, datetime(2026, 9, 28, 8, tzinfo=UTC) + timedelta(minutes=index))
                    for index in range(8)
                ]
            ),
            (None, "robust_24h_latest_sample_stale"),
        ),
        (
            _snapshot_with_history(
                [
                    _history_row(
                        10_000,
                        datetime(2026, 9, 28, 20, tzinfo=UTC) + timedelta(minutes=index),
                        offer_count=10 if index < 5 else None,
                    )
                    for index in range(8)
                ]
            ),
            (None, "robust_24h_depth_coverage_low"),
        ),
    ],
)
def test_robust_24h_mean_reports_stable_missing_evidence_reasons(
    snapshot: FrozenLoadoutSnapshot,
    expected: tuple[int | None, str | None],
) -> None:
    assert _robust_24h_mean(snapshot, "part-a") == expected


def _flea_snapshot(
    quote: SimpleNamespace | None,
    fees: tuple[SimpleNamespace, ...] = (),
) -> FrozenLoadoutSnapshot:
    economy = SimpleNamespace(
        graph=SimpleNamespace(flea_quotes=() if quote is None else (quote,)),
        evidence=_history_evidence([]),
        project_fee_evidence=lambda item_id, count: fees,
    )
    return cast(FrozenLoadoutSnapshot, SimpleNamespace(economy=economy, source_fetched_at="2026-09-29T00:00:00Z"))


def _changed(value: SimpleNamespace, **changes: object) -> SimpleNamespace:
    return SimpleNamespace(**{**vars(value), **changes})


def _latest_spec(limit: int = 1) -> PresetSpec:
    return PresetSpec(
        "gun",
        "preset",
        recovery=RecoveryPolicy(limit, FleaPriceBasis.LATEST_MARKET),
    )


def test_flea_recovery_fails_closed_for_limit_quote_listing_and_price_boundaries() -> None:
    quote = SimpleNamespace(
        item_id="part-a",
        no_flea=False,
        missing_reason=None,
        last_low_price_rub=12_000,
    )
    assert _flea_recovery(_flea_snapshot(quote), "part-a", _latest_spec(0)) == (
        None,
        None,
        False,
        "flea_limit_zero",
    )
    assert _flea_recovery(_flea_snapshot(None), "part-a", _latest_spec())[-1] == "flea_quote_missing"
    assert _flea_recovery(_flea_snapshot(_changed(quote, no_flea=True)), "part-a", _latest_spec())[-1] == "no_flea"
    assert (
        _flea_recovery(_flea_snapshot(_changed(quote, missing_reason="flea_disabled")), "part-a", _latest_spec())[-1]
        == "flea_disabled"
    )
    assert (
        _flea_recovery(_flea_snapshot(_changed(quote, last_low_price_rub=0)), "part-a", _latest_spec())[-1]
        == "latest_market_missing"
    )


def test_flea_recovery_uses_exact_fee_then_versioned_basis_and_rejects_bad_fee() -> None:
    quote = SimpleNamespace(
        item_id="part-a",
        no_flea=False,
        missing_reason=None,
        last_low_price_rub=12_000,
    )
    exact = SimpleNamespace(
        sell_price_rub=12_000,
        fee_rub=600,
        missing_reason=None,
        base_price_rub=5_000,
        formula_version=1,
    )
    assert _flea_recovery(_flea_snapshot(quote, (exact,)), "part-a", _latest_spec()) == (
        12_000,
        600,
        True,
        None,
    )
    spec = _latest_spec()
    discounted = replace(
        spec, recovery=replace(spec.recovery, intelligence_center_level=3, hideout_management_level=51)
    )
    assert _flea_recovery(_flea_snapshot(quote, (exact,)), "part-a", discounted)[1] == 330
    assert _flea_recovery(_flea_snapshot(quote), "part-a", discounted, catalog_base=12_000)[1] == 396
    basis = _changed(exact, sell_price_rub=11_000, fee_rub=None)
    gross, fee, eligible, reason = _flea_recovery(_flea_snapshot(quote, (basis,)), "part-a", _latest_spec())
    assert gross == 12_000 and fee is not None and eligible and reason is None
    assert _flea_recovery(_flea_snapshot(quote), "part-a", _latest_spec())[-1] == "flea_fee_evidence_missing"
    excessive = _changed(exact, fee_rub=12_001)
    assert _flea_recovery(_flea_snapshot(quote, (excessive,)), "part-a", _latest_spec())[-1] == ("flea_fee_unavailable")


@pytest.mark.parametrize(
    "action",
    [
        lambda: mapping([], "value"),
        lambda: strings([1], "value"),
        lambda: integer(True, "value"),
        lambda: integer(-1, "value"),
        lambda: optional_signed_integer(False, "value"),
        lambda: _sequence({}, "value"),
        lambda: _sequence([{"ok": 1}, {1: "bad"}], "value"),
        lambda: _capacity_usage({}),
        lambda: _capacity_usage([{"capacityId": "cap", "units": 1}, {"capacityId": "cap", "units": 2}]),
        lambda: _text(" bad ", "value"),
        lambda: _utc("2026-09-29T00:00:00"),
    ],
)
def test_production_projection_decoders_reject_ambiguous_shapes(action: Any) -> None:
    with pytest.raises(ValueError):
        action()
    assert optional_integer(None, "value") is None
    assert optional_signed_integer(None, "value") is None


def test_production_projection_decoders_accept_canonical_shapes() -> None:
    assert mapping({"value": 1}, "value") == {"value": 1}
    assert strings(["a", "b"], "value") == ("a", "b")
    assert integer(0, "value") == 0
    assert optional_integer(1, "value") == 1
    assert optional_signed_integer(-1, "value") == -1
    assert _sequence([{"value": 1}], "value") == ({"value": 1},)
    assert _capacity_usage([{"capacityId": "cap", "units": 2}]) == (("cap", 2),)
    assert _text("value", "value") == "value"
    assert _utc("2026-09-29T00:00:00Z") == datetime(2026, 9, 29, tzinfo=UTC)


def test_route_helpers_require_one_complete_frozen_route() -> None:
    unavailable = SimpleNamespace(route_id="missing", available=False, complete=True, cost_rub=1)
    selection = SimpleNamespace(best=unavailable, alternatives=(), diagnostics=(), optimality="proven")
    assert selected_complete_route(cast(Any, selection)) is None
    with pytest.raises(ValueError, match="absent"):
        selected_route(cast(Any, selection), "other")


def _baseline(instances: tuple[BaselineModelInstance, ...], *, complete: bool = True) -> ProductionBaseline:
    return cast(
        ProductionBaseline,
        SimpleNamespace(
            hydrated=SimpleNamespace(preset_id="preset"),
            instances=instances,
            direct_proof_complete=complete,
            direct_purchase_rub=100 if complete else None,
            direct_capacity_usage=(),
            direct_route_id="preset-route" if complete else None,
        ),
    )


def test_joint_preset_projection_prunes_same_cost_subsets_without_changing_route_choices() -> None:
    instances = (
        BaselineModelInstance("instance-a", "root/a", "part-a", 0),
        BaselineModelInstance("instance-b", "root/b", "part-b", 0),
    )
    route = ProcurementChoice(
        "route-a",
        "route-batch-a",
        ProcurementSourceKind.ROUTE,
        "route-a",
        "route-instance-a",
        80,
    )
    procurement = (
        ProjectedItemProcurement("part-a", (route,), True),
        ProjectedItemProcurement("part-b", (), True),
    )
    projected = _with_joint_preset_choices(procurement, _baseline(instances))
    assert route in projected[0].choices
    preset_batches = {
        choice.batch_id
        for row in projected
        for choice in row.choices
        if choice.source_kind is ProcurementSourceKind.DEFAULT_PRESET
    }
    assert len(preset_batches) == 1
    assert _with_joint_preset_choices(procurement, _baseline(instances, complete=False)) == procurement
    assert _prune_equivalent_preset_batches(procurement) == procurement

    too_many = tuple(
        BaselineModelInstance(f"instance-{index}", f"root/{index}", f"part-{index}", 0) for index in range(17)
    )
    with pytest.raises(AppError) as raised:
        _with_joint_preset_choices(procurement, _baseline(too_many))
    assert raised.value.code == "loadout_joint_preset_instance_limit"


def _materialization_snapshot() -> FrozenLoadoutSnapshot:
    return cast(FrozenLoadoutSnapshot, SimpleNamespace(context_identity="context", economy=SimpleNamespace()))


def _preset_solution(batch: dict[str, object]) -> tuple[dict[str, object], tuple[dict[str, object], ...]]:
    selection = {
        "path": "root/mod",
        "itemId": "part-a",
        "procurementBatchId": batch["batchId"],
        "suppliedInstanceId": "supply-a",
        "reuseInstanceId": None,
    }
    return {"procurementBatches": [batch], "purchaseCostRUB": 1}, (selection,)


def test_default_preset_batch_materialization_reconstructs_gross_recovery_and_proof() -> None:
    batch = {
        "batchId": "preset-batch",
        "sourceKind": "default_preset",
        "sourceId": "preset",
        "costRUB": 60,
        "capacityUsage": [],
    }
    solution, selections = _preset_solution(batch)
    instances = cast(
        dict[str, InstallationInstance],
        {"part-a": SimpleNamespace(path="root/mod")},
    )
    batches, references, proofs, records, unknown = _materialize_batches(
        _materialization_snapshot(),
        solution,
        selections,
        instances,
        baseline=_baseline((BaselineModelInstance("instance-a", "root/mod", "part-a", 0),)),
    )
    assert not unknown
    assert batches[0].purchase_cost_rub == 100
    assert batches[0].eligible_recovery_rub == 40
    assert references[0].path == "root/mod"
    assert proofs[0].procurement_proof_complete is True
    assert records[0].source_kind == "default_preset"


@pytest.mark.parametrize(
    "batch",
    [
        {
            "batchId": "preset-batch",
            "sourceKind": "default_preset",
            "sourceId": "other",
            "costRUB": 60,
            "capacityUsage": [],
        },
        {
            "batchId": "preset-batch",
            "sourceKind": "default_preset",
            "sourceId": "preset",
            "costRUB": 60,
            "capacityUsage": [{"capacityId": "cap", "units": 1}],
        },
        {
            "batchId": "preset-batch",
            "sourceKind": "default_preset",
            "sourceId": "preset",
            "costRUB": 101,
            "capacityUsage": [],
        },
        {
            "batchId": "preset-batch",
            "sourceKind": "unsupported",
            "sourceId": "preset",
            "costRUB": 60,
            "capacityUsage": [],
        },
    ],
)
def test_batch_materialization_rejects_unbound_capacity_negative_recovery_and_source(
    batch: dict[str, object],
) -> None:
    solution, selections = _preset_solution(batch)
    instances = cast(
        dict[str, InstallationInstance],
        {"part-a": SimpleNamespace(path="root/mod")},
    )
    with pytest.raises(ValueError):
        _materialize_batches(
            _materialization_snapshot(),
            solution,
            selections,
            instances,
            baseline=_baseline((BaselineModelInstance("instance-a", "root/mod", "part-a", 0),)),
        )


def test_batch_materialization_rejects_unreferenced_mixed_item_and_missing_references() -> None:
    instances = cast(
        dict[str, InstallationInstance],
        {
            "part-a": SimpleNamespace(path="root/a"),
            "part-b": SimpleNamespace(path="root/b"),
        },
    )
    with pytest.raises(ValueError, match="unreferenced"):
        _materialize_batches(
            _materialization_snapshot(),
            {
                "procurementBatches": [
                    {
                        "batchId": "unused",
                        "sourceKind": "route",
                        "sourceId": "route",
                        "costRUB": 1,
                        "capacityUsage": [],
                    }
                ],
                "purchaseCostRUB": None,
            },
            (),
            instances,
            baseline=None,
        )

    mixed = (
        {
            "path": "root/a",
            "itemId": "part-a",
            "procurementBatchId": "batch",
            "suppliedInstanceId": "supply-a",
            "reuseInstanceId": None,
        },
        {
            "path": "root/b",
            "itemId": "part-b",
            "procurementBatchId": "batch",
            "suppliedInstanceId": "supply-b",
            "reuseInstanceId": None,
        },
    )
    with pytest.raises(ValueError, match="one item"):
        _materialize_batches(
            _materialization_snapshot(),
            {
                "procurementBatches": [
                    {
                        "batchId": "batch",
                        "sourceKind": "route",
                        "sourceId": "route",
                        "costRUB": 1,
                        "capacityUsage": [],
                    }
                ],
                "purchaseCostRUB": 1,
            },
            mixed,
            instances,
            baseline=None,
        )

    incomplete: dict[str, object] = {
        "batchId": "batch",
        "sourceKind": "route",
        "sourceId": "route",
        "costRUB": None,
        "capacityUsage": [],
    }
    solution, selections = _preset_solution(incomplete)
    solution["purchaseCostRUB"] = None
    with pytest.raises(ValueError, match="invalid unpriced route"):
        _materialize_batches(_materialization_snapshot(), solution, selections, instances, baseline=None)
    solution["procurementBatches"] = []
    solution["purchaseCostRUB"] = 1
    with pytest.raises(ValueError, match="requires one procurement reference"):
        _materialize_batches(_materialization_snapshot(), solution, selections, instances, baseline=None)


def test_build_tree_from_records_rejects_empty_multiple_roots_and_orphan_parent() -> None:
    snapshot = cast(
        FrozenLoadoutSnapshot,
        SimpleNamespace(
            catalog=SimpleNamespace(
                projection=SimpleNamespace(
                    items=(
                        SimpleNamespace(item_id="gun", attributes=()),
                        SimpleNamespace(item_id="part-a", attributes=()),
                    )
                )
            )
        ),
    )
    with pytest.raises(ValueError, match="no nodes"):
        build_tree_from_records(snapshot, "gun", ())
    with pytest.raises(ValueError, match="root"):
        build_tree_from_records(
            snapshot,
            "gun",
            (
                LoadoutNodeRecord("root-a", "gun", "gun", 0, None, None, None),
                LoadoutNodeRecord("root-b", "part-a", "part-a", 0, None, None, None),
            ),
        )
    with pytest.raises(ValueError, match="parent"):
        build_tree_from_records(
            snapshot,
            "gun",
            (
                LoadoutNodeRecord("root", "gun", "gun", 0, None, None, None),
                LoadoutNodeRecord("part", "part-a", "gun/mod:part-a@0", 0, "missing", "mod", None),
            ),
        )


def test_lifecycle_private_decoders_and_unrouted_bindings_fail_closed() -> None:
    with pytest.raises(LoadoutPortError):
        UnroutedValidator().validate(cast(LoadoutApplicationRequest, object()))
    with pytest.raises(LoadoutPortError):
        UnroutedModelBuilder().build(cast(LoadoutApplicationRequest, object()), cast(FrozenLoadoutSnapshot, object()))
    with pytest.raises(LoadoutPortError):
        UnroutedSolver().solve(
            cast(OperationModel, object()),
            deadline=MonotonicDeadline.start(10),
            stop_token=StopToken(),
            progress_sink=NullProgressSink(),
        )
    with pytest.raises(LoadoutPortError):
        UnroutedCanonicalizer().build(
            cast(LoadoutApplicationRequest, object()),
            cast(FrozenLoadoutSnapshot, object()),
            SolverOutcome(SolverStatus.INFEASIBLE, None, None, True, True, True),
        )
    with pytest.raises(LoadoutPortError):
        UnroutedRevalidator().revalidate(
            cast(LoadoutApplicationRequest, object()),
            cast(FrozenLoadoutSnapshot, object()),
            CanonicalResult("test", FrozenJsonObject()),
        )

    assert _required_category_groups([["b", "a"]]) == (("a", "b"),)
    assert _optional_int(None) is None
    assert _optional_signed_int(-1) == -1
    for action in (
        lambda: _required_category_groups({}),
        lambda: _required_category_groups([["a", "a"]]),
        lambda: _required_category_groups([[1]]),
        lambda: _mapping([], "value"),
        lambda: _strings([1], "value"),
        lambda: _int(True, "value"),
        lambda: _optional_int(-1),
        lambda: _best_bound(1.5),
        lambda: _root_item_id(()),
    ):
        with pytest.raises((ValueError, LoadoutPortError)):
            action()


def test_unused_execution_control_constructor_remains_typed() -> None:
    control = ExecutionControl(MonotonicDeadline.start(10), StopToken(), NullProgressSink())
    assert control.poll().requested is False
    with pytest.raises(ValueError):
        _root_item_id(
            (
                LoadoutNodeRecord("a", "a", "a", 0, None, None, None),
                LoadoutNodeRecord("b", "b", "b", 0, None, None, None),
            )
        )


def _empty_production_model(mode: LoadoutModelMode = LoadoutModelMode.FULL) -> ProductionLoadoutModel:
    return ProductionLoadoutModel(
        schema_version=16,
        mode=mode,
        catalog_revision_id="catalog",
        root_item_id="gun",
        root_category_ids=(),
        root_ergonomics_milli=0,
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


def _operation(
    command: LoadoutCommand = LoadoutCommand.OPTIMIZE,
    kind: ProductionSolveKind = ProductionSolveKind.FULL,
    model: ProductionLoadoutModel | None = None,
    point: SensitivitySolvePoint | None = None,
) -> ProductionOperationModel:
    return ProductionOperationModel(
        command,
        "context",
        FrozenJsonObject(),
        model or _empty_production_model(),
        kind,
        1_000,
        ProductionSolveConstraints(),
        point,
    )


def test_production_solver_bridge_rejects_every_invalid_invocation_boundary() -> None:
    invalid_factories: tuple[Callable[[], object], ...] = (
        lambda: ProductionOperationModel(
            LoadoutCommand.OPTIMIZE,
            "context",
            FrozenJsonObject(),
            cast(ProductionLoadoutModel, object()),
            ProductionSolveKind.FULL,
            1_000,
            ProductionSolveConstraints(),
        ),
        lambda: ProductionOperationModel(
            LoadoutCommand.OPTIMIZE,
            "context",
            FrozenJsonObject(),
            _empty_production_model(),
            cast(ProductionSolveKind, object()),
            1_000,
            ProductionSolveConstraints(),
        ),
        lambda: ProductionOperationModel(
            LoadoutCommand.OPTIMIZE,
            "context",
            FrozenJsonObject(),
            _empty_production_model(),
            ProductionSolveKind.FULL,
            1_000,
            cast(ProductionSolveConstraints, object()),
        ),
        lambda: _operation(point=SensitivitySolvePoint(1_000, None, True)),
        lambda: _operation(
            LoadoutCommand.PRESET,
            ProductionSolveKind.INCREMENTAL,
            _empty_production_model(LoadoutModelMode.INCREMENTAL),
            SensitivitySolvePoint(1_000, None, True),
        ),
        lambda: _operation(LoadoutCommand.SENSITIVITY, ProductionSolveKind.SENSITIVITY_POINT),
    )
    for factory in invalid_factories:
        with pytest.raises(ValueError):
            factory()

    adapter = ProductionApplicationSolverAdapter(ProductionSolverAdapter())
    valid = _operation()
    invalid_controls: tuple[dict[str, Any], ...] = (
        {
            "deadline": cast(MonotonicDeadline, object()),
            "stop_token": StopToken(),
            "progress_sink": NullProgressSink(),
        },
        {
            "deadline": MonotonicDeadline.start(10),
            "stop_token": cast(StopToken, object()),
            "progress_sink": NullProgressSink(),
        },
        {
            "deadline": MonotonicDeadline.start(10),
            "stop_token": StopToken(),
            "progress_sink": cast(NullProgressSink, object()),
        },
    )
    for controls in invalid_controls:
        with pytest.raises(LoadoutPortError):
            adapter.solve(valid, **controls)
    with pytest.raises(LoadoutPortError):
        _application_outcome(cast(ProductionSolveResult, object()))


def test_sensitivity_rejects_unprovable_shared_projection_before_any_point(monkeypatch: pytest.MonkeyPatch) -> None:
    incomplete = replace(
        _empty_production_model(),
        procurement_complete=False,
        incomplete_reasons=("procurement_price_incomplete:fixture",),
    )
    monkeypatch.setattr(lifecycle_adapters, "_optional_default_baseline", lambda *args: None)
    monkeypatch.setattr(
        lifecycle_adapters, "project_production_model", lambda *args, **kwargs: SimpleNamespace(model=incomplete)
    )
    projector = lifecycle_adapters.ProductionSensitivityProjector(cast(Any, object()))
    request = SimpleNamespace(
        specification=OptimizeSpec("fixture", LoadoutConstraints()),
        analysis=SimpleNamespace(budget_enabled=True, recoil_weight_enabled=False),
    )
    with pytest.raises(AppError) as exc:
        projector.project(cast(Any, request), cast(Any, object()))
    assert exc.value.code == "loadout_sensitivity_incomplete_prices"
    assert exc.value.details["missingPriceCount"] == 1


def test_sensitivity_production_adapter_preserves_empty_category_and_reference_boundaries() -> None:
    adapter = ProductionSensitivitySolverAdapter(ProductionSolverAdapter())

    def sensitivity_operation(model: ProductionLoadoutModel) -> ProductionOperationModel:
        return ProductionOperationModel(
            LoadoutCommand.SENSITIVITY,
            "context",
            FrozenJsonObject.from_mapping({"requiredCategoryGroups": [[]]}),
            model,
            ProductionSolveKind.SENSITIVITY_POINT,
            1_000,
            ProductionSolveConstraints(),
            SensitivitySolvePoint(1_000, None, True),
        )

    controls: dict[str, Any] = {
        "deadline": MonotonicDeadline.start(10),
        "stop_token": StopToken(),
        "progress_sink": NullProgressSink(),
    }
    assert adapter.solve(sensitivity_operation(_empty_production_model()), **controls).status is SolverStatus.INFEASIBLE
    incomplete = replace(_empty_production_model(), candidate_complete=False)
    unknown = adapter.solve(sensitivity_operation(incomplete), **controls)
    assert unknown.status is SolverStatus.UNKNOWN
    assert unknown.incomplete_reasons == ("projection_incomplete",)
    with pytest.raises(LoadoutPortError):
        adapter.solve(cast(OperationModel, object()), **controls)


def _route_choice(
    *,
    cost: int | None = 10,
    capacity: tuple[CapacityUse, ...] = (),
) -> ProcurementChoice:
    return ProcurementChoice(
        "root-choice",
        "root-batch",
        ProcurementSourceKind.ROUTE,
        "root-route",
        "root-supply",
        cost,
        capacity,
        "price_missing" if cost is None else None,
    )


def _optimize_operation(
    *,
    policy: RootProcurementPolicy = RootProcurementPolicy.OWNED,
    root: ProjectedItemProcurement | None = None,
    unavailable: bool = False,
    constraints: ProductionSolveConstraints | None = None,
    production: ProductionLoadoutModel | None = None,
) -> OptimizeOperationModel:
    return OptimizeOperationModel(
        LoadoutCommand.OPTIMIZE,
        "context",
        FrozenJsonObject(),
        production or _empty_production_model(),
        ProductionSolveKind.FULL,
        1_000,
        constraints or ProductionSolveConstraints(),
        None,
        policy,
        root,
        unavailable,
    )


def test_optimize_root_procurement_bridge_rejects_invalid_state_and_preserves_partial_proof() -> None:
    projection = ProjectedItemProcurement("gun", (_route_choice(),), True)
    invalid_factories: tuple[Callable[[], object], ...] = (
        lambda: _optimize_operation(policy=cast(RootProcurementPolicy, object())),
        lambda: _optimize_operation(unavailable=cast(bool, 1)),
        lambda: _optimize_operation(root=projection),
        lambda: _optimize_operation(policy=RootProcurementPolicy.INCLUDE),
    )
    for factory in invalid_factories:
        with pytest.raises(ValueError):
            factory()

    included = _optimize_operation(policy=RootProcurementPolicy.INCLUDE, root=projection)
    assert (
        _root_adjusted_invocation(
            included,
            (),
            _route_choice(cost=11),
        )
        is not None
    )
    over_budget = replace(included, constraints=ProductionSolveConstraints(budget_max_rub=9))
    assert _root_adjusted_invocation(over_budget, (), _route_choice()) is None
    with pytest.raises(LoadoutPortError, match="capacity"):
        _root_adjusted_invocation(included, (), _route_choice(capacity=(CapacityUse("daily", 1),)))
    limited_model = replace(_empty_production_model(), capacity_limits=(CapacityLimit("daily", 0),))
    limited = _optimize_operation(
        policy=RootProcurementPolicy.INCLUDE,
        root=projection,
        production=limited_model,
    )
    assert _root_adjusted_invocation(limited, (), _route_choice(capacity=(CapacityUse("daily", 1),))) is None

    payload = FrozenJsonObject.from_mapping(
        {
            "procurementBatches": [],
            "knownPurchaseCostRUB": 0,
            "knownNetCostRUB": 0,
            "unpricedBatchCount": 0,
            "purchaseCostRUB": 0,
            "netCostRUB": 0,
            "warnings": [],
        }
    )
    optimal = SolverOutcome(SolverStatus.OPTIMAL, payload, 0, True, True, True)
    augmented = _with_root_solution(included, _route_choice(), optimal)
    assert augmented.status is SolverStatus.OPTIMAL
    assert augmented.payload is not None
    assert augmented.payload.to_dict()["purchaseCostRUB"] == 10

    duplicate = payload.to_dict()
    duplicate["procurementBatches"] = [{"batchId": "root-batch"}]
    with pytest.raises(LoadoutPortError, match="duplicate"):
        _with_root_solution(
            included,
            _route_choice(),
            replace(optimal, payload=FrozenJsonObject.from_mapping(duplicate)),
        )

    unpriced_choice = _route_choice(cost=None)
    unpriced_projection = ProjectedItemProcurement("gun", (unpriced_choice,), True)
    unpriced_model = _optimize_operation(
        policy=RootProcurementPolicy.INCLUDE,
        root=unpriced_projection,
        constraints=ProductionSolveConstraints(allow_unpriced=True),
    )
    unpriced = _with_root_solution(unpriced_model, unpriced_choice, optimal)
    assert unpriced.status is SolverStatus.FEASIBLE
    assert unpriced.payload is not None
    assert unpriced.payload.to_dict()["purchaseCostRUB"] is None
    assert set(unpriced.incomplete_reasons) == {"root_price_unavailable", "root_procurement_incomplete"}

    incomplete_projection = ProjectedItemProcurement("gun", (_route_choice(),), False)
    incomplete_model = _optimize_operation(policy=RootProcurementPolicy.INCLUDE, root=incomplete_projection)
    feasible = _with_root_solution(incomplete_model, _route_choice(), optimal)
    assert feasible.status is SolverStatus.FEASIBLE
    unknown = _with_root_solution(
        incomplete_model,
        None,
        SolverOutcome(SolverStatus.INFEASIBLE, None, None, True, True, True),
    )
    assert unknown.status is SolverStatus.UNKNOWN


def test_optimize_proof_decoder_rejects_each_ambiguous_proof_shape() -> None:
    valid = {
        "status": SolverStatus.OPTIMAL.value,
        "bestBoundMicro": 1,
        "allStagesOptimal": True,
        "candidateComplete": True,
        "procurementComplete": True,
    }
    assert _validated_proof(valid)["status"] == SolverStatus.OPTIMAL.value
    invalid_values: tuple[object, ...] = (
        [],
        {**valid, "extra": True},
        {**valid, "status": "forged"},
        {**valid, "bestBoundMicro": True},
        {**valid, "candidateComplete": 1},
        {**valid, "procurementComplete": False},
    )
    for value in invalid_values:
        with pytest.raises(ValueError):
            _validated_proof(value)
    with pytest.raises(ValueError):
        _boolean(1, "value")


def test_optimize_independent_revalidation_reports_every_material_risk(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        optimize_service,
        "validate_loadout_tree",
        lambda tree, catalog: SimpleNamespace(
            diagnostics=(
                SimpleNamespace(
                    code="tree_invalid",
                    paths=("root/mod",),
                    item_ids=(),
                    slot_ids=(),
                    related_ids=(),
                ),
            )
        ),
    )
    monkeypatch.setattr(
        optimize_service,
        "_capacity_limits",
        lambda graph: (CapacityLimit("cap-over", 1),),
    )
    request = OptimizeRequest(
        SnapshotSelector("pve", SnapshotCapabilityProfile.OPTIMIZATION),
        OptimizeSpec(
            "gun",
            LoadoutConstraints(
                budget_max_rub=5,
                attribute_constraints=(
                    AttributeConstraint("ergonomics", minimum_milli=100),
                    AttributeConstraint("recoil", maximum_milli=0),
                    AttributeConstraint("weight", minimum_milli=1),
                ),
            ),
        ),
    )
    tree = SimpleNamespace(attributes=SimpleNamespace(values=(("ergonomics", 10), ("recoil", 10))))

    def route(
        path: str,
        batch: str,
        supply: str,
        cost: int | None,
        usage: tuple[tuple[str, int], ...],
        context: str = "other",
    ) -> SimpleNamespace:
        return SimpleNamespace(
            path=path,
            batch_id=batch,
            supplied_instance_id=supply,
            projection=SimpleNamespace(context_identity=context),
            capacity_usage=usage,
            cost_rub=cost,
        )

    materialized = cast(
        Any,
        SimpleNamespace(
            tree=tree,
            route_batches=(
                route("root/mod", "batch", "supply", None, (("cap-missing", 1),)),
                route("root/mod", "batch", "supply", 10, (("cap-over", 2),)),
            ),
        ),
    )
    snapshot = cast(
        FrozenLoadoutSnapshot,
        SimpleNamespace(
            context_identity="context",
            catalog=SimpleNamespace(projection=object()),
            economy=SimpleNamespace(graph=object()),
        ),
    )
    codes = {row.code for row in optimize_service._extended_revalidation_diagnostics(request, snapshot, materialized)}
    assert codes == {
        "attribute_above_maximum",
        "attribute_below_minimum",
        "attribute_fact_missing",
        "budget_price_unknown",
        "procurement_node_duplicate",
        "route_capacity_exceeded",
        "route_capacity_limit_missing",
        "route_context_mismatch",
        "supplied_instance_reused",
        "tree_invalid",
    }

    priced = cast(
        Any,
        SimpleNamespace(
            tree=tree,
            route_batches=(route("root/mod", "batch", "supply", 10, (), context="context"),),
        ),
    )
    assert "budget_exceeded" in {
        row.code for row in optimize_service._extended_revalidation_diagnostics(request, snapshot, priced)
    }


def test_required_category_solver_distinguishes_infeasible_from_cancelled() -> None:
    operation = ProductionOperationModel(
        LoadoutCommand.SENSITIVITY,
        "context",
        FrozenJsonObject(),
        _empty_production_model(),
        ProductionSolveKind.SENSITIVITY_POINT,
        1_000,
        ProductionSolveConstraints(),
        SensitivitySolvePoint(1_000, None, True),
    )
    infeasible = _solve_required_categories(
        ProductionSolverAdapter(),
        operation,
        (("missing",),),
        ExecutionControl.start(10),
    )
    assert infeasible.status is SolverStatus.INFEASIBLE

    stop = StopToken()
    stop.request_stop(CancellationReason.EXPLICIT)
    cancelled = _solve_required_categories(
        ProductionSolverAdapter(),
        operation,
        (("missing-a", "missing-b"),),
        ExecutionControl(MonotonicDeadline.start(10), stop, NullProgressSink()),
    )
    assert cancelled.status is SolverStatus.CANCELLED


def test_shared_fixed_tree_revalidation_rejects_all_hard_constraint_classes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(lifecycle_adapters, "LoadoutRevalidationRequest", lambda *args, **kwargs: object())
    monkeypatch.setattr(
        lifecycle_adapters,
        "revalidate_fixed_loadout",
        lambda request: SimpleNamespace(diagnostics=()),
    )
    materialized = cast(
        Any,
        SimpleNamespace(
            tree=SimpleNamespace(instances=(SimpleNamespace(item_id="selected"),)),
            batches=(),
            references=(),
            proofs=(),
            node_records=(),
            summary={"tree": "actual"},
            storage={"storage": "actual"},
        ),
    )
    snapshot = cast(
        FrozenLoadoutSnapshot,
        SimpleNamespace(
            context_identity="context",
            context=object(),
            economy=object(),
            catalog=SimpleNamespace(
                projection=SimpleNamespace(
                    items=(
                        ProjectedCatalogItem(
                            "selected", ("excluded-category",), (), (), (), (), ScaledAttributes(1000, ())
                        ),
                    )
                )
            ),
        ),
    )
    constraints = LoadoutConstraints(
        required_item_ids=("missing",),
        excluded_item_ids=("selected",),
        required_category_ids=("required-category",),
        excluded_category_ids=("excluded-category",),
    )
    codes = {
        row.code
        for row in lifecycle_adapters._fixed_diagnostics(
            snapshot,
            materialized,
            budget_max_rub=None,
            expected_domain={"tree": "forged", "storage": "forged"},
            constraints=constraints,
        )
    }
    assert codes == {
        "excluded_category_selected",
        "excluded_item_selected",
        "loadout_projection_mismatch",
        "required_category_missing",
        "required_item_missing",
    }


def test_production_projection_helpers_reject_disconnected_presets_and_preserve_frontiers() -> None:
    with pytest.raises(ValueError, match="unique root"):
        _solver_paths(cast(Any, SimpleNamespace(nodes=())))

    root = SimpleNamespace(instance_path="preset", parent_path=None, slot_id=None)
    disconnected = SimpleNamespace(instance_path="preset/missing", parent_path="absent", slot_id="mod")
    with pytest.raises(ValueError, match="disconnected"):
        _solver_paths(cast(Any, SimpleNamespace(nodes=(root, disconnected))))

    first = SimpleNamespace(instance_path="preset/a", parent_path="preset", slot_id="mod")
    second = SimpleNamespace(instance_path="preset/b", parent_path="preset", slot_id="mod")
    with pytest.raises(ValueError, match="duplicate"):
        _solver_paths(cast(Any, SimpleNamespace(nodes=(root, first, second))))

    root_item = SimpleNamespace(
        item_id="root",
        is_weapon_root=True,
        slots=(SimpleNamespace(allowed_item_ids=("child",), excluded_item_ids=()),),
    )
    child_item = SimpleNamespace(
        item_id="child",
        slots=(SimpleNamespace(allowed_item_ids=("root",), excluded_item_ids=()),),
    )
    catalog = cast(Any, SimpleNamespace(items=(root_item, child_item)))
    assert production_reachable_item_ids(catalog, "root") == {"root", "child"}

    graph = cast(
        Any,
        SimpleNamespace(
            trader_cash_offers=(
                SimpleNamespace(route_id="trader-none", buy_limit=None),
                SimpleNamespace(route_id="trader", buy_limit=2),
            ),
            barters=(
                SimpleNamespace(route_id="barter-none", buy_limit=None),
                SimpleNamespace(route_id="barter", buy_limit=3),
            ),
        ),
    )
    assert production_capacity_limits(graph) == (CapacityLimit("barter", 3), CapacityLimit("trader", 2))

    unavailable = cast(Any, SimpleNamespace(available=False))
    available = cast(Any, SimpleNamespace(available=True))
    selection = cast(
        Any,
        SimpleNamespace(best=unavailable, alternatives=(available,), diagnostics=(unavailable,)),
    )
    routes = production_selection_routes(selection)
    assert routes[0] is unavailable
    assert routes[1] is available
    assert routes[2] is unavailable
    assert production_selection_available(selection) is True

    quote = SimpleNamespace(
        item_id="part-a",
        no_flea=False,
        missing_reason=None,
        last_low_price_rub=12_000,
    )
    robust = PresetSpec(
        "gun",
        "preset",
        recovery=RecoveryPolicy(1, FleaPriceBasis.ROBUST_24H_MEAN),
    )
    assert _flea_recovery(_flea_snapshot(quote), "part-a", robust)[-1] == "robust_24h_samples_missing"
