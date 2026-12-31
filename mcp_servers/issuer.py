"""A local sign-in service, modeled on Microsoft Entra ID.

It uses the same flows, paths, and token claims, so the servers check tokens as they
would in a company. It asks for no password: you pick a made-up person on a page. So
it shows the design and protects nothing. Never use it for real data.
"""

import base64
import hashlib
import secrets
import time
import uuid
from html import escape
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet, RSAKey
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.routing import Route

from mcp_servers.access import ACCESS, APPS, ISSUER, KEYS, PEOPLE, SIGN_IN, TENANT

TOKEN_SECONDS = 3600
CODE_SECONDS = 300
ON_BEHALF = "urn:ietf:params:oauth:grant-type:jwt-bearer"
LOCAL = ("localhost", "127.0.0.1")


class Refused(Exception):
    def __init__(self, error: str, reason: str):
        super().__init__(reason)
        self.error, self.reason = error, reason


def new_key() -> RSAKey:
    return RSAKey.generate_key(2048, {"kid": uuid.uuid4().hex, "use": "sig"})


def app_named(client_id: str | None) -> str:
    for name, app in APPS.items():
        if app["id"] == client_id:
            return name
    raise Refused("unauthorized_client", "no program has this client_id")


def same_redirect(app: dict, asked: str) -> bool:
    """Compare without the port, which a program on a laptop picks when it runs."""
    registered, given = urlsplit(app.get("redirect", "")), urlsplit(asked)
    return bool(app.get("redirect")) and (
        (given.scheme, given.hostname, given.path, given.query, given.fragment)
        == (registered.scheme, registered.hostname, registered.path, "", "")
        and given.username is None
    )


