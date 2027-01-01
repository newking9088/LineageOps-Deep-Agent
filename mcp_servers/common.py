"""What every server shares: finding them, checking each call, and starting them."""

import asyncio
import json
import os
import time
from collections.abc import Callable
from datetime import date
from importlib import import_module
from pathlib import Path
from urllib.parse import urlsplit

import jsonschema  # noqa: F401
from fastmcp import FastMCP
from fastmcp.exceptions import NotFoundError, ToolError
from fastmcp.server.auth import AuthContext, AuthProvider
from fastmcp.server.dependencies import get_access_token
from fastmcp.server.middleware import Middleware

from lineageops.audit import Audit, digest, milliseconds
from lineageops.desk import NotFound, Reader, records_line
from mcp_servers import database
from mcp_servers.access import caller_id, may_use
from mcp_servers.catalog import HOST, PORT
from mcp_servers.database import create, scenario  # noqa: F401

# The MCP client imports `jsonschema` on the first tool call. That reads files, and
# Studio stops a run that does so in its event loop. So it is imported above.

HERE = Path(__file__).parent
CATALOG = f"http://{HOST}:{PORT}"

SERVERS = {
    path.parent.name: json.loads(path.read_text(encoding="utf-8"))
    for path in sorted(HERE.glob("*/server.json"))
}
"""Each server's description. A folder with a `server.json` is a server."""


def chosen() -> tuple[int, date]:
    """The scenario and day named in the settings."""
    return (
        int(os.environ.get("LINEAGEOPS_SEED", "1")),
        date.fromisoformat(os.environ.get("LINEAGEOPS_DAY", "2027-04-26")),
    )


def open_desk(name: str, path: Path, day: date, actions: Path | None = None) -> Reader:
    """Give one server its own data and nothing else."""
    reader = import_module(f"mcp_servers.{name}.server").READER
    desk = reader(database.read(path, name), day)
    desk.name = path.stem
    desk.actions_path = actions
    return desk


def open_desks(path: Path, day: date, actions: Path | None = None) -> dict[str, Reader]:
    return {name: open_desk(name, path, day, actions) for name in SERVERS}


def address(name: str) -> tuple[str, int]:
    """Where a server listens, as its description says."""
    url = urlsplit(SERVERS[name]["remotes"][0]["url"])
    return url.hostname, url.port


def answer(look_up: Callable[[], dict]) -> dict:
    # The model can correct a wrong ID, so it gets the reason.
    try:
        return look_up()
    except NotFound as error:
        raise ToolError(str(error)) from None


class LogCalls(Middleware):
    """Write each tool call to the audit log, whether it was allowed or not."""

    def __init__(self, name: str, desk: Reader, log: Audit, claims: dict | None):
        self.name, self.desk, self.log, self.claims = name, desk, log, claims

    @staticmethod
    def _ids(context) -> dict:
        """The run and call that the caller names. It is their word only."""
        request = context.fastmcp_context and context.fastmcp_context.request_context
        named = (getattr(request, "meta", None) or {}).get("lineageops")
        named = named if isinstance(named, dict) else {}
        return {k: str(named.get(k) or "")[:200] for k in ("run", "call")}

    def _write(
        self, call, claims: dict, outcome: str, started: float, ids: dict, result=None
    ) -> None:
        self.log.write(
            source=f"{self.name} server",
            event="tool",
            name=call.name,
            caller=caller_id(claims) if claims else "unknown",
            program=claims.get("azp", ""),
            inputs=call.arguments,
            outcome=outcome,
            duration_ms=milliseconds(started),
            **ids,
            scenario=self.desk.name,
            # With the inputs, this is enough to work the result out again.
            data_version=self.desk.version,
            actions_digest=digest(self.desk.actions()),
            result_digest=digest(result) if result is not None else "",
        )

    async def on_call_tool(self, context, call_next):
        token = get_access_token()
        claims = (token.claims if token else self.claims) or {}
        call = context.message
        started, ids = time.perf_counter(), self._ids(context)
        try:
            result = await call_next(context)
        except Exception as error:
            # The library reports a tool that is not allowed as one that is not there.
            refused = isinstance(error, NotFoundError)
            outcome = "refused" if refused else f"failed: {type(error).__name__}"
            await asyncio.to_thread(self._write, call, claims, outcome, started, ids)
            raise
        found = result.structured_content
        await asyncio.to_thread(self._write, call, claims, "ok", started, ids, found)
        return result


def serve(
    name: str,
    desk: Reader,
    log: Audit,
    claims: dict | None = None,
    auth: AuthProvider | None = None,
) -> FastMCP:
    """Build one server.

    Over HTTP, the caller's token says who calls. A connection from the same process
    has no token, so `claims` says it instead. Without either, nothing is allowed.
    """

    def allowed(context: AuthContext) -> bool:
        if auth:
            caller = context.token.claims if context.token else {}
        else:
            caller = claims or {}
        return may_use(context.component.name, caller)

    # Errors other than ToolError could show internals, so callers get no detail.
    server = FastMCP(
        name,
        instructions=records_line(desk),
        auth=auth,
        mask_error_details=True,
        middleware=[LogCalls(name, desk, log, claims)],
    )
    for tool in import_module(f"mcp_servers.{name}.server").tools(desk):
        server.tool(tool, auth=allowed, annotations={"readOnlyHint": True})
    return server
