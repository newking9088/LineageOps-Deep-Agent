# Shared MCP servers

Each folder here is one server that stands in for a business system with its own owner. The agent in this project is one user of them. Other programs can use them without any of the agent's code.

| Server | Stands in for |
|---|---|
| [`planning`](planning/README.md) | The planning system |
| [`engineering`](engineering/README.md) | Engineering records |
| [`messages`](messages/README.md) | The supplier inbox |

| File | What it holds |
|---|---|
| `<server>/server.json` | What the server is and where to reach it, in the [MCP registry format](https://modelcontextprotocol.io/registry/about) |
| `<server>/server.py` | Its tools |
| `access.json` | Which caller may use which tool |
| `database.py` | Which tables and columns each server may read |
| `catalog.py` | The list of servers, for programs that look for one |
| `common.py` | The permission check and startup that all servers share |
| [`.mcp.json`](../.mcp.json) | Settings for an MCP client that opens this project |

## Add a server

1. Create a folder with `__init__.py`, `server.py`, `server.json`, and `README.md`. In `server.py`, `READER` is the class that looks things up, and `tools(desk)` returns the tool functions.
2. Give it a free port in `server.json`.
3. In `database.py`, grant it the tables and columns it needs.
4. In `access.json`, add its tools to the callers that need them. Without this, nobody can use them.
5. Add it to `.mcp.json`. The catalog finds it by its `server.json`.
6. Run `uv run python -m unittest tests.test_servers tests.test_database`.

## Limits

- The servers look things up with the classes in `lineageops.desk`, so they are not separate packages yet.
- The agent also runs them in its own process, not over HTTP. See [how the servers work](../docs/servers.md).
