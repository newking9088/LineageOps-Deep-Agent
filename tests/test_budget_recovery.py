"""Budgets survive concurrent requests, unknown outcomes and damaged caches."""

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from lineageops.budget import Budget, OverBudget, UnresolvedRequest
from lineageops.claims import Unsupported
from lineageops.extract import DamagedAnswer, Extractor
from tests.test_claims import ORDER, FakeModel, message, reading

ANSWER = 0.000225
"""What one answer from the stand-in model costs."""


class Refused(Exception):
    def __init__(self, status_code):
        super().__init__(status_code)
        self.status_code = status_code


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

    def failing(self, *errors):
        """A model that raises each error in turn, then answers."""
        queue = list(errors)

        class Model(FakeModel):
            def invoke(self, *args, **kwargs):
                if queue:
                    raise queue.pop(0)
                return super().invoke(*args, **kwargs)

        return Model(reading("none", ""))

    def read(self, model, folder="cache"):
        extractor = Extractor(model, self.budget(), self.path / folder)
        with patch("lineageops.extract.time.sleep"):
            return extractor.read(message("hello"), ORDER)

    def test_unknown_outcome_stays_counted_and_can_be_tried_again(self):
        with self.assertRaises(ValueError):
            self.read(self.failing(ValueError("connection lost midway")))
        kept = self.budget().spent
        self.assertGreater(kept, 0)
        self.read(self.failing())
        self.assertAlmostEqual(self.budget().spent, kept + ANSWER)

    def test_rate_limit_is_tried_again_and_costs_nothing(self):
        self.read(self.failing(Refused(429), Refused(429)))
        self.assertAlmostEqual(self.budget().spent, ANSWER)

    def test_refused_key_is_not_tried_again(self):
        model = self.failing(Refused(401))
        with self.assertRaises(Refused):
            self.read(model)
        self.assertEqual((model.calls, self.budget().spent), (0, 0))

    def test_timeout_is_counted_at_its_highest_cost(self):
        self.read(self.failing(TimeoutError()))
        self.assertGreater(self.budget().spent, 2 * ANSWER)

    def test_unreadable_answer_can_be_read_again(self):
        with self.assertRaises(Unsupported):
            self.read(FakeModel(None))
        self.assertEqual(self.read(self.failing()).kind, "none")

    def test_repeat_trials_of_one_message_are_paid_separately(self):
        for trial in ("trial-1", "trial-2"):
            self.read(self.failing(), trial)
        self.assertAlmostEqual(self.budget().spent, 2 * ANSWER)

    def test_same_call_in_two_runs_is_refused_until_the_first_is_old(self):
        self.budget().reserve(10, 10, "a")
        with self.assertRaises(UnresolvedRequest):
            self.budget().reserve(10, 10, "a")
        with patch("lineageops.budget.OPEN_SECONDS", -1):
            self.budget().reserve(10, 10, "a")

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
        with self.assertRaises(DamagedAnswer):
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
