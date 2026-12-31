"""Budgets survive concurrent requests, unknown outcomes and damaged caches."""

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

from lineageops.budget import Budget, OverBudget, UnresolvedRequest
from lineageops.claims import Unsupported
from lineageops.extract import Extractor
from tests.test_claims import ORDER, FakeModel, message, reading


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)

    def budget(self, limit=1):
        return Budget(self.path / "ledger.sqlite3", limit, "gpt-6-luna")

    def test_concurrent_reservations_cannot_both_spend_remaining_budget(self):
        self.budget(0.00013)

        def reserve(key):
            try:
                return self.budget(0.00013).reserve(1000, 0, key)
            except OverBudget:
                return None

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(reserve, ["a", "b"]))
        self.assertEqual(sum(r is not None for r in results), 1)
        self.assertAlmostEqual(self.budget().spent, 0.000125)

    def test_failed_request_remains_reserved_after_restart(self):
        class Failed:
            def invoke(self, *args, **kwargs):
                raise TimeoutError("unknown provider outcome")

        extractor = Extractor(Failed(), self.budget(), self.path / "cache")
        with self.assertRaises(TimeoutError):
            extractor.read(message("hello"), ORDER)
        self.assertGreater(self.budget().spent, 0)
        with self.assertRaises(UnresolvedRequest):
            Extractor(Failed(), self.budget(), self.path / "cache").read(
                message("hello"), ORDER
            )

    def test_missing_usage_retains_reservation(self):
        class MissingUsage:
            def invoke(self, *args, **kwargs):
                return {
                    "raw": SimpleNamespace(usage_metadata=None),
                    "parsed": reading("none", ""),
                }

        with self.assertRaisesRegex(RuntimeError, "missing usage"):
            Extractor(MissingUsage(), self.budget(), self.path / "cache").read(
                message("hello"), ORDER
            )
        self.assertGreater(self.budget().spent, 0)

    def test_corrupt_cache_does_not_trigger_paid_retry(self):
        model = FakeModel(reading("none", ""))
        extractor = Extractor(model, self.budget(), self.path / "cache")
        extractor.read(message("hello"), ORDER)
        next((self.path / "cache").glob("*.json")).write_text(
            "broken", encoding="utf-8"
        )
        with self.assertRaisesRegex(Unsupported, "corrupt"):
            extractor.read(message("hello"), ORDER)
        self.assertEqual(model.calls, 1)

    def test_legacy_ledger_is_imported_once(self):
        legacy = self.path / "spend.json"
        legacy.write_text(json.dumps({"spent_usd": 0.5}), encoding="utf-8")
        for _ in range(2):
            budget = Budget(self.path / "import.sqlite3", 1, "gpt-6-luna", legacy)
            self.assertEqual(budget.spent, 0.5)

    def test_bad_limits_and_repeated_settlement_are_rejected(self):
        for limit in (-1, 0, float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                self.budget(limit)
        budget = self.budget()
        token = budget.reserve(1000, 1000, "a")
        budget.settle(token, 100, 100)
        with self.assertRaises(ValueError):
            budget.settle(token, 100, 100)

    def test_excess_usage_is_recorded_then_stops(self):
        budget = self.budget()
        token = budget.reserve(1, 1, "a")
        with self.assertRaises(OverBudget):
            budget.settle(token, 1000, 1000)
        self.assertAlmostEqual(budget.spent, 0.000625)
