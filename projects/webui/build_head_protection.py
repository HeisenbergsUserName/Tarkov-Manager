"""Publish the WebUI protection supplement from local Tarkov.dev items snapshots."""

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from tarkov_core.head_choices import head_choices, layers_for
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.loadout_catalog_repository import load_catalog_items
from tarkov_optimizer_cli.paths import DEFAULT_DATABASE

from tarkov_optimizer_webui.head_protection import PROTECTION_FILE, protection_options


def build(snapshot: Path, database: Path) -> None:
    source = hashlib.sha256()
    for suffix in ("", "-en", "-zh"):
        source.update((snapshot / f"pve-items{suffix}.raw.json").read_bytes())
    with DatabaseManager(database).read_session() as conn:
        rev, digest = conn.execute("SELECT revision_id,content_sha256 FROM catalog_revisions WHERE active=1").fetchone()
        if rev != f"tarkov-dev-live-{source.hexdigest()[:16]}-baseprice-recoil-pct-v1":
            raise ValueError("Source files do not match the active catalog")
        catalog, _ = load_catalog_items(conn, rev)
        visible = {r[0] for r in conn.execute("SELECT DISTINCT item_id FROM catalog_texts WHERE revision_id=?", (rev,))}
    keys = set(head_choices([row for row in catalog if row.item_id in visible]))
    items: dict[str, list[dict[str, Any]]] = {}
    for mode in ("pve", "regular", "pvp-season"):
        raw = json.loads((snapshot / f"{mode}-items.raw.json").read_bytes())["data"]["items"]
        projected = {k: layers_for(raw[k]) for k in sorted(keys)}
        if mode != "pve" and items != projected:
            raise ValueError(f"Head protection differs for {mode}")
        items = projected
    doc = {"source": "json.tarkov.dev", "revision": rev, "contentDigest": digest, "items": items}
    with TemporaryDirectory(dir=PROTECTION_FILE.parent) as tmp:
        output = Path(tmp) / PROTECTION_FILE.name
        output.write_text(json.dumps(doc, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf8")
        if protection_options(rev, digest, keys, output)["status"] != "ok":
            raise ValueError("Invalid protection data")
        output.replace(PROTECTION_FILE)
    print(f"{len(keys)} items, {sum(bool(v) for v in items.values())} rated, {sum(map(len, items.values()))} records")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--db", type=Path, default=DEFAULT_DATABASE)
    args = parser.parse_args()
    build(args.snapshot, args.db)
