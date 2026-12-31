"""Limits that hold whatever the model writes: which tools run, and what is spent."""

import asyncio

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import ToolMessage

from lineageops.budget import Budget


def tool_name(tool) -> str:
    if isinstance(tool, dict):
        return tool.get("name") or tool.get("function", {}).get("name", "")
    return tool.name


class AllowedTools(AgentMiddleware):
    """Offer and run only the named tools.

    Deep Agents always registers file tools. Hiding them is not enough, because a
    model can still name a hidden tool, so calls are checked as well.
    """

    def __init__(self, names: set[str]):
        super().__init__()
        self.names = frozenset(names)

    def _limit(self, request):
        allowed = [t for t in request.tools if tool_name(t) in self.names]
        return request.override(tools=allowed)

    def _refusal(self, request) -> ToolMessage | None:
        name = request.tool_call["name"]
        if name in self.names:
            return None
        return ToolMessage(
            content=f"Refused: {name} is not a tool this agent has.",
            tool_call_id=request.tool_call["id"] or "",
            name=name,
            status="error",
        )

    def wrap_model_call(self, request, handler):
        return handler(self._limit(request))

    async def awrap_model_call(self, request, handler):
        return await handler(self._limit(request))

    def wrap_tool_call(self, request, handler):
        return self._refusal(request) or handler(request)

    async def awrap_tool_call(self, request, handler):
        return self._refusal(request) or await handler(request)


class SpendingCap(AgentMiddleware):
    """Stop before a model call that could pass the cap, and count each call."""

    def __init__(self, budget: Budget, max_output_tokens: int):
        super().__init__()
        self.budget = budget
        self.max_output_tokens = max_output_tokens

    def _check(self, request) -> None:
        size = len(str(request.system_message)) + len(str(request.messages))
        # Tool descriptions are sent too. Three characters a token is on the safe side.
        size += sum(len(str(getattr(t, "args", t))) + 1000 for t in request.tools)
        self.budget.check(size // 3 + 1000, self.max_output_tokens)

    def _count(self, response) -> None:
        for message in response.result:
            usage = getattr(message, "usage_metadata", None)
            if usage:
                self.budget.add(usage["input_tokens"], usage["output_tokens"])

    def wrap_model_call(self, request, handler):
        self._check(request)
        response = handler(request)
        self._count(response)
        return response

    async def awrap_model_call(self, request, handler):
        await asyncio.to_thread(self._check, request)
        response = await handler(request)
        await asyncio.to_thread(self._count, response)
        return response
