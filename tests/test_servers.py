import ast
import json
import re
import subprocess
import sys
import tempfile
import tomllib
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import jsonschema
from fastmcp import Client
from fastmcp.exceptions import ToolError

from lineageops.audit import Audit
from lineageops.generate import generate
from mcp_servers.access import ACCESS, APPS, PEOPLE, made_up_claims, may_act, may_use
from mcp_servers.common import SERVERS, open_desks, serve
from mcp_servers.database import create

ROOT = Path(__file__).parents[1]
with tempfile.TemporaryDirectory() as folder:
    create(Path(folder) / "company.sqlite3", generate(1, "dev").records)
    DESKS = open_desks(Path(folder) / "company.sqlite3", date(2027, 4, 26))
OWN_TOOLS = {
    "planning": {
        "list_shortages",
        "operation_shortages",
        "order_status",
        "what_if_arrival",
        "outlook",
    },
    "engineering": {"find_alternates"},
    "messages": {"read_messages", "check_claim", "list_messages"},
}
# Valid arguments, so that a refusal can only come from the permission check.
ORDER = {"order_id": DESKS["planning"].records.orders[0].order_id}


def setUpModule():
    global LOG
    folder = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(folder.cleanup)
    LOG = Audit(Path(folder.name) / "audit.sqlite3")


async def names(client: Client) -> set[str]:
    return {tool.name for tool in await client.list_tools()}


EVERY = set().union(*OWN_TOOLS.values())
MANAGER = made_up_claims("material-manager")
BUYER = made_up_claims("buyer")
REPORT = {
    "azp": APPS["buyer-report"]["id"],
    "idtyp": "app",
    "roles": ["Orders.Read.All"],
}


def usable(claims: dict) -> set[str]:
    return {tool for tool in EVERY if may_use(tool, claims)}


ACTIONS = {"propose_alternate", "propose_expedite"}


class VersionTests(unittest.TestCase):
    def test_every_server_has_the_projects_version(self):
        root = Path(__file__).parents[1]
        with open(root / "pyproject.toml", "rb") as file:
            version = tomllib.load(file)["project"]["version"]
        for name, described in SERVERS.items():
            self.assertEqual(described["version"], version, name)


class RuleTests(unittest.TestCase):
    def test_actions_need_a_person_with_the_role(self):
        def may(claims):
            return {action for action in ACTIONS if may_act(action, claims)}

        self.assertEqual(may(MANAGER), ACTIONS)
        self.assertEqual(may(BUYER), {"propose_expedite"})
        for claims in (REPORT, {**REPORT, "roles": ["MaterialManager"]}, {}):
            self.assertEqual(may(claims), set())
        # They are the agent's own, so no server offers them.
        self.assertFalse(usable(MANAGER) & ACTIONS)

    def test_a_person_can_use_what_their_role_allows(self):
        self.assertEqual(usable(MANAGER), EVERY)
        self.assertEqual(
            usable(BUYER), {"list_shortages", "operation_shortages", "order_status"}
        )

    def test_a_program_alone_can_use_only_its_own_tools(self):
        self.assertEqual(usable(REPORT), {"list_shortages", "order_status"})

    def test_a_role_is_not_enough_without_a_known_program(self):
        for program in ("unknown", None, APPS["lineageops-cli"]["id"]):
            self.assertEqual(usable({**MANAGER, "azp": program}), set())
            self.assertEqual(usable({**REPORT, "azp": program}), set())

    def test_the_token_can_allow_less_than_the_role(self):
        self.assertEqual(usable({**MANAGER, "scp": "order_status"}), {"order_status"})
        self.assertEqual(usable({**MANAGER, "scp": ""}), set())

    def test_the_two_kinds_of_role_and_token_do_not_mix(self):
        refused = [
            {**MANAGER, "roles": ["Orders.Read.All"]},
            {**REPORT, "roles": ["MaterialManager"]},
            # The agent may not act alone, and the report may not act for people.
            {**REPORT, "azp": MANAGER["azp"]},
            {**MANAGER, "azp": REPORT["azp"]},
            # Neither kind, or both.
            {k: v for k, v in MANAGER.items() if k != "scp"},
            {**MANAGER, "idtyp": "app"},
            {},
        ]
        for claims in refused:
            with self.subTest(claims):
                self.assertEqual(usable(claims), set())

    def test_every_name_in_the_access_file_exists(self):
        self.assertEqual(set(SERVERS), set(OWN_TOOLS))
        for name, own in OWN_TOOLS.items():
            self.assertEqual(set(APPS[name]["scopes"]), own)
        self.assertLessEqual(set(ACCESS["programs"]), set(APPS))
        granted = [*ACCESS["user_roles"].values(), *ACCESS["program_roles"].values()]
        for program in ACCESS["programs"].values():
            granted += program.values()
        self.assertEqual(set().union(*granted), EVERY | {"ask", *ACTIONS})
        for person in PEOPLE.values():
            self.assertLessEqual(set(person["roles"]), set(ACCESS["user_roles"]))
        for app in APPS.values():
            self.assertLessEqual(
                set(app.get("roles", ())), set(ACCESS["program_roles"])
            )
        ids = [x["id"] for x in APPS.values()]
        self.assertEqual(len(ids), len(set(ids)))


class PermissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_each_caller_sees_only_what_it_may_use(self):
        for claims in (MANAGER, BUYER, REPORT):
            for name, own in OWN_TOOLS.items():
                with self.subTest(claims=claims, server=name):
                    async with Client(serve(name, DESKS[name], LOG, claims)) as client:
                        self.assertEqual(await names(client), own & usable(claims))

    async def test_a_tool_that_is_not_allowed_cannot_be_called(self):
        async with Client(serve("messages", DESKS["messages"], LOG, BUYER)) as client:
            with self.assertRaises(ToolError):
                await client.call_tool("read_messages", ORDER)

    async def test_nothing_is_allowed_by_default(self):
        async with Client(serve("planning", DESKS["planning"], LOG)) as client:
            self.assertEqual(await names(client), set())
            with self.assertRaises(ToolError):
                await client.call_tool("order_status", ORDER)

    async def test_tools_are_marked_as_read_only(self):
        for name, own in OWN_TOOLS.items():
            async with Client(serve(name, DESKS[name], LOG, MANAGER)) as client:
                tools = await client.list_tools()
                self.assertEqual({t.name for t in tools}, own)
                for tool in tools:
                    self.assertTrue(tool.annotations.read_only_hint)


class StudioTests(unittest.TestCase):
    def test_the_first_tool_call_does_not_block_the_event_loop(self):
        # In a new process, because only the first call imports what it needs.
        code = """
import asyncio
from datetime import date
from blockbuster import blockbuster_ctx
from pathlib import Path
import sys
from lineageops.agent import connect, in_process
from lineageops.audit import Audit
from mcp_servers.common import open_desks, scenario

async def call(desks, log):
    tools = await connect(in_process(desks, "material-manager", log))
    with blockbuster_ctx():
        await tools["list_shortages"].ainvoke({})

folder = Path(sys.argv[1])
desks = open_desks(scenario(1, folder), date(2027, 4, 26))
asyncio.run(call(desks, Audit(folder / "audit.sqlite3")))
"""
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run(
                [sys.executable, "-c", code, folder], capture_output=True
            )
        self.assertEqual(done.returncode, 0, done.stderr.decode(errors="replace"))


class ErrorTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_wrong_id_is_explained(self):
        async with Client(serve("planning", DESKS["planning"], LOG, MANAGER)) as client:
            with self.assertRaisesRegex(ToolError, "no order"):
                await client.call_tool("order_status", {"order_id": "PO-99999"})

    async def test_an_unexpected_error_shows_no_details(self):
        broken = patch.object(
            type(DESKS["planning"]), "order_status", side_effect=OSError("secret")
        )
        async with Client(serve("planning", DESKS["planning"], LOG, MANAGER)) as client:
            with broken, self.assertRaises(ToolError) as caught:
                await client.call_tool("order_status", ORDER)
        self.assertNotIn("secret", str(caught.exception))


class DescriptionTests(unittest.TestCase):
    def test_every_description_follows_the_registry_format(self):
        # A copy of static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json
        path = ROOT / "tests/schemas/server.schema.json"
        schema = json.loads(path.read_text(encoding="utf-8"))
        for name, described in SERVERS.items():
            with self.subTest(server=name):
                jsonschema.validate(described, schema)
                self.assertEqual(described["$schema"], schema["$id"])
                self.assertTrue(described["name"].endswith(f"/{name}"))

    def test_client_settings_match_the_descriptions_and_hold_no_token(self):
        settings = json.loads((ROOT / ".mcp.json").read_text(encoding="utf-8"))
        self.assertEqual(set(settings), {"mcpServers"})
        self.assertEqual(set(settings["mcpServers"]), set(SERVERS))
        for name, entry in settings["mcpServers"].items():
            with self.subTest(server=name):
                self.assertEqual(set(entry), {"type", "url", "headers"})
                self.assertEqual(entry["url"], SERVERS[name]["remotes"][0]["url"])
                self.assertTrue(entry["url"].startswith("http://127.0.0.1:"))
                self.assertEqual(set(entry["headers"]), {"Authorization"})
                self.assertRegex(
                    entry["headers"]["Authorization"], r"^Bearer \$\{[A-Z_]+\}$"
                )
                variable = re.search(r"[A-Z_]{2,}", entry["headers"]["Authorization"])
                # The name that `lineageops.sign_in` sets.
                self.assertEqual(variable[0], f"LINEAGEOPS_TOKEN_{name.upper()}")


class SeparationTests(unittest.TestCase):
    """The servers and the agent know each other only through MCP."""

    def imports(self, path: Path) -> set[str]:
        found = set()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                found |= {name.name for name in node.names}
            elif isinstance(node, ast.ImportFrom):
                found |= {f"{node.module}.{name.name}" for name in node.names}
        return found

    def test_the_servers_do_not_use_the_agent(self):
        for path in (ROOT / "mcp_servers").rglob("*.py"):
            for name in self.imports(path):
                self.assertFalse(name.startswith("lineageops.agent"), path.name)

    def test_the_project_does_not_import_a_servers_tools(self):
        for path in (ROOT / "src/lineageops").glob("*.py"):
            for name in self.imports(path):
                if name.startswith("mcp_servers"):
                    shared = ("mcp_servers.common.", "mcp_servers.access.")
                    self.assertTrue(name.startswith(shared), path.name)

    def test_the_buyer_report_uses_none_of_this_projects_code(self):
        found = self.imports(ROOT / "examples/buyer_report.py")
        self.assertFalse([n for n in found if n.startswith(("lineageops", "mcp_"))])


if __name__ == "__main__":
    unittest.main()
