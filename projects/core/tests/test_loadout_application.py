from __future__ import annotations

import json
from dataclasses import FrozenInstanceError, replace
from typing import cast

import pytest

from tarkov_optimizer_cli.economy import EconomyGraph
from tarkov_optimizer_cli.economy_evidence import PublishedEconomyEvidence
from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.errors import EXIT_CONFLICT, EXIT_DATA_UNAVAILABLE, EXIT_EXTERNAL, EXIT_VALIDATION, AppError
from tarkov_optimizer_cli.loadout_application import (
    HeadApplicationResult,
    LoadoutApplicationError,
    LoadoutApplicationResult,
    LoadoutApplicationService,
    OperationBinding,
    SensitivityApplicationResult,
    SubstituteApplicationResult,
)
from tarkov_optimizer_cli.loadout_catalog_repository import LoadedLoadoutCatalog
from tarkov_optimizer_cli.loadout_economy import LoadoutEconomyProjection
from tarkov_optimizer_cli.loadout_execution import (
    APPLICATION_PHASE_SEQUENCE,
    CancellationReason,
    ExecutionControl,
    ExecutionPhase,
    MonotonicDeadline,
    ProgressSink,
    ProgressSnapshot,
    StopToken,
)
from tarkov_optimizer_cli.loadout_ports import (
    ApplicationDiagnostic,
    CanonicalResult,
    DeliveryCandidate,
    DeliveryReceipt,
    ExportReceipt,
    FrozenJsonObject,
    LoadoutPortError,
    OperationModel,
    PersistenceReceipt,
    PortErrorCategory,
    RevalidationOutcome,
    SolverOutcome,
    SolverStatus,
)
from tarkov_optimizer_cli.loadout_requests import (
    ExportFormat,
    ExportRequest,
    HeadRequest,
    LoadoutApplicationRequest,
    LoadoutCommand,
    LoadoutConstraints,
    OptimizeRequest,
    OptimizeSpec,
    OutputOptions,
    PresetRequest,
    PresetSpec,
    RepriceRequest,
    SaveRequest,
    SensitivityRequest,
    SubstituteRequest,
    request_command,
)
from tarkov_optimizer_cli.loadout_snapshot import FrozenLoadoutSnapshot, SnapshotCapabilityProfile, SnapshotSelector
from tarkov_optimizer_cli.loadout_validation import LoadoutCatalogProjection


class FakeClock:
    def __init__(self, value: float = 100.0) -> None:
        self.value = value

    def __call__(self) -> float:
        return self.value


class RecordingProgressSink:
    def __init__(self) -> None:
        self.events: list[ProgressSnapshot] = []

    def emit(self, progress: ProgressSnapshot) -> None:
        self.events.append(progress)


class FakeSnapshotPort:
    def __init__(self, snapshot: FrozenLoadoutSnapshot, events: list[str]) -> None:
        self.snapshot = snapshot
        self.events = events
        self.drift = False
        self.freeze_calls = 0
        self.seen_snapshot: FrozenLoadoutSnapshot | None = None

    def freeze(self, selector: SnapshotSelector) -> FrozenLoadoutSnapshot:
        self.events.append("snapshot")
        self.freeze_calls += 1
        self.seen_snapshot = replace(self.snapshot, capability_profile=selector.capability_profile, selector=selector)
        return self.seen_snapshot

    def assert_current(self, snapshot: FrozenLoadoutSnapshot) -> None:
        self.events.append("current")
        assert snapshot is self.seen_snapshot
        if self.drift:
            raise LoadoutPortError(PortErrorCategory.CONFLICT, "loadout_snapshot_drift")


class FakeValidator:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.error: LoadoutPortError | None = None
        self.exception: BaseException | None = None

    def validate(self, request: LoadoutApplicationRequest) -> None:
        self.events.append("validate")
        if self.exception is not None:
            raise self.exception
        if self.error is not None:
            raise self.error


