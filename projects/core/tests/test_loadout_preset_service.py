from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import replace
from typing import cast

import pytest

from tarkov_optimizer_cli.economy_repository import ComputationContext
from tarkov_optimizer_cli.errors import EXIT_CONFLICT, AppError
from tarkov_optimizer_cli.loadout_catalog_repository import LoadedLoadoutCatalog
from tarkov_optimizer_cli.loadout_economy import LoadoutEconomyProjection
from tarkov_optimizer_cli.loadout_execution import (
    CancellationReason,
    ExecutionControl,
    ExecutionPhase,
    ProgressSnapshot,
)
from tarkov_optimizer_cli.loadout_ports import (
    ApplicationDiagnostic,
    DeliveryCandidate,
    DeliveryReceipt,
    ExportReceipt,
    FrozenJsonObject,
    PersistenceReceipt,
    RevalidationOutcome,
    SolverStatus,
)
from tarkov_optimizer_cli.loadout_preset_command import (
    dispatch_loadout_preset,
    preset_request_from_namespace,
    register_loadout_preset_parser,
)
from tarkov_optimizer_cli.loadout_preset_service import (
    LoadoutPresetService,
    PresetLifecycleCandidate,
    PresetRecoveryAllocation,
)
from tarkov_optimizer_cli.loadout_requests import (
    ExportFormat,
    ExportRequest,
    LoadoutCommand,
    LoadoutConstraints,
    OutputOptions,
    PresetRequest,
    PresetSpec,
    RecoveryPolicy,
    SaveRequest,
)
from tarkov_optimizer_cli.loadout_snapshot import (
    FrozenLoadoutSnapshot,
    SnapshotCapabilityProfile,
    SnapshotSelector,
)


def _context(*, generation: str = "eco-1") -> ComputationContext:
    return ComputationContext(16, "pve", "cat-1", generation, "profile-1", "loadout-v1", ())


def _snapshot(context: ComputationContext | None = None) -> FrozenLoadoutSnapshot:
    selected = context or _context()
    selector = SnapshotSelector(
        selected.mode,
        SnapshotCapabilityProfile.OPTIMIZATION,
        profile_revision_id=selected.profile_revision,
    )
    return FrozenLoadoutSnapshot(
        selected,
        cast(LoadedLoadoutCatalog, object()),
        cast(LoadoutEconomyProjection, object()),
        "2026-09-29T00:00:00Z",
        SnapshotCapabilityProfile.OPTIMIZATION,
        selector,
    )


def _request(
    *,
    output: OutputOptions | None = None,
    budget: int | None = 60_000,
    allow_unpriced: bool = False,
) -> PresetRequest:
    selector = SnapshotSelector(
        "pve",
        SnapshotCapabilityProfile.OPTIMIZATION,
        profile_revision_id="profile-1",
    )
    return PresetRequest(
        selector,
        PresetSpec(
            "gun",
            "preset-official",
            LoadoutConstraints(budget_max_rub=budget, allow_unpriced=allow_unpriced),
            3000,
            ("root/scope",),
            ("root/rail",),
            RecoveryPolicy(flea_resale_item_limit=1),
        ),
        output or OutputOptions(),
    )


def _delivery(request: PresetRequest, context: ComputationContext) -> DeliveryCandidate:
    return DeliveryCandidate(
        LoadoutCommand.PRESET,
        SolverStatus.OPTIMAL,
        FrozenJsonObject.from_mapping(request.to_dict()),
        FrozenJsonObject.from_mapping(context.as_dict()),
        context.identity,
        FrozenJsonObject.from_mapping({"contract": "loadout.preset.v1", "storage": {"completeTree": True}}),
        False,
        (),
        warnings=("missing_recovery_quote",),
    )


