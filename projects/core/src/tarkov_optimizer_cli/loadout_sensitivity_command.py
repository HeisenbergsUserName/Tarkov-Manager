"""T23-ready argparse fragment for the foreground sensitivity service.

The fragment intentionally does not import or mutate the root CLI.  T23 owns
registration and presentation; this module owns only sensitivity argv mapping
and execution against the public T22 service.
"""

from __future__ import annotations

import argparse
import time
from collections.abc import Callable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from tarkov_optimizer_cli.fee_options import register_fee_levels
from tarkov_optimizer_cli.loadout_execution import (
    DEFAULT_TIMEOUT_SECONDS,
    ExecutionControl,
    ProgressSink,
)
from tarkov_optimizer_cli.loadout_optimize_command import parse_attribute_bounds, register_attribute_bounds
from tarkov_optimizer_cli.loadout_requests import (
    LoadoutConstraints,
    OptimizeSpec,
    OutputOptions,
    PresetSpec,
    RecoveryPolicy,
    SensitivityAnalysis,
    SensitivityRequest,
)
from tarkov_optimizer_cli.loadout_sensitivity import normalized_slider_index, recoil_weight_grid
from tarkov_optimizer_cli.loadout_sensitivity_service import (
    CURRENT_LOG_PARAMETER,
    LoadoutSensitivityService,
    SensitivityServiceResult,
)
from tarkov_optimizer_cli.loadout_snapshot import SnapshotCapabilityProfile, SnapshotSelector


@dataclass(frozen=True, slots=True)
class SensitivityCommandPlan:
    request: SensitivityRequest


