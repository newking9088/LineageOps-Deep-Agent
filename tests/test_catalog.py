import json
import unittest
from pathlib import Path
from urllib.parse import quote

import jsonschema
import yaml
from starlette.testclient import TestClient

from mcp_servers.catalog import catalog
from mcp_servers.common import SERVERS

# A copy of docs/reference/api/openapi.yaml in modelcontextprotocol/registry
CONTRACT = yaml.safe_load(
    (Path(__file__).parent / "schemas/registry-openapi.yaml").read_text("utf-8")
)
BASE = "/v0.1/servers"
NAMES = sorted(s["name"] for s in SERVERS.values())


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(catalog(SERVERS))

    def get(self, path: str, kind: str, **query) -> dict:
        """Fetch a page and check it against the registry's own description."""
        reply = self.client.get(path, params=query)
        self.assertEqual(reply.status_code, 200, reply.text)
        schema = {
            "$ref": f"#/components/schemas/{kind}",
            "components": CONTRACT["components"],
        }
        jsonschema.Draft202012Validator(schema).validate(reply.json())
        return reply.json()

    def names(self, found: dict) -> list[str]:
        return [x["server"]["name"] for x in found["servers"]]

    def test_the_saved_contract_is_the_expected_version(self):
        self.assertEqual(CONTRACT["info"]["version"], "2025-12-01")
        for path in ("", "/{serverName}/versions", "/{serverName}/versions/{version}"):
            self.assertIn("get", CONTRACT["paths"][BASE + path])

    def test_the_list_holds_every_server_as_its_owner_described_it(self):
        found = self.get(BASE, "ServerList")
        self.assertEqual(self.names(found), NAMES)
        for x in found["servers"]:
            self.assertIn(x["server"], SERVERS.values())
        self.assertNotIn("nextCursor", found["metadata"])

    def test_pages_cover_the_list_once(self):
        seen, query = [], {"limit": 2}
        while True:
            found = self.get(BASE, "ServerList", **query)
            seen += self.names(found)
            if not (cursor := found["metadata"].get("nextCursor")):
                break
            query["cursor"] = cursor
        self.assertEqual(seen, NAMES)

    def test_filters(self):
        self.assertEqual(
            self.names(self.get(BASE, "ServerList", version="latest")), NAMES
        )
        self.assertEqual(self.names(self.get(BASE, "ServerList", version="9.9.9")), [])
        [found] = self.names(self.get(BASE, "ServerList", search="messages"))
        self.assertTrue(found.endswith("/messages"))

    def test_one_server_by_encoded_name(self):
        for server in SERVERS.values():
            path = f"{BASE}/{quote(server['name'], safe='')}/versions"
            self.assertEqual(self.names(self.get(path, "ServerList")), [server["name"]])
            for version in ("latest", server["version"]):
                found = self.get(f"{path}/{version}", "ServerResponse")
                self.assertEqual(found["server"], server)

    def test_what_is_not_there(self):
        known = quote(NAMES[0], safe="")
        for path in (
            "/example%2Fnone/versions",
            "/example%2Fnone/versions/latest",
            f"/{known}/versions/9.9.9",
        ):
            reply = self.client.get(BASE + path)
            self.assertEqual(reply.status_code, 404, path)
            self.assertIn("error", reply.json())

    def test_bad_questions_are_refused(self):
        for query in (
            {"limit": 0},
            {"limit": 101},
            {"limit": "many"},
            {"cursor": "\u00e9"},
            {"updated_since": "2026-01-01T00:00:00Z"},
        ):
            reply = self.client.get(BASE, params=query)
            self.assertEqual(reply.status_code, 422, query)

    def test_nothing_can_be_published_or_changed(self):
        for method in ("post", "put", "patch", "delete"):
            self.assertEqual(getattr(self.client, method)(BASE).status_code, 405)
        self.assertEqual(self.client.post("/v0.1/publish").status_code, 404)

    def test_no_secret_is_listed(self):
        for x in self.get(BASE, "ServerList")["servers"]:
            for header in x["server"]["remotes"][0]["headers"]:
                self.assertTrue(header["isSecret"])
                self.assertFalse({"value", "default"} & set(header))
        self.assertNotIn("LINEAGEOPS_TOKEN", json.dumps(SERVERS))


if __name__ == "__main__":
    unittest.main()