class Issuer:
    """Holds the signing keys, the programs' secrets, and unused codes in memory."""

    def __init__(self):
        # The last key signs. All of them are published.
        self.keys = [new_key()]
        self.secrets = {
            name: secrets.token_urlsafe(32)
            for name, app in APPS.items()
            if app.get("confidential")
        }
        self.codes: dict[str, dict] = {}

    def save_secrets(self, folder: Path) -> None:
        """Leave each program's secret where that program can read it.

        It is plain text, as a company's secret store would not allow. Each start makes
        new ones, they work only on this computer, and they guard only made-up data.
        """
        folder.mkdir(parents=True, exist_ok=True)
        for name, secret in self.secrets.items():
            path = folder / f"{name}.secret"
            path.unlink(missing_ok=True)
            # Only the owner can read it. Windows uses the folder's permissions.
            path.touch(mode=0o600)
            path.write_text(secret, encoding="utf-8")

    def sign(self, claims: dict) -> str:
        now = int(time.time())
        times = {"iat": now, "nbf": now, "exp": now + TOKEN_SECONDS}
        issued = {"iss": ISSUER, "tid": TENANT, "ver": "2.0", **times, **claims}
        key = self.keys[-1]
        return jwt.encode({"alg": "RS256", "kid": key.kid}, issued, key)

    def asked_api(self, scope: str) -> tuple[str, str]:
        """Split `api://<id>/<permission>`. One token is for one API."""
        parts = [s.removeprefix("api://").partition("/") for s in scope.split()]
        ids = {i for i, _, _ in parts}
        if len(ids) != 1 or not all(s.startswith("api://") for s in scope.split()):
            raise Refused("invalid_scope", "ask for the permissions of one API")
        api = next((n for n, a in APPS.items() if a["id"] in ids), None)
        if not api or "scopes" not in APPS[api]:
            raise Refused("invalid_scope", "no API has this ID")
        return api, " ".join(name for _, _, name in parts)

    def person_token(self, program: str, person: str, scope: str) -> dict:
        api, names = self.asked_api(scope)
        may = set(APPS[api]["scopes"]) & set(ACCESS["programs"][program]["for_people"])
        granted = may if names == ".default" else set(names.split())
        if not granted or granted - may:
            raise Refused("invalid_grant", "the program has no consent for this scope")
        claims = {
            "aud": APPS[api]["id"],
            "azp": APPS[program]["id"],
            "oid": PEOPLE[person]["oid"],
            "sub": PEOPLE[person]["oid"],
            "scp": " ".join(sorted(granted)),
            "roles": PEOPLE[person]["roles"],
        }
        return self.reply(claims)

    def reply(self, claims: dict) -> dict:
        return {
            "token_type": "Bearer",
            "expires_in": TOKEN_SECONDS,
            "access_token": self.sign(claims),
        }

    def check_request(self, asked: dict) -> str:
        """Check a sign-in request before anyone is sent anywhere."""
        program = app_named(asked.get("client_id"))
        if not same_redirect(APPS[program], asked.get("redirect_uri", "")):
            raise Refused("invalid_request", "this redirect_uri is not registered")
        if asked.get("response_type") != "code":
            raise Refused("unsupported_response_type", "response_type must be code")
        if asked.get("code_challenge_method") != "S256" or not asked.get(
            "code_challenge"
        ):
            raise Refused("invalid_request", "PKCE with S256 is required")
        self.asked_api(asked.get("scope", ""))
        return program

    def new_code(self, program: str, person: str, asked: dict) -> str:
        now = time.time()
        self.codes = {c: x for c, x in self.codes.items() if x["until"] > now}
        code = secrets.token_urlsafe(32)
        self.codes[code] = {
            "program": program,
            "person": person,
            "until": now + CODE_SECONDS,
            **{k: asked[k] for k in ("redirect_uri", "code_challenge", "scope")},
        }
        return code

    def redeem(self, program: str, form: dict) -> dict:
        # Removed before it is checked, so that a code works once at most.
        kept = self.codes.pop(form.get("code", ""), None)
        if not kept or kept["until"] < time.time() or kept["program"] != program:
            raise Refused("invalid_grant", "the code is not valid")
        digest = hashlib.sha256(form.get("code_verifier", "").encode()).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        if not secrets.compare_digest(
            challenge.encode(), kept["code_challenge"].encode()
        ):
            raise Refused("invalid_grant", "the code_verifier does not match")
        if form.get("redirect_uri") != kept["redirect_uri"]:
            raise Refused("invalid_grant", "the redirect_uri does not match")
        return self.person_token(program, kept["person"], kept["scope"])

    def exchange(self, program: str, form: dict) -> dict:
        """Swap a person's token for one that this program can send to an API."""
        if form.get("requested_token_use") != "on_behalf_of":
            raise Refused("invalid_request", "requested_token_use must be on_behalf_of")
        try:
            given = jwt.decode(
                form.get("assertion", ""), KeySet(self.keys), algorithms=["RS256"]
            ).claims
        except (JoseError, ValueError):
            raise Refused("invalid_grant", "the assertion is not valid") from None
        if given["exp"] < time.time():
            raise Refused("invalid_grant", "the assertion has expired")
        # Only the program that the person signed in to may act for them.
        if given["aud"] != APPS[program]["id"]:
            raise Refused("invalid_grant", "the assertion is for another program")
        if "scp" not in given:
            raise Refused("invalid_grant", "the assertion is not for a person")
        person = next(n for n, p in PEOPLE.items() if p["oid"] == given["oid"])
        return self.person_token(program, person, form.get("scope", ""))

    def program_token(self, program: str, form: dict) -> dict:
        api, names = self.asked_api(form.get("scope", ""))
        if names != ".default":
            raise Refused("invalid_scope", "a program must ask for .default")
        app = APPS[program]
        if "oid" not in app:
            raise Refused("unauthorized_client", "this program needs a person")
        claims = {
            "aud": APPS[api]["id"],
            "azp": app["id"],
            "oid": app["oid"],
            "sub": app["oid"],
            "idtyp": "app",
            "roles": app["roles"],
        }
        return self.reply(claims)

    def token(self, form: dict) -> dict:
        program = app_named(form.get("client_id"))
        secret = self.secrets.get(program)
        if secret and not secrets.compare_digest(
            secret.encode(), form.get("client_secret", "").encode()
        ):
            raise Refused("invalid_client", "the client_secret is wrong or missing")
        grant = form.get("grant_type")
        if grant == "authorization_code":
            return self.redeem(program, form)
        if secret and grant == ON_BEHALF:
            return self.exchange(program, form)
        if secret and grant == "client_credentials":
            return self.program_token(program, form)
        raise Refused("unsupported_grant_type", "this program cannot use this grant")


