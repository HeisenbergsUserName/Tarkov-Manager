"""Local display labels and selection options for public CLI arguments."""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tarkov_optimizer_cli.catalog_publisher import CatalogItemDTO
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_repository import EconomyRepository
from tarkov_optimizer_cli.loadout_catalog_repository import load_catalog_items
from tarkov_optimizer_cli.loadout_display import supplement
from tarkov_optimizer_cli.loadout_preset import hydrate_default_preset
from tarkov_optimizer_cli.loadout_preset_repository import LoadoutPresetRepository
from tarkov_optimizer_cli.loadout_production import _solver_paths
from tarkov_optimizer_cli.loadout_validation import IRON_SIGHT_CATEGORY, OPTIC_CATEGORY, SIGHT_CATEGORY, is_optic
from tarkov_optimizer_cli.settings import SettingsService

from .build_choices import MAGAZINE_CATEGORY, build_choices

BUILD_CATEGORIES = {"sights": OPTIC_CATEGORY, "silencer": "550aa4cd4bdc2dd8348b456c", "magazine": MAGAZINE_CATEGORY}
BUILD_COMMANDS = {"loadout/optimize", "loadout/preset", "loadout/sensitivity"}
ROCKET_LAUNCHER_CATEGORY = "67446d4f04141c10630604e7"
type HeadOptions = Callable[[str, str, list[CatalogItemDTO]], tuple[dict[str, dict[str, Any]], dict[str, Any]]]

TRADERS = {
    "54cb50c76803fa8b248b4571": "Prapor",
    "54cb57776803fa99248b456e": "Therapist",
    "579dc571d53a0658a154fbec": "Fence",
    "58330581ace78e27b8b10cee": "Skier",
    "5935c25fb3acc3127c3d8cd9": "Peacekeeper",
    "5a7c2eca46aef81a7ca2145d": "Mechanic",
    "5ac3b934156ae10c4430e83c": "Ragman",
    "5c0647fdd443bc2504c2d371": "Jaeger",
    "6617beeaa9cfa777ca915b7c": "Ref",
}


def submitted_policies(argv: list[str]) -> dict[str, str]:
    """Read the actual category flags for the three WebUI calculation forms."""
    flags = set(argv[: argv.index("--")] if "--" in argv else argv)
    values = {}
    for name, category in BUILD_CATEGORIES.items():
        if f"--require-category={category}" in flags or f"--required-category={category}" in flags:
            values[name] = "require"
        elif (
            f"--exclude-category={category}" in flags
            or f"--excluded-category={category}" in flags
            or (name == "sights" and "--allow-sights" not in flags)
        ):
            values[name] = "exclude"
        else:
            values[name] = "auto"
    return values


def public_options(
    path: Path, locale: str, *, icons_dir: Path, head_options: HeadOptions | None = None
) -> dict[str, Any]:
    """Build the public catalog without loading profiles, saved results or local settings."""
    with DatabaseManager(path).read_session() as c:
        return _catalog(c, locale, icons_dir, set(), set(), head_options)


def desktop_options(path: Path, locale: str, *, icons_dir: Path, head_options: HeadOptions) -> dict[str, Any]:
    if not path.is_file():
        return {}
    manager = DatabaseManager(path)
    settings = SettingsService(manager)
    disabled = set(settings.get_disabled_item_ids()["disabledItemIds"])
    build_setting = settings.get_disabled_item_ids(loadout_only=True)
    build_disabled = set(build_setting["disabledItemIds"])
    build_policies = settings.get_build_policies()
    with manager.read_session() as c:
        profiles = [
            dict(x)
            for x in c.execute(
                "SELECT p.profile_id AS id, p.display_name AS name, r.revision_id AS revision, r.mode, "
                "r.player_level AS level,r.created_at AS date,r.active FROM profile_revisions r "
                "JOIN profile_profiles p USING(profile_id) ORDER BY r.created_at DESC,r.revision_id"
            )
        ]
        saved = [
            dict(x)
            for x in c.execute(
                "SELECT p.result_id AS id,p.module,p.created_at AS date,l.mode,l.valid,n.item_id AS root "
                "FROM platform_results p JOIN loadout_results l USING(result_id) "
                "JOIN loadout_result_nodes n ON n.result_id=l.result_id AND n.parent_instance_id IS NULL "
                "WHERE p.module='loadout' ORDER BY p.created_at DESC,p.result_id"
            )
        ]
        data: dict[str, Any] = {"profiles": profiles, "saved": saved, "buildPolicies": build_policies}
        catalog = _catalog(c, locale, icons_dir, disabled, build_disabled, head_options)
        if catalog:
            data.update(catalog, buildRevision=build_setting["revision"])
        return data


