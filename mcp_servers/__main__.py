"""Start the catalog and the servers over HTTP: `python -m mcp_servers`."""

import argparse
import asyncio

import uvicorn
from dotenv import load_dotenv
from fastmcp.server.auth import StaticTokenVerifier

from mcp_servers import catalog
from mcp_servers.common import (
    SERVERS,
    address,
    chosen,
    open_desk,
    scenario,
    serve,
    tokens,
)


async def run(names: list[str], known: dict[str, dict]) -> None:
    seed, day = chosen()
    path = scenario(seed)
    app = catalog.catalog(SERVERS)
    settings = uvicorn.Config(app, catalog.HOST, catalog.PORT, log_level="warning")
    running = [uvicorn.Server(settings).serve()]
    for name in names:
        desk = open_desk(name, path, day)
        server = serve(name, desk, auth=StaticTokenVerifier(known))
        # Only this machine can connect, since tokens travel without encryption.
        host, port = address(name)
        running.append(server.run_http_async(host=host, port=port, show_banner=False))
    await asyncio.gather(*running)


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(
        prog="python -m mcp_servers",
        description="Start the catalog and the MCP servers over HTTP.",
    )
    parser.add_argument("server", nargs="*", help=f"any of {', '.join(SERVERS)}")
    names = parser.parse_args().server or list(SERVERS)
    if unknown := set(names) - set(SERVERS):
        parser.error(f"no server named {', '.join(sorted(unknown))}")
    known = tokens()
    if not known:
        raise SystemExit("Set a token for at least one caller. See docs/servers.md.")
    try:
        asyncio.run(run(names, known))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
