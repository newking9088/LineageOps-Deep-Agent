"""What every server shares: finding them, checking each call, and starting them."""

import json
import os
from collections.abc import Callable
from datetime import date
from importlib import import_module
from pathlib import Path
from urllib.parse import urlsplit

import jsonschema  # noqa: F401
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth import AuthContext, AuthProvider

from lineageops.desk import NotFound, Reader
from mcp_servers import database
from mcp_servers.access import may_use
from mcp_servers.catalog import HOST, PORT
from mcp_servers.database import scenario  # noqa: F401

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


def open_desk(name: str, path: Path, day: date) -> Reader:
    """Give one server its own data and nothing else."""
    reader = import_module(f"mcp_servers.{name}.server").READER
    desk = reader(database.read(path, name), day)
    desk.name = path.stem
    return desk


def open_desks(path: Path, day: date) -> dict[str, Reader]:
    return {name: open_desk(name, path, day) for name in SERVERS}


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


def serve(
    name: str,
    desk: Reader,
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
    server = FastMCP(name, auth=auth, mask_error_details=True)
    for tool in import_module(f"mcp_servers.{name}.server").tools(desk):
        server.tool(tool, auth=allowed, annotations={"readOnlyHint": True})
    return server
