"""Look up, in code, what every question about shortages needs.

The same tools are called as the model would call, as the same person, and the
results are put in the conversation before the model's first turn. So the model
reads messages and explains, and does not spend turns deciding what to look up.
"""

import asyncio
import time
import uuid

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import BaseTool

from lineageops.audit import CALL, Trail, digest, milliseconds

MOST = 10
"""Short lines and orders looked into, earliest need first."""


class Gather(AgentMiddleware):
    def __init__(self, tools: dict[str, BaseTool], trail: Trail):
        """`tools` holds only those that this person may use."""
        super().__init__()
        self.found, self.trail = tools, trail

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
        lines = []
        for _, result in done:
            if result.status != "error":
                found = result.artifact["structured_content"]
                lines += found["overdue"] + found["shown"]
        lines = lines[:MOST]
        operations = dict.fromkeys((x["unit"], x["operation_id"]) for x in lines)
        orders = dict.fromkeys(o for x in lines for o in x["order_ids"])
        about = [{"order_id": o} for o in list(orders)[:MOST]]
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
