"""Rebuild the bundled, read-only 2026-12 audio snapshot from local source records."""

import csv
import json
import math
import sqlite3
from contextlib import closing
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory

from tarkov_optimizer_webui.head_audio import API_FIELDS, AUDIO_DB

ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "reports/head-audio-20261216"
RAW = ROOT / "projects/cli/.test-runs/live-m4a1-20261212"
REVISION = "tarkov-dev-live-5ae5e6f9f82cc3ea-baseprice-recoil-pct-v1"
DIGEST = "e63ce8784a50e17a1c54e27b944f0af874f316e1a1adc47c7fc5a56235588471"
BANDS = ((80, 300), (300, 2500), (2500, 10000))
SCHEMA = """
CREATE TABLE snapshot(revision TEXT PRIMARY KEY, content_digest TEXT NOT NULL, api_date TEXT NOT NULL);
CREATE TABLE dev_equipment(
  item_id TEXT PRIMARY KEY, deafening TEXT CHECK(deafening IN ('None','Low','Medium','High')),
  parameters TEXT CHECK(parameters IS NULL OR json_valid(parameters))
);
CREATE TABLE providers(
  source_id TEXT PRIMARY KEY, name TEXT NOT NULL, source_date TEXT NOT NULL, url TEXT NOT NULL
);
CREATE TABLE external_mix(
  item_id TEXT PRIMARY KEY REFERENCES dev_equipment, source_id TEXT NOT NULL REFERENCES providers,
  parameters TEXT NOT NULL CHECK(json_valid(parameters))
);
CREATE TABLE frequency_model(
  item_id TEXT PRIMARY KEY REFERENCES external_mix, profile TEXT NOT NULL,
  bands TEXT NOT NULL CHECK(json_array_length(bands)=6)
);
"""


def response(p: dict[str, float], freq: float, bandwidth: bool) -> float:
    """Biquad magnitude approximation. Common 22 kHz low pass cancels in comparisons."""
    w = math.tau * freq / 48000
    c, s = math.cos(w), math.sin(w)
    w0 = math.tau * p["HighpassFreq"] / 48000
    alpha = math.sin(w0) / (2 * p["HighpassResonance"])
    h = (1 + math.cos(w0)) * (1 - c) / 2 / abs(complex(c - math.cos(w0), alpha * s))
    for i in range(1, 4):
        key = f"EQBand{i}"
        w0 = math.tau * p[key + "Frequency"] / 48000
        q, a = p[key + "Q"], math.sqrt(p[key + "Gain"])
        alpha = (
            math.sin(w0) * math.sinh(math.log(2) / 2 * q * w0 / math.sin(w0)) if bandwidth else math.sin(w0) / (2 * q)
        )
        h *= abs(complex(c - math.cos(w0), alpha * a * s) / complex(c - math.cos(w0), alpha / a * s))
    return 20 * math.log10(h)


def bands(p: dict[str, float]) -> list[float]:
    return [
        mean(response(p, lo * (hi / lo) ** ((i + 0.5) / 96), bw) for i in range(96))
        for bw in (True, False)
        for lo, hi in BANDS
    ]


def api_data(keys: set[str], path: Path) -> dict[str, tuple[str | None, dict[str, float] | None]]:
    items = json.loads(path.read_bytes())["data"]["items"]
    result = {}
    for key in sorted(keys):
        props = items[key].get("properties") or {}
        params = (
            {name: props[name] for name in API_FIELDS}
            if props.get("propertiesType") == "ItemPropertiesHeadphone"
            else None
        )
        result[key] = (props.get("deafening"), params)
    return result


def create(target: Path) -> None:
    with (REPORT / "head-audio.csv").open(encoding="utf-8-sig") as stream:
        keys = {r["物品ID"] for r in csv.DictReader(stream)}
    api = api_data(keys, RAW / "pve-items.raw.json")
    for mode in ("regular", "pvp-season"):
        if api != api_data(keys, RAW / f"{mode}-items.raw.json"):
            raise ValueError("Audio differs across modes")
    mix = REPORT / "mix"
    with (mix / "headset-mix.csv").open(encoding="utf-8-sig") as stream:
        manifest = {r["物品ID"]: r for r in csv.DictReader(stream)}
    dbs = {key: json.loads((mix / "sources" / f"{key}.json").read_bytes()) for key in ("carls", "wtt")}
    if set(manifest) != {k for k, (_, p) in api.items() if p} or len(keys) != 483:
        raise ValueError("Unexpected audio coverage")
    mapped = {k: ("RolloffMultiplier" if k == "distanceModifier" else k[0].upper() + k[1:]) for k in API_FIELDS}
    groups: dict[str, dict[str, float]] = {}
    with closing(sqlite3.connect(target)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(SCHEMA)
        db.execute("INSERT INTO snapshot VALUES(?,?,?)", (REVISION, DIGEST, "2026-12-12"))
        for key, (deaf, params) in api.items():
            db.execute("INSERT INTO dev_equipment VALUES(?,?,?)", (key, deaf, json.dumps(params) if params else None))
            if not params:
                continue
            record = manifest[key]
            primary = key in dbs["carls"]
            profile = dbs["carls" if primary else "wtt"][key]
            if any(key in data and data[key] != profile for data in dbs.values()):
                raise ValueError(f"Conflicting sources for {key}")
            if any(profile[field] != params[name] for name, field in mapped.items()):
                raise ValueError(f"Mismatch with Tarkov.dev for {key}")
            extra = {k: v for k, v in profile.items() if k not in mapped.values()}
            if len(extra) != 28 or extra["LowpassFreq"] != 22000 or any(not math.isfinite(v) for v in profile.values()):
                raise ValueError(f"Incomplete mix for {key}")
            source = "carls" if primary else record["来源"]
            info = (
                ("carlsmei", "2026-02-19", record["原始库链接"])
                if primary
                else ("WTT-Backport", "2026-09-26" if source == "WTT 3" else "2026-09-24", record["移植配置链接"])
            )
            db.execute("INSERT OR IGNORE INTO providers VALUES(?,?,?,?)", (source, *info))
            db.execute("INSERT INTO external_mix VALUES(?,?,?)", (key, source, json.dumps(extra, sort_keys=True)))
            tag = record["同参组"]
            if groups.setdefault(tag, profile) != profile:
                raise ValueError(f"Broken group {tag}")
            db.execute("INSERT INTO frequency_model VALUES(?,?,?)", (key, tag, json.dumps(bands(extra))))
        if len(groups) != 15 or len({json.dumps(p, sort_keys=True) for p in groups.values()}) != 15:
            raise ValueError("Expected 15 unique mixes")


if __name__ == "__main__":
    from tarkov_optimizer_webui.head_audio import audio_options

    with TemporaryDirectory(dir=AUDIO_DB.parent) as directory:
        output = Path(directory) / AUDIO_DB.name
        create(output)
        if audio_options(REVISION, DIGEST, output)["status"] != "ok":
            raise ValueError("Audio validation failed")
        output.replace(AUDIO_DB)
    print("Published independent audio database:", AUDIO_DB)
