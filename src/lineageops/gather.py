"""Look up, in code, what every question about shortages needs.

The same tools are called as the model would call, as the same person, and the
results are put in the conversation before the model's first turn. So the model
reads messages and explains, and does not spend turns deciding what to look up.

Code also reads every supplier message and replans with what they state. That finds
stops that the planning system does not show yet.
"""

import asyncio
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import BaseTool
from pydantic import TypeAdapter

from lineageops.audit import CALL, Trail, digest, milliseconds
from lineageops.claims import Unsupported
from lineageops.domain import Message, OrderLine
from lineageops.extract import WORKERS, Extractor

MOST = 10
"""Short lines and orders looked into, earliest need first."""
ORDERS = TypeAdapter(list[OrderLine])
MESSAGES = TypeAdapter(list[Message])


class Gather(AgentMiddleware):
    def __init__(
        self, tools: dict[str, BaseTool], trail: Trail, reader: Extractor | None = None
    ):
        """`tools` holds only those that this person may use.

        `reader` takes claims from messages. With none, they are not read in bulk.
        """
        super().__init__()
        self.found, self.trail, self.reader = tools, trail, reader

    def _statements(self, listed: dict) -> list[dict]:
        """What each message states, if its words support it."""
        # The servers send dates as text. This turns every date field back.
        orders = {o.order_id: o for o in ORDERS.validate_python(listed["orders"])}
        messages = MESSAGES.validate_python(listed["messages"])

        def read(message: Message):
            try:
                return self.reader.claim(message, orders[message.order_id])
            except Unsupported:
                return None

        with ThreadPoolExecutor(WORKERS) as pool:
            claims = [c for c in pool.map(read, messages) if c and c.kind != "none"]
        return [
            {
                "message_id": c.message_id,
                "kind": c.kind,
                "date": c.date and c.date.isoformat(),
                "precision": c.precision,
                "first_date": c.first_date and c.first_date.isoformat(),
                "first_quantity": c.first_quantity,
            }
            for c in claims
        ]

    async def _outlook(self) -> list:
        """Replan with what suppliers wrote, if this person may read it."""
        if not self.reader or not {"list_messages", "outlook"} <= set(self.found):
            return []
        asked, listed = await self._call("list_messages", {})
        if listed.status == "error":
            # The model sees the failure, so the answer says what is missing.
            return [(asked, listed)]
        found = listed.artifact["structured_content"]
        statements = await asyncio.to_thread(self._statements, found)
        call, result = await self._call("outlook", {"statements": statements})
        # Not repeated to the model: the result holds what it needs.
        return [(call | {"args": {}}, result)]

    async def _call(self, name: str, args: dict) -> tuple[dict, ToolMessage]:
        call = {"name": name, "args": args, "id": f"gather-{uuid.uuid4().hex}"}
        token = CALL.set({"run": self.trail.run(), "call": call["id"]})
        started = time.perf_counter()
        try:
            result = await self.found[name].ainvoke(call | {"type": "tool_call"})
        finally:
            CALL.reset(token)
        await asyncio.to_thread(
            self.trail.write,
            source="planner",
            event="tool",
            name=name,
            inputs=args,
            outcome="error" if result.status == "error" else "ok",
            call=call["id"],
            duration_ms=milliseconds(started),
            result_digest=digest(result.text),
        )
        return call, result

    async def _calls(self, name: str, asked: list[dict]) -> list:
        if name not in self.found:
            return []
        return await asyncio.gather(*(self._call(name, args) for args in asked))

    async def abefore_agent(self, state, runtime):
        done = await self._calls("list_shortages", [{"limit": MOST}])
        outlook = await self._outlook()
        warned = []
        for _, result in outlook:
            if result.status != "error" and result.name == "outlook":
                for stop in result.artifact["structured_content"]["may_stop"]:
                    warned += [o for x in stop["short"] for o in x["order_ids"]]
        lines = []
        for _, result in done:
            if result.status != "error":
                found = result.artifact["structured_content"]
                lines += found["overdue"] + found["shown"]
        lines = lines[:MOST]
        operations = dict.fromkeys((x["unit"], x["operation_id"]) for x in lines)
        orders = dict.fromkeys(o for x in lines for o in x["order_ids"])
        about = [
            {"order_id": o}
            for o in dict.fromkeys([*list(orders)[:MOST], *warned[:MOST]])
        ]
        done += outlook
        done += await self._calls(
            "operation_shortages",
            [{"unit": u, "operation_id": o} for u, o in operations],
        )
        done += await self._calls("order_status", about)
        done += await self._calls("read_messages", about)
        names = ("unit", "operation_id", "part_number")
        done += await self._calls(
            "find_alternates", [{n: x[n] for n in names} for x in lines]
        )
        if not done:
            return None
        asked = AIMessage("", tool_calls=[call for call, _ in done])
        return {"messages": [asked, *(result for _, result in done)]}