def _candidate(request: PresetRequest, context: ComputationContext) -> PresetLifecycleCandidate:
    allocations = (
        PresetRecoveryAllocation("i-stock", "root/stock", "flea", 20_000, 8_000),
        PresetRecoveryAllocation("i-grip", "root/grip", "trader", 10_000, -2_000, "flea_not_better"),
        PresetRecoveryAllocation("i-adapter", "root/adapter", "trader", 0, None, "missing_recovery_quote"),
    )
    return PresetLifecycleCandidate(
        _delivery(request, context),
        "preset-official",
        ("i-adapter", "i-dup-a", "i-dup-b", "i-grip", "i-rail", "i-rail-optic", "i-scope", "i-stock"),
        ("adapter", "optic-dup", "optic-dup", "grip", "rail", "rail-optic", "scope", "stock"),
        (
            "root/adapter",
            "root/dup-a",
            "root/dup-b",
            "root/grip",
            "root/rail",
            "root/rail/optic",
            "root/scope",
            "root/stock",
        ),
        ("root/rail", "root/rail/optic", "root/scope"),
        ("gun", "laser", "rail", "scope", "stock-new"),
        "quotes-1",
        allocations,
        90_000,
        30_000,
        60_000,
        "unavailable",
    )


class _SnapshotPort:
    def __init__(self, snapshot: FrozenLoadoutSnapshot) -> None:
        self.snapshot = snapshot
        self.drift = False
        self.cancel_execution: ExecutionControl | None = None

    def freeze(self, selector: SnapshotSelector) -> FrozenLoadoutSnapshot:
        assert selector.mode == self.snapshot.context.mode
        return self.snapshot

    def assert_current(self, snapshot: FrozenLoadoutSnapshot) -> None:
        assert snapshot is self.snapshot
        if self.cancel_execution is not None:
            self.cancel_execution.stop_token.request_stop(CancellationReason.EXPLICIT)
        if self.drift:
            raise AppError("loadout_snapshot_drift", "drift", EXIT_CONFLICT)


class _Evaluator:
    def __init__(self, candidate: PresetLifecycleCandidate) -> None:
        self.candidate = candidate
        self.cancel_after = False

    def evaluate(
        self,
        request: PresetRequest,
        snapshot: FrozenLoadoutSnapshot,
        execution: ExecutionControl,
    ) -> PresetLifecycleCandidate:
        assert request.specification.preset_id == "preset-official"
        assert snapshot.context.mode == "pve"
        assert execution.poll().requested is False
        if self.cancel_after:
            execution.stop_token.request_stop(CancellationReason.EXPLICIT)
        return self.candidate


class _Revalidator:
    def __init__(self, context_identity: str) -> None:
        self.outcome = RevalidationOutcome(True, context_identity, (ApplicationDiagnostic("full_tree_revalidated"),))
        self.cancel_execution: ExecutionControl | None = None

    def revalidate(
        self,
        request: PresetRequest,
        snapshot: FrozenLoadoutSnapshot,
        candidate: PresetLifecycleCandidate,
    ) -> RevalidationOutcome:
        assert request.specification.preset_id == candidate.authoritative_preset_id
        assert snapshot.context.mode == "pve"
        if self.cancel_execution is not None:
            self.cancel_execution.stop_token.request_stop(CancellationReason.EXPLICIT)
        return self.outcome


class _Delivery:
    def __init__(self) -> None:
        self.calls: list[DeliveryCandidate] = []
        self.fail = False
        self.override: object | None = None

    def deliver(self, candidate: DeliveryCandidate, output: OutputOptions) -> DeliveryReceipt:
        if self.fail:
            raise AppError("delivery_rolled_back", "rollback", EXIT_CONFLICT)
        self.calls.append(candidate)
        if self.override is not None:
            return cast(DeliveryReceipt, self.override)
        exports = tuple(ExportReceipt(row.format, "result.json", 2, "a" * 64) for row in output.exports)
        return DeliveryReceipt(PersistenceReceipt(True, True, "result-child"), exports)


class _CancelOnFinalDelivery:
    def __init__(self) -> None:
        self.execution: ExecutionControl | None = None

    def emit(self, progress: ProgressSnapshot) -> None:
        if progress.phase is ExecutionPhase.DELIVER and progress.completed_units == 4:
            assert self.execution is not None
            self.execution.stop_token.request_stop(CancellationReason.EXPLICIT)


def _service(
    request: PresetRequest,
) -> tuple[LoadoutPresetService, _SnapshotPort, _Evaluator, _Revalidator, _Delivery]:
    snapshot = _snapshot()
    snapshot_port = _SnapshotPort(snapshot)
    evaluator = _Evaluator(_candidate(request, snapshot.context))
    revalidator = _Revalidator(snapshot.context_identity)
    delivery = _Delivery()
    return (
        LoadoutPresetService(snapshot_port, evaluator, revalidator, delivery),
        snapshot_port,
        evaluator,
        revalidator,
        delivery,
    )