class FakeModelPort:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.seen_snapshot: FrozenLoadoutSnapshot | None = None
        self.command_override: LoadoutCommand | None = None
        self.context_override: str | None = None

    def build(self, request: LoadoutApplicationRequest, snapshot: FrozenLoadoutSnapshot) -> OperationModel:
        self.events.append("model")
        self.seen_snapshot = snapshot
        return OperationModel(
            self.command_override or request_command(request),
            self.context_override or snapshot.context_identity,
            FrozenJsonObject.from_mapping({"model": request_command(request).value}),
        )


class FakeSolver:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.outcome = SolverOutcome(
            SolverStatus.OPTIMAL,
            FrozenJsonObject.from_mapping({"solutionId": "solution-1"}),
            100,
            True,
            True,
            True,
        )
        self.cancel_reason: CancellationReason | None = None
        self.deadline: MonotonicDeadline | None = None
        self.stop_token: StopToken | None = None
        self.progress_sink: ProgressSink | None = None

    def solve(
        self,
        model: OperationModel,
        *,
        deadline: MonotonicDeadline,
        stop_token: StopToken,
        progress_sink: ProgressSink,
    ) -> SolverOutcome:
        del model
        self.events.append("solve")
        self.deadline = deadline
        self.stop_token = stop_token
        self.progress_sink = progress_sink
        if self.cancel_reason is not None:
            stop_token.request_stop(self.cancel_reason)
        return self.outcome


class FakeCanonicalPort:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.seen_snapshot: FrozenLoadoutSnapshot | None = None

    def build(
        self,
        request: LoadoutApplicationRequest,
        snapshot: FrozenLoadoutSnapshot,
        outcome: SolverOutcome,
    ) -> CanonicalResult:
        self.events.append("canonical")
        self.seen_snapshot = snapshot
        return CanonicalResult(
            request_command(request).value,
            FrozenJsonObject.from_mapping(
                {
                    "nested": {"values": [1, 2]},
                    "solution": None if outcome.payload is None else outcome.payload.to_dict(),
                }
            ),
            warnings=("fixture_warning",),
        )


class FakeRevalidator:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.valid = True
        self.seen_snapshot: FrozenLoadoutSnapshot | None = None
        self.context_identity: str | None = None

    def revalidate(
        self,
        request: LoadoutApplicationRequest,
        snapshot: FrozenLoadoutSnapshot,
        result: CanonicalResult,
    ) -> RevalidationOutcome:
        del request, result
        self.events.append("revalidate")
        self.seen_snapshot = snapshot
        diagnostics = () if self.valid else (ApplicationDiagnostic("tree_invalid"),)
        return RevalidationOutcome(self.valid, self.context_identity or snapshot.context_identity, diagnostics)


class FakeDelivery:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.candidates: list[DeliveryCandidate] = []
        self.fail = False
        self.receipt_override: object | None = None
        self.advance_clock: FakeClock | None = None

    def deliver(self, candidate: DeliveryCandidate, output: OutputOptions) -> DeliveryReceipt:
        self.events.append("delivery")
        if self.fail:
            raise LoadoutPortError(PortErrorCategory.CONFLICT, "delivery_rolled_back")
        if self.receipt_override is not None:
            return cast(DeliveryReceipt, self.receipt_override)
        self.candidates.append(candidate)
        if self.advance_clock is not None:
            self.advance_clock.value += 0.050
        persistence = PersistenceReceipt(
            output.save is not None,
            output.save is not None,
            "result-1" if output.save is not None else None,
            _parent_result_id(candidate.command),
        )
        exports = tuple(ExportReceipt(row.format, row.target.rsplit("/", 1)[-1], 2, "a" * 64) for row in output.exports)
        return DeliveryReceipt(persistence, exports)


def _parent_result_id(command: LoadoutCommand) -> str | None:
    if command in (LoadoutCommand.REPRICE, LoadoutCommand.SUBSTITUTE):
        return "source-1"
    return None


def _context() -> ComputationContext:
    return ComputationContext(13, "pve", "catalog-1", "economy-1", None, "loadout-v1", ())


