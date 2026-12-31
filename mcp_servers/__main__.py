"""Start the sign-in, the catalog, and the servers: `python -m mcp_servers`."""

import argparse
import asyncio

import uvicorn
from dotenv import load_dotenv

from lineageops import recorded
from lineageops.audit import PATH, Audit
from mcp_servers import catalog
from mcp_servers.access import ISSUER_HOST, ISSUER_PORT, SECRETS, sign_in_check
from mcp_servers.common import SERVERS, address, chosen, open_desk, scenario, serve
from mcp_servers.issuer import Issuer, application


async def run(names: list[str], issuer: Issuer) -> None:
    seed, day = chosen()
    path = scenario(seed)
    issuer.save_secrets(SECRETS)
    log = Audit(PATH)
    # Only this machine can connect, since tokens travel without encryption.
    running = [
        uvicorn.Server(uvicorn.Config(app, host, port, log_level="warning")).serve()
        for app, host, port in (
            (application(issuer), ISSUER_HOST, ISSUER_PORT),
            (catalog.catalog(SERVERS), catalog.HOST, catalog.PORT),
        )
    ]
    for name in names:
        host, port = address(name)
        auth = sign_in_check(name, f"http://{host}:{port}")
        desk = open_desk(name, path, day, recorded.PATH)
        server = serve(name, desk, log, auth=auth)
        running.append(server.run_http_async(host=host, port=port, show_banner=False))
    await asyncio.gather(*running)


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(
        prog="python -m mcp_servers",
        description="Start the local sign-in, the catalog, and the MCP servers.",
    )
    parser.add_argument("server", nargs="*", help=f"any of {', '.join(SERVERS)}")
    names = parser.parse_args().server or list(SERVERS)
    if unknown := set(names) - set(SERVERS):
        parser.error(f"no server named {', '.join(sorted(unknown))}")
    try:
        asyncio.run(run(names, Issuer()))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
