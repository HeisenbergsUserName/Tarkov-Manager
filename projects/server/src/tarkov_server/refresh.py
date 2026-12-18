"""Scheduled publisher. Only this separate Linux service contacts the game data API."""

import argparse
import asyncio
import gc
import gzip
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

import aiohttp
from tarkov_core.choices import public_options
from tarkov_core.head_choices import head_choices, layers_for
from tarkov_optimizer_cli.catalog_publisher import CatalogRevisionPublisher, stage_catalog
from tarkov_optimizer_cli.database import DatabaseManager
from tarkov_optimizer_cli.economy_publisher import EconomyGenerationPublisher
from tarkov_optimizer_cli.loadout_display import bind_public_stats

from . import history, normalize
from .market_windows import write_windows
from .public_model import check_database, generation

ROOT = Path(__file__).resolve().parents[2]
API = "https://json.tarkov.dev"
LIMIT = 48 * 1024**2


def write_json(path, obj):
    path.write_text(
        json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False), encoding="utf8"
    )


def now():
    return time.time_ns() // 1_000_000


async def get(session, endpoint, *, attempts=3):
    for attempt in range(attempts):
        try:
            async with session.get(API + "/" + endpoint, allow_redirects=False) as response:
                if response.status != 200:
                    raise ValueError(f"Upstream HTTP {response.status}")
                body = bytearray()
                async for block in response.content.iter_chunked(64 * 1024):
                    body.extend(block)
                    if len(body) > LIMIT:
                        raise ValueError("Response too large")
                doc = json.loads(body)
                if not isinstance(doc, dict) or "data" not in doc:
                    raise ValueError("Invalid data envelope")
                return doc
        except (aiohttp.ClientError, TimeoutError, ValueError):
            if attempt + 1 == attempts:
                raise
            await asyncio.sleep(2 ** (attempt + 1))


async def fetch(session, raw=None):
    async def read(mode, kind, lang=""):
        if raw:
            return json.loads((raw / f"{mode}-{kind}{'-' + lang if lang else ''}.raw.json").read_bytes())
        return await get(session, f"{mode}/{kind}{'_' + lang if lang else ''}")

    packages = {}
    offers = {}
    for mode, endpoint in normalize.MODES.items():
        items, barters = await asyncio.gather(read(endpoint, "items"), read(endpoint, "barters"))
        packages[mode] = items
        offers[mode] = barters["data"]
        if not isinstance(offers[mode], list) or not offers[mode]:
            raise ValueError("Missing barter data")
    labels = {locale: await read("pve", "items", locale) for locale in ("zh", "en")}
    if any(len(doc["data"]) < 1000 for doc in labels.values()):
        raise ValueError("Incomplete translations")
    tasks = {}
    if not raw:
        for mode, endpoint in normalize.MODES.items():
            for locale, lang in (("zh-CN", "zh"), ("en", "en")):
                try:
                    doc = await get(session, f"{endpoint}/tasks_{lang}", attempts=1)
                    if isinstance(doc["data"], dict):
                        tasks[mode, locale] = doc["data"]
                except (aiohttp.ClientError, TimeoutError, ValueError):
                    print(mode, locale, "using bundled task labels", flush=True)
    return packages, offers, labels, tasks