def _snapshot() -> FrozenLoadoutSnapshot:
    context = _context()
    evidence = PublishedEconomyEvidence("economy-1", "catalog-1", "pve", "2026-01-01", (), (), ())
    economy = LoadoutEconomyProjection._from_parts_for_test(EconomyGraph("pve"), context, None, evidence)
    catalog = LoadedLoadoutCatalog(LoadoutCatalogProjection("catalog-1", (), (), ()), 0)
    selector = SnapshotSelector("pve", SnapshotCapabilityProfile.OPTIMIZATION)
    return FrozenLoadoutSnapshot(context, catalog, economy, "2026-01-01", selector.capability_profile, selector)


def _requests(
    output: OutputOptions | None = None,
) -> tuple[tuple[str, LoadoutApplicationRequest, type[LoadoutApplicationResult]], ...]:
    optimization = SnapshotSelector("pve", SnapshotCapabilityProfile.OPTIMIZATION)
    head = SnapshotSelector("pve", SnapshotCapabilityProfile.HEAD)
    selected_output = output or OutputOptions()
    optimize_spec = OptimizeSpec("weapon-1", LoadoutConstraints(budget_max_rub=100_000))
    preset_spec = PresetSpec("weapon-1", "preset-1", LoadoutConstraints(budget_max_rub=25_000))
    return (
        ("optimize", OptimizeRequest(optimization, optimize_spec, selected_output), LoadoutApplicationResult),
        ("preset", PresetRequest(optimization, preset_spec, selected_output), LoadoutApplicationResult),
        ("reprice", RepriceRequest(optimization, "source-1", selected_output), LoadoutApplicationResult),
        (
            "substitute",
            SubstituteRequest(optimization, "source-1", "root/slot", ("candidate-b", "candidate-a"), selected_output),
            SubstituteApplicationResult,
        ),
        (
            "sensitivity",
            SensitivityRequest(optimization, optimize_spec, output=selected_output),
            SensitivityApplicationResult,
        ),
        ("head", HeadRequest(head, "helmet-1", ("visor-1",), selected_output), HeadApplicationResult),
    )


def _fixture() -> tuple[
    LoadoutApplicationService,
    FakeSnapshotPort,
    FakeValidator,
    FakeModelPort,
    FakeSolver,
    FakeCanonicalPort,
    FakeRevalidator,
    FakeDelivery,
    list[str],
]:
    events: list[str] = []
    snapshot = FakeSnapshotPort(_snapshot(), events)
    validator = FakeValidator(events)
    model = FakeModelPort(events)
    solver = FakeSolver(events)
    canonical = FakeCanonicalPort(events)
    revalidator = FakeRevalidator(events)
    delivery = FakeDelivery(events)
    bindings = {
        command: OperationBinding(
            validator,
            model,
            solver,
            canonical,
            revalidator,
            supports_partial=command is LoadoutCommand.SENSITIVITY,
        )
        for command in LoadoutCommand
    }
    return (
        LoadoutApplicationService(snapshot, bindings, delivery),
        snapshot,
        validator,
        model,
        solver,
        canonical,
        revalidator,
        delivery,
        events,
    )


@pytest.mark.parametrize(("method_name", "application_request", "result_type"), _requests())
def test_all_six_use_cases_are_expressed_by_typed_ports(
    method_name: str,
    application_request: LoadoutApplicationRequest,
    result_type: type[LoadoutApplicationResult],
) -> None:
    service, snapshot, _, model, solver, canonical, revalidator, delivery, events = _fixture()
    control = ExecutionControl.start()

    result = cast(LoadoutApplicationResult, getattr(service, method_name)(application_request, control))

    assert isinstance(result, result_type)
    assert result.command.value == method_name
    assert result.context_identity == _context().identity
    assert result.network_requested is False
    assert snapshot.freeze_calls == 1
    assert model.seen_snapshot is canonical.seen_snapshot is revalidator.seen_snapshot is snapshot.seen_snapshot
    assert solver.deadline is control.deadline
    assert solver.stop_token is control.stop_token
    assert solver.progress_sink is control.progress_sink
    assert delivery.candidates == []
    assert events == ["validate", "snapshot", "model", "solve", "canonical", "revalidate", "current"]


