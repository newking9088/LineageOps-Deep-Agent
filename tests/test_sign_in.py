import asyncio
import base64
import contextlib
import hashlib
import importlib.util
import io
import json
import logging
import os
import re
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx2
from fastmcp import Client
from fastmcp.exceptions import ToolError
from joserfc import jwt
from starlette.testclient import TestClient

from lineageops import agent, sign_in
from lineageops.audit import Audit
from mcp_servers import __main__ as start
from mcp_servers import access, catalog
from mcp_servers.access import APPS, ISSUER, PEOPLE, SIGN_IN, TENANT, scope
from mcp_servers.common import SERVERS
from mcp_servers.issuer import ON_BEHALF, Issuer, application, new_key

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location(
    "buyer_report", ROOT / "examples/buyer_report.py"
)
buyer_report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(buyer_report)

PROOF = "a-value-that-only-the-program-knows"
CHALLENGE = (
    base64.urlsafe_b64encode(hashlib.sha256(PROOF.encode()).digest())
    .rstrip(b"=")
    .decode()
)
BACK = "http://localhost:5000/callback"


def read(token: str) -> dict:
    body = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


class IssuerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.issuer = Issuer()
        cls.web = TestClient(
            application(cls.issuer), "http://127.0.0.1", follow_redirects=False
        )

    def ask(self, person="buyer", **changes):
        asked = {
            "client_id": APPS["lineageops-cli"]["id"],
            "response_type": "code",
            "redirect_uri": BACK,
            "scope": scope("lineageops-agent", "ask"),
            "state": "s",
            "code_challenge": CHALLENGE,
            "code_challenge_method": "S256",
        } | changes
        url = f"{SIGN_IN}/oauth2/v2.0/authorize?{urlencode(asked)}"
        return self.web.post(url, data={"person": person})

    def code(self, **changes) -> str:
        back = self.ask(**changes).headers["location"]
        return parse_qs(urlsplit(back).query)["code"][0]

    def token(self, **form):
        return self.web.post(f"{SIGN_IN}/oauth2/v2.0/token", data=form)

    def redeem(self, code, **changes):
        form = {
            "grant_type": "authorization_code",
            "client_id": APPS["lineageops-cli"]["id"],
            "code": code,
            "code_verifier": PROOF,
            "redirect_uri": BACK,
        }
        return self.token(**form | changes)

    def exchange(self, assertion, **changes):
        form = {
            "grant_type": ON_BEHALF,
            "client_id": APPS["lineageops-agent"]["id"],
            "client_secret": self.issuer.secrets["lineageops-agent"],
            "assertion": assertion,
            "requested_token_use": "on_behalf_of",
            "scope": scope("messages"),
        }
        return self.token(**form | changes)

    def alone(self, program="buyer-report", **changes):
        form = {
            "grant_type": "client_credentials",
            "client_id": APPS[program]["id"],
            "client_secret": self.issuer.secrets.get(program, ""),
            "scope": scope("planning"),
        }
        return self.token(**form | changes)

    def assertRefused(self, reply, error, status=400):
        self.assertEqual((reply.status_code, reply.json()["error"]), (status, error))

    def test_the_discovery_document_describes_this_service(self):
        found = self.web.get(f"{ISSUER}/.well-known/openid-configuration").json()
        self.assertEqual(found["issuer"], ISSUER)
        self.assertEqual(found["jwks_uri"], access.KEYS)
        for key in self.web.get(found["jwks_uri"]).json()["keys"]:
            self.assertEqual(set(key), {"kty", "n", "e", "kid", "use"})

    def test_the_page_offers_the_made_up_people(self):
        reply = self.ask(person="")
        self.assertEqual(reply.status_code, 400)
        page = self.web.get(str(reply.request.url)).text
        for person in PEOPLE:
            self.assertIn(f'value="{person}"', page)

    def test_a_person_signs_in_and_the_agent_exchanges_the_token(self):
        first = self.redeem(self.code()).json()["access_token"]
        claims = read(first)
        self.assertEqual(claims["aud"], APPS["lineageops-agent"]["id"])
        self.assertEqual(claims["azp"], APPS["lineageops-cli"]["id"])
        self.assertEqual(claims["tid"], TENANT)
        self.assertEqual(claims["exp"] - claims["iat"], 3600)
        second = read(self.exchange(first).json()["access_token"])
        self.assertEqual(second["aud"], APPS["messages"]["id"])
        self.assertEqual(second["azp"], APPS["lineageops-agent"]["id"])
        self.assertEqual(second["oid"], PEOPLE["buyer"]["oid"])
        self.assertEqual(set(second["scp"].split()), set(APPS["messages"]["scopes"]))
        self.assertNotIn("idtyp", second)

    def test_a_program_alone_has_no_scopes(self):
        claims = read(self.alone().json()["access_token"])
        self.assertEqual(claims["idtyp"], "app")
        self.assertNotIn("scp", claims)

    def test_a_bad_sign_in_request_is_never_redirected(self):
        for changes in (
            {"redirect_uri": "http://example.com/callback"},
            {"redirect_uri": "http://localhost:5000/other"},
            {"redirect_uri": "http://localhost@example.com/callback"},
            {"client_id": "unknown"},
            {"client_id": APPS["buyer-report"]["id"]},
            {"code_challenge_method": "plain"},
            {"code_challenge": ""},
            {"response_type": "token"},
            {"scope": f"{scope('planning')} {scope('messages')}"},
        ):
            with self.subTest(changes):
                reply = self.ask(**changes)
                self.assertEqual(reply.status_code, 400)
                self.assertNotIn("location", reply.headers)

    def test_a_code_works_once_and_only_for_its_program(self):
        code = self.code()
        self.assertEqual(self.redeem(code).status_code, 200)
        self.assertRefused(self.redeem(code), "invalid_grant")
        for changes in (
            {"code_verifier": "wrong"},
            {"client_id": APPS["desktop-client"]["id"]},
            {"redirect_uri": "http://localhost:5001/callback"},
        ):
            with self.subTest(changes):
                self.assertRefused(self.redeem(self.code(), **changes), "invalid_grant")

    def test_an_old_code_is_refused(self):
        code = self.code()
        self.issuer.codes[code]["until"] = time.time() - 1
        self.assertRefused(self.redeem(code), "invalid_grant")

    def test_only_a_token_for_the_agent_can_be_exchanged(self):
        good = self.redeem(self.code()).json()["access_token"]
        for_server = self.exchange(good).json()["access_token"]
        expired = self.issuer.sign({**read(good), "exp": int(time.time()) - 1})
        for bad in (for_server, expired, "", "not.a.token", good[:-8] + "AAAAAAAA"):
            with self.subTest(bad[-8:]):
                self.assertRefused(self.exchange(bad), "invalid_grant")

    def test_a_program_needs_its_secret_and_its_own_grants(self):
        for secret in ("wrong", ""):
            reply = self.alone(client_secret=secret)
            self.assertRefused(reply, "invalid_client", 401)
        # The agent never acts without a person.
        self.assertRefused(self.alone("lineageops-agent"), "unauthorized_client")
        self.assertRefused(self.alone("desktop-client"), "unsupported_grant_type")

    def test_a_program_cannot_get_a_scope_it_has_no_consent_for(self):
        for wanted in (scope("messages"), scope("planning", "order_status")):
            reply = self.redeem(self.code(scope=wanted))
            self.assertRefused(reply, "invalid_grant")

    def test_a_new_start_replaces_the_saved_secrets(self):
        with tempfile.TemporaryDirectory() as folder:
            for issuer in (Issuer(), self.issuer):
                issuer.save_secrets(Path(folder))
            for name, secret in self.issuer.secrets.items():
                path = Path(folder) / f"{name}.secret"
                self.assertEqual(path.read_text(encoding="utf-8"), secret)
                if os.name == "posix":
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_another_host_name_is_refused(self):
        reply = self.web.get(access.KEYS, headers={"Host": "example.com"})
        self.assertEqual(reply.status_code, 400)


