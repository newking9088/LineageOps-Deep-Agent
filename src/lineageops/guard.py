"""Limits that hold whatever the model writes: which tools run, and what is spent."""

import asyncio
import json
import time
import uuid

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool

from lineageops.budget import Budget
from lineageops.extract import RETRY_WAITS, passing, refused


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
    """Set aside the most each model call can cost, then record what it did cost."""

    def __init__(self, budget: Budget, max_output_tokens: int):
        super().__init__()
        self.budget = budget
        self.max_output_tokens = max_output_tokens

    def _reserve(self, request) -> str:
        tools = [convert_to_openai_tool(t) for t in request.tools]
        sent = f"{request.system_message}{request.messages}{json.dumps(tools)}"
        # A structured answer's schema is sent as one more tool.
        if schema := getattr(request.response_format, "schema", None):
            sent += json.dumps(schema.model_json_schema())
        # Bytes are never fewer than tokens, so this is the most the call can cost.
        most = len(sent.encode("utf-8")) + 1024
        # An agent may send the same request twice on purpose, so each has its own key.
        return self.budget.reserve(most, self.max_output_tokens, uuid.uuid4().hex)

    def _settle(self, token: str, response) -> None:
        usage = [getattr(m, "usage_metadata", None) for m in response.result]
        usage = [u for u in usage if u]
        if not usage:
            # The cost is unknown, so the highest cost stays counted.
            self.budget.fail(token, charged=True)
            return
        self.budget.settle(
            token,
            sum(u["input_tokens"] for u in usage),
            sum(u["output_tokens"] for u in usage),
        )

    def _fail(self, token: str, error: Exception) -> None:
        self.budget.fail(token, charged=not refused(error))

    @staticmethod
    def _counted(response, attempts: int):
        response.result[-1].response_metadata["attempts"] = attempts
        return response

    def wrap_model_call(self, request, handler):
        for attempt, wait in enumerate((*RETRY_WAITS, None), 1):
            token = self._reserve(request)
            try:
                response = handler(request)
            except Exception as error:
                self._fail(token, error)
                if wait is None or not passing(error):
                    error.attempts = attempt
                    raise
                time.sleep(wait)
                continue
            self._settle(token, response)
            return self._counted(response, attempt)

    async def awrap_model_call(self, request, handler):
        for attempt, wait in enumerate((*RETRY_WAITS, None), 1):
            token = await asyncio.to_thread(self._reserve, request)
            try:
                response = await handler(request)
            except Exception as error:
                await asyncio.to_thread(self._fail, token, error)
                if wait is None or not passing(error):
                    error.attempts = attempt
                    raise
                await asyncio.sleep(wait)
                continue
            await asyncio.to_thread(self._settle, token, response)
            return self._counted(response, attempt)