def test_fixed_operation_order_revalidates_and_checks_freshness_before_atomic_delivery() -> None:
    output = OutputOptions(
        SaveRequest("idem-1"),
        (ExportRequest(ExportFormat.JSON, "out/result.json"),),
    )
    service, _, _, _, _, _, _, delivery, events = _fixture()
    request = cast(OptimizeRequest, _requests(output)[0][1])

    result = service.optimize(request, ExecutionControl.start())

    assert events == [
        "validate",
        "snapshot",
        "model",
        "solve",
        "canonical",
        "revalidate",
        "current",
        "delivery",
    ]
    assert len(delivery.candidates) == 1
    assert result.persistence == PersistenceReceipt(True, True, "result-1")
    assert result.exports[0].artifact_name == "result.json"


def test_delivery_and_returned_result_share_one_frozen_elapsed_value() -> None:
    output = OutputOptions(SaveRequest("idem-elapsed"))
    service, _, _, _, _, _, _, delivery, _ = _fixture()
    clock = FakeClock()
    delivery.advance_clock = clock

    result = service.optimize(
        cast(OptimizeRequest, _requests(output)[0][1]),
        ExecutionControl.start(clock=clock),
    )

    assert delivery.candidates[0].elapsed_ms == result.elapsed_ms == 0


def test_progress_has_one_stable_monotonic_phase_sequence() -> None:
    service, *_ = _fixture()
    sink = RecordingProgressSink()
    control = ExecutionControl.start(progress_sink=sink)

    service.optimize(cast(OptimizeRequest, _requests()[0][1]), control)

    assert tuple(row.phase for row in sink.events) == APPLICATION_PHASE_SEQUENCE
    assert tuple(row.completed_units for row in sink.events) == tuple(range(8))
    assert all(row.total_units == 7 for row in sink.events)


def test_validation_failure_happens_before_snapshot_or_solver_and_is_safely_mapped() -> None:
    service, snapshot, validator, _, _, _, _, delivery, events = _fixture()
    validator.error = LoadoutPortError(
        PortErrorCategory.VALIDATION,
        "root_item_invalid",
        parameters=FrozenJsonObject.from_mapping({"source": r"C:\private\request.json"}),
    )

    with pytest.raises(LoadoutApplicationError) as caught:
        service.optimize(cast(OptimizeRequest, _requests()[0][1]), ExecutionControl.start())

    assert caught.value.code == "root_item_invalid"
    assert caught.value.exit_code == 2
    error_payload = cast(dict[str, object], caught.value.to_dict()["error"])
    assert error_payload["parameters"] == {"source": "request.json"}
    assert snapshot.freeze_calls == 0
    assert delivery.candidates == []
    assert events == ["validate"]


def test_ordinary_cancel_during_solve_publishes_nothing() -> None:
    output = OutputOptions(SaveRequest("idem-1"))
    service, _, _, _, solver, _, _, delivery, events = _fixture()
    solver.cancel_reason = CancellationReason.EXPLICIT
    solver.outcome = SolverOutcome(SolverStatus.CANCELLED, None, None, False, False, False)

    with pytest.raises(LoadoutApplicationError) as caught:
        service.optimize(cast(OptimizeRequest, _requests(output)[0][1]), ExecutionControl.start())

    assert caught.value.code == "loadout_cancelled"
    assert caught.value.exit_code == 5
    assert delivery.candidates == []
    assert events == ["validate", "snapshot", "model", "solve"]


def test_single_absolute_deadline_is_not_renewed_and_expiry_publishes_nothing() -> None:
    service, snapshot, _, _, _, _, _, delivery, events = _fixture()
    clock = FakeClock()
    control = ExecutionControl.start(10, clock=clock)
    expiry = control.deadline.expires_at
    clock.value = expiry

    with pytest.raises(LoadoutApplicationError) as caught:
        service.optimize(cast(OptimizeRequest, _requests()[0][1]), control)

    assert caught.value.code == "loadout_deadline_exceeded"
    assert control.deadline.expires_at == expiry
    assert snapshot.freeze_calls == 0
    assert delivery.candidates == []
    assert events == []