def test_preset_golden_duplicate_instances_locks_net_cost_and_missing_quote() -> None:
    request = _request()
    service, _, evaluator, _, delivery = _service(request)

    result = service.run(request, ExecutionControl.start())

    assert result.status is SolverStatus.OPTIMAL
    assert result.persistence == PersistenceReceipt(False, False)
    assert result.diagnostics[0].code == "full_tree_revalidated"
    assert delivery.calls == []
    assert evaluator.candidate.baseline_item_ids.count("optic-dup") == 2
    assert evaluator.candidate.net_upgrade_rub == 60_000
    assert next(row for row in evaluator.candidate.recovery_allocations if row.instance_id == "i-adapter").reason == (
        "missing_recovery_quote"
    )


def test_preset_save_export_runs_only_after_revalidation_and_uses_one_frozen_result() -> None:
    output = OutputOptions(SaveRequest("preset-idem"), (ExportRequest(ExportFormat.JSON, "result.json"),))
    request = _request(output=output)
    service, _, _, _, delivery = _service(request)

    result = service.run(request, ExecutionControl.start())

    assert result.persistence.saved is True
    assert result.persistence.result_id == "result-child"
    assert result.exports[0].format is ExportFormat.JSON
    assert len(delivery.calls) == 1
    assert delivery.calls[0].diagnostics[0].code == "full_tree_revalidated"


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda row: replace(row, authoritative_preset_id="other"), "loadout_default_preset_mismatch"),
        (
            lambda row: replace(row, retained_instance_paths=("root/rail", "root/scope")),
            "loadout_locked_path_replaced",
        ),
        (
            lambda row: replace(row, direct_acquisition_included_in_cost=True),
            "loadout_preset_acquisition_double_counted",
        ),
        (lambda row: replace(row, net_upgrade_rub=59_999), "loadout_incremental_net_cost_mismatch"),
        (lambda row: replace(row, removed_recovery_net_rub=29_999), "loadout_incremental_net_cost_mismatch"),
        (
            lambda row: replace(row, incremental_purchase_rub=None),
            "loadout_incremental_cost_completeness_mismatch",
        ),
    ],
)
def test_preset_contract_failures_never_deliver(
    mutate: Callable[[PresetLifecycleCandidate], PresetLifecycleCandidate],
    code: str,
) -> None:
    request = _request()
    service, _, evaluator, _, delivery = _service(request)
    evaluator.candidate = mutate(evaluator.candidate)

    with pytest.raises(AppError) as caught:
        service.run(request, ExecutionControl.start())

    assert caught.value.code == code
    assert delivery.calls == []


def test_preset_revalidation_stale_context_and_rollback_fail_closed() -> None:
    request = _request(output=OutputOptions(SaveRequest("save")))
    service, snapshot, _, revalidator, delivery = _service(request)
    revalidator.outcome = RevalidationOutcome(
        False, snapshot.snapshot.context_identity, (ApplicationDiagnostic("bad"),)
    )
    with pytest.raises(AppError) as invalid:
        service.run(request, ExecutionControl.start())
    assert invalid.value.code == "loadout_revalidation_failed"
    assert delivery.calls == []

    revalidator.outcome = RevalidationOutcome(True, snapshot.snapshot.context_identity)
    snapshot.drift = True
    with pytest.raises(AppError) as stale:
        service.run(request, ExecutionControl.start())
    assert stale.value.code == "loadout_snapshot_drift"
    assert delivery.calls == []

    snapshot.drift = False
    delivery.fail = True
    with pytest.raises(AppError) as rollback:
        service.run(request, ExecutionControl.start())
    assert rollback.value.code == "delivery_rolled_back"
    assert delivery.calls == []


def test_preset_negative_net_cost_is_not_clamped_and_cancel_stops_before_evaluation() -> None:
    request = _request(budget=0)
    service, _, evaluator, _, delivery = _service(request)
    evaluator.candidate = replace(
        evaluator.candidate,
        incremental_purchase_rub=20_000,
        removed_recovery_net_rub=30_000,
        net_upgrade_rub=-10_000,
    )
    assert service.run(request, ExecutionControl.start()).status is SolverStatus.OPTIMAL
    assert delivery.calls == []

    execution = ExecutionControl.start()
    execution.stop_token.request_stop(CancellationReason.EXPLICIT)
    with pytest.raises(AppError) as cancelled:
        service.run(request, execution)
    assert cancelled.value.code == "loadout_cancelled"


