"""Print the orders to chase this week. It uses no model and none of the agent's code.

It stands in for a program that another team runs. It signs in as itself, with no
person, and may use only two tools. Start the servers first, then run
`python examples/buyer_report.py`.
"""

import asyncio
from pathlib import Path

import httpx2
from fastmcp import Client

# What the company's administrators would give this team.
TENANT = "8e497e52-26ca-5331-916f-fa52ccd0d8b7"
SIGN_IN = f"http://127.0.0.1:8110/{TENANT}/oauth2/v2.0/token"
CATALOG = "http://127.0.0.1:8100/v0.1/servers"
CLIENT_ID = "9527c1be-0adc-59bf-b9cd-b8179519f317"
PLANNING_ID = "c9217431-c86b-507f-a0fd-6a50cde3fc62"
SECRET = Path("data/sign-in/buyer-report.secret")


async def report() -> None:
    async with httpx2.AsyncClient(timeout=10) as web:
        reply = await web.get(
            f"{CATALOG}/example.lineageops%2Fplanning/versions/latest"
        )
        reply.raise_for_status()
        address = reply.json()["server"]["remotes"][0]["url"]
        form = {
            "grant_type": "client_credentials",
            "client_id": CLIENT_ID,
            "client_secret": SECRET.read_text(encoding="utf-8"),
            "scope": f"api://{PLANNING_ID}/.default",
        }
        reply = await web.post(SIGN_IN, data=form)
        reply.raise_for_status()
        token = reply.json()["access_token"]

    async with Client(address, auth=token) as planning:
        found = await planning.call_tool("list_shortages", {"days_ahead": 7})
        today = found.data["today"]
        print(f"Late for the line: overdue, or due within 7 days of {today}")
        # An order is shown once, with the earliest line that waits for it.
        needs = {}
        for line in found.data["overdue"] + found.data["shown"]:
            for order_id in line["order_ids"]:
                needs.setdefault(order_id, line)
        for order_id, short in needs.items():
            ready = short["ready_on"] or "unknown"
            order = await planning.call_tool("order_status", {"order_id": order_id})
            print(
                f"{order_id} from {order.data['supplier_id']}: "
                f"{short['short_quantity']} of {short['part_number']} short, "
                f"needed {short['needed_on']}, expected {ready}"
            )


if __name__ == "__main__":
    try:
        asyncio.run(report())
    except (httpx2.TransportError, FileNotFoundError):
        raise SystemExit("Start the servers first: python -m mcp_servers") from None