def test_sensitivity_alone_can_return_and_explicitly_save_validated_partial() -> None:
    output = OutputOptions(SaveRequest("idem-partial"))
    service, _, _, _, solver, _, _, delivery, events = _fixture()
    solver.cancel_reason = CancellationReason.DEADLINE_EXCEEDED
    solver.outcome = SolverOutcome(
        SolverStatus.CANCELLED,
        FrozenJsonObject.from_mapping({"completedPoints": [0, 1]}),
        None,
        False,
        True,
        True,
        partial=True,
        incomplete_reasons=("deadline_exceeded",),
    )
    request = cast(SensitivityRequest, _requests(output)[4][1])

    result = service.sensitivity(request, ExecutionControl.start())

    assert result.partial is True
    assert result.status is SolverStatus.CANCELLED
    assert result.incomplete_reasons == ("deadline_exceeded", "optimality_not_proven")
    assert result.persistence.saved is True
    assert len(delivery.candidates) == 1
    assert events[-1] == "delivery"


@pytest.mark.parametrize("failure", ["drift", "revalidation"])
def test_snapshot_drift_or_revalidation_failure_prevents_all_delivery(failure: str) -> None:
    output = OutputOptions(SaveRequest("idem-1"), (ExportRequest(ExportFormat.JSON, "result.json"),))
    service, snapshot, _, _, _, _, revalidator, delivery, events = _fixture()
    snapshot.drift = failure == "drift"
    revalidator.valid = failure != "revalidation"

    with pytest.raises(LoadoutApplicationError) as caught:
        service.optimize(cast(OptimizeRequest, _requests(output)[0][1]), ExecutionControl.start())

    assert caught.value.code == ("loadout_snapshot_drift" if failure == "drift" else "loadout_revalidation_failed")
    assert delivery.candidates == []
    assert "delivery" not in events


def test_atomic_delivery_failure_exposes_no_published_candidate() -> None:
    output = OutputOptions(SaveRequest("idem-1"), (ExportRequest(ExportFormat.JSON, "result.json"),))
    service, _, _, _, _, _, _, delivery, _ = _fixture()
    delivery.fail = True

    with pytest.raises(LoadoutApplicationError) as caught:
        service.optimize(cast(OptimizeRequest, _requests(output)[0][1]), ExecutionControl.start())

    assert caught.value.code == "delivery_rolled_back"
    assert caught.value.phase.value == "deliver"
    assert delivery.candidates == []


def test_application_output_is_deeply_immutable_and_detaches_json_projection() -> None:
    service, *_ = _fixture()
    result = service.optimize(cast(OptimizeRequest, _requests()[0][1]), ExecutionControl.start())

    first = result.to_dict()
    encoded = json.dumps(first, ensure_ascii=False, sort_keys=True)
    cast(dict[str, object], first["domain"])["nested"] = "mutated"
    second = result.to_dict()

    assert '"networkRequested": false' in encoded
    assert cast(dict[str, object], second["domain"])["nested"] == {"values": [1, 2]}
    with pytest.raises(FrozenInstanceError):
        result.partial = True  # type: ignore[misc]


def test_typed_requests_normalize_set_like_inputs_and_reject_implicit_output() -> None:
    selector = SnapshotSelector(
        "pve",
        SnapshotCapabilityProfile.OPTIMIZATION,
        parameters=(("priceMode", "smart"), ("alpha", 1)),
    )
    request = SubstituteRequest(selector, "source", "root/slot", ("b", "a"))

    assert request.candidate_item_ids == ("a", "b")
    assert selector.parameters == (("alpha", 1), ("priceMode", "smart"))
    assert request.output.to_dict() == {"save": {"requested": False}, "exports": []}
    with pytest.raises(ValueError, match="idempotency"):
        SaveRequest(" ")
    with pytest.raises(ValueError, match="unique"):
        OutputOptions(exports=(ExportRequest(ExportFormat.JSON, "same"), ExportRequest(ExportFormat.MARKDOWN, "same")))
    with pytest.raises(ValueError, match="optimization"):
        OptimizeRequest(
            SnapshotSelector("pve", SnapshotCapabilityProfile.HEAD),
            OptimizeSpec("weapon"),
        )