def test_preset_cancellation_after_each_external_stage_never_delivers() -> None:
    request = _request(output=OutputOptions(SaveRequest("save")))
    for stage in ("evaluation", "revalidation", "snapshot", "delivery"):
        service, snapshot, evaluator, revalidator, delivery = _service(request)
        sink = _CancelOnFinalDelivery() if stage == "delivery" else None
        execution = ExecutionControl.start(progress_sink=sink)
        if sink is not None:
            sink.execution = execution
        if stage == "evaluation":
            evaluator.cancel_after = True
        elif stage == "revalidation":
            revalidator.cancel_execution = execution
        elif stage == "snapshot":
            snapshot.cancel_execution = execution
        with pytest.raises(AppError) as cancelled:
            service.run(request, execution)
        assert cancelled.value.code == "loadout_cancelled"
        assert delivery.calls == []


def test_preset_unknown_purchase_cost_requires_explicit_incomplete_preview_policy() -> None:
    denied = _request(budget=None)
    service, _, evaluator, _, delivery = _service(denied)
    evaluator.candidate = replace(
        evaluator.candidate,
        delivery=replace(evaluator.candidate.delivery, incomplete_reasons=("purchase_quote_missing",)),
        incremental_purchase_rub=None,
        net_upgrade_rub=None,
    )
    with pytest.raises(AppError) as forbidden:
        service.run(denied, ExecutionControl.start())
    assert forbidden.value.code == "loadout_unpriced_purchase_forbidden"
    assert delivery.calls == []

    allowed = _request(budget=None, allow_unpriced=True)
    service, _, evaluator, _, delivery = _service(allowed)
    evaluator.candidate = replace(
        evaluator.candidate,
        delivery=replace(evaluator.candidate.delivery, incomplete_reasons=("purchase_quote_missing",)),
        incremental_purchase_rub=None,
        net_upgrade_rub=None,
    )
    result = service.run(allowed, ExecutionControl.start())
    assert result.incomplete_reasons == ("purchase_quote_missing",)
    assert delivery.calls == []

    budgeted = _request(allow_unpriced=True)
    service, _, evaluator, _, delivery = _service(budgeted)
    evaluator.candidate = replace(
        evaluator.candidate,
        delivery=replace(evaluator.candidate.delivery, incomplete_reasons=("purchase_quote_missing",)),
        incremental_purchase_rub=None,
        net_upgrade_rub=None,
    )
    with pytest.raises(AppError) as unsupported:
        service.run(budgeted, ExecutionControl.start())
    assert unsupported.value.code == "loadout_unpriced_purchase_evidence_missing"
    assert delivery.calls == []

    missing_evidence = _request(budget=None, allow_unpriced=True)
    service, _, evaluator, _, delivery = _service(missing_evidence)
    evaluator.candidate = replace(
        evaluator.candidate,
        incremental_purchase_rub=None,
        net_upgrade_rub=None,
    )
    with pytest.raises(AppError) as missing:
        service.run(missing_evidence, ExecutionControl.start())
    assert missing.value.code == "loadout_unpriced_purchase_evidence_missing"
    assert delivery.calls == []


def test_preset_command_fragment_maps_argv_and_dispatches() -> None:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    register_loadout_preset_parser(subparsers)
    args = parser.parse_args(
        [
            "preset",
            "--root",
            "gun",
            "--preset",
            "preset-official",
            "--mode",
            "pve",
            "--profile-revision",
            "profile-1",
            "--budget",
            "60000",
            "--lock-path",
            "root/scope",
            "--lock-subtree",
            "root/rail",
            "--flea-resale-item-limit",
            "1",
        ]
    )
    request = preset_request_from_namespace(args)
    service, *_ = _service(request)

    payload = dispatch_loadout_preset(args, service, ExecutionControl.start())

    assert payload["command"] == "preset"
    operation = cast(dict[str, object], cast(dict[str, object], payload["request"])["operation"])
    assert operation["baseline"] == {"type": "default_preset", "presetId": "preset-official"}


