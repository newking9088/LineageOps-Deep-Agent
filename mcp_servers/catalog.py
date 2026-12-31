"""A read-only list of the servers, through the MCP registry's API.

It answers the read routes of the registry API that a client needs to find a server:
the list, the versions of one server, and one version. Nothing can be published here.
"""

import base64
import binascii

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

HOST, PORT = "127.0.0.1", 8100
MOST = 100


def entry(server: dict) -> dict:
    # Each folder holds one version, so it is always the latest.
    return {
        "server": server,
        "_meta": {"example.lineageops/catalog": {"isLatest": True}},
    }


def problem(status: int, text: str) -> JSONResponse:
    return JSONResponse({"error": text}, status)


def page(request: Request, found: list[dict]) -> JSONResponse:
    """One page of servers, in order of name."""
    asked = request.query_params
    try:
        limit = int(asked.get("limit", MOST))
        after = base64.urlsafe_b64decode(asked.get("cursor", "")).decode()
    except (ValueError, binascii.Error):
        return problem(422, "Invalid cursor or limit")
    if not 1 <= limit <= MOST:
        return problem(422, f"limit must be from 1 to {MOST}")
    if after:
        found = [s for s in found if s["name"] > after]
    shown = found[:limit]
    metadata = {"count": len(shown)}
    if len(found) > limit:
        last = shown[-1]["name"].encode()
        metadata["nextCursor"] = base64.urlsafe_b64encode(last).decode()
    return JSONResponse({"servers": [entry(s) for s in shown], "metadata": metadata})


def catalog(servers: dict[str, dict]) -> Starlette:
    known = {s["name"]: s for s in servers.values()}
    ordered = [known[name] for name in sorted(known)]

    def every(request: Request) -> JSONResponse:
        if "updated_since" in request.query_params:
            # Ignoring it would look like an answer to it.
            return problem(422, "updated_since is not supported")
        search = request.query_params.get("search", "")
        version = request.query_params.get("version", "latest")
        found = [
            s
            for s in ordered
            if search in s["name"] and version in ("latest", s["version"])
        ]
        return page(request, found)

    def versions(request: Request) -> JSONResponse:
        server = known.get(request.path_params["name"])
        return page(request, [server]) if server else problem(404, "Server not found")

    def one(request: Request) -> JSONResponse:
        server = known.get(request.path_params["name"])
        if server and request.path_params["version"] in ("latest", server["version"]):
            return JSONResponse(entry(server))
        return problem(404, "Server not found")

    # A name holds a slash. It arrives encoded, and is decoded before this matches.
    base = "/v0.1/servers"
    return Starlette(
        routes=[
            Route(base, every),
            Route(f"{base}/{{name:path}}/versions", versions),
            Route(f"{base}/{{name:path}}/versions/{{version}}", one),
        ]
    )