def test_service_rejects_missing_bindings_and_competing_partial_contracts() -> None:
    service, snapshot, validator, model, solver, canonical, revalidator, delivery, _ = _fixture()
    del service
    binding = OperationBinding(validator, model, solver, canonical, revalidator)
    with pytest.raises(ValueError, match="exactly"):
        LoadoutApplicationService(snapshot, {LoadoutCommand.OPTIMIZE: binding}, delivery)
    bindings = {command: binding for command in LoadoutCommand}
    with pytest.raises(ValueError, match="only sensitivity"):
        LoadoutApplicationService(snapshot, bindings, delivery)


@pytest.mark.parametrize("mismatch", ["command", "context", "revalidation"])
def test_pipeline_rejects_cross_command_or_cross_context_objects(mismatch: str) -> None:
    service, _, _, model, _, _, revalidator, delivery, _ = _fixture()
    if mismatch == "command":
        model.command_override = LoadoutCommand.PRESET
    elif mismatch == "context":
        model.context_override = "other-context"
    else:
        revalidator.context_identity = "other-context"

    with pytest.raises(LoadoutApplicationError) as caught:
        service.optimize(cast(OptimizeRequest, _requests()[0][1]), ExecutionControl.start())

    assert caught.value.code == (
        "loadout_revalidation_scope_mismatch" if mismatch == "revalidation" else "loadout_model_scope_mismatch"
    )
    assert delivery.candidates == []


@pytest.mark.parametrize(
    ("outcome", "code"),
    [
        (cast(SolverOutcome, object()), "loadout_solver_outcome_invalid"),
        (
            SolverOutcome(
                SolverStatus.CANCELLED,
                FrozenJsonObject.from_mapping({"partial": True}),
                None,
                False,
                True,
                True,
                partial=True,
                incomplete_reasons=("cancelled",),
            ),
            "loadout_partial_not_supported",
        ),
        (SolverOutcome(SolverStatus.CANCELLED, None, None, False, True, True), "loadout_cancelled"),
        (SolverOutcome(SolverStatus.UNKNOWN, None, None, False, True, True), "loadout_solver_unknown"),
    ],
)
def test_solver_terminal_states_map_without_canonicalizing_or_publishing(
    outcome: SolverOutcome,
    code: str,
) -> None:
    service, _, _, _, solver, _, _, delivery, events = _fixture()
    solver.outcome = outcome

    with pytest.raises(LoadoutApplicationError) as caught:
        service.optimize(cast(OptimizeRequest, _requests()[0][1]), ExecutionControl.start())

    assert caught.value.code == code
    assert delivery.candidates == []
    assert "canonical" not in events


@pytest.mark.parametrize(
    ("raised", "code", "exit_code"),
    [
        (KeyboardInterrupt(), "loadout_cancelled", 5),
        (RuntimeError("private adapter detail"), "loadout_application_internal", 10),
        (AppError("bad_input", "bad", EXIT_VALIDATION, {"field": "root"}), "bad_input", 2),
        (AppError("missing_data", "bad", EXIT_DATA_UNAVAILABLE), "missing_data", 3),
        (AppError("adapter_failed", "bad", EXIT_EXTERNAL), "adapter_failed", 4),
        (AppError("context_conflict", "bad", EXIT_CONFLICT), "context_conflict", 5),
        (AppError("unexpected_exit", "bad", 99), "unexpected_exit", 10),
    ],
)
def test_expected_platform_keyboard_and_unknown_errors_have_stable_safe_mapping(
    raised: BaseException,
    code: str,
    exit_code: int,
) -> None:
    service, _, validator, _, _, _, _, delivery, _ = _fixture()
    validator.exception = raised

    with pytest.raises(LoadoutApplicationError) as caught:
        service.optimize(cast(OptimizeRequest, _requests()[0][1]), ExecutionControl.start())

    assert caught.value.code == code
    assert caught.value.exit_code == exit_code
    assert delivery.candidates == []