def page(program: str) -> str:
    choices = "".join(
        f'<p><button name="person" value="{escape(name)}">{escape(name)}</button> '
        f"{escape(', '.join(person['roles']))}</p>"
        for name, person in PEOPLE.items()
    )
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<title>Local sign-in</title>
<style>body{{font:1rem system-ui;max-width:34rem;margin:4rem auto;padding:0 1rem}}
button{{font:inherit;padding:.5rem 1rem}}</style>
<h1>Local sign-in</h1>
<p><b>{escape(program)}</b> asks to act for you. Choose a made-up person. There is no
password, because this page is for demonstration only.</p>
<form method="post">{choices}</form></html>"""


def application(issuer: Issuer) -> Starlette:
    def discovery(request: Request) -> JSONResponse:
        grants = ["authorization_code", "client_credentials", ON_BEHALF]
        return JSONResponse(
            {
                "issuer": ISSUER,
                "authorization_endpoint": f"{SIGN_IN}/oauth2/v2.0/authorize",
                "token_endpoint": f"{SIGN_IN}/oauth2/v2.0/token",
                "jwks_uri": KEYS,
                "response_types_supported": ["code"],
                "grant_types_supported": grants,
                "code_challenge_methods_supported": ["S256"],
                "token_endpoint_auth_methods_supported": ["client_secret_post", "none"],
            }
        )

    def keys(request: Request) -> JSONResponse:
        return JSONResponse({"keys": [k.as_dict(private=False) for k in issuer.keys]})

    async def authorize(request: Request) -> HTMLResponse | RedirectResponse:
        asked = dict(request.query_params)
        try:
            program = issuer.check_request(asked)
        except Refused as refusal:
            # Shown here. An unchecked address must not receive a redirect.
            return HTMLResponse(f"<p>{escape(refusal.reason)}</p>", 400)
        if request.method == "GET":
            return HTMLResponse(page(program))
        person = (await request.form()).get("person")
        if person not in PEOPLE:
            return HTMLResponse("<p>Choose a person from the list.</p>", 400)
        back = {
            "code": issuer.new_code(program, person, asked),
            "state": asked.get("state", ""),
        }
        return RedirectResponse(f"{asked['redirect_uri']}?{urlencode(back)}", 303)

    async def token(request: Request) -> JSONResponse:
        form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
        headers = {"Cache-Control": "no-store"}
        try:
            return JSONResponse(issuer.token(form), headers=headers)
        except Refused as refusal:
            return JSONResponse(
                {"error": refusal.error, "error_description": refusal.reason},
                401 if refusal.error == "invalid_client" else 400,
                headers,
            )

    base = f"/{TENANT}"
    return Starlette(
        routes=[
            Route(f"{base}/v2.0/.well-known/openid-configuration", discovery),
            Route(f"{base}/discovery/v2.0/keys", keys),
            Route(f"{base}/oauth2/v2.0/authorize", authorize, methods=["GET", "POST"]),
            Route(f"{base}/oauth2/v2.0/token", token, methods=["POST"]),
        ],
        # Another website cannot reach this through a name that points here.
        middleware=[Middleware(TrustedHostMiddleware, allowed_hosts=list(LOCAL))],
    )