async def backfill(session, store, queue):
    """Bounded round-robin history fetch. No first-run burst across the full catalog."""
    start = time.monotonic()
    saved = checked = failed = 0
    for offset in range(0, len(queue), 3):
        if time.monotonic() - start > 540 or failed > max(12, checked // 3):
            break
        if not history.capacity(store)["canBackfill"]:
            print("Historical backfill paused at storage reserve", flush=True)
            break
        group = queue[offset : offset + 3]

        async def one(mode, item):
            try:
                if not re.fullmatch(r"[0-9a-f]{24}", item):
                    raise ValueError("Invalid upstream item key")
                data = (await get(session, f"{normalize.MODES[mode]}/prices/{item}", attempts=1))["data"]
                if not isinstance(data, list) or not all(isinstance(p, dict) for p in data):
                    raise ValueError("Invalid history")
                return mode, item, data
            except (ValueError, TimeoutError, aiohttp.ClientError):
                return mode, item, None

        result = await asyncio.gather(*(one(*row) for row in group))
        checked += len(result)
        failed += sum(row[2] is None for row in result)
        saved += history.store_histories(store, result, now())
        await asyncio.sleep(1.5)
    print(f"History checked={checked} failed={failed} inserted={saved}", flush=True)


def supplemental(items, template):
    def head(revision, digest, visible):
        choices = head_choices(visible)
        protection = {key: layers_for(items[key]) for key in choices}
        levels = {key: (items[key].get("properties") or {}).get("deafening") for key in choices}
        audio = {**template, "levels": {key: value for key, value in levels.items() if value is not None}}
        # Only reuse an independent mix when its overlapping API facts still match.
        if any(
            key not in items
            or any((items[key].get("properties") or {}).get(k) != v for k, v in phone["api"].items())
            for key, phone in template["phones"].items()
        ):
            audio = {"status": "stale"}
        return choices, {"headAudio": audio, "headProtection": {"status": "ok", "items": protection}}

    return head


def supplement_scans(payload, archive, received):
    # Only fill a missing week. A coarser historical low never replaces a current scan.
    if not archive.exists():
        return
    scans = payload["priceHistory"]
    eligible = {q["itemId"] for q in payload["quotes"] if q["source"] == "flea" and not q["noFlea"]}
    recent = {
        p["itemId"]
        for p in scans
        if received - 7 * history.DAY <= history.millis(p["observedAt"]) <= received
    }
    with closing(history.Archive(archive, received)) as reader:
        for key, stamp, price, count in reader.recent_lows(payload["mode"]):
            if key in eligible and key not in recent:
                scans.append(
                    {
                        "source": "flea",
                        "itemId": key,
                        "unitPriceRUB": price,
                        "observedAt": history.iso(stamp),
                        "offerCount": count,
                    }
                )


def prepare(folder, packages, offers, catalog, received, icons, template, tasks, archive):
    revision = catalog["revisionId"]
    path = folder / "catalog.db"
    db = DatabaseManager(path)
    db.initialize()
    CatalogRevisionPublisher(db).publish(stage_catalog(catalog))
    published = {}
    for mode, endpoint in normalize.MODES.items():
        payload, counts = normalize.economy(
            packages[mode]["data"],
            offers[mode],
            mode,
            endpoint,
            revision,
            history.iso(received),
            str(received),
        )
        supplement_scans(payload, archive, received)
        print(mode, "duplicate barters removed", counts["duplicateBarters"], flush=True)
        if counts.get("pricedFleaItems", 0) < 100:
            raise ValueError(f"Insufficient {mode} market data")
        published[mode] = EconomyGenerationPublisher(db).publish(payload)["generationId"]
        del payload
        gc.collect()
    items = packages["pve"]["data"]["items"]
    stats = normalize.stats(revision, items)
    bind_public_stats(stats)
    write_json(folder / "game_stats.json", stats)
    head = supplemental(items, template)
    for locale in ("zh-CN", "en"):
        choices = public_options(path, locale, icons_dir=icons, head_options=head)
        for task in choices["tasks"]:
            key = task["id"] + " name"
            translated = tasks.get((task["mode"], locale), {}).get(key)
            english = tasks.get((task["mode"], "en"), {}).get(key)
            task["name"] = translated or english or task["name"]
        if {"profiles", "saved", "buildPolicies"} & choices.keys() or not choices["defaultPresets"]:
            raise ValueError("Unexpected public projection")
        if len(choices["items"]) != len(items):
            raise ValueError("Missing item labels")
        raw = json.dumps(choices, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
        (folder / f"choices-{locale}.json.gz").write_bytes(gzip.compress(raw, compresslevel=5, mtime=0))
        print(
            locale,
            len(items),
            "audio",
            choices["headAudio"]["status"],
            "head",
            len(choices["headProtection"]["items"]),
            flush=True,
        )
        del raw, choices
    with closing(sqlite3.connect(path)) as conn:
        if conn.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
            raise ValueError("Catalog not sealed")
        if (
            conn.execute("PRAGMA integrity_check").fetchone() != ("ok",)
            or conn.execute("PRAGMA foreign_key_check").fetchone()
        ):
            raise ValueError("Snapshot integrity check failed")
    path.chmod(0o444)
    check_database(path, generation(path))
    write_json(
        folder / "manifest.json",
        {
            "received": received,
            "revision": revision,
            "count": len(items),
            "generations": published,
            "upstream": {
                m: max(x.get("updated") or "" for x in pkg["data"]["items"].values())
                for m, pkg in packages.items()
            },
        },
    )
    for file in folder.iterdir():
        file.chmod(0o444)
    folder.chmod(0o755)


def rotate(root, stage, received):
    # A manifest lease held by the HTTP service protects a still-active generation
    # if preheating a newer revision failed or a job has not finished yet.
    target = root / f"gen-{received}"
    stage.rename(target)
    link = root / ".next"
    link.unlink(missing_ok=True)
    link.symlink_to(target.name, target_is_directory=True)
    os.replace(link, root / "current")
    if sys.platform != "linux":
        return
    import fcntl

    candidates = sorted((p for p in root.glob("gen-*") if re.fullmatch(r"gen-\d{13}", p.name)), reverse=True)
    for entry in candidates[3:]:
        if entry.is_symlink() or entry.resolve().parent != root or entry == target:
            continue
        with (entry / "manifest.json").open("rb") as lease:
            try:
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            shutil.rmtree(entry)


async def update(args):
    root = args.state.resolve()
    root.mkdir(parents=True, exist_ok=True)
    archive = root / history.DB_NAME
    print("Storage", history.require_space(archive), flush=True)
    if archive.exists():
        with history.writer(archive) as db:
            history.prune(db, now())
    timeout = aiohttp.ClientTimeout(total=80, connect=15)
    async with aiohttp.ClientSession(
        timeout=timeout, headers={"User-Agent": "Tarkov-Manager/1.0 (public price snapshots)"}
    ) as session:
        packages, offers, labels, tasks = await fetch(session, args.offline)
        received = now()
        catalog = normalize.catalog(packages, labels)
        print("Loaded", len(catalog["items"]), catalog["revisionId"], flush=True)
        with tempfile.TemporaryDirectory(dir=root, prefix="building-") as tmp:
            stage = Path(tmp) / "generation"
            stage.mkdir()
            prepare(
                stage,
                packages,
                offers,
                catalog,
                received,
                args.icons,
                json.loads(args.template.read_bytes()),
                tasks,
                archive,
            )
            print("New observations", history.record(archive, packages, received), flush=True)
            archive.chmod(0o644)
            write_windows(
                stage / "market-windows.json.gz", archive, sorted(packages["pve"]["data"]["items"]), received
            )
            if sum(p.stat().st_size for p in stage.iterdir()) > history.BUILD_RESERVE // 2:
                raise OSError("Public generation exceeds the release size limit")
            history.require_space(archive)
            rotate(root, stage, received)
        print("Published", received, flush=True)
        if args.history_limit and not args.offline:
            queue = history.pending(archive, packages, received, args.history_limit)
            del catalog, packages, labels, offers
            gc.collect()
            await backfill(session, archive, queue)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--icons", type=Path, required=True)
    parser.add_argument("--template", type=Path, default=ROOT / "head-audio.json")
    parser.add_argument("--offline", type=Path)
    parser.add_argument("--history-limit", type=int, default=360, choices=range(0, 601), metavar="0..600")
    args = parser.parse_args()
    asyncio.run(update(args))


if __name__ == "__main__":
    main()