def _catalog(
    c: sqlite3.Connection,
    locale: str,
    icons_dir: Path,
    disabled: set[str],
    build_disabled: set[str],
    head_options: HeadOptions | None,
) -> dict[str, Any]:
    revision = c.execute("SELECT revision_id,content_sha256 FROM catalog_revisions WHERE active=1").fetchone()
    data: dict[str, Any] = {}
    if not revision:
        return data
    rev = revision[0]
    catalog, _ = load_catalog_items(c, rev)
    build_examples: dict[str, list[str]] = defaultdict(list)
    categories: dict[str, list[str]] = defaultdict(list)
    roles: dict[str, str] = {}
    if head_options is not None:
        roles = dict(c.execute("SELECT category_id,role FROM catalog_head_taxonomy_roles WHERE revision_id=?", (rev,)))
    labels = json.loads(Path(__file__).with_name("categories.json").read_text(encoding="utf-8"))
    texts: dict[str, dict[str, tuple[str, str]]] = defaultdict(dict)
    for key, lang, name, short in c.execute(
        "SELECT item_id,locale,name,short_name FROM catalog_texts WHERE revision_id=? ORDER BY item_id,locale",
        (rev,),
    ):
        texts[key][lang] = (name, short or "")
    aliases: dict[str, list[str]] = defaultdict(list)
    for key, alias in c.execute("SELECT item_id,alias FROM catalog_aliases WHERE revision_id=?", (rev,)):
        aliases[key].append(alias)
    stats = supplement(rev)["items"]
    visible = [row for row in catalog if row.item_id in texts]
    head: dict[str, dict[str, Any]] = {}
    if head_options is not None:
        head, extra = head_options(rev, revision[1], visible)
        data.update(extra)
    choices = build_choices(catalog, tuple(row.item_id for row in visible))
    items: list[dict[str, Any]] = []
    icons = {p.stem for p in icons_dir.glob("*.webp")}
    for row in visible:
        key = row.item_id
        lang_names = texts[key]
        name, short = lang_names.get(locale) or lang_names.get("en") or next(iter(lang_names.values()))
        names = [x for v in lang_names.values() for x in v if x]
        cats = row.category_ids
        build_root = key in choices.root_parts
        for cat in cats:
            categories[cat].append(short or name)
            if key in choices.parts and cat not in choices.policy_categories:
                build_examples[cat].append(short or name)
        items.append(
            {
                "id": key,
                "icon": f"/api/icons/{key}.webp" if key in icons else None,
                "name": name,
                "short": short,
                "labels": list(dict.fromkeys([*names, *aliases[key]])),
                "types": list(row.item_types),
                "buildEligible": key in choices.parts,
                **({"buildPolicyPart": True} if key in choices.policy_parts else {}),
                "buildRoot": build_root,
                **({"isSight": True} if is_optic(cats) else {}),
                **({"isIronSight": True} if IRON_SIGHT_CATEGORY in cats else {}),
                "roles": [roles[k] for k in cats if k in roles],
                **({"head": head[key]} if key in head else {}),
                "disabled": key in disabled,
                "buildDisabled": key in build_disabled,
                **({"gameStats": stats[key]} if key in stats else {}),
            }
        )
        if build_root:
            items[-1].update(partIndexes=choices.root_parts[key], magazines=choices.magazines[key])
    groups = []
    for i, (key, examples) in enumerate(sorted(categories.items())):
        title = labels.get(key, {}).get(locale) or labels.get(key, {}).get("en") or f"自定义分类 {i + 1}"
        sample = build_examples[key]
        groups.append(
            {
                "id": key,
                "name": title,
                "short": f"{len(examples)} 件 · " + "、".join(examples[:2]),
                "buildEligible": bool(sample) and key not in choices.root_categories and key != SIGHT_CATEGORY,
                "buildShort": f"{len(sample)} 件 · " + "、".join(sample[:2]),
            }
        )
    data.update(items=items, categories=groups, revision=rev)
    if head_options is None:
        return data

    # Check the base item, not the preset wrapper. A slot alone may be empty or ammo-only.
    preset_roots = {
        row.item_id
        for row in visible
        if row.item_id in choices.root_parts
        and row.item_id not in disabled
        and ROCKET_LAUNCHER_CATEGORY not in row.category_ids
        and not {"armor", "rig", "helmet"}.intersection(row.item_types)
        and any("ammo" not in visible[i].item_types for i in choices.root_parts[row.item_id])
    }
    task_names = json.loads(Path(__file__).with_name("market_tasks.json").read_text("utf8"))
    traders = set()
    tasks: dict[tuple[str, str], list[str]] = defaultdict(list)
    sources: dict[tuple[str, str], set[str]] = defaultdict(set)
    for game, trader, task, key in c.execute(
        "SELECT q.mode,q.trader_id,q.task_unlock_id,q.item_id FROM economy_quotes q JOIN economy_generations g "
        "ON q.generation_id=g.generation_id WHERE g.active=1 AND q.trader_id IS NOT NULL UNION "
        "SELECT b.mode,b.trader_id,b.task_id,b.output_item_id FROM economy_barters b JOIN economy_generations g "
        "ON b.generation_id=g.generation_id WHERE g.active=1 ORDER BY 1,2,3,4"
    ):
        traders.add(trader)
        if task:
            tasks[game, task].append(key)
            sources[game, task].add(TRADERS.get(trader, "其他商人"))
    traders.update(
        row[0]
        for row in c.execute(
            "SELECT DISTINCT t.trader_id FROM economy_trader_sell_offers t "
            "JOIN economy_generations g USING(generation_id) WHERE g.active=1"
        )
    )
    data.update(
        defaultPresets=[
            {"id": preset, "rootId": root}
            for preset, root in c.execute(
                "SELECT preset_id,base_item_id FROM catalog_presets "
                "WHERE revision_id=? AND is_default=1 ORDER BY preset_id",
                (rev,),
            )
            if root in preset_roots and preset not in disabled
        ],
        traders=[{"id": t, "name": TRADERS.get(t, f"其他商人 {i + 1}")} for i, t in enumerate(sorted(traders))],
        tasks=[
            {
                "id": task,
                "name": task_names.get(task, {}).get(locale) or task_names.get(task, {}).get("en"),
                "mode": mode,
                "items": list(dict.fromkeys(keys)),
                "source": " / ".join(sorted(sources[mode, task])),
            }
            for (mode, task), keys in tasks.items()
        ],
    )
    return data


def preset_slots(manager: DatabaseManager, root: str, mode: str) -> list[dict[str, str]]:
    context = EconomyRepository(manager).load_active(mode).context
    loaded = LoadoutPresetRepository(manager).load_default(context, root)
    tree = hydrate_default_preset(root, loaded.preset.preset_id, loaded.preset, loaded.items)
    paths = _solver_paths(tree)
    return [{"path": paths[node.instance_path], "item": node.item_id} for node in tree.nodes if node.parent_path]
