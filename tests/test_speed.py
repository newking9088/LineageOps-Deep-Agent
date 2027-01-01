"""Work that a question needs once is done once."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from lineageops import desk, planning, replay
from tests.test_agent import COMPANY, DAY, company

REAL = planning.plan


class Counted:
    def __init__(self):
        self.calls = 0

    def __call__(self, *args, **kwargs):
        self.calls += 1
        return REAL(*args, **kwargs)


class OnceTests(unittest.TestCase):
    def test_lookups_at_the_same_time_share_one_plan(self):
        ready = COMPANY["engineering"]
        lines = [x for x in ready.plan.lines if x.short][:10]
        asked = [(x.unit, x.operation_id, x.part_number) for x in lines]
        expected = [ready.alternates(*x) for x in asked]
        cold = company()["engineering"]  # Has worked nothing out yet.
        count = Counted()
        with patch.object(planning, "plan", count), patch.object(desk, "plan", count):
            with ThreadPoolExecutor(10) as pool:
                found = list(pool.map(lambda x: cold.alternates(*x), asked))
        self.assertEqual(found, expected)
        # The plan, and the stock that is left when nothing is on order.
        self.assertEqual(count.calls, 2)

    def test_outlook_plans_only_the_case_that_it_reports(self):
        planner = COMPANY["planning"]
        scored = replay.scores(
            planner.records, planner._model, [], DAY, desk.HORIZON_DAYS
        )
        certain = [k for k, (_, risk) in scored.items() if risk >= 1]
        count = Counted()
        with patch.object(replay, "plan", count):
            found = planner.outlook([])
        self.assertEqual(found["total"], len(certain))
        self.assertEqual(count.calls, 1)


if __name__ == "__main__":
    unittest.main()
