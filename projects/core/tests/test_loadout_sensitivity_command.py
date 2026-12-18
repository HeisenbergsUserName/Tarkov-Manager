from __future__ import annotations

import argparse
from typing import cast

import pytest

from tarkov_optimizer_cli.loadout_execution import ExecutionControl, ExecutionPhase, ProgressSnapshot
from tarkov_optimizer_cli.loadout_ports import PersistenceReceipt
from tarkov_optimizer_cli.loadout_requests import OptimizeSpec, PresetSpec, SaveRequest, SensitivityRequest
from tarkov_optimizer_cli.loadout_sensitivity_command import (
    execute_loadout_sensitivity_command,
    parse_sensitivity_point,
    plan_sensitivity_command,
    register_loadout_sensitivity_parser,
)
from tarkov_optimizer_cli.loadout_sensitivity_service import (
    CURRENT_LOG_PARAMETER,
    LoadoutSensitivityService,
    SensitivityServiceResult,
)


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="tarkov loadout")
    register_loadout_sensitivity_parser(root.add_subparsers(dest="loadout_action"))
    return root


@pytest.mark.parametrize("amount, expected", [(None, None), ("0", None), ("10500", 10500)])
def test_public_budget_input_is_unlimited_for_zero_or_omitted(amount: str | None, expected: int | None) -> None:
    from tarkov_optimizer_cli.cli import build_parser
    from tarkov_optimizer_cli.loadout_optimize_command import optimize_request_from_namespace
    from tarkov_optimizer_cli.loadout_preset_command import preset_request_from_namespace

    root = build_parser()
    common = ["--mode", "pve"]
    budget = ["--budget", amount] if amount else []
    analysis_budget = ["--budget-max-rub", amount] if amount else []
    optimize = root.parse_args(["loadout", "optimize", "example", *common, *budget])
    preset = root.parse_args(["loadout", "preset", "--root", "example", "--preset", "base", *common, *budget])
    analysis = root.parse_args(["loadout", "sensitivity", "example", "--build-mode", "full", *common, *analysis_budget])
    assert optimize_request_from_namespace(optimize).specification.constraints.budget_max_rub == expected
    assert preset_request_from_namespace(preset).specification.constraints.budget_max_rub == expected
    assert plan_sensitivity_command(analysis).request.specification.constraints.budget_max_rub == expected


class ProgressCapture:
    def __init__(self) -> None:
        self.events: list[ProgressSnapshot] = []

    def emit(self, progress: ProgressSnapshot) -> None:
        self.events.append(progress)


class Service:
    def __init__(self) -> None:
        self.requests: list[SensitivityRequest] = []
        self.controls: list[ExecutionControl] = []
        self.run_saves: list[bool] = []
        self.selected_saves: list[tuple[str, int, SaveRequest, bool]] = []
        self.result = cast(SensitivityServiceResult, object())

    def analyze(self, request: SensitivityRequest, execution: ExecutionControl) -> SensitivityServiceResult:
        self.requests.append(request)
        self.controls.append(execution)
        execution.report(ExecutionPhase.VALIDATE, 0, 1)
        execution.report(ExecutionPhase.COMPLETE, 1, 1)
        return self.result

    def save_run(self, result: SensitivityServiceResult, *, save_partial: bool) -> PersistenceReceipt:
        assert result is self.result
        self.run_saves.append(save_partial)
        return PersistenceReceipt(True, True, "run-command")

    def save_selected(
        self,
        result: SensitivityServiceResult,
        *,
        axis: str,
        point_index: int,
        request: SaveRequest,
        save_partial: bool,
    ) -> PersistenceReceipt:
        assert result is self.result
        self.selected_saves.append((axis, point_index, request, save_partial))
        return PersistenceReceipt(True, True, "selected-command", "run-command")


def test_full_argv_maps_explicit_context_default_axes_and_fixed_weight_grid() -> None:
    args = parser().parse_args(
        [
            "sensitivity",
            "weapon-1",
            "--mode",
            "pve",
            "--build-mode",
            "full",
            "--budget-max-rub",
            "300000",
            "--current-log-position",
            "1.24",
            "--required-item",
            "mod-b",
            "--required-item",
            "mod-a",
        ]
    )

    plan = plan_sensitivity_command(args)

    assert isinstance(plan.request.specification, OptimizeSpec)
    assert plan.request.specification.constraints.required_item_ids == ("mod-a", "mod-b")
    assert plan.request.analysis.budget_enabled is True
    assert plan.request.analysis.budget_boundary_count == 6
    assert plan.request.analysis.recoil_weight_enabled is True
    assert plan.request.snapshot.parameters == ((CURRENT_LOG_PARAMETER, 112),)
    assert plan.request.analysis.log_step_tenths == 1
    assert plan.request.output.requested is False


