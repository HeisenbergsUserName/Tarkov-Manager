"""Offline reconciliation of an optimizer's missing-choice IDs with frozen game data."""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any


def load(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object in {path.name}")
    return data


def codes(result: dict[str, Any], prefix: str) -> set[str]:
    return {row["code"].split(":", 1)[1] for row in result["diagnostics"] if row["code"].startswith(prefix + ":")}


def reconcile(args: argparse.Namespace, connection: sqlite3.Connection) -> list[dict[str, str]]:
    report: dict[str, dict[str, str]] = {}
    missing: set[str] | None = None
    for mode, endpoint in (("pve", "pve"), ("pvp", "regular"), ("pvps", "pvp-season")):
        before = load(args.before / f"{mode}.json")
        after = load(args.after / f"{mode}.json")
        if before["contextIdentity"] != after["contextIdentity"] or before["request"] != after["request"]:
            raise ValueError(f"{mode} comparison is not for the same request and snapshot")
        keys = codes(before, "procurement_choice_missing")
        if missing is not None and missing != keys:
            raise ValueError("The modes have different affected sets. Do not merge them.")
        missing = keys
        if codes(after, "purchase_blocked_by_rules") != keys or codes(after, "procurement_choice_missing"):
            raise ValueError(f"{mode} classification differs from evidence")
        if before["domain"]["solution"] != after["domain"]["solution"]:
            raise ValueError(f"{mode} selected solution changed")
        if codes(before, "procurement_price_incomplete") != codes(after, "procurement_price_incomplete"):
            raise ValueError(f"{mode} genuine price gaps changed")
        gen = before["context"]["economyGeneration"]
        meta = load(args.raw / "normalization-summary.json")
        if gen != meta["modes"][mode]["generation"] or before["context"]["mode"] != mode:
            raise ValueError(f"{mode} generation mismatch")
        items = load(args.raw / f"{endpoint}-items.raw.json")["data"]["items"]
        recipes = load(args.raw / f"{endpoint}-barters.raw.json")["data"]
        outputs: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for recipe in recipes:
            outputs[recipe["offeredItem"]["item"]].append(recipe)
        published = {
            row[0]
            for row in connection.execute(
                "SELECT barter_id FROM economy_barters WHERE mode=? AND generation_id=?", (mode, gen)
            )
        }
        quotes: dict[str, list[tuple[Any, ...]]] = defaultdict(list)
        for key, source, banned, reason in connection.execute(
            "SELECT item_id,source,no_flea,missing_reason FROM economy_quotes WHERE mode=? AND generation_id=?",
            (mode, gen),
        ):
            quotes[key].append((source, banned, reason))
        for key in sorted(keys):
            if (
                quotes[key] != [("flea", 1, "flea_prohibited")]
                or "noFlea" not in items[key]["types"]
                or items[key].get("buyFromTrader")
            ):
                raise ValueError(f"{mode} unexpected cash or market evidence")
            row = report.setdefault(key, {"game_item_id": key, "noFlea": "true", "cash_offers": "0"})
            if not outputs[key]:
                row[mode] = "无独立易货"
                continue
            (recipe,) = outputs[key]
            (part,) = recipe["requiredItems"]
            currency = part["item"]
            name = connection.execute(
                "SELECT name FROM catalog_texts WHERE item_id=? AND revision_id=? AND locale='en'",
                (currency, before["context"]["catalogRevision"]),
            ).fetchone()
            if (
                name != ("GP coin",)
                or quotes[currency] != [("flea", 1, "flea_prohibited")]
                or outputs[currency]
                or items[currency].get("buyFromTrader")
            ):
                raise ValueError(f"{mode} currency restriction changed")
            count = part["count"]
            if count <= 0 or part.get("attributes") or recipe["offeredItem"].get("attributes"):
                raise ValueError(f"{mode} unknown input contract")
            staged = recipe["id"] in published
            if staged != (type(count) is int):
                raise ValueError(f"{mode} unexpected staging rule")
            # Preserve the upstream decimal representation separately from the integer ledger.
            row[mode] = f"GP 币 {count}" + ("（已入库，币无报价）" if staged else "（小数，未入整数账）")
        print(
            mode,
            len(keys),
            "matched;",
            sum(bool(outputs[k]) for k in keys),
            "GP rows;",
            len(codes(after, "procurement_price_incomplete")),
            "other price gaps",
        )
    return sorted(report.values(), key=lambda row: (row["pve"].startswith("无"), row["game_item_id"]))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("db", "raw", "before", "after", "out"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    conn = sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        rows = reconcile(args, conn)
    finally:
        conn.close()
    if not rows:
        raise ValueError("No evidence rows")
    with args.out.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
