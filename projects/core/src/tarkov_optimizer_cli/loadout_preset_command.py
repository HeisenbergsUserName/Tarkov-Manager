"""Parser/dispatch fragment for ``tarkov loadout preset``; T23 owns registration."""

from __future__ import annotations

import argparse
from collections.abc import Mapping

from tarkov_optimizer_cli.errors import validation_error
from tarkov_optimizer_cli.fee_options import register_fee_levels
from tarkov_optimizer_cli.loadout_execution import ExecutionControl
from tarkov_optimizer_cli.loadout_optimize_command import (
    allow_unpriced,
    parse_attribute_bounds,
    register_attribute_bounds,
    register_unpriced_policy,
)
from tarkov_optimizer_cli.loadout_preset_service import LoadoutPresetService
from tarkov_optimizer_cli.loadout_requests import (
    FleaPriceBasis,
    LoadoutConstraints,
    PresetRequest,
    PresetSpec,
    RecoveryPolicy,
)
from tarkov_optimizer_cli.loadout_snapshot import SnapshotCapabilityProfile, SnapshotSelector


def register_loadout_preset_parser(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
) -> argparse.ArgumentParser:
    parser = commands.add_parser("preset", help="从当前官方 defaultPreset 求净增量配装")
    parser.add_argument("--root", required=True, dest="root_item_id", type=_trimmed_text)
    parser.add_argument("--preset", required=True, dest="preset_id", type=_trimmed_text)
    parser.add_argument("--mode", required=True, choices=("pve", "pvp", "pvps"))
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument("--profile", dest="profile_id", type=_trimmed_text)
    profile.add_argument("--profile-revision", dest="profile_revision_id", type=_trimmed_text)
    parser.add_argument("--budget", type=_nonnegative_integer, dest="budget_max_rub")
    parser.add_argument("--recoil-weight-milli", type=_nonnegative_integer, default=3000)
    parser.add_argument("--require-item", action="append", default=[], type=_trimmed_text)
    parser.add_argument("--exclude-item", action="append", default=[], type=_trimmed_text)
    parser.add_argument("--require-category", action="append", default=[], type=_trimmed_text)
    parser.add_argument("--exclude-category", action="append", default=[], type=_trimmed_text)
    register_attribute_bounds(parser)
    parser.add_argument("--lock-path", action="append", default=[], dest="locked_paths", type=_trimmed_text)
    parser.add_argument(
        "--lock-subtree",
        action="append",
        default=[],
        dest="locked_subtree_paths",
        type=_trimmed_text,
    )
    parser.add_argument("--flea-resale-item-limit", type=_nonnegative_integer, default=0)
    parser.add_argument(
        "--flea-price-basis",
        choices=tuple(FleaPriceBasis),
        default=FleaPriceBasis.ROBUST_24H_MEAN.value,
    )
    register_fee_levels(parser)
    register_unpriced_policy(parser)
    return parser


def preset_request_from_namespace(args: argparse.Namespace) -> PresetRequest:
    try:
        selector = SnapshotSelector(
            args.mode,
            SnapshotCapabilityProfile.OPTIMIZATION,
            args.profile_revision_id,
            args.profile_id,
            parameters=(("priceMode", "smart"),),
        )
        constraints = LoadoutConstraints(
            budget_max_rub=args.budget_max_rub or None,
            required_item_ids=tuple(args.require_item),
            excluded_item_ids=tuple(args.exclude_item),
            required_category_ids=tuple(args.require_category),
            excluded_category_ids=tuple(args.exclude_category),
            attribute_constraints=parse_attribute_bounds(args.min_attribute, args.max_attribute),
            allow_unpriced=allow_unpriced(args),
            allow_sights=args.allow_sights,
        )
        recovery = RecoveryPolicy(
            flea_resale_item_limit=args.flea_resale_item_limit,
            flea_price_basis=FleaPriceBasis(args.flea_price_basis),
            intelligence_center_level=args.intelligence_center_level,
            hideout_management_level=args.hideout_management_level,
        )
        specification = PresetSpec(
            args.root_item_id,
            args.preset_id,
            constraints,
            args.recoil_weight_milli,
            tuple(args.locked_paths),
            tuple(args.locked_subtree_paths),
            recovery,
        )
        return PresetRequest(selector, specification)
    except ValueError as error:
        raise validation_error("loadout_preset_argument_invalid", str(error)) from error


def dispatch_loadout_preset(
    args: argparse.Namespace,
    service: LoadoutPresetService,
    execution: ExecutionControl,
) -> Mapping[str, object]:
    return service.run(preset_request_from_namespace(args), execution).to_dict()


def _nonnegative_integer(value: str) -> int:
    try:
        result = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be an integer") from error
    if result < 0:
        raise argparse.ArgumentTypeError("must be a nonnegative integer")
    return result


def _trimmed_text(value: str) -> str:
    if not value.strip() or value != value.strip():
        raise argparse.ArgumentTypeError("must be trimmed nonempty text")
    return value


__all__ = [
    "dispatch_loadout_preset",
    "preset_request_from_namespace",
    "register_loadout_preset_parser",
]