class VerifierTests(unittest.IsolatedAsyncioTestCase):
    """What one server makes of tokens that are wrong in a single way."""

    @classmethod
    def setUpClass(cls):
        cls.issuer = Issuer()

    def check(self, **options):
        transport = httpx2.ASGITransport(application(self.issuer))
        return access.Verifier(
            jwks_uri=access.KEYS,
            issuer=ISSUER,
            audience=APPS["messages"]["id"],
            http_client=httpx2.AsyncClient(transport=transport),
            **options,
        )

    def claims(self, **changes):
        return {"aud": APPS["messages"]["id"], "oid": "x", **changes}

    async def test_one_wrong_claim_is_enough_to_refuse(self):
        check = self.check()
        good = await check.verify_token(self.issuer.sign(self.claims()))
        self.assertEqual(good.claims["oid"], "x")
        for changes in (
            {"aud": APPS["planning"]["id"]},
            {"aud": APPS["lineageops-agent"]["id"]},
            {"iss": "http://127.0.0.1:8110/other/v2.0"},
            {"tid": "other"},
            {"exp": int(time.time()) - 1},
            {"exp": None},
        ):
            with self.subTest(changes):
                token = self.issuer.sign(self.claims(**changes))
                self.assertIsNone(await check.verify_token(token))

    async def test_a_token_signed_by_someone_else_is_refused(self):
        token = Issuer().sign(self.claims())
        self.assertIsNone(await self.check().verify_token(token))
        # The right key ID with another key.
        own = self.issuer.keys[-1].kid
        forged = jwt.encode({"alg": "RS256", "kid": own}, read(token), new_key())
        self.assertIsNone(await self.check().verify_token(forged))

    async def test_a_new_key_works_and_a_removed_one_stops_after_a_restart(self):
        old = self.issuer.keys[-1]
        # No wait between refreshes, which is 30 seconds by default.
        check = self.check(jwks_refresh_interval=0)
        before = self.issuer.sign(self.claims())
        self.assertTrue(await check.verify_token(before))
        self.issuer.keys.append(new_key())
        after = self.issuer.sign(self.claims())
        self.assertTrue(await check.verify_token(after))
        self.assertTrue(await check.verify_token(before))
        self.issuer.keys.remove(old)
        restarted = self.check()
        self.assertIsNone(await restarted.verify_token(before))
        self.assertTrue(await restarted.verify_token(after))


