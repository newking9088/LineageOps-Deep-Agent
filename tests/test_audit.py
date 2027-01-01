import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastmcp import Client
from langchain_core.messages import AIMessage
from langgraph.types import Command
from mcp.shared.exceptions import MCPError

from lineageops.audit import MOST, Audit, digest, line
from mcp_servers.common import serve
from tests.test_agent import COMPANY, AgentCase, call, final
from tests.test_approvals import (
    APPROVE,
    MANAGER,
    REJECT,
    WHO,
    StepCase,
    alternate,
)

ORDER = COMPANY["messages"].records.messages[0].order_id


class TurnTests(unittest.TestCase):
    def test_writers_in_one_process_wait_their_turn(self):
        def hasty(log):
            # No patience for a busy file, so any overlap between writers fails.
            return sqlite3.connect(log.path, timeout=0)

        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(Audit, "_open", hasty),
        ):
            log = Audit(Path(folder) / "audit.sqlite3")
            with ThreadPoolExecutor(8) as pool:
                writes = (
                    pool.submit(log.write, source="x", event="tool") for _ in range(200)
                )
                for write in list(writes):
                    write.result()
            self.assertEqual(len(log.events()), 200)


class LogTests(AgentCase):
    def test_events_cannot_be_changed_or_removed(self):
        self.log.write(source="test", event="one")
        for change in ("UPDATE events SET outcome='x'", "DELETE FROM events"):
            with closing(sqlite3.connect(self.log.path)) as db:
                with self.assertRaisesRegex(sqlite3.IntegrityError, "final"):
                    db.execute(change)
        self.assertEqual(len(Audit(self.log.path).events()), 1)

    def test_writers_at_the_same_time_lose_nothing(self):
        def write(n):
            Audit(self.log.path).write(source="test", event="tool", inputs=n)

        with ThreadPoolExecutor(8) as pool:
            list(pool.map(write, range(40)))
        found = [e["inputs"] for e in self.log.events()]
        self.assertEqual(sorted(found), list(range(40)))

    def test_a_very_long_input_is_cut_but_can_still_be_checked(self):
        long = "x" * (MOST * 2)
        self.log.write(source="test", event="tool", inputs=long)
        [event] = self.log.events()
        self.assertLess(len(event["inputs"]["cut"]), len(long))
        self.assertEqual(event["inputs"]["digest"], digest(json.dumps(long)))

    def test_one_run_can_be_picked_by_the_end_of_its_name(self):
        for run in ("person:abc", "person:abd", ""):
            self.log.write(source="test", event="one", run=run)
        self.assertEqual([e["run"] for e in self.log.events("abc")], ["person:abc"])
        self.assertEqual(len(self.log.events()), 3)
        self.assertEqual(len(self.log.events(last=2)), 2)

    def test_the_command_prints_the_log(self):
        folder = self.log.path.parent
        (folder / "data").mkdir()
        Audit(folder / "data/audit.sqlite3").write(source="test", event="question")
        done = subprocess.run(
            [sys.executable, "-W", "ignore", "-m", "lineageops.audit", "--json"],
            capture_output=True,
            cwd=folder,
        )
        self.assertEqual(done.returncode, 0, done.stderr.decode(errors="replace"))
        self.assertEqual(json.loads(done.stdout)["event"], "question")


