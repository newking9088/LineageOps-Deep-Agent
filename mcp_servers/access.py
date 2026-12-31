"""Who may use which tool. Every server asks this on every call."""

import json
import tomllib
from pathlib import Path

from fastmcp.server.auth import AccessToken, RemoteAuthProvider
from fastmcp.server.auth.providers.jwt import JWTVerifier

HERE = Path(__file__).parent
DIRECTORY = tomllib.loads((HERE / "directory.toml").read_text(encoding="utf-8"))
ACCESS = json.loads((HERE / "access.json").read_text(encoding="utf-8"))

TENANT = DIRECTORY["tenant"]
PEOPLE = DIRECTORY["people"]
APPS = DIRECTORY["apps"]

ISSUER_HOST, ISSUER_PORT = "127.0.0.1", 8110
SIGN_IN = f"http://{ISSUER_HOST}:{ISSUER_PORT}/{TENANT}"
ISSUER = f"{SIGN_IN}/v2.0"
KEYS = f"{SIGN_IN}/discovery/v2.0/keys"

SECRETS = Path("data/sign-in")
"""Where the local issuer leaves each program's secret. Git ignores it."""


def scope(app: str, name: str = ".default") -> str:
    """The full name of a permission, as a program asks for it."""
    return f"api://{APPS[app]['id']}/{name}"


def may_use(tool: str, claims: dict) -> bool:
    """Whether a verified token allows a tool.

    A person's token needs three things: a program that may use the tool for people,
    the tool in the token's scopes, and a role of that person that allows it. A
    program's own token needs a program that may use the tool by itself, and a program
    role that allows it. Anything else is refused.
    """
    program = next(
        (
            ACCESS["programs"].get(name)
            for name, app in APPS.items()
            if app["id"] == claims.get("azp")
        ),
        None,
    )
    if not program:
        return False
    kind = claims.get("idtyp")
    if "scp" in claims and kind != "app":
        uses, allowed = program["for_people"], ACCESS["user_roles"]
        if tool not in claims["scp"].split():
            return False
    elif "scp" not in claims and kind == "app":
        uses, allowed = program["alone"], ACCESS["program_roles"]
    else:
        return False
    return tool in uses and any(
        tool in allowed.get(role, ()) for role in claims.get("roles", ())
    )


def may_act(action: str, claims: dict) -> bool:
    """Whether a person may propose and approve an action in the agent.

    Only the person's role counts, since no server is called. A program never may.
    """
    return "scp" in claims and any(
        action in ACCESS["user_roles"].get(role, ()) for role in claims.get("roles", ())
    )


def caller_id(claims: dict) -> str:
    """Who calls, by permanent ID, and whether they proved it."""
    who = f"{claims['tid']}/{claims['oid']}"
    # Only a token from the sign-in service names its issuer.
    return who if "iss" in claims else f"{who} (not signed in)"


def made_up_claims(person: str, program: str = "lineageops-agent") -> dict:
    """What a token would say, for a run in one process where nobody signs in."""
    return {
        "tid": TENANT,
        "oid": PEOPLE[person]["oid"],
        "azp": APPS[program]["id"],
        "scp": " ".join(ACCESS["programs"][program]["for_people"]),
        "roles": PEOPLE[person]["roles"],
    }


class Verifier(JWTVerifier):
    """Also require an expiry and this tenant, which the library does not."""

    async def load_access_token(self, token: str) -> AccessToken | None:
        found = await super().load_access_token(token)
        if not found or not found.expires_at or found.claims.get("tid") != TENANT:
            return None
        return found


def verifier(name: str) -> Verifier:
    """Accept only the issuer's tokens that were made for this server."""
    return Verifier(jwks_uri=KEYS, issuer=ISSUER, audience=APPS[name]["id"])


def sign_in_check(name: str, base_url: str) -> RemoteAuthProvider:
    """Check tokens, and tell clients where to get one and which scopes exist."""
    # Scopes are not required here. That would refuse a program's own token.
    return RemoteAuthProvider(
        token_verifier=verifier(name),
        authorization_servers=[ISSUER],
        base_url=base_url,
        scopes_supported=[scope(name, tool) for tool in APPS[name]["scopes"]],
    )
