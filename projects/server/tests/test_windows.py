"""Check precomputed market windows against the shared market implementation."""

import sys
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from tarkov_optimizer_cli.market_service import history_window
from tarkov_optimizer_cli.market_statistics import aligned_window

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from tarkov_server import history as h  # noqa: E402
from tarkov_server import market_windows as mw


class PrecomputedTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = self.root / "archive.db"
        self.output = self.root / "windows.gz"
        self.t = h.millis("2026-12-13T02:03:01.145Z")
        self.source = mw.source_time(self.t)
        with h.writer(self.store) as db:
            for mode, offset in zip(h.MODES, (0, 1000, 2000), strict=True):
                h.append(
                    db,
                    (
                        (
                            mode,
                            "box",
                            self.t - i * 1800000,
                            0,
                            self.t,
                            100 + offset + i % 15,
                            i % 7 if i % 8 else None,
                            None,
                            None,
                            None,
                            None,
                        )
                        for i in range(1440)
                    ),
                )
            h.append(db, [("pve", "box", self.t - 7200000, 1, self.t, 1, 0, None, None, None, None)])
        mw.write_windows(self.output, self.store, ["box", "empty"], self.t)
        self.addCleanup(self.output.chmod, 0o600)
        self.bank = mw.read_windows(self.output, self.t)

    def test_summary_and_depth_exactly_match_raw_calculation(self):
        with closing(h.Archive(self.store, self.t)) as a:
            for mode in h.MODES:
                for key in ("box", "empty"):
                    for days in mw.PERIODS:
                        start, end = aligned_window(self.source, days)
                        since = min(
                            datetime.fromisoformat(self.source) - timedelta(hours=48),
                            datetime.fromisoformat(start),
                        )
                        raw = history_window(a.points(mode, key, since.isoformat()), self.source, start, end)
                        self.assertEqual(raw, self.bank[mode][key][start, end])
        with self.assertRaises(ValueError):
            mw.read_windows(self.output, self.t + 1000)

    def test_custom_end_date_uses_real_observations_and_only_once_per_job(self):
        from unittest.mock import Mock

        from tarkov_optimizer_cli.economy import EconomyGraph
        from tarkov_optimizer_cli.economy_repository import ComputationContext
        from tarkov_optimizer_cli.market_contracts import MarketItemFact, MarketModeSnapshot

        with closing(h.Archive(self.store, self.t)) as a:
            reader = Mock(wraps=a.points)
            ctx = ComputationContext(17, "pve", "catalog", "quotes", None, "example", ())
            row = MarketItemFact("box", last_low_price_rub=100, avg_24h_price_rub=99, offer_count=8)
            snapshot = MarketModeSnapshot("pve", ctx, self.source, (row,), EconomyGraph("pve"), None, reader)
            with patch.object(mw.PublishedMarketRepository, "load", return_value=snapshot):
                market = mw.MarketRepository(Mock(), self.bank).load("pve")
            start, end = aligned_window(self.source, 7)
            market.window_reader("pve", "box", start, end)
            reader.assert_not_called()
            start, end = aligned_window(h.iso(self.t - 3 * h.DAY), 7)
            first = market.window_reader("pve", "box", start, end)
            second = market.window_reader("pve", "box", start, end)
            self.assertIs(first, second)
            reader.assert_called_once()
            self.assertEqual(first.summary.analysis_end_utc, end)