@pytest.mark.parametrize("receipt_kind", ["untyped", "save", "count", "format"])
def test_delivery_receipt_must_exactly_match_explicit_request(receipt_kind: str) -> None:
    output = OutputOptions(SaveRequest("idem"), (ExportRequest(ExportFormat.JSON, "result.json"),))
    service, _, _, _, _, _, _, delivery, _ = _fixture()
    if receipt_kind == "untyped":
        delivery.receipt_override = object()
    elif receipt_kind == "save":
        delivery.receipt_override = DeliveryReceipt(PersistenceReceipt(False, False), ())
    elif receipt_kind == "count":
        delivery.receipt_override = DeliveryReceipt(PersistenceReceipt(True, True, "result"), ())
    else:
        delivery.receipt_override = DeliveryReceipt(
            PersistenceReceipt(True, True, "result"),
            (ExportReceipt(ExportFormat.MARKDOWN, "result.md", 1, "a" * 64),),
        )

    with pytest.raises(LoadoutApplicationError) as caught:
        service.optimize(cast(OptimizeRequest, _requests(output)[0][1]), ExecutionControl.start())

    assert caught.value.code.startswith("loadout_")
    assert delivery.candidates == []


def test_application_error_and_result_defensive_constructors_fail_closed() -> None:
    with pytest.raises(ValueError, match="category"):
        LoadoutApplicationError(cast(PortErrorCategory, "conflict"), "code", APPLICATION_PHASE_SEQUENCE[0])
    with pytest.raises(ValueError, match="code"):
        LoadoutApplicationError(PortErrorCategory.CONFLICT, " ", APPLICATION_PHASE_SEQUENCE[0])
    with pytest.raises(ValueError, match="phase"):
        LoadoutApplicationError(PortErrorCategory.CONFLICT, "code", cast(ExecutionPhase, "validate"))
    with pytest.raises(ValueError, match="supports_partial"):
        OperationBinding(*_fixture()[2:7], supports_partial=cast(bool, 1))

    service, *_ = _fixture()
    result = service.optimize(cast(OptimizeRequest, _requests()[0][1]), ExecutionControl.start())
    invalid_values = (
        {"schema_version": 2},
        {"command": cast(LoadoutCommand, "optimize")},
        {"network_requested": True},
        {"request": cast(FrozenJsonObject, {})},
        {"context_identity": ""},
        {"elapsed_ms": -1},
        {"partial": cast(bool, 1)},
        {"persistence": cast(PersistenceReceipt, object())},
        {"exports": cast(tuple[ExportReceipt, ...], [])},
        {"warnings": cast(tuple[str, ...], [])},
        {"incomplete_reasons": ("duplicate", "duplicate")},
        {"diagnostics": cast(tuple[ApplicationDiagnostic, ...], [])},
        {"diagnostics": (cast(ApplicationDiagnostic, "bad"),)},
    )
    for changes in invalid_values:
        with pytest.raises(ValueError):
            replace(result, **changes)


def test_result_with_export_serializes_receipt_and_posix_paths_are_redacted() -> None:
    output = OutputOptions(SaveRequest("export-result"), (ExportRequest(ExportFormat.JSON, "result.json"),))
    service, _, validator, _, _, _, _, _, _ = _fixture()
    result = service.optimize(cast(OptimizeRequest, _requests(output)[0][1]), ExecutionControl.start())

    assert cast(list[object], result.to_dict()["exports"])[0] == result.exports[0].to_dict()

    validator.error = LoadoutPortError(
        PortErrorCategory.EXTERNAL,
        "external_failed",
        parameters=FrozenJsonObject.from_mapping({"paths": ["/private/source.json"]}),
    )
    with pytest.raises(LoadoutApplicationError) as caught:
        service.optimize(cast(OptimizeRequest, _requests()[0][1]), ExecutionControl.start())
    assert caught.value.to_dict()["error"] == {
        "category": "external",
        "code": "external_failed",
        "phaseCode": "validate",
        "parameters": {"paths": ["source.json"]},
        "retryable": True,
    }


def test_service_rejects_non_execution_control_before_using_any_port() -> None:
    service, *_, events = _fixture()
    with pytest.raises(ValueError, match="ExecutionControl"):
        service.optimize(cast(OptimizeRequest, _requests()[0][1]), cast(ExecutionControl, object()))
    assert events == []
