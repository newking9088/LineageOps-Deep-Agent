"""Sign a person in, and reach the servers on their behalf.

Run `python -m lineageops.sign_in --as buyer -- <command>` to start another MCP client
with a token for each server in its environment.
"""

import argparse
import asyncio
import base64
import hashlib
import os
import secrets
import shutil
import subprocess
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, quote, urlencode, urlsplit

import httpx2
from fastmcp import Client

from lineageops.mcp_client import TracedClient
from mcp_servers.access import APPS, PEOPLE, SECRETS, SIGN_IN, scope, verifier
from mcp_servers.common import CATALOG, SERVERS

AUTHORIZE = f"{SIGN_IN}/oauth2/v2.0/authorize"
TOKEN = f"{SIGN_IN}/oauth2/v2.0/token"
ON_BEHALF = "urn:ietf:params:oauth:grant-type:jwt-bearer"
WAIT_SECONDS = 180
RENEW_SECONDS = 300
"""Get a new token this long before the old one expires."""


class SignInError(Exception):
    """The sign-in, the catalog, or a token is missing, so nothing may continue."""


async def send(method: str, url: str, **options) -> httpx2.Response:
    try:
        async with httpx2.AsyncClient(timeout=10) as client:
            return await client.request(method, url, **options)
    except httpx2.TransportError:
        raise SignInError(
            f"Nothing answers at {url.partition('?')[0]}. "
            "Start it with: python -m mcp_servers"
        ) from None


async def get_token(**form) -> dict:
    reply = await send("POST", TOKEN, data=form)
    if reply.status_code != 200:
        # The reason never holds a token or a secret.
        reason = reply.json().get("error_description", "no reason given")
        raise SignInError(f"The sign-in service refused: {reason}")
    return reply.json()


def choose_in_browser(listener: HTTPServer, url: str) -> str:
    """Open the sign-in page and wait for the browser to come back."""
    webbrowser.open(url)
    end = time.monotonic() + WAIT_SECONDS
    while not listener.answer and time.monotonic() < end:
        listener.handle_request()
    return listener.answer


class Callback(BaseHTTPRequestHandler):
    timeout = 5

    def do_GET(self):
        found = urlsplit(self.path).path == "/callback"
        if found:
            self.server.answer = self.path
        self.send_response(200 if found else 404)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"Signed in. You can close this page." if found else b"")

    def log_message(self, *args):
        # The default prints the address, which holds the code.
        pass


async def person_token(program: str, wanted: str, person: str | None = None) -> str:
    """Sign a person in to a program, in the browser unless `person` is named."""
    # PKCE: only the program that made this value can use the code that comes back.
    proof, state = secrets.token_urlsafe(48), secrets.token_urlsafe(24)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(proof.encode()).digest())
    with HTTPServer(("127.0.0.1", 0), Callback) as listener:
        listener.answer, listener.timeout = "", 1
        redirect = f"http://localhost:{listener.server_port}/callback"
        asked = {
            "client_id": APPS[program]["id"],
            "response_type": "code",
            "redirect_uri": redirect,
            "scope": wanted,
            "state": state,
            "code_challenge": challenge.rstrip(b"=").decode(),
            "code_challenge_method": "S256",
        }
        url = f"{AUTHORIZE}?{urlencode(asked)}"
        if person:
            # Only the local page allows this, since it asks for no password.
            reply = await send("POST", url, data={"person": person})
            answer = reply.headers.get("location", "")
        else:
            await send("GET", url)
            answer = await asyncio.to_thread(choose_in_browser, listener, url)
    back = parse_qs(urlsplit(answer).query)
    if not secrets.compare_digest(back.get("state", [""])[0], state):
        raise SignInError("Nobody signed in, or the answer was for another request.")
    reply = await get_token(
        grant_type="authorization_code",
        client_id=asked["client_id"],
        code=back.get("code", [""])[0],
        code_verifier=proof,
        redirect_uri=redirect,
    )
    return reply["access_token"]


CALL_SECONDS = 30
"""How long one call to a server may take."""


class OnBehalf(httpx2.Auth):
    """Swap a person's sign-in for a token that one server accepts, and renew it."""

    def __init__(self, server: str, person_token: str):
        self.server, self.person_token = server, person_token
        self.token, self.until = "", 0.0

    async def current(self) -> str:
        if time.time() > self.until - RENEW_SECONDS:
            path = SECRETS / "lineageops-agent.secret"
            try:
                secret = path.read_text(encoding="utf-8")
            except FileNotFoundError:
                raise SignInError("The agent has no secret to sign in with.") from None
            # The scope comes from our own settings. If it came from the server, a
            # false server could ask for a token that works on another one.
            reply = await get_token(
                grant_type=ON_BEHALF,
                client_id=APPS["lineageops-agent"]["id"],
                client_secret=secret,
                assertion=self.person_token,
                requested_token_use="on_behalf_of",
                scope=scope(self.server),
            )
            self.token = reply["access_token"]
            self.until = time.time() + reply["expires_in"]
        return self.token

    async def async_auth_flow(self, request):
        request.headers["Authorization"] = f"Bearer {await self.current()}"
        yield request


async def find(name: str) -> str:
    """Ask the catalog where a server is."""
    known = quote(SERVERS[name]["name"], safe="")
    reply = await send("GET", f"{CATALOG}/v0.1/servers/{known}/versions/latest")
    if reply.status_code != 200:
        raise SignInError(f"The catalog does not list the {name} server.")
    url = reply.json()["server"]["remotes"][0]["url"]
    if urlsplit(url).hostname != "127.0.0.1":
        raise SignInError(f"The catalog gives an address elsewhere for {name}.")
    return url


async def signed_in(person: str | None = None) -> tuple[dict[str, Client], dict]:
    """Connect to every server for a person, and say who that is.

    There is no way on without a token.
    """
    addresses = {name: await find(name) for name in SERVERS}
    token = await person_token(
        "lineageops-cli", scope("lineageops-agent", "ask"), person
    )
    # The token is for the agent, so the agent checks it like any server would.
    checked = await verifier("lineageops-agent").verify_token(token)
    if not checked:
        raise SignInError("The sign-in service sent a token that is not valid.")
    clients = {}
    for name, url in addresses.items():
        auth = OnBehalf(name, token)
        await auth.current()
        clients[name] = TracedClient(url, auth=auth, timeout=CALL_SECONDS)
    return clients, checked.claims


async def tokens(person: str) -> dict[str, str]:
    """A token for each server, as the variables that `.mcp.json` names."""
    return {
        f"LINEAGEOPS_TOKEN_{name.upper()}": await person_token(
            "desktop-client", scope(name), person
        )
        for name in SERVERS
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="python -m lineageops.sign_in",
        description="Start an MCP client with a token for each server.",
    )
    parser.add_argument("--as", dest="person", choices=PEOPLE, required=True)
    parser.add_argument("command", nargs="+", help="put -- before it")
    args = parser.parse_args()
    program = shutil.which(args.command[0])
    if not program:
        parser.error(f"no command named {args.command[0]}")
    try:
        found = asyncio.run(tokens(args.person))
    except SignInError as error:
        raise SystemExit(str(error)) from None
    done = subprocess.run([program, *args.command[1:]], env={**os.environ, **found})
    raise SystemExit(done.returncode)


if __name__ == "__main__":
    main()
