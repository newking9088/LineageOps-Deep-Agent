import asyncio
import os
import socket
import subprocess
import sys
import unittest
import urllib.request
from datetime import date
from unittest.mock import patch
from urllib.error import HTTPError

from fastmcp import Client
from fastmcp.exceptions import ToolError
from fastmcp.server.auth import StaticTokenVerifier

from lineageops.desk import open_desk
from lineageops.servers import GRANTS, SERVERS, serve, tokens

DESK = open_desk(1, date(2027, 4, 26))
OWN_TOOLS = {
    "planning": {
        "list_shortages",
        "operation_shortages",
        "order_status",
        "what_if_arrival",
    },
    "engineering": {"find_alternates"},
    "messages": {"read_messages", "check_claim"},
}
# Valid arguments, so that a refusal can only come from the permission check.
ORDER = {"order_id": DESK.records.orders[0].order_id}


async def names(client: Client) -> set[str]:
    return {tool.name for tool in await client.list_tools()}


class PermissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_each_caller_sees_only_what_it_was_granted(self):
        for caller, granted in GRANTS.items():
            for name, own in OWN_TOOLS.items():
                with self.subTest(caller=caller, server=name):
                    async with Client(serve(name, DESK, granted)) as client:
                        self.assertEqual(await names(client), own & granted)

    async def test_every_grant_names_a_tool_that_exists(self):
        self.assertEqual(set(SERVERS), set(OWN_TOOLS))
        served = set().union(*OWN_TOOLS.values())
        self.assertEqual(set().union(*GRANTS.values()), served)

    async def test_a_tool_that_was_not_granted_cannot_be_called(self):
        async with Client(serve("messages", DESK, GRANTS["planner"])) as client:
            with self.assertRaises(ToolError):
                await client.call_tool("read_messages", ORDER)

    async def test_nothing_is_granted_by_default(self):
        async with Client(serve("planning", DESK)) as client:
            self.assertEqual(await names(client), set())
            with self.assertRaises(ToolError):
                await client.call_tool("order_status", ORDER)

    async def test_tools_are_marked_as_read_only(self):
        for name, own in OWN_TOOLS.items():
            async with Client(serve(name, DESK, own)) as client:
                for tool in await client.list_tools():
                    self.assertTrue(tool.annotations.read_only_hint)


class StudioTests(unittest.TestCase):
    def test_the_first_tool_call_does_not_block_the_event_loop(self):
        # In a new process, because only the first call imports what it needs.
        code = """
import asyncio
from datetime import date
from blockbuster import blockbuster_ctx
from lineageops.agent import connect
from lineageops.desk import open_desk

async def call(desk):
    [tool] = [t for t in await connect(desk, "planner") if t.name == "list_shortages"]
    with blockbuster_ctx():
        await tool.ainvoke({})

asyncio.run(call(open_desk(1, date(2027, 4, 26))))
"""
        done = subprocess.run([sys.executable, "-c", code], capture_output=True)
        self.assertEqual(done.returncode, 0, done.stderr.decode(errors="replace"))


class ErrorTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_wrong_id_is_explained(self):
        async with Client(serve("planning", DESK, GRANTS["planner"])) as client:
            with self.assertRaisesRegex(ToolError, "no order"):
                await client.call_tool("order_status", {"order_id": "PO-99999"})

    async def test_an_unexpected_error_shows_no_details(self):
        broken = patch.object(type(DESK), "order_status", side_effect=OSError("secret"))
        async with Client(serve("planning", DESK, GRANTS["planner"])) as client:
            with broken, self.assertRaises(ToolError) as caught:
                await client.call_tool("order_status", ORDER)
        self.assertNotIn("secret", str(caught.exception))


class HttpTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        settings = {
            "LINEAGEOPS_TOKEN_PLANNER": "planner-token",
            "LINEAGEOPS_TOKEN_SUPPLIER_EVIDENCE": "supplier-token",
        }
        with patch.dict(os.environ, settings):
            auth = StaticTokenVerifier(tokens())
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}/mcp"
        # `granted` must not matter once there are tokens.
        server = serve("messages", DESK, OWN_TOOLS["messages"], auth=auth)
        running = asyncio.create_task(
            server.run_http_async(
                show_banner=False, host="127.0.0.1", port=port, log_level="critical"
            )
        )

        async def stop():
            running.cancel()
            await asyncio.gather(running, return_exceptions=True)

        self.addAsyncCleanup(stop)
        for _ in range(100):
            try:
                _, writer = await asyncio.open_connection("127.0.0.1", port)
            except OSError:
                await asyncio.sleep(0.1)
            else:
                writer.close()
                return
        self.fail("the server did not start")

    async def test_the_token_decides_what_a_caller_may_use(self):
        async with Client(self.url, auth="supplier-token") as client:
            self.assertEqual(await names(client), OWN_TOOLS["messages"])
            await client.call_tool("read_messages", ORDER)
        async with Client(self.url, auth="planner-token") as client:
            self.assertEqual(await names(client), set())
            with self.assertRaises(ToolError):
                await client.call_tool("read_messages", ORDER)

    async def test_a_missing_or_wrong_token_is_turned_away(self):
        for headers in ({}, {"Authorization": "Bearer wrong"}):
            request = urllib.request.Request(self.url, b"{}", headers)
            with self.subTest(headers), self.assertRaises(HTTPError) as caught:
                await asyncio.to_thread(urllib.request.urlopen, request)
            with caught.exception as refusal:
                self.assertEqual(refusal.code, 401)


class TokenTests(unittest.TestCase):
    def test_two_callers_cannot_share_a_token(self):
        same = {
            "LINEAGEOPS_TOKEN_PLANNER": "same",
            "LINEAGEOPS_TOKEN_ENGINEERING": "same",
        }
        with patch.dict(os.environ, same), self.assertRaises(ValueError):
            tokens()


if __name__ == "__main__":
    unittest.main()
