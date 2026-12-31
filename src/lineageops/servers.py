"""Stand-ins for three business systems, served over the Model Context Protocol (MCP).

`planning`, `engineering`, and `messages` each list their own tools and check every
call against what the caller was granted. No tool changes a record.

The agent connects to them in the same process. To serve one over HTTP, run
`python -m lineageops.servers planning`. See docs/servers.md.
"""

import argparse
import os
from collections.abc import Callable, Iterable
from datetime import date
from typing import Literal

import jsonschema  # noqa: F401
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth import AuthContext, StaticTokenVerifier

from lineageops.claims import Kind, Reading
from lineageops.desk import Desk, NotFound, chosen, open_desk

# The MCP client imports `jsonschema` on the first tool call. That reads files, and
# Studio stops a run that does so in its event loop. So it is imported above.

PORTS = {"planning": 8101, "engineering": 8102, "messages": 8103}

GRANTS = {
    "planner": {
        "list_shortages",
        "operation_shortages",
        "order_status",
        "what_if_arrival",
    },
    "supplier-evidence": {"order_status", "read_messages", "check_claim"},
    "engineering": {"operation_shortages", "find_alternates"},
}
"""The tools each caller may use, on any server. Anything else is refused."""


def answer(look_up: Callable[[], dict]) -> dict:
    # The model can correct a wrong ID, so it gets the reason.
    try:
        return look_up()
    except NotFound as error:
        raise ToolError(str(error)) from None


def planning_tools(desk: Desk) -> list[Callable]:
    def list_shortages(days_ahead: int = 60, limit: int = 10) -> dict:
        """List parts that will be short, earliest need first, with today's date."""
        return answer(lambda: desk.shortages(days_ahead, limit))

    def operation_shortages(unit: int, operation_id: str) -> dict:
        """Show every short part for one operation on one unit, and the orders."""
        return answer(lambda: desk.operation(unit, operation_id))

    def order_status(order_id: str) -> dict:
        """Show an order's dates, receipts, held quantity, forecast, and messages."""
        return answer(lambda: desk.order_status(order_id))

    def what_if_arrival(order_id: str, arrival: date) -> dict:
        """Show which operations change if an open order arrives on another day.

        Nothing is saved.
        """
        return answer(lambda: desk.what_if(order_id, arrival))

    return [list_shortages, operation_shortages, order_status, what_if_arrival]


def engineering_tools(desk: Desk) -> list[Callable]:
    def find_alternates(unit: int, operation_id: str, part_number: str) -> dict:
        """List substitutes approved for this unit with spare stock for the shortage."""
        return answer(lambda: desk.alternates(unit, operation_id, part_number))

    return [find_alternates]


def message_tools(desk: Desk) -> list[Callable]:
    def read_messages(order_id: str) -> dict:
        """Read the supplier messages about one order."""
        return answer(lambda: desk.order_messages(order_id))

    def check_claim(
        message_id: str,
        kind: Kind,
        quote: str,
        stated_date: str | None = None,
        precision: Literal["day", "week"] | None = None,
        first_date: str | None = None,
        first_quantity: int | None = None,
    ) -> dict:
        """Check that a message's exact words support a claim about supply.

        Dates are ISO dates. For a week, give its Monday and precision `week`.
        `first_date` and `first_quantity` are for the first part of a split delivery.
        """
        reading = Reading(
            kind=kind,
            date=stated_date,
            precision=precision,
            first_date=first_date,
            first_quantity=first_quantity,
            evidence=quote,
        )
        return answer(lambda: desk.check_claim(message_id, reading))

    return [read_messages, check_claim]


SERVERS = {
    "planning": planning_tools,
    "engineering": engineering_tools,
    "messages": message_tools,
}


def serve(
    name: str,
    desk: Desk,
    granted: Iterable[str] = (),
    auth: StaticTokenVerifier | None = None,
) -> FastMCP:
    """Build one server.

    Over HTTP, the caller's token says what it may use. A connection from the same
    process has no token, so it gets `granted`, which is nothing by default.
    """
    granted = frozenset(granted)

    def may_use(context: AuthContext) -> bool:
        if auth:
            uses = context.token.scopes if context.token else ()
        else:
            uses = granted
        return context.component.name in uses

    # Errors other than ToolError could show internals, so callers get no detail.
    server = FastMCP(name, auth=auth, mask_error_details=True)
    for tool in SERVERS[name](desk):
        server.tool(tool, auth=may_use, annotations={"readOnlyHint": True})
    return server


def tokens() -> dict[str, dict]:
    """Read each caller's token, for example `LINEAGEOPS_TOKEN_SUPPLIER_EVIDENCE`."""
    found = {}
    for caller, tools in GRANTS.items():
        token = os.environ.get(f"LINEAGEOPS_TOKEN_{caller.upper().replace('-', '_')}")
        if token in found:
            raise ValueError("two callers have the same token")
        if token:
            found[token] = {"client_id": caller, "scopes": sorted(tools)}
    return found


def main() -> None:
    from dotenv import load_dotenv

    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("server", choices=sorted(SERVERS))
    parser.add_argument("--port", type=int, help="8101, 8102, or 8103 by default")
    args = parser.parse_args()
    known = tokens()
    if not known:
        raise SystemExit("Set a token for at least one caller. See docs/servers.md.")
    server = serve(args.server, open_desk(*chosen()), auth=StaticTokenVerifier(known))
    # Only this machine can connect, since tokens travel without encryption.
    server.run("http", host="127.0.0.1", port=args.port or PORTS[args.server])


if __name__ == "__main__":
    main()