def register_loadout_sensitivity_parser(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> argparse.ArgumentParser:
    """Register only ``loadout sensitivity`` beneath T23's loadout parser."""
    parser = subparsers.add_parser(
        "sensitivity",
        help="analyze hard-budget and recoil-weight sensitivity",
    )
    parser.set_defaults(loadout_action="sensitivity")
    parser.add_argument("root_item_id")
    parser.add_argument("--mode", choices=("pve", "pvp", "pvps"), required=True)
    parser.add_argument("--build-mode", choices=("full", "incremental"), required=True)
    parser.add_argument("--preset-id")
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument("--profile-id")
    profile.add_argument("--profile-revision-id")
    parser.add_argument("--budget-max-rub", type=int)
    parser.add_argument("--budget-boundary-count", type=int, default=6)
    parser.add_argument("--axis", choices=("both", "budget", "weight"), default="both")
    parser.add_argument("--current-log-position", default="0.0")
    parser.add_argument("--recoil-weight-milli", type=int)
    parser.add_argument("--required-item", action="append", default=[])
    parser.add_argument("--excluded-item", action="append", default=[])
    parser.add_argument("--required-category", action="append", default=[])
    parser.add_argument("--excluded-category", action="append", default=[])
    register_attribute_bounds(parser)
    parser.add_argument("--locked-path", action="append", default=[])
    parser.add_argument("--locked-subtree-path", action="append", default=[])
    parser.add_argument("--flea-resale-item-limit", type=int, default=0)
    register_fee_levels(parser)
    parser.add_argument("--time-limit-seconds", type=float, default=DEFAULT_TIMEOUT_SECONDS)
    return parser


def plan_sensitivity_command(args: argparse.Namespace) -> SensitivityCommandPlan:
    """Map a parsed fragment to an immutable calculation request."""
    current_index = normalized_slider_index(_argument(args, "current_log_position"))
    weight_milli = _optional_integer(args, "recoil_weight_milli")
    if weight_milli is None:
        weight_milli = _grid_weight_milli(current_index)
    constraints = LoadoutConstraints(
        budget_max_rub=None if args.axis == "weight" else (_optional_integer(args, "budget_max_rub") or None),
        required_item_ids=_string_tuple(args, "required_item"),
        excluded_item_ids=_string_tuple(args, "excluded_item"),
        required_category_ids=_string_tuple(args, "required_category"),
        excluded_category_ids=_string_tuple(args, "excluded_category"),
        attribute_constraints=parse_attribute_bounds(
            _string_tuple(args, "min_attribute"), _string_tuple(args, "max_attribute")
        ),
        allow_unpriced=False,
        allow_sights=args.allow_sights,
    )
    build_mode = _argument(args, "build_mode")
    root_item_id = _argument(args, "root_item_id")
    if build_mode == "full":
        if _optional_argument(args, "preset_id") is not None:
            raise ValueError("--preset-id is valid only with --build-mode incremental")
        if _string_tuple(args, "locked_path") or _string_tuple(args, "locked_subtree_path"):
            raise ValueError("lock paths are valid only with --build-mode incremental")
        specification: OptimizeSpec | PresetSpec = OptimizeSpec(root_item_id, constraints, weight_milli)
    elif build_mode == "incremental":
        preset_id = _optional_argument(args, "preset_id")
        if preset_id is None:
            raise ValueError("--preset-id is required with --build-mode incremental")
        specification = PresetSpec(
            root_item_id,
            preset_id,
            constraints,
            weight_milli,
            _string_tuple(args, "locked_path"),
            _string_tuple(args, "locked_subtree_path"),
            RecoveryPolicy(
                flea_resale_item_limit=_integer(args, "flea_resale_item_limit"),
                intelligence_center_level=_integer(args, "intelligence_center_level"),
                hideout_management_level=_integer(args, "hideout_management_level"),
            ),
        )
    else:  # pragma: no cover - argparse choice, retained for direct callers
        raise ValueError("build mode must be full or incremental")

    axis = _argument(args, "axis")
    analysis = SensitivityAnalysis(
        budget_enabled=axis in {"both", "budget"},
        budget_boundary_count=_integer(args, "budget_boundary_count"),
        recoil_weight_enabled=axis in {"both", "weight"},
    )
    selector = SnapshotSelector(
        _argument(args, "mode"),
        SnapshotCapabilityProfile.OPTIMIZATION,
        profile_revision_id=_optional_argument(args, "profile_revision_id"),
        profile_id=_optional_argument(args, "profile_id"),
        parameters=((CURRENT_LOG_PARAMETER, current_index),),
    )
    request = SensitivityRequest(selector, specification, analysis, OutputOptions())

    return SensitivityCommandPlan(request)


def execute_loadout_sensitivity_command(
    args: argparse.Namespace,
    service: LoadoutSensitivityService,
    *,
    progress_sink: ProgressSink | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> SensitivityServiceResult:
    """Execute the plan under one deadline captured before request mapping."""
    execution = ExecutionControl.start(
        args.time_limit_seconds,
        clock=clock,
        progress_sink=progress_sink,
    )
    plan = plan_sensitivity_command(args)
    return service.analyze(plan.request, execution)


def parse_sensitivity_point(value: str) -> tuple[str, int]:
    """Parse the stable ``budget:N`` or ``recoil_weight:N`` selector."""
    if not isinstance(value, str) or value.count(":") != 1:
        raise ValueError("selected point must be AXIS:INDEX")
    axis, raw_index = value.split(":", 1)
    if axis not in {"budget", "recoil_weight"}:
        raise ValueError("selected point axis must be budget or recoil_weight")
    try:
        point_index = int(raw_index)
    except ValueError as error:
        raise ValueError("selected point index must be an integer") from error
    if str(point_index) != raw_index:
        raise ValueError("selected point index must use canonical integer syntax")
    return axis, point_index


def _grid_weight_milli(index: int) -> int:
    point = recoil_weight_grid()[index]
    return int((point.weight * Decimal(1000)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _argument(args: argparse.Namespace, name: str) -> str:
    value = getattr(args, name, None)
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{name} must be a trimmed nonempty string")
    return value


def _optional_argument(args: argparse.Namespace, name: str) -> str | None:
    value = getattr(args, name, None)
    return None if value is None else _argument(args, name)


def _integer(args: argparse.Namespace, name: str) -> int:
    value = getattr(args, name, None)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    return value


def _optional_integer(args: argparse.Namespace, name: str) -> int | None:
    value = getattr(args, name, None)
    return None if value is None else _integer(args, name)


def _string_tuple(args: argparse.Namespace, name: str) -> tuple[str, ...]:
    value = getattr(args, name, ())
    if not isinstance(value, (list, tuple)) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{name} must contain strings")
    return tuple(value)


__all__ = [
    "SensitivityCommandPlan",
    "execute_loadout_sensitivity_command",
    "parse_sensitivity_point",
    "plan_sensitivity_command",
    "register_loadout_sensitivity_parser",
]
