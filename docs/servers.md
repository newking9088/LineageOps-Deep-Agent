# MCP servers

Three servers stand in for business systems. They speak the [Model Context Protocol](https://modelcontextprotocol.io/) (MCP), so any MCP client can use them. All data is invented, and no tool changes a record.

| Server | Port | Tools |
|---|---|---|
| `planning` | 8101 | `list_shortages`, `operation_shortages`, `order_status`, `what_if_arrival` |
| `engineering` | 8102 | `find_alternates` |
| `messages` | 8103 | `read_messages`, `check_claim` |

## Permissions

Each server checks every call itself, whatever the agent does. `GRANTS` in `lineageops.servers` says which tools each caller may use:

| Caller | Tools |
|---|---|
| `planner` | All four `planning` tools |
| `supplier-evidence` | `order_status`, `read_messages`, `check_claim` |
| `engineering` | `operation_shortages`, `find_alternates` |

A caller does not see a tool it was not granted, and a call to one is refused. With no grant, a caller has no tools.

- **Agent:** it runs the servers in its own process, and connects once for each planner or subagent with that caller's grants.
- **HTTP:** the caller's token decides. A request without a valid token gets a 401 response.

The servers do not offer the stdio transport, because the MCP library skips these checks there.

## Run a server over HTTP

1. In `.env`, set a token for each caller you want to allow. Use a different random value for each one:

   ```bash
   LINEAGEOPS_TOKEN_PLANNER=
   LINEAGEOPS_TOKEN_SUPPLIER_EVIDENCE=
   LINEAGEOPS_TOKEN_ENGINEERING=
   ```

   To make a value, run `python -c "import secrets; print(secrets.token_urlsafe(32))"`.

2. Start the server:

   ```bash
   uv run python -m lineageops.servers planning
   ```

3. Connect a client to `http://127.0.0.1:8101/mcp` and send the token as a bearer token.

`LINEAGEOPS_SEED` and `LINEAGEOPS_DAY` choose the scenario and the day, as they do for [the agent](agent.md).

## Limits

- Tokens are fixed values in a settings file, with no expiry. That suits a local demonstration, not production.
- The server accepts connections only from the same machine, because the traffic is not encrypted.
- The agent does not connect over HTTP yet.
- LangChain's MCP support is in beta, so an update may need changes here.
