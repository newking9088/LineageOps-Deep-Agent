"""An MCP client that tells each server which run and call a request belongs to."""

from fastmcp import Client
from fastmcp.client.elicitation import ElicitResult

from lineageops.audit import CALL


async def _decline(*_) -> ElicitResult:
    return ElicitResult(action="decline")


class TracedClient(Client):
    def __init__(self, *args, **kwargs):
        # No server here asks for input. With a handler of its own, the LangChain
        # adapter calls `call_tool` below, not the session beneath it.
        kwargs.setdefault("elicitation_handler", _decline)
        super().__init__(*args, **kwargs)

    async def call_tool(self, name, arguments=None, **kwargs):
        if ids := CALL.get():
            kwargs["meta"] = {**(kwargs.get("meta") or {}), "lineageops": ids}
        return await super().call_tool(name, arguments, **kwargs)
