"""Reproduce the archived public snapshot with typed catalog base prices."""

from __future__ import annotations

import json
import runpy
import shutil
from pathlib import Path
from sys import argv
from zipfile import ZipFile

CLI = Path(__file__).resolve().parents[2] / "cli"
EVIDENCE = CLI / ".test-runs/live-loadout-20261206"


def main() -> None:
    target = Path(argv[1]).resolve()
    target.mkdir(parents=True, exist_ok=False)
    with ZipFile(EVIDENCE / "source-snapshots.zip") as archive:
        for member in archive.infolist():
            name = member.filename
            if name != Path(name).name or not name.endswith(".raw.json"):
                raise ValueError("Unexpected snapshot archive path")
            (target / name).write_bytes(archive.read(member))
    shutil.copyfile(EVIDENCE / "fetch-summary.json", target / "fetch-summary.json")
    prepare = runpy.run_path(str(EVIDENCE / "prepare_live_inputs.py"))["main"]
    prepare.__globals__["RUN"] = target
    prepare()
    catalog_path = target / "tarkov-dev-live-catalog.json"
    catalog = json.loads(catalog_path.read_bytes())
    catalog["revisionId"] += "-baseprice-common-v1"
    sources = [
        json.loads((target / f"{mode}-items.raw.json").read_bytes())["data"]["items"]
        for mode in ("pve", "regular", "pvp-season")
    ]
    count = 0
    differing_prices = 0
    for item in catalog["items"]:
        values = {source[item["itemId"]].get("basePrice") for source in sources}
        if len(values) != 1:
            differing_prices += 1
            continue
        (value,) = values
        if type(value) is int and value > 0:
            item["basePrice"] = value
            count += 1
    catalog_path.write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")
    for mode in ("pve", "pvp", "pvps"):
        economy_path = target / f"tarkov-dev-live-economy-{mode}.json"
        economy = json.loads(economy_path.read_bytes())
        economy["generationId"] += "-baseprice-common-v1"
        economy["catalogRevisionId"] = catalog["revisionId"]
        economy_path.write_text(json.dumps(economy, ensure_ascii=False), encoding="utf-8")
    print(
        json.dumps(
            {"revisionId": catalog["revisionId"], "basePricedItems": count, "modeConflictsOmitted": differing_prices}
        )
    )


if __name__ == "__main__":
    main()
