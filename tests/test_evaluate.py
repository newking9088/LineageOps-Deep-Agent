import asyncio
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from lineageops import agent, evaluate
from lineageops.budget import Budget
from mcp_servers.database import create
from tests.test_agent import DAY, RECORDS, TOOLS, Scripted, call, final

STOPS = {1: {(1, "A"): date(2027, 5, 10), (2, "A"): date(2027, 5, 20)}}


def listing(listed, day="2027-05-01", **more) -> evaluate.Listing:
    return evaluate.Listing("x", 1, day, 1, listed, **more)


class MeasureTests(unittest.TestCase):
    def test_a_list_is_scored_against_what_really_stopped(self):
        found = evaluate.measure([listing([[1, "A"], [9, "A"]])], STOPS)
        self.assertEqual((found["precision"], found["recall"]), (0.5, 0.5))
        self.assertEqual((found["top_priority"], found["missed_share"]), (1.0, 0.5))
        self.assertEqual(found["lead_days"], 9)

    def test_an_empty_list_misses_everything(self):
        found = evaluate.measure([listing([], failed="TimeoutError")], STOPS)
        self.assertIsNone(found["precision"])
        self.assertEqual((found["recall"], found["top_priority"]), (0.0, 0.0))
        self.assertEqual((found["empty_runs"], found["failed_runs"]), (1, 1))

    def test_a_baseline_lists_the_earliest_need_first(self):
        early, late = date(2027, 5, 2), date(2027, 5, 9)
        scored = {(1, "B"): (late, 1.0), (1, "A"): (early, 0.5), (2, "A"): (early, 0.1)}
        self.assertEqual(evaluate.ranked(scored, 0.5), [(1, "A"), (1, "B")])


class SingleAgentTests(unittest.TestCase):
    def test_one_agent_has_every_read_tool_and_lists_checked_findings(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            path = data / "records.sqlite3"
            create(path, RECORDS)
            desk = evaluate.open_desks(path, DAY)["planning"]
            line = desk.upcoming_shortages[0]
            operation = (line.unit, line.operation_id)
            real = {
                "kind": "may_stop",
                "unit": line.unit,
                "operation_id": line.operation_id,
            }
            model = Scripted(
                replies=[
                    call("list_shortages"),
                    final("Chase it.", real, {"kind": "may_stop", "unit": 999}),
                ]
            )
            budget = Budget(data / "spend.sqlite3", 1.0, evaluate.MODEL)
            with patch.object(agent, "_model", lambda: (model, budget)):
                found = asyncio.run(
                    evaluate.ask_agent("one agent", path, DAY, {operation}, data)
                )
        self.assertEqual(found["listed"], [operation])
        self.assertEqual((found["findings"], found["kept"]), (2, 1))
        every = set().union(*TOOLS.values()) - {"task"}
        offered = model.offered[0] - {"Answer"}
        self.assertEqual(offered, every - {"propose_alternate", "propose_expedite"})


if __name__ == "__main__":
    unittest.main()
