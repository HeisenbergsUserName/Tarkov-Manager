"""Generate the offline WebUI display supplement from the matching local game export."""

import argparse
import json
import math
import sqlite3
from pathlib import Path

from tarkov_optimizer_cli.loadout_display import GAME_STATS
from tarkov_optimizer_cli.paths import DEFAULT_DATABASE

FIELDS = (
    "recoilHorizontal",
    "recoilVertical",
    "fireRate",
    "effectiveDistance",
    "sightingRange",
    "capacity",
    "maxDurability",
    "centerOfImpact",
)


def generate(source: Path, database: Path, revision: str) -> None:
    items = json.loads(source.read_bytes())["data"]["items"]
    connection = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        catalog = {
            k: json.loads(v)
            for k, v in connection.execute(
                "SELECT item_id,raw_json FROM catalog_items WHERE revision_id=?", (revision,)
            )
        }
    finally:
        connection.close()
    if not catalog or set(items) != set(catalog):
        raise ValueError("目录版本与本机导出的物品集合不一致。")
    result = {}
    group_slots: dict[str, str] = {}
    for key, row in items.items():
        if not {"gun", "mods", "weapon"}.intersection(row["types"]):
            continue
        properties = row.get("properties") or {}
        for slot in properties.get("slots") or []:
            for role in ("mod_muzzle", "mod_handguard", "mod_stock"):
                name = slot.get("nameId", "")
                if name == role or name.startswith(role + "_"):
                    group_slots[slot["id"]] = role
        mod = properties.get("recoilModifier")
        if mod is not None and round(mod * 100000) != catalog[key]["scaledAttributes"].get("recoil", 0):
            raise ValueError("游戏属性与目录版本不匹配。")
        data = {field: properties.get(field) for field in FIELDS}
        data["weight"] = row.get("weight")
        result[key] = {f: v for f, v in data.items() if isinstance(v, (float, int)) and math.isfinite(v)}
    GAME_STATS.write_text(
        json.dumps(
            {"revision": revision, "items": result, "groupSlots": group_slots}, sort_keys=True, separators=(",", ":")
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"{revision} · {len(result)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("revision")
    parser.add_argument("--db", type=Path, default=DEFAULT_DATABASE)
    args = parser.parse_args()
    generate(args.source, args.db, args.revision)