class AgentLogTests(AgentCase):
    def test_the_final_model_call_is_logged_in_full(self):
        self.run_agent([final("Chase it.")])
        [event] = [e for e in self.log.events() if e["event"] == "model"]
        self.assertEqual(event["details"]["tools_called"], ["Answer"])
        self.assertTrue(event["details"]["usage"])

    def test_a_run_can_be_followed_from_question_to_answer(self):
        first = AIMessage(
            "",
            tool_calls=call("read_messages", order_id=ORDER).tool_calls,
            response_metadata={"model_name": "gpt-6-luna-2026-12-01"},
        )
        self.run_agent([first, final("Chase it.")])
        found = self.log.events()
        steps = [(e["source"], e["event"], e["name"]) for e in found]
        # Code's own lookups are logged by both sides, before the first model call.
        before = steps[: steps.index(("planner", "model", "Scripted"))]
        self.assertEqual(before[0], ("planner", "question", ""))
        for who in ("planner", "planning server"):
            self.assertIn((who, "tool", "list_shortages"), before)
        self.assertEqual(
            steps[len(before) :],
            [
                ("planner", "model", "Scripted"),
                ("messages server", "tool", "read_messages"),
                ("planner", "tool", "read_messages"),
                ("planner", "model", "Scripted"),
                ("planner", "answer", ""),
            ],
        )
        self.assertEqual(found[0]["inputs"], "What should I chase?")
        model, server = found[len(before)], found[len(before) + 1]
        self.assertEqual(model["details"]["model_version"], "gpt-6-luna-2026-12-01")
        self.assertEqual(server["inputs"], {"order_id": ORDER})
        self.assertEqual(server["details"]["data_version"], COMPANY["messages"].version)
        self.assertIn("Chase it.", found[-1]["details"]["text"])
        self.assertIn("No finding could be checked", line(found[-1]))
        self.assertIn(ORDER, line(server))
        self.assertEqual({e["caller"] for e in found}, {"tenant/person", WHO})

    def test_both_sides_of_a_call_carry_the_run_the_call_and_the_time(self):
        for thread in ("one", "two"):
            asked = [call("order_status", order_id=ORDER), AIMessage("Done.")]
            self.run_agent(asked, thread=thread)
        found = self.log.events()
        tools = [e for e in found if e["event"] == "tool"]
        for thread in ("one", "two"):
            mine = [e for e in tools if e["run"] == thread]
            ours = {e["details"]["call"] for e in mine if e["source"] == "planner"}
            theirs = {e["details"]["call"] for e in mine if e["source"] != "planner"}
            self.assertTrue(ours)
            self.assertEqual(ours, theirs)
            for event in mine:
                self.assertGreaterEqual(event["details"]["duration_ms"], 0)
        model = next(e for e in found if e["event"] == "model")
        self.assertEqual(model["details"]["attempts"], 1)

    def test_refused_failed_and_empty_results_are_logged(self):
        self.run_agent(
            [
                call("mark_received", order_id=ORDER),
                call("order_status", order_id="PO-99999"),
                AIMessage(""),
            ]
        )
        found = [
            (e["source"], e["name"], e["outcome"])
            for e in self.log.events()
            if e["event"] in ("tool", "answer")
        ]
        # Code's own lookups come first. These are what the model asked for.
        found = found[found.index(("planner", "mark_received", "error")) :]
        self.assertEqual(
            found,
            [
                # The agent refused the first, so no server saw it.
                ("planner", "mark_received", "error"),
                ("planning server", "order_status", "failed: ToolError"),
                ("planner", "order_status", "error"),
                ("planner", "", "empty"),
            ],
        )

    def test_a_failed_model_call_is_logged(self):
        with self.assertRaises(ValueError):
            self.run_agent([ValueError("a detail that may hold a secret")])
        last = self.log.events()[-1]
        self.assertEqual(
            (last["event"], last["outcome"]), ("model", "failed: ValueError")
        )
        self.assertNotIn("secret", json.dumps(last))

    def test_nothing_goes_on_without_the_log(self):
        with patch.object(Audit, "write", side_effect=sqlite3.OperationalError("full")):
            with self.assertRaises(sqlite3.OperationalError):
                self.run_agent([AIMessage("Done.")])


class ServerLogTests(AgentCase, unittest.IsolatedAsyncioTestCase):
    async def test_a_server_keeps_back_a_result_it_cannot_log(self):
        server = serve("messages", COMPANY["messages"], self.log, MANAGER)
        async with Client(server) as client:
            await client.call_tool("read_messages", {"order_id": ORDER})
            full = sqlite3.OperationalError("full")
            with patch.object(Audit, "write", side_effect=full):
                with self.assertRaises(MCPError) as caught:
                    await client.call_tool("read_messages", {"order_id": ORDER})
        self.assertNotIn("full", str(caught.exception))
        self.assertEqual(len(self.log.events()), 1)

    async def test_the_log_does_not_copy_message_text(self):
        server = serve("messages", COMPANY["messages"], self.log, MANAGER)
        async with Client(server) as client:
            await client.call_tool("read_messages", {"order_id": ORDER})
        [event] = self.log.events()
        text = COMPANY["messages"].records.messages[0].text
        self.assertNotIn(text[:20], json.dumps(event))
        self.assertEqual(len(event["details"]["result_digest"]), 64)


class ApprovalLogTests(StepCase):
    def approvals(self) -> list[tuple]:
        return [
            (e["event"], e["outcome"])
            for e in self.log.events()
            if e["source"] == "approvals"
        ]

    def test_a_proposal_and_its_decision_are_logged_with_the_exact_action(self):
        self.ask(call("propose_alternate", **alternate(9), reason="Short."))
        waiting = self.log.events()[-1]
        self.assertEqual(waiting["outcome"], "waiting for a person")
        self.step([AIMessage("Recorded.")], Command(resume=APPROVE))
        proposal, decision = (
            e for e in self.log.events() if e["source"] == "approvals"
        )
        [action] = self.actions.recorded(COMPANY["engineering"])
        self.assertEqual(proposal["inputs"], action)
        self.assertEqual(decision["inputs"], action)
        self.assertEqual(decision["outcome"], "recorded")
        self.assertEqual(decision["caller"], WHO)
        self.assertEqual(decision["run"], "one")
        self.assertEqual(
            decision["details"]["data_version"], COMPANY["engineering"].version
        )

    def test_a_rejection_is_logged(self):
        self.ask(call("propose_alternate", **alternate(9), reason="Short."))
        self.step([AIMessage("Rejected.")], Command(resume=REJECT))
        self.assertEqual(
            self.approvals(), [("proposal", "waiting"), ("decision", "rejected")]
        )

    def test_an_action_that_cannot_be_logged_is_not_recorded(self):
        self.ask(call("propose_alternate", **alternate(9), reason="Short."))
        real = Audit.write

        def full(log, **event):
            if event["event"] == "decision":
                raise sqlite3.OperationalError("full")
            real(log, **event)

        with patch.object(Audit, "write", full):
            with self.assertRaises(sqlite3.OperationalError):
                self.step([AIMessage("Recorded.")], Command(resume=APPROVE))
        self.assertEqual(self.actions.recorded(COMPANY["engineering"]), [])


if __name__ == "__main__":
    unittest.main()
