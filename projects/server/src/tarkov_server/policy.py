"""Public application contract. A new CLI option never becomes public implicitly."""

from functools import cache
from math import isfinite

from tarkov_core.arguments import LOCALES, MODES, command_registry
from tarkov_optimizer_cli.economy_sell import flea_fee_discount

PRICE = "item_id quantity mode source_policy price_mode availability max_depth"
MARKET = (
    "mode sale_price_basis view quantity flea_price_basis availability_basis source_policy max_depth "
    "intelligence_center_level hideout_management_level history_days analysis_end_utc query category_ids "
    "min_price_rub min_offer_count min_confidence flea_state"
)
COMMON_BUILD = (
    "root_item_id mode recoil_weight_milli allow_sights min_attribute max_attribute time_limit_seconds"
)
BUILD = COMMON_BUILD + " budget_max_rub"
SENSITIVITY = "loadout/sensitivity"
FIXED_ANALYSIS = {"build_mode": "full", "axis": "weight"}
RECOVERY = " preset_id flea_resale_item_limit intelligence_center_level hideout_management_level"
COMMANDS = {
    "db/status": "",
    "data/search": "query locale limit",
    "price/route": PRICE,
    "price/sell": PRICE + " base_price flea_sell_price sale_price_basis history_days trader_sell "
    "intelligence_center_level hideout_management_level offer_price_mode fee_formula_version",
    "loadout/head": "helmet_id mode selected_item_ids rules_version time_limit_seconds",
    "loadout/optimize": BUILD + " required_item_ids excluded_item_ids required_category_ids "
    "excluded_category_ids unpriced_policy root_owned objective_version rules_version",
    "loadout/preset": BUILD + RECOVERY + " require_item exclude_item require_category exclude_category "
    "locked_paths locked_subtree_paths flea_price_basis unpriced_policy",
    SENSITIVITY: COMMON_BUILD + " build_mode axis current_log_position "
    "required_item excluded_item required_category excluded_category",
    "market/radar": MARKET + " basis sort_by",
    "market/price-gap": MARKET,
}
FIELDS = {key: frozenset(fields.split()) for key, fields in COMMANDS.items()}
PRIVATE_FIELDS = {"profile_id", "profile_revision_id", "export_json", "export_markdown"}


@cache
def registry(locale):
    if locale not in LOCALES:
        raise ValueError("Invalid locale")
    all_commands = command_registry(locale)
    for command, fields in FIELDS.items():
        spec = all_commands[command]
        if not fields <= spec.fields.keys() or any(
            spec.fields[k].upload or spec.fields[k].type == "path" for k in fields
        ):
            raise RuntimeError("Public command definition changed: " + command)
    return {k: all_commands[k] for k in FIELDS}


def bootstrap(locale):
    commands = {}
    for name, spec in registry(locale).items():
        public = spec.public()
        # Preserve the desktop form controls but mark private fields unavailable.
        public["fields"] = [
            {**f, "private": f["name"] not in FIELDS[name]}
            for f in public["fields"]
            if f["name"] in FIELDS[name] | PRIVATE_FIELDS
        ]
        if name == SENSITIVITY:
            for field in public["fields"]:
                if field["name"] in FIXED_ANALYSIS:
                    value = FIXED_ANALYSIS[field["name"]]
                    field.update(choices=[value], default=value, required=False, help="")
        commands[name] = public
    return {
        "apiVersion": 1,
        "environment": "server",
        "commands": commands,
        "modes": MODES,
        "defaultMode": "pve",
        "locales": LOCALES,
        "feeDiscountPercent": [
            [float(100 * flea_fee_discount(center, skill)) for skill in range(52)] for center in range(4)
        ],
    }


def no_upload(_):
    raise ValueError("Uploads are not supported")


def arguments(db, command, payload):
    if command not in FIELDS or not isinstance(payload, dict) or payload.keys() - {"args", "locale"}:
        raise ValueError("Unsupported command")
    args = payload.get("args", {})
    locale = payload.get("locale", "zh-CN")
    if locale not in LOCALES or not isinstance(args, dict) or not args.keys() <= FIELDS[command]:
        raise ValueError("Unsupported arguments")
    if command == SENSITIVITY:
        # Enforced by both the HTTP host and the forked worker before CLI parsing.
        if any(args.get(key, value) != value for key, value in FIXED_ANALYSIS.items()):
            raise ValueError("Only full weight analysis is public")
        args = {**args, **FIXED_ANALYSIS}
    spec = registry(locale)[command]
    for k, v in args.items():
        field = spec.fields[k]
        if field.multiple:
            if (
                not isinstance(v, list)
                or len(v) > 256
                or any(not isinstance(s, str) or len(s) > 1024 for s in v)
            ):
                raise ValueError("Invalid list")
        elif field.type == "boolean":
            if type(v) is not bool:
                raise ValueError("Invalid boolean")
        elif field.type in {"integer", "number"}:
            if type(v) not in (int, float) or abs(v) > 10**13 or not isfinite(v):
                raise ValueError("Invalid number")
            if field.type == "integer" and type(v) is not int:
                raise ValueError("Invalid integer")
        elif not isinstance(v, str) or len(v) > 512:
            raise ValueError("Invalid string")
    if (
        "mode" in FIELDS[command]
        and args.get("mode") not in MODES
        or args.get("availability", "theoretical") != "theoretical"
        or ("time_limit_seconds" in args and not 0.1 <= args["time_limit_seconds"] <= 100)
        or args.get("rules_version", "loadout-v1") != "loadout-v1"
        or not 1 <= args.get("quantity", 1) <= 1_000_000
        or not 1 <= args.get("limit", 1) <= 1000
    ):
        raise ValueError("Out of range")
    return spec.argv(db, args, locale, no_upload)
