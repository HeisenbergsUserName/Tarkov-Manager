"""Synthetic clock checks for queue order, time accounting and cancellation races."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from tarkov_server.admission import Admission  # noqa: E402


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.q = Admission(lambda: self.now, lambda: None)
        self.first = self.q.admit("loadout/optimize", {"root_item_id": "a"})
        self.now = 2
        self.others = [self.q.admit("loadout/sensitivity", {}) for _ in range(4)]

    def test_deducts_work_at_previous_load_and_counts_fast_predecessors(self):
        self.now = 3
        a = self.q.admit("data/search", {})
        b = self.q.admit("price/route", {})
        c = self.q.admit("market/radar", {})
        self.assertIsNone(self.q.admit("loadout/head", {}))
        expected = (4.1 - 2) / 0.36 - 1
        self.assertAlmostEqual(self.q.snapshot(a)["eta"], expected, places=3)
        self.assertAlmostEqual(self.q.snapshot(c)["eta"], expected + (0.12 + 0.18) / 0.36, places=3)
        self.now = 4
        self.assertTrue(self.q.cancel(b))
        self.assertFalse(self.q.cancel(b))
        self.assertEqual(self.q.snapshot(c)["position"], 2)
        self.assertAlmostEqual(self.q.snapshot(c)["eta"], expected - 1 + 0.12 / 0.36, places=3)
        self.q.release(self.first, False)
        self.assertFalse(self.q.cancel(a))
        self.assertEqual(self.q.snapshot(a), {"state": "running", "elapsed": 0, "waited": 1})
        self.assertFalse(self.q.history)
        self.q.release(a, True)
        self.assertIn(c, self.q.running)
        self.assertTrue(self.q.history)

    def test_disconnect_removes_waiter_and_does_not_start_it(self):
        waiting = self.q.admit("loadout/optimize", {})
        self.q.release(waiting, False)
        self.q.release(self.first, False)
        self.assertFalse(self.q.waiting)
        self.assertIsNone(waiting.started)
        self.assertEqual(len(self.q.running), 4)
        for job in self.others:
            self.q.release(job, False)
        self.assertTrue(self.q.idle.is_set())

    def test_overdue_prediction_cannot_promote_early(self):
        later = self.q.admit("loadout/optimize", {})
        self.now += 60
        self.assertEqual(self.q.snapshot(later)["state"], "waiting")
        self.assertGreater(self.q.snapshot(later)["eta"], 0)
        self.assertIsNone(later.started)
        self.assertEqual(later.limit, 41)
        self.assertEqual(self.q.admit("loadout/optimize", {"time_limit_seconds": 2}).limit, 3)

    def test_reestimate_when_cpu_delivery_drops(self):
        self.q.usage = lambda: self.now
        item = self.q.admit("data/search", {})
        eta = self.q.snapshot(item)["eta"]
        self.now += 1
        self.assertGreater(self.q.snapshot(item)["eta"], eta)
        self.assertLess(self.q.capacity, 1.8)