class WholeSystemTests(unittest.IsolatedAsyncioTestCase):
    """The sign-in, the catalog, and the servers over HTTP, on free ports."""

    @classmethod
    def setUpClass(cls):
        with contextlib.ExitStack() as stack:
            folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            taken = [socket.socket() for _ in range(2 + len(SERVERS))]
            for s in taken:
                s.bind(("127.0.0.1", 0))
            ports = [s.getsockname()[1] for s in taken]
            for s in taken:
                s.close()
            issuer, listing, *others = ports
            cls.log = Audit(folder / "audit.sqlite3")
            base = f"http://127.0.0.1:{issuer}/{TENANT}"
            listed = f"http://127.0.0.1:{listing}"
            secret = folder / "buyer-report.secret"
            make = start.scenario
            changes = [
                (start, "ISSUER_PORT", issuer),
                (start, "SECRETS", folder),
                (start, "PATH", folder / "audit.sqlite3"),
                (start, "scenario", lambda seed: make(seed, folder)),
                (catalog, "PORT", listing),
                (access, "KEYS", f"{base}/discovery/v2.0/keys"),
                (sign_in, "AUTHORIZE", f"{base}/oauth2/v2.0/authorize"),
                (sign_in, "TOKEN", f"{base}/oauth2/v2.0/token"),
                (sign_in, "CATALOG", listed),
                (sign_in, "SECRETS", folder),
                (buyer_report, "SIGN_IN", f"{base}/oauth2/v2.0/token"),
                (buyer_report, "CATALOG", f"{listed}/v0.1/servers"),
                (buyer_report, "SECRET", secret),
            ]
            for where, name, value in changes:
                stack.enter_context(patch.object(where, name, value))
            for server, port in zip(SERVERS.values(), others, strict=True):
                url = {"url": f"http://127.0.0.1:{port}/mcp"}
                stack.enter_context(patch.dict(server["remotes"][0], url))
            started = threading.Event()

            async def run():
                cls.loop, cls.running = (
                    asyncio.get_running_loop(),
                    asyncio.current_task(),
                )
                started.set()
                with contextlib.suppress(asyncio.CancelledError):
                    await start.run(list(SERVERS), Issuer())

            # `asyncio.run` also ends what the servers leave behind.
            thread = threading.Thread(target=lambda: asyncio.run(run()), daemon=True)
            thread.start()
            started.wait(10)
            stack.callback(thread.join, 20)
            stack.callback(cls.loop.call_soon_threadsafe, cls.running.cancel)
            # Stopping them this way is expected, so uvicorn need not report it.
            quiet = logging.getLogger("uvicorn.error")
            stack.callback(setattr, quiet, "disabled", True)
            for port in ports:
                end = time.monotonic() + 30
                while True:
                    try:
                        socket.create_connection(("127.0.0.1", port), 1).close()
                        break
                    except OSError:
                        if time.monotonic() > end or not thread.is_alive():
                            raise
                        time.sleep(0.05)
            cls.addClassCleanup(stack.pop_all().close)

    async def test_the_agent_gets_the_same_tools_as_in_process(self):
        for person in PEOPLE:
            with self.subTest(person):
                remote = await agent.connect((await sign_in.signed_in(person))[0])
                claims = access.made_up_claims(person)
                expected = {
                    tool
                    for name in SERVERS
                    for tool in APPS[name]["scopes"]
                    if access.may_use(tool, claims)
                }
                self.assertEqual(set(remote), expected)
        # A tool still works after the connection that listed it has closed.
        self.assertTrue(await remote["list_shortages"].ainvoke({}))

    async def test_every_call_to_a_server_has_a_deadline(self):
        clients, _ = await sign_in.signed_in("buyer")
        for name, client in clients.items():
            with self.subTest(server=name):
                self.assertEqual(client._session_kwargs["read_timeout_seconds"], 30)

    async def test_a_buyer_cannot_read_messages_through_the_agent(self):
        order = {"order_id": "PO-00001"}
        manager, _ = await sign_in.signed_in("material-manager")
        async with manager["messages"] as client:
            await client.call_tool("read_messages", order)
        buyer, claims = await sign_in.signed_in("buyer")
        self.assertEqual(claims["oid"], PEOPLE["buyer"]["oid"])
        self.assertIn("iss", claims)
        async with buyer["messages"] as client:
            with self.assertRaises(ToolError):
                await client.call_tool("read_messages", order)
        *_, allowed, refused = self.log.events()
        self.assertEqual((allowed["outcome"], refused["outcome"]), ("ok", "refused"))
        self.assertTrue(refused["caller"].endswith(PEOPLE["buyer"]["oid"]))
        self.assertEqual(refused["program"], APPS["lineageops-agent"]["id"])
        self.assertEqual(refused["inputs"], order)

    async def test_a_token_works_on_one_server_only(self):
        found = await sign_in.tokens("material-manager")
        self.assertEqual(len(found), len(SERVERS))
        planning = found["LINEAGEOPS_TOKEN_PLANNING"]
        async with Client(await sign_in.find("planning"), auth=planning) as client:
            self.assertTrue(await client.list_tools())
        async with httpx2.AsyncClient() as web:
            for headers in ({}, {"Authorization": f"Bearer {planning}"}):
                reply = await web.post(
                    await sign_in.find("messages"), headers=headers, json={}
                )
                self.assertEqual(reply.status_code, 401)

    async def test_a_server_says_where_to_sign_in(self):
        url = await sign_in.find("messages")
        async with httpx2.AsyncClient() as web:
            refusal = (await web.post(url, json={})).headers["www-authenticate"]
            where = re.search(r'resource_metadata="([^"]+)"', refusal)[1]
            told = (await web.get(where)).json()
        self.assertEqual(told["resource"], url)
        self.assertEqual(told["authorization_servers"], [ISSUER])
        self.assertIn(scope("messages", "read_messages"), told["scopes_supported"])

    async def test_a_token_is_renewed_before_it_expires(self):
        token = await sign_in.person_token(
            "lineageops-cli", scope("lineageops-agent", "ask"), "buyer"
        )
        auth = sign_in.OnBehalf("planning", token)
        with patch.object(sign_in, "get_token", wraps=sign_in.get_token) as asked:
            first = await auth.current()
            self.assertEqual(await auth.current(), first)
            self.assertEqual(asked.call_count, 1)
            auth.until = time.time() + sign_in.RENEW_SECONDS - 1
            await auth.current()
            self.assertEqual(asked.call_count, 2)

    async def test_the_browser_sign_in_returns_a_token(self):
        def browser(url):
            def click():
                body = urlencode({"person": "buyer"}).encode()
                urllib.request.urlopen(url, body).close()

            threading.Thread(target=click, daemon=True).start()

        with patch.object(sign_in.webbrowser, "open", browser):
            token = await sign_in.person_token(
                "lineageops-cli", scope("lineageops-agent", "ask")
            )
        self.assertEqual(read(token)["oid"], PEOPLE["buyer"]["oid"])

    async def test_an_answer_with_the_wrong_state_is_refused(self):
        def browser(url):
            back = parse_qs(urlsplit(url).query)["redirect_uri"][0]

            def click():
                urllib.request.urlopen(f"{back}?code=x&state=wrong").close()

            threading.Thread(target=click, daemon=True).start()

        with patch.object(sign_in.webbrowser, "open", browser):
            with self.assertRaisesRegex(sign_in.SignInError, "another request"):
                await sign_in.person_token(
                    "lineageops-cli", scope("lineageops-agent", "ask")
                )

    async def test_the_agent_stops_when_something_is_missing(self):
        nowhere = "http://127.0.0.1:9"
        with self.subTest("catalog"), patch.object(sign_in, "CATALOG", nowhere):
            with self.assertRaises(sign_in.SignInError):
                await sign_in.signed_in("buyer")
        with self.subTest("sign-in"), patch.object(sign_in, "TOKEN", nowhere):
            with self.assertRaises(sign_in.SignInError):
                await sign_in.signed_in("buyer")
        missing = patch.object(sign_in, "SECRETS", Path("nowhere"))
        with self.subTest("secret"), missing:
            with self.assertRaises(sign_in.SignInError):
                await sign_in.signed_in("buyer")
        with self.subTest("server"):
            found, _ = await sign_in.signed_in("buyer")
            found["messages"] = Client(f"{nowhere}/mcp", auth="x")
            with self.assertRaises(Exception):
                await agent.connect(found)

    async def test_the_catalog_cannot_send_a_token_elsewhere(self):
        remote = SERVERS["planning"]["remotes"][0]
        with patch.dict(remote, {"url": "http://example.com/mcp"}):
            with self.assertRaisesRegex(sign_in.SignInError, "elsewhere"):
                await sign_in.signed_in("buyer")

    async def test_the_buyer_report_runs_with_two_tools(self):
        shown = io.StringIO()
        with contextlib.redirect_stdout(shown):
            await buyer_report.report()
        self.assertIn("PO-", shown.getvalue())
        form = {
            "grant_type": "client_credentials",
            "client_id": buyer_report.CLIENT_ID,
            "client_secret": buyer_report.SECRET.read_text(encoding="utf-8"),
        }
        # The server logged the program by its own ID, since no person signed in.
        [*_, logged] = self.log.events()
        self.assertEqual(logged["source"], "planning server")
        self.assertEqual(logged["name"], "order_status")
        self.assertTrue(logged["caller"].endswith(APPS["buyer-report"]["oid"]))
        self.assertEqual(logged["program"], buyer_report.CLIENT_ID)

        offered = set()
        for name in SERVERS:
            token = await sign_in.get_token(**form, scope=scope(name))
            url = await sign_in.find(name)
            async with Client(url, auth=token["access_token"]) as client:
                offered |= {tool.name for tool in await client.list_tools()}
                if name == "messages":
                    with self.assertRaises(ToolError):
                        await client.call_tool("read_messages", {"order_id": "x"})
        self.assertEqual(offered, {"list_shortages", "order_status"})


