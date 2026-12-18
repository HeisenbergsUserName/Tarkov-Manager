"""Immutable time windows for public market queries. The archive always retains raw observations."""

import gzip
import json
from bisect import bisect_left
from contextlib import closing
from dataclasses import asdict, replace
from datetime import UTC, datetime
from decimal import Decimal
from functools import lru_cache

from tarkov_optimizer_cli.market_contracts import MarketHistorySummary, MarketWindow
from tarkov_optimizer_cli.market_repository import PublishedMarketRepository
from tarkov_optimizer_cli.market_service import history_window
from tarkov_optimizer_cli.market_statistics import aligned_window

from .history import DAY, MODES, Archive, iso

PERIODS = (1, 7, 30)
DECIMALS = (
    "price_coverage",
    "span_coverage",
    "offer_count_coverage",
    "mean_offer_count",
    "volatility_percent",
)


def source_time(cutoff):
    # Same precision as the published Economy generation.
    return datetime.fromtimestamp(cutoff / 1000, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def write_windows(path, store, keys, cutoff, modes=MODES):
    """Compute the ordinary UTC-aligned windows outside request processes, one item at a time."""
    source = source_time(cutoff)
    bounds = [aligned_window(source, d) for d in PERIODS]
    recent = iso((cutoff // 1000) * 1000 - 2 * DAY)
    with (
        closing(Archive(store, cutoff)) as archive,
        gzip.open(path, "wt", encoding="utf8", compresslevel=2) as out,
    ):
        print(json.dumps({"cutoff": cutoff, "bounds": bounds}), file=out)
        for mode in modes:
            for key in keys:
                points = archive.points(mode, key)
                stamps = [p.observed_at for p in points]
                reports = []
                for start, end in bounds:
                    since = min(recent, start.replace("Z", ".000Z"))
                    offset = bisect_left(stamps, since)
                    reports.append(asdict(history_window(points[offset:], source, start, end)))
                print(json.dumps([mode, key, reports], default=str, separators=(",", ":")), file=out)
    path.chmod(0o444)


def read_windows(path, cutoff, modes=MODES):
    result = {mode: {} for mode in modes}
    with gzip.open(path, "rt", encoding="utf8") as f:
        meta = json.loads(next(f))
        if meta["cutoff"] != cutoff:
            raise ValueError("Mismatched analytics generation")
        for line in f:
            mode, key, reports = json.loads(line)
            data = {}
            for bound, report in zip(meta["bounds"], reports, strict=True):
                values = report.pop("summary")
                for k in DECIMALS:
                    if values[k] is not None:
                        values[k] = Decimal(values[k])
                summary = MarketHistorySummary(**values)
                if (summary.analysis_start_utc, summary.analysis_end_utc) != tuple(bound):
                    raise ValueError("Incorrect price analysis window")
                data[tuple(bound)] = MarketWindow(summary, **report)
            result[mode][key] = data
    return result


class MarketRepository(PublishedMarketRepository):
    def __init__(self, db, windows):
        super().__init__(db)
        self.windows = windows

    def load(self, mode, **options):
        snapshot = super().load(mode, **options)

        @lru_cache(maxsize=len(snapshot.items))
        def lookup(requested, key, start, end):
            if requested != mode:
                raise ValueError("Invalid market mode")
            prepared = self.windows[mode][key].get((start, end))
            if prepared is not None:
                return prepared
            # A custom end date must use the actual requested interval. Reuse
            # that summary between reference and sale prices within this job.
            since = min(
                datetime.fromisoformat(start).timestamp(),
                datetime.fromisoformat(snapshot.source_utc).timestamp() - 172800,
            )
            points = snapshot.history_reader(mode, key, iso(round(since * 1000)))
            return history_window(points, snapshot.source_utc, start, end)

        return replace(snapshot, window_reader=lookup)