def test_preset_value_objects_and_incomplete_save_reject_ambiguous_inputs() -> None:
    with pytest.raises(ValueError, match="positive advantage"):
        PresetRecoveryAllocation("i", "p", "flea", 1, 0)
    with pytest.raises(ValueError, match="source"):
        PresetRecoveryAllocation("i", "p", "unknown", 1)
    request = _request(output=OutputOptions(SaveRequest("save")))
    service, _, evaluator, _, delivery = _service(request)
    evaluator.candidate = replace(
        evaluator.candidate,
        delivery=replace(evaluator.candidate.delivery, incomplete_reasons=("solver_not_proven",)),
    )
    with pytest.raises(AppError) as caught:
        service.run(request, ExecutionControl.start())
    assert caught.value.code == "loadout_incomplete_save_unsupported"
    assert delivery.calls == []


def test_preset_candidate_budget_and_delivery_receipts_fail_closed() -> None:
    request = _request(output=OutputOptions(SaveRequest("save")))
    service, _, evaluator, _, delivery = _service(request)
    evaluator.candidate = cast(PresetLifecycleCandidate, object())
    with pytest.raises(AppError) as candidate:
        service.run(request, ExecutionControl.start())
    assert candidate.value.code == "loadout_preset_candidate_invalid"
    assert delivery.calls == []

    service, _, evaluator, _, delivery = _service(request)
    evaluator.candidate = replace(
        evaluator.candidate,
        incremental_purchase_rub=100_000,
        net_upgrade_rub=70_000,
    )
    with pytest.raises(AppError) as budget:
        service.run(request, ExecutionControl.start())
    assert budget.value.code == "loadout_incremental_budget_exceeded"
    assert delivery.calls == []

    cases = (
        (object(), "loadout_delivery_receipt_invalid"),
        (DeliveryReceipt(PersistenceReceipt(False, False), ()), "loadout_delivery_receipt_mismatch"),
        (
            DeliveryReceipt(
                PersistenceReceipt(True, True, "result-child"), (ExportReceipt(ExportFormat.JSON, "x", 1, "a" * 64),)
            ),
            "loadout_export_receipt_mismatch",
        ),
    )
    for receipt, code in cases:
        service, _, _, _, delivery = _service(request)
        delivery.override = receipt
        with pytest.raises(AppError) as invalid:
            service.run(request, ExecutionControl.start())
        assert invalid.value.code == code


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (
            lambda row: replace(row, delivery=replace(row.delivery, command=LoadoutCommand.OPTIMIZE)),
            "loadout_preset_command_mismatch",
        ),
        (
            lambda row: replace(row, delivery=replace(row.delivery, context_identity="wrong")),
            "loadout_preset_context_mismatch",
        ),
        (
            lambda row: replace(row, delivery=replace(row.delivery, request=FrozenJsonObject.from_mapping({}))),
            "loadout_preset_request_mismatch",
        ),
        (
            lambda row: replace(row, delivery=replace(row.delivery, status=SolverStatus.INFEASIBLE)),
            "loadout_preset_status_not_publishable",
        ),
        (
            lambda row: replace(row, retained_instance_paths=(*row.retained_instance_paths, "root/foreign")),
            "loadout_retained_path_not_in_baseline",
        ),
        (
            lambda row: replace(
                row,
                baseline_instance_paths=tuple(
                    "root/unlocked" if path == "root/scope" else path for path in row.baseline_instance_paths
                ),
                retained_instance_paths=tuple(path for path in row.retained_instance_paths if path != "root/scope"),
            ),
            "loadout_locked_path_missing",
        ),
        (
            lambda row: replace(row, recovery_allocations=row.recovery_allocations[:-1]),
            "loadout_recovery_total_mismatch",
        ),
        (
            lambda row: replace(
                row,
                recovery_allocations=(
                    *row.recovery_allocations,
                    PresetRecoveryAllocation("extra", "root/extra", "flea", 0, 1),
                ),
            ),
            "loadout_flea_recovery_limit_exceeded",
        ),
        (lambda row: replace(row, net_upgrade_rub=60_001), "loadout_incremental_net_cost_mismatch"),
    ],
)
def test_preset_adapter_contract_edges_fail_before_delivery(
    mutate: Callable[[PresetLifecycleCandidate], PresetLifecycleCandidate],
    code: str,
) -> None:
    request = _request()
    service, _, evaluator, _, delivery = _service(request)
    evaluator.candidate = mutate(evaluator.candidate)

    with pytest.raises(AppError) as caught:
        service.run(request, ExecutionControl.start())

    assert caught.value.code == code
    assert delivery.calls == []