class ModeTests(unittest.IsolatedAsyncioTestCase):
    async def test_local_mode_never_falls_back_to_no_sign_in(self):
        settings = {"LINEAGEOPS_SIGN_IN": "local", "OPENAI_API_KEY": "not-a-key"}
        down = patch.object(sign_in, "CATALOG", "http://127.0.0.1:9")
        in_process = patch.object(agent, "in_process", side_effect=AssertionError)
        with patch.dict(os.environ, settings), down, in_process:
            with self.assertRaises(sign_in.SignInError):
                await agent.ask("Hello", "one", "buyer")
            with self.assertRaises(sign_in.SignInError):
                await agent.make_graph()

    def test_an_unknown_setting_is_an_error(self):
        with patch.dict(os.environ, {"LINEAGEOPS_SIGN_IN": "off"}):
            with self.assertRaises(ValueError):
                agent.sign_in_mode()

    def test_another_client_starts_with_a_token_for_each_server(self):
        async def tokens(person):
            return {"LINEAGEOPS_TOKEN_PLANNING": person}

        code = (
            "import os, sys; "
            "sys.exit(os.environ['LINEAGEOPS_TOKEN_PLANNING'] != 'buyer')"
        )
        command = ["sign_in", "--as", "buyer", "--", sys.executable, "-c", code]
        with (
            patch.object(sign_in, "tokens", tokens),
            patch.object(sys, "argv", command),
        ):
            with self.assertRaises(SystemExit) as end:
                sign_in.main()
        self.assertEqual(end.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
