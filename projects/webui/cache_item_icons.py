"""Explicit local cache preparation from the public Tarkov.dev game catalog (never run on startup)."""

from __future__ import annotations

import argparse
import json
import re
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import httpx

BASE = Path(__file__).resolve().parent
CACHE = BASE / "var" / "item-icons"
VALID = re.compile(r"[a-zA-Z0-9_-]{1,80}")
LINK = re.compile(r"https://assets\.tarkov\.dev/[a-zA-Z0-9_-]+-icon\.webp")


def manifest(source: Path) -> list[tuple[str, str]]:
    raw = json.loads(source.read_bytes())["data"]["items"]
    return [
        (k, raw[k]["iconLink"])
        for k in sorted(raw)
        if VALID.fullmatch(k) and LINK.fullmatch(raw[k].get("iconLink", ""))
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    records = manifest(args.snapshot)[: args.limit]
    CACHE.mkdir(parents=True, exist_ok=True)
    if CACHE.resolve() != CACHE or CACHE.parent.resolve() != CACHE.parent:
        raise ValueError("Unexpected cache junction")
    stop = Event()
    fallback = json.loads(args.snapshot.read_bytes())["data"]["items"]
    with httpx.Client(timeout=12.0, verify=ssl.create_default_context(), follow_redirects=False) as client:

        def fetch(record: tuple[str, str]) -> str:
            key, url = record
            target = CACHE / f"{key}.webp"
            if target.exists():
                return "cached"
            if stop.is_set():
                return "pending"
            for attempt in range(3):
                try:
                    r = client.get(url)
                    if r.status_code == 429:
                        stop.set()
                        return "rate_limit"
                    if r.status_code == 404:
                        for field in ("gridImageLink", "baseImageLink", "image512pxLink", "image8xLink"):
                            other = fallback[key].get(field) or ""
                            if re.fullmatch(
                                r"https://assets\.tarkov\.dev/[a-zA-Z0-9_-]+-(?:(?:base|grid)-image|512|8x)\.webp",
                                other,
                            ):
                                r = client.get(other)
                                if r.status_code != 404:
                                    break
                        if r.status_code == 404:
                            return "absent"
                    r.raise_for_status()
                    blob = r.content
                    if not 16 < len(blob) < 500000 or blob[:4] != b"RIFF" or blob[8:12] != b"WEBP":
                        return "invalid"
                    with target.open("xb") as f:
                        f.write(blob)
                    return "saved"
                except httpx.HTTPError as exc:
                    if attempt == 2:
                        return type(exc).__name__
                    time.sleep(0.6 * (attempt + 1))
            return "failed"

        from collections import Counter

        stats: Counter[str] = Counter()
        failed = []
        print("requested", len(records), flush=True)
        with ThreadPoolExecutor(max_workers=6) as workers:
            for n, (record, status) in enumerate(zip(records, workers.map(fetch, records), strict=True), start=1):
                stats[status] += 1
                if status not in {"saved", "cached"}:
                    failed.append([record[0], status])
                if n % 250 == 0:
                    print(n, dict(stats), flush=True)
                if n == 12 and not stats["saved"] and not stats["cached"]:
                    stop.set()
        print(stats)
        (CACHE.parent / "icon-status.json").write_text(
            json.dumps({"counts": stats, "missing": failed}), encoding="utf8"
        )


if __name__ == "__main__":
    main()
