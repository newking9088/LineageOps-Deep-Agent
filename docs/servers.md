# MCP servers

Three servers stand in for business systems that different teams would own. They are in [`mcp_servers`](../mcp_servers/README.md), apart from the agent, so that other programs can use them. They speak the [Model Context Protocol](https://modelcontextprotocol.io/) (MCP), so any MCP client can use them. All data is invented, and no tool changes a record.

| Server | Port | Tools |
|---|---|---|
| `planning` | 8101 | `list_shortages`, `operation_shortages`, `order_status`, `what_if_arrival` |
| `engineering` | 8102 | `find_alternates` |
| `messages` | 8103 | `read_messages`, `check_claim` |

## Permissions

Each server checks every call itself, whatever the agent does. [`access.json`](../mcp_servers/access.json) says which tools each caller may use:

| Caller | Tools |
|---|---|
| `planner` | All four `planning` tools |
| `supplier-evidence` | `order_status`, `read_messages`, `check_claim` |
| `engineering` | `operation_shortages`, `find_alternates` |

A caller does not see a tool it was not granted, and a call to one is refused. With no grant, a caller has no tools.

- **Agent:** it runs the servers in its own process, and connects once for each planner or subagent with that caller's grants.
- **HTTP:** the caller's token decides. A request without a valid token gets a 401 response.

The servers do not offer the stdio transport, because the MCP library skips these checks there.

## What each server can read

One SQLite file stands in for the company's systems. Each server opens it with its own permissions, which `GRANTS` in [`database.py`](../mcp_servers/database.py) lists by table and column:

| Server | Can read | Cannot read |
|---|---|---|
| `planning` | Orders, promises, receipts, holds, stock, reservations, the build plan, past deliveries, and the ID, order, and date of each message | Message text, approved alternates |
| `engineering` | Approved alternates, and the planning tables that show what stock is spare | Messages, past deliveries |
| `messages` | Messages and orders | Stock, the build plan, approved alternates |

A mistake in a planning tool therefore cannot show message text. The file is also opened read-only, so no server can write.

The file is written to `data/company/` the first time a scenario is used. The answer key is never in it.

## Run the servers over HTTP

1. In `.env`, set a token for each caller you want to allow. Use a different random value for each one:

   ```bash
   LINEAGEOPS_TOKEN_PLANNER=
   LINEAGEOPS_TOKEN_SUPPLIER_EVIDENCE=
   LINEAGEOPS_TOKEN_ENGINEERING=
   ```

   To make a value, run `python -c "import secrets; print(secrets.token_urlsafe(32))"`.

2. Start the catalog and all three servers. To start only some of the servers, add their names:

   ```bash
   uv run python -m mcp_servers
   ```

3. Connect a client to `http://127.0.0.1:8101/mcp` and send the token as a bearer token.

`LINEAGEOPS_SEED` and `LINEAGEOPS_DAY` choose the scenario and the day, as they do for [the agent](agent.md).

## Find a server in the catalog

The catalog at `http://127.0.0.1:8100` lists every server with its address, owner, and sensitivity:

```bash
curl http://127.0.0.1:8100/v0.1/servers
```

It answers the read routes of the [MCP registry API](https://github.com/modelcontextprotocol/registry/blob/main/docs/reference/api/openapi.yaml), so a client made for a registry can read it:

| Route | Answer |
|---|---|
| `/v0.1/servers` | Every server. `search`, `version`, `limit`, and `cursor` work |
| `/v0.1/servers/{name}/versions` | The versions of one server. There is only one each |
| `/v0.1/servers/{name}/versions/{version}` | One version, or `latest` |

A name contains a slash, so encode it: `example.lineageops%2Fplanning`. The catalog needs no token, holds no secret, and cannot be changed over HTTP. The agent does not use it yet.

## Use them from an MCP client

[`.mcp.json`](../.mcp.json) lists the servers for clients that read that file. It holds the names of the token variables and never a token.

- Start the servers first. Otherwise the client cannot connect.
- The client reads the variables from its own environment, not from `.env`. Set them there before you start it.
- The client may ask you to approve the servers. Check the addresses before you do.
- Keep your personal servers in the client's own settings, not in this file.

## Limits

- Tokens are fixed values in a settings file, with no expiry. That suits a local demonstration, not production.
- The server accepts connections only from the same machine, because the traffic is not encrypted.
- The agent does not connect over HTTP yet.
- SQLite has no accounts, so our own code sets each server's permissions. That shows the design and catches mistakes. It does not stop someone who controls the computer.
- LangChain's MCP support is in beta, so an update may need changes here.
