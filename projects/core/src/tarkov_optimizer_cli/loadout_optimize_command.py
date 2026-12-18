"""T23-ready argparse and dispatch fragment for ``loadout optimize``."""

from __future__ import annotations

import argparse
import json

from tarkov_optimizer_cli.errors import AppError, validation_error
from tarkov_optimizer_cli.loadout_application import (
    LoadoutApplicationError,
    LoadoutApplicationResult,
    LoadoutApplicationService,
)
from tarkov_optimizer_cli.loadout_execution import OPTIMIZE_TIMEOUT_SECONDS, ExecutionControl, ProgressSink
from tarkov_optimizer_cli.loadout_ports import JsonValue
from tarkov_optimizer_cli.loadout_requests import (
    AttributeConstraint,
    LoadoutConstraints,
    OptimizeRequest,
    OptimizeSpec,
    RootProcurementPolicy,
)
from tarkov_optimizer_cli.loadout_snapshot import SnapshotCapabilityProfile, SnapshotSelector


def register_unpriced_policy(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--unpriced-policy",
        choices=("off", "unlimited", "on"),
        default="off",
        help="缺价路线参与策略。off 排除，unlimited 仅无预算上限时允许，on 只限制已知支出，实际总价可能超限。",
    )


def allow_unpriced(args: argparse.Namespace) -> bool:
    return bool(args.unpriced_policy == "on" or (args.unpriced_policy == "unlimited" and not args.budget_max_rub))


def register_loadout_optimize_command(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> argparse.ArgumentParser:
    """Register only the task-owned leaf; T23 owns the parent and root parser."""
    parser = subparsers.add_parser("optimize", help="从零优化一棵完整武器配装树", allow_abbrev=False)
    parser.add_argument("root_item_id")
    parser.add_argument("--mode", required=True, choices=("pve", "pvp", "pvps"))
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument("--profile", dest="profile_id")
    profile.add_argument("--profile-revision", dest="profile_revision_id")
    parser.add_argument("--budget", type=int, dest="budget_max_rub")
    parser.add_argument("--require-item", action="append", default=[], dest="required_item_ids")
    parser.add_argument("--exclude-item", action="append", default=[], dest="excluded_item_ids")
    parser.add_argument("--require-category", action="append", default=[], dest="required_category_ids")
    parser.add_argument("--exclude-category", action="append", default=[], dest="excluded_category_ids")
    register_attribute_bounds(parser)
    register_unpriced_policy(parser)
    parser.add_argument(
        "--root-owned",
        action="store_true",
        help="已拥有本体，预算和支出只计配件；默认计入本体价格",
    )
    parser.add_argument("--recoil-weight-milli", type=int, default=3000)
    parser.add_argument("--objective-version", default="loadout-objective-v1")
    parser.add_argument("--rules-version", default="loadout-v1")
    parser.add_argument("--time-limit", type=float, default=OPTIMIZE_TIMEOUT_SECONDS, dest="time_limit_seconds")
    return parser


def optimize_request_from_namespace(args: argparse.Namespace) -> OptimizeRequest:
    try:
        constraints = LoadoutConstraints(
            budget_max_rub=args.budget_max_rub or None,
            required_item_ids=tuple(args.required_item_ids),
            excluded_item_ids=tuple(args.excluded_item_ids),
            required_category_ids=tuple(args.required_category_ids),
            excluded_category_ids=tuple(args.excluded_category_ids),
            attribute_constraints=parse_attribute_bounds(args.min_attribute, args.max_attribute),
            allow_unpriced=allow_unpriced(args),
            allow_sights=args.allow_sights,
        )
        return OptimizeRequest(
            SnapshotSelector(
                args.mode,
                SnapshotCapabilityProfile.OPTIMIZATION,
                profile_revision_id=args.profile_revision_id,
                profile_id=args.profile_id,
                rules_version=args.rules_version,
            ),
            OptimizeSpec(
                args.root_item_id,
                constraints,
                args.recoil_weight_milli,
                args.objective_version,
            ),
            root_procurement_policy=(RootProcurementPolicy.OWNED if args.root_owned else RootProcurementPolicy.INCLUDE),
        )
    except (TypeError, ValueError) as error:
        raise validation_error("loadout_optimize_arguments_invalid", str(error)) from error


def dispatch_loadout_optimize_command(
    args: argparse.Namespace,
    service: LoadoutApplicationService,
    *,
    progress_sink: ProgressSink | None = None,
) -> dict[str, JsonValue]:
    request = optimize_request_from_namespace(args)
    try:
        result = service.optimize(
            request,
            ExecutionControl.start(args.time_limit_seconds, progress_sink=progress_sink),
        )
    except ValueError as error:
        raise validation_error("loadout_optimize_arguments_invalid", str(error)) from error
    except LoadoutApplicationError as error:
        raise _application_error(error, "Loadout optimization failed.") from error
    return result.to_dict()


def render_optimize_result(result: LoadoutApplicationResult, output_format: str) -> str:
    """Render both formats from the same immutable application result."""
    payload = result.to_dict()
    if output_format == "json":
        return json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n"
    if output_format != "human":
        raise ValueError("output_format must be human or json")
    domain = payload["domain"]
    if not isinstance(domain, dict):  # pragma: no cover - frozen result contract enforces this
        raise ValueError("optimize result domain is invalid")
    tree = domain.get("tree")
    tree_rows = tree if isinstance(tree, dict) else {}
    persistence = payload["persistence"]
    persistence_rows = persistence if isinstance(persistence, dict) else {}
    return (
        f"command: {payload['command']}\n"
        f"status: {payload['status']}\n"
        f"feasible: {'yes' if domain['feasible'] else 'no'}\n"
        f"solutionId: {tree_rows.get('solutionId', '-')}\n"
        f"actualCostRUB: {tree_rows.get('actualCostRUB', '-')}\n"
        f"contextIdentity: {payload['contextIdentity']}\n"
        f"saved: {'yes' if persistence_rows.get('saved') else 'no'}\n"
    )


def register_attribute_bounds(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--allow-sights", action="store_true", help="允许游戏目录中的瞄具及瞄具基座参与配装")
    parser.add_argument("--min-attribute", action="append", default=[], metavar="NAME=MILLI")
    parser.add_argument("--max-attribute", action="append", default=[], metavar="NAME=MILLI")


def parse_attribute_bounds(
    minimums: tuple[str, ...] | list[str], maximums: tuple[str, ...] | list[str]
) -> tuple[AttributeConstraint, ...]:
    values: dict[str, dict[str, int]] = {}
    for direction, rows in (("minimum", minimums), ("maximum", maximums)):
        for row in rows:
            name, separator, raw_value = row.partition("=")
            if not separator or not name or name != name.strip():
                raise ValueError("attribute constraints must use NAME=MILLI")
            try:
                value = int(raw_value)
            except ValueError as error:
                raise ValueError("attribute constraint values must be integers") from error
            if direction in values.setdefault(name, {}):
                raise ValueError("attribute constraint directions must be unique per name")
            values[name][direction] = value
    return tuple(
        AttributeConstraint(name, parts.get("minimum"), parts.get("maximum")) for name, parts in sorted(values.items())
    )


def _application_error(error: LoadoutApplicationError, message: str) -> AppError:
    return AppError(
        error.code,
        error.command_message(message),
        error.exit_code,
        {
            "category": error.category.value,
            "phaseCode": error.phase.value,
            "parameters": error.parameters.to_dict(),
        },
    )


__all__ = [
    "dispatch_loadout_optimize_command",
    "optimize_request_from_namespace",
    "register_loadout_optimize_command",
    "render_optimize_result",
]
