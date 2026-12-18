"""Run from projects/cli against the 2026-12-12 import. Writes only public game IDs and pricing diagnostics."""

import csv
import json
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.loadout_lifecycle_adapters import _optional_default_baseline
from tarkov_optimizer_cli.loadout_preset_repository import LoadoutPresetRepository
from tarkov_optimizer_cli.loadout_production import _procurement_projection, project_production_model
from tarkov_optimizer_cli.loadout_requests import LoadoutConstraints, OptimizeSpec
from tarkov_optimizer_cli.loadout_snapshot import (
    FrozenLoadoutSnapshotGateway,
    SnapshotCapabilityProfile,
    SnapshotSelector,
)
from tarkov_optimizer_cli.loadout_validation import loadout_filter_scope

ROOT = Path("var/tarkov_optimizer.db").resolve()
INPUTS = Path(".test-runs/live-m4a1-20261212")
OUTPUT = Path(__file__).with_name("gunbuild-prices-20261215.csv")
CASE = json.loads(Path("../gunbuild-trial/tests/fixtures/public_case.json").read_bytes())
DB = DatabaseManager(ROOT)
GATEWAY = FrozenLoadoutSnapshotGateway(DB)
PRESETS = LoadoutPresetRepository(DB)


def audit(mode, endpoint):
    snap = GATEWAY.freeze(SnapshotSelector(mode, SnapshotCapabilityProfile.OPTIMIZATION))
    with closing(sqlite3.connect(ROOT.as_uri() + "?mode=ro", uri=True)) as db:
        quotes = {
            key: (price, reason)
            for key, price, reason in db.execute(
                "SELECT item_id,unit_price_rub,missing_reason FROM economy_quotes "
                "WHERE source='flea' AND mode=? AND generation_id=?",
                (mode, snap.context.economy_generation),
            )
        }
        names = dict(
            db.execute(
                "SELECT item_id,name FROM catalog_texts WHERE revision_id=? AND locale='zh-CN'",
                (snap.context.catalog_revision,),
            )
        )
    source = json.loads((INPUTS / f"{endpoint}-items.raw.json").read_bytes())["data"]
    raw = source["items"]
    assert set(raw) == set(quotes)
    for key, row in raw.items():
        blocked = "noFlea" in row["types"] or not source["fleaMarket"]["enabled"]
        value = (
            None
            if blocked
            else next((row[k] for k in ("lastLowPrice", "avg24hPrice") if type(row.get(k)) is int and row[k] > 0), None)
        )
        reason = None if value else ("flea_prohibited" if blocked else "upstream_price_missing")
        assert quotes[key] == (value, reason), key
    items = snap.catalog.projection.items
    scope = loadout_filter_scope(items)
    roots = {item.item_id for item in items if item.is_weapon_root}
    parts = scope.item_ids - roots
    print(
        mode,
        len(raw),
        len(roots),
        len(parts),
        len(scope.category_ids),
        Counter(reason for _, reason in quotes.values()),
    )
    rows, _ = _procurement_projection(snap, parts)
    constraints = LoadoutConstraints(excluded_category_ids=("5448bc234bdc2d3c308b4569",), allow_sights=False)
    case = CASE[mode]
    joint = _optional_default_baseline(PRESETS, OptimizeSpec(case, constraints), snap)

    # Compare only the model projection. No request or solution is published.
    def project(include_unpriced):
        return project_production_model(
            snap,
            case,
            replace(constraints, allow_unpriced=include_unpriced),
            joint_preset=joint,
            allow_joint_preset=True,
        ).model

    prior = project(True)
    current = project(False)
    missing = {s.split(":")[1] for s in prior.incomplete_reasons if s.startswith("procurement_price_incomplete:")}
    assert current.procurement_complete
    assert all(c.complete for r in current.candidates for c in r.procurement_choices)
    eligible = {r.item_id for r in current.candidates if r.available}
    print(
        "prior missing",
        len(missing),
        "still selectable",
        len(missing & eligible),
        "proof complete",
        current.procurement_complete,
    )
    for r in rows:
        k = r.item_id
        if quotes[k][1] != "upstream_price_missing":
            continue
        assert r.routes_complete and any(not c.complete for c in r.choices)
        data = raw[k]
        yield [
            mode,
            k,
            names.get(k, ""),
            str(data.get("lastLowPrice")),
            str(data.get("avg24hPrice")),
            str(data.get("lastOfferCount")),
            int(any(c.complete for c in r.choices)),
            int(k in missing),
            int(k in eligible) if k in missing else "",
        ]


if __name__ == "__main__":
    with closing(sqlite3.connect(ROOT.as_uri() + "?mode=ro", uri=True)) as con:
        assert con.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert not con.execute("PRAGMA foreign_key_check").fetchall()
    results = [r for m, tag in (("pve", "pve"), ("pvp", "regular"), ("pvps", "pvp-season")) for r in audit(m, tag)]
    with OUTPUT.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "模式",
                "游戏物品ID",
                "游戏内名称",
                "最近最低价",
                "24h均价",
                "挂单数",
                "有其他单件计价来源",
                "旧版样例触发缺价",
                "样例缺价项仍可计价",
            ]
        )
        writer.writerows(results)
    print(Counter((r[0], r[6]) for r in results))