def test_incremental_argv_preserves_locks_recovery_custom_axis() -> None:
    args = parser().parse_args(
        [
            "sensitivity",
            "weapon-1",
            "--mode",
            "pvps",
            "--build-mode",
            "incremental",
            "--preset-id",
            "preset-1",
            "--axis",
            "budget",
            "--budget-boundary-count",
            "9",
            "--locked-path",
            "root/slot-b",
            "--locked-path",
            "root/slot-a",
            "--flea-resale-item-limit",
            "2",
            "--intelligence-center-level",
            "3",
            "--hideout-management-level",
            "51",
        ]
    )

    plan = plan_sensitivity_command(args)

    assert isinstance(plan.request.specification, PresetSpec)
    assert plan.request.specification.locked_paths == ("root/slot-a", "root/slot-b")
    assert plan.request.specification.recovery.flea_resale_item_limit == 2
    assert plan.request.specification.recovery.intelligence_center_level == 3
    assert plan.request.specification.recovery.hideout_management_level == 51
    assert plan.request.analysis.budget_boundary_count == 9
    assert plan.request.analysis.recoil_weight_enabled is False
    assert not plan.request.output.requested


@pytest.mark.parametrize(
    "argv",
    [
        ["sensitivity", "weapon-1", "--mode", "pve", "--build-mode", "incremental"],
        [
            "sensitivity",
            "weapon-1",
            "--mode",
            "pve",
            "--build-mode",
            "full",
            "--preset-id",
            "preset-1",
        ],
        [
            "sensitivity",
            "weapon-1",
            "--mode",
            "pve",
            "--build-mode",
            "full",
            "--save-partial",
        ],
        [
            "sensitivity",
            "weapon-1",
            "--mode",
            "pve",
            "--build-mode",
            "full",
            "--save-selected",
            "budget:0",
        ],
    ],
)
def test_cross_argument_validation_fails_before_service(argv: list[str]) -> None:
    with pytest.raises(SystemExit if any(a.startswith("--save") for a in argv) else ValueError):
        plan_sensitivity_command(parser().parse_args(argv))


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("budget:0", ("budget", 0)),
        ("recoil_weight:-50", ("recoil_weight", -50)),
    ],
)
def test_selected_point_uses_stable_axis_index_syntax(value: str, expected: tuple[str, int]) -> None:
    assert parse_sensitivity_point(value) == expected


@pytest.mark.parametrize("value", ["budget", "other:0", "budget:+1", "budget:01", "budget:x"])
def test_selected_point_rejects_ambiguous_or_noncanonical_syntax(value: str) -> None:
    with pytest.raises(ValueError):
        parse_sensitivity_point(value)


def test_execute_captures_deadline_before_mapping_and_emits_phase_events() -> None:
    args = parser().parse_args(["sensitivity", "weapon-1", "--mode", "pve", "--build-mode", "full"])
    clock_calls: list[int] = []

    def clock() -> float:
        clock_calls.append(len(clock_calls))
        return 100.0

    capture = ProgressCapture()
    service = Service()
    result = execute_loadout_sensitivity_command(
        args,
        cast(LoadoutSensitivityService, service),
        progress_sink=capture,
        clock=clock,
    )

    assert result is service.result
    assert len(service.requests) == 1
    assert service.controls[0].deadline.started_at == 100.0
    assert clock_calls
    assert [event.phase for event in capture.events] == [ExecutionPhase.VALIDATE, ExecutionPhase.COMPLETE]
    assert service.run_saves == []
    assert service.selected_saves == []


def test_solver_does_not_accept_output_options() -> None:
    for flag in ("--save-run", "--save-selected", "--save-partial", "--selected-idempotency-key"):
        with pytest.raises(SystemExit):
            parser().parse_args(["sensitivity", "weapon-1", "--mode", "pve", "--build-mode", "full", flag])


def test_invalid_timeout_is_rejected_before_service_call() -> None:
    args = parser().parse_args(
        [
            "sensitivity",
            "weapon-1",
            "--mode",
            "pve",
            "--build-mode",
            "full",
            "--time-limit-seconds",
            "0.01",
        ]
    )
    service = Service()

    with pytest.raises(ValueError, match=r"0\.1 through 100"):
        execute_loadout_sensitivity_command(args, cast(LoadoutSensitivityService, service))
    assert service.requests == []


def test_full_mode_rejects_incremental_lock_paths() -> None:
    args = parser().parse_args(
        [
            "sensitivity",
            "weapon-1",
            "--mode",
            "pve",
            "--build-mode",
            "full",
            "--locked-path",
            "root/slot",
        ]
    )
    with pytest.raises(ValueError, match="incremental"):
        plan_sensitivity_command(args)