def test_preset_revalidation_scope_and_input_types_fail_closed() -> None:
    request = _request()
    service, _, _, revalidator, delivery = _service(request)
    revalidator.outcome = RevalidationOutcome(True, "wrong")
    with pytest.raises(AppError) as scope:
        service.run(request, ExecutionControl.start())
    assert scope.value.code == "loadout_revalidation_scope_mismatch"
    assert delivery.calls == []

    with pytest.raises(AppError) as bad_request:
        service.run(cast(PresetRequest, object()), ExecutionControl.start())
    assert bad_request.value.code == "loadout_preset_request_invalid"
    with pytest.raises(ValueError, match="ExecutionControl"):
        service.run(request, cast(ExecutionControl, object()))


def test_preset_value_object_shape_guards() -> None:
    request = _request()
    context = _context()
    candidate = _candidate(request, context)
    with pytest.raises(ValueError, match="trimmed"):
        PresetRecoveryAllocation(" i", "p", "trader", 0)
    with pytest.raises(ValueError, match="nonnegative"):
        PresetRecoveryAllocation("i", "p", "trader", -1)
    with pytest.raises(ValueError, match="reason"):
        PresetRecoveryAllocation("i", "p", "trader", 0, reason=" ")
    with pytest.raises(ValueError, match="DeliveryCandidate"):
        replace(candidate, delivery=cast(DeliveryCandidate, object()))
    with pytest.raises(ValueError, match="baseline_item_ids"):
        replace(candidate, baseline_item_ids=cast(tuple[str, ...], ["item"]))
    with pytest.raises(ValueError, match="equal cardinality"):
        replace(candidate, baseline_item_ids=("item",))
    with pytest.raises(ValueError, match="typed tuple"):
        replace(candidate, recovery_allocations=cast(tuple[PresetRecoveryAllocation, ...], (object(),)))
    duplicate = PresetRecoveryAllocation("i-stock", "other", "trader", 0)
    with pytest.raises(ValueError, match="instance IDs"):
        replace(candidate, recovery_allocations=(*candidate.recovery_allocations, duplicate))
    duplicate_path = PresetRecoveryAllocation("other", "root/stock", "trader", 0)
    with pytest.raises(ValueError, match="paths"):
        replace(candidate, recovery_allocations=(*candidate.recovery_allocations, duplicate_path))
    with pytest.raises(ValueError, match="integer or None"):
        replace(candidate, net_upgrade_rub=cast(int, 1.5))
    with pytest.raises(ValueError, match="boolean"):
        replace(candidate, direct_acquisition_included_in_cost=cast(bool, 1))
    with pytest.raises(ValueError, match="tuple"):
        replace(candidate, final_instance_ids=cast(tuple[str, ...], ["instance"]))
    with pytest.raises(ValueError, match="duplicates"):
        replace(candidate, final_instance_ids=("instance", "instance"))


def test_preset_command_rejects_inline_output_options() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    register_loadout_preset_parser(commands)
    base = ["preset", "--root", "gun", "--preset", "preset-official", "--mode", "pve"]
    mapped = preset_request_from_namespace(parser.parse_args(base))
    assert not mapped.output.requested
    for flag in ("--save-key", "--export-json", "--export-markdown"):
        with pytest.raises(SystemExit):
            parser.parse_args([*base, flag, "removed"])
    with pytest.raises(AppError) as namespace:
        preset_request_from_namespace(parser.parse_args([*base, "--lock-path", "same", "--lock-path", "same"]))
    assert namespace.value.code == "loadout_preset_argument_invalid"
    with pytest.raises(SystemExit):
        parser.parse_args([*base, "--budget", "-1"])
    with pytest.raises(SystemExit):
        parser.parse_args([*base, "--budget", "not-an-integer"])
    with pytest.raises(SystemExit):
        parser.parse_args(["preset", "--root", " ", "--preset", "preset-official", "--mode", "pve"])
