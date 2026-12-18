"""Read the independent, catalog-bound audio database. No catalog writes or network I/O."""

import json
import math
import sqlite3
from contextlib import closing
from pathlib import Path
from statistics import median
from typing import Any

AUDIO_DB = Path(__file__).with_name("head_audio.sqlite3")
CHANNELS = ("ClientPlayer", "Ambient", "EnvNature", "EnvTechnical")
EXTERNAL_FIELDS = {
    "HighpassFreq",
    "HighpassResonance",
    "LowpassFreq",
    "HeadphonesMixerVolume",
    "EffectsReturnsGroupVolume",
    "PrecipitationVolume",
    "GunsCompressorAttack",
    "GunsCompressorRelease",
    "GunsCompressorGain",
    "GunsCompressorThreshold",
    *(
        name + "CompressorSendLevel"
        for name in (*CHANNELS, "Guns", "Npc", "EnvCommon", "ObservedPlayer", "EffectsReturns")
    ),
    *(f"EQBand{index}{suffix}" for index in (1, 2, 3) for suffix in ("Frequency", "Gain", "Q")),
}
API_FIELDS = (
    "distanceModifier",
    "ambientVolume",
    "dryVolume",
    "compressorAttack",
    "compressorRelease",
    "compressorThreshold",
    "compressorGain",
    "distortion",
)


def audio_options(revision: str, digest: str, database: Path = AUDIO_DB) -> dict[str, Any]:
    """Keep sources distinct through the JSON boundary, including missing reductions."""
    if not database.is_file():
        return {"status": "missing"}
    try:
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            meta = db.execute("SELECT revision, content_digest, api_date FROM snapshot").fetchone()
            if not meta or meta[:2] != (revision, digest):
                return {"status": "stale"}
            levels = dict(db.execute("SELECT item_id, deafening FROM dev_equipment WHERE deafening IS NOT NULL"))
            providers = {
                key: {"name": name, "date": date, "url": url}
                for key, name, date, url in db.execute("SELECT source_id, name, source_date, url FROM providers")
            }
            phones: dict[str, Any] = {}
            unique: dict[str, list[float]] = {}
            for item, api, source, extra, group, bands in db.execute(
                "SELECT d.item_id, d.parameters, x.source_id, x.parameters, a.profile, a.bands "
                "FROM dev_equipment d JOIN external_mix x USING(item_id) JOIN frequency_model a USING(item_id) "
                "ORDER BY d.item_id"
            ):
                base, supplement, values = json.loads(api), json.loads(extra), json.loads(bands)
                if (
                    not isinstance(base, dict)
                    or set(base) != set(API_FIELDS)
                    or not isinstance(supplement, dict)
                    or set(supplement) != EXTERNAL_FIELDS
                    or source not in providers
                    or not isinstance(values, list)
                    or len(values) != 6
                    or not all(
                        type(n) in (int, float) and math.isfinite(n)
                        for n in (*base.values(), *supplement.values(), *values)
                    )
                ):
                    raise ValueError("Invalid audio profile")
                channels = [supplement[key + "CompressorSendLevel"] for key in CHANNELS]
                if unique.setdefault(group, values + channels) != values + channels:
                    raise ValueError("Inconsistent mix group")
                phones[item] = {
                    "api": base,
                    "extra": supplement,
                    "source": source,
                    "profile": group,
                    "bands": values,
                    "channels": channels,
                }
            if len(phones) != 28 or len(unique) != 15 or len(levels) != 112:
                raise ValueError("Incomplete audio database")
            mid = [median(column) for column in zip(*unique.values(), strict=True)]
            return {
                "status": "ok",
                "apiDate": meta[2],
                "levels": levels,
                "providers": providers,
                "phones": phones,
                "median": {"bands": mid[:6], "channels": mid[6:]},
            }
    except (sqlite3.Error, ValueError, TypeError, KeyError, OverflowError):
        return {"status": "invalid"}
