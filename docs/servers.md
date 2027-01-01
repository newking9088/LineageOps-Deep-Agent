# MCP servers

Three servers stand in for business systems that different teams would own. They are in [`mcp_servers`](../mcp_servers/README.md), apart from the agent, so that other programs can use them. They speak the [Model Context Protocol](https://modelcontextprotocol.io/) (MCP), so any MCP client can use them. All data is invented, and no tool changes a record.

| Server | Port | Tools |
|---|---|---|
| `planning` | 8101 | `list_shortages`, `operation_shortages`, `order_status`, `what_if_arrival`, `outlook` |
| `engineering` | 8102 | `find_alternates` |
| `messages` | 8103 | `read_messages`, `check_claim`, `list_messages` |

## Permissions

Each server checks every call itself, whatever the agent does. [`access.json`](../mcp_servers/access.json) holds the rules, and [`directory.toml`](../mcp_servers/directory.toml) holds the made-up people and programs.

| Caller | Tools |
|---|---|
| `material-manager`, through the agent or another MCP client | All nine |
| `buyer`, through the agent or another MCP client | `list_shortages`, `operation_shortages`, `order_status` |
| The buyer report, with no person | `list_shortages`, `order_status` |
| Anyone else | None |

For a person, the program, the token's scopes, and the person's role must all allow the tool. For a program alone, the program and its own role must. A caller does not see a tool it may not use, and a call to one is refused.

The servers do not offer the stdio transport, because the MCP library skips these checks there.

## Two ways to run

`LINEAGEOPS_SIGN_IN` in `.env` chooses how the agent reaches the servers:

| Value | What happens |
|---|---|
| `none` (default) | The agent runs the servers in its own process. Nobody signs in. The same rules apply to the made-up person in `LINEAGEOPS_PERSON` |
| `local` | A made-up person signs in, and the agent uses the servers over HTTP. If the sign-in, the catalog, a server, or a token is missing, the agent stops. Studio does not support this value |

## What each server can read

One SQLite file stands in for the company's systems. Each server opens it with its own permissions, which `GRANTS` in [`database.py`](../mcp_servers/database.py) lists by table and column:

| Server | Can read | Cannot read |
|---|---|---|
| `planning` | Orders, promises, receipts, holds, stock, reservations, the build plan, past deliveries, and the ID, order, and date of each message | Message text, approved alternates |
| `engineering` | Approved alternates, and the planning tables that show what stock is spare | Messages, past deliveries |
| `messages` | Messages and orders | Stock, the build plan, approved alternates |

The planning and engineering servers also read the [approved actions](approval.md), without who approved them. Planning shows only that an alternate was approved, not which one.

A mistake in a planning tool therefore cannot show message text. The file is also opened read-only, so no server can write.

The file is written to `data/company/` the first time a scenario is used. The answer key is never in it.

## Run everything with a sign-in

1. Start the sign-in service, the catalog, and all three servers. This needs no account and no `.env` file:

   ```bash
   uv run python -m mcp_servers
   ```

2. In another terminal, run the buyer report. It uses no model and costs nothing:

   ```bash
   uv run python examples/buyer_report.py
   ```

3. To ask the agent, set `LINEAGEOPS_SIGN_IN=local` in `.env`. This calls a paid API:

   ```bash
   uv run python -m lineageops.agent "What should I chase first today?"
   ```

   A page opens in your browser. Choose a made-up person. To skip the page, add `--as buyer` or `--as material-manager`.

To start only some of the servers, add their names to the first command. The agent needs all three. `LINEAGEOPS_SEED` and `LINEAGEOPS_DAY` choose the scenario and the day.

## How the sign-in works

The [local sign-in service](../mcp_servers/issuer.py) follows the flows, paths, and token claims that Microsoft documents for Entra ID. It was not tested against Entra ID.

1. The command line signs a person in, with an authorization code and PKCE. The token it gets is for the agent.
2. The agent exchanges that token for one token per server, on behalf of the person.
3. Each server checks the token's signature, issuer, tenant, audience, and expiry. A token for another server gets a 401 response. Then the server applies the permission rule for each tool.

A program with no person, such as the buyer report, gets a token with its own secret (client credentials).

| Claim | Meaning | Check |
|---|---|---|
| `iss`, `exp`, signature | Who issued the token, and until when | The local service, and not expired |
| `aud` | The server it is for | This server |
| `tid` | The tenant, which is the company's directory | The one in `directory.toml` |
| `azp` | The program | May use the tool |
| `scp` | What the program may do for a person | Includes the tool |
| `roles` | The person's roles, or the program's if it has no person | One of them allows the tool |
| `idtyp` | `app` when there is no person | Decides which rule applies |
| `oid` | The permanent ID of the person or program | Written to the [audit log](audit.md) with `tid`, never a name or email address |

Tokens last an hour. The service makes new keys and program secrets each time it starts, and writes the secrets to `data/sign-in/`, which Git ignores.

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

A name contains a slash, so encode it: `example.lineageops%2Fplanning`. The catalog needs no token, holds no secret, and cannot be changed over HTTP. With `LINEAGEOPS_SIGN_IN=local`, the agent and the buyer report find the servers here. The agent uses only the servers it already knows by name, and only addresses on this computer.

## Use them from an MCP client

[`.mcp.json`](../.mcp.json) lists the servers for clients that read that file. It holds the names of the token variables and never a token.

1. Start the servers.
2. Start your client through the command below, with your client's command in place of `<client>`. It signs a made-up person in, and gives the client a token for each server:

   ```bash
   uv run python -m lineageops.sign_in --as material-manager -- <client>
   ```

- The tokens last an hour. To renew them, start the client again.
- The client may ask you to approve the servers. Check the addresses before you do.
- Keep your personal servers in the client's own settings, not in this file.

Each server also publishes where to sign in and which scopes it has, as the MCP specification describes. That does not remove step 2, because a client must first be registered with the sign-in service, and the local one registers no new programs.

## Limits

- The sign-in asks for no password. It shows the design and protects nothing.
- The servers accept connections only from the same computer, because the traffic is not encrypted.
- The programs' secrets are plain text files in `data/sign-in/`. A company would keep them in a secret store.
- With `none`, the rules apply but nobody has proved who they are.
- SQLite has no accounts, so our own code sets each server's permissions. That shows the design and catches mistakes. It does not stop someone who controls the computer.
- [Recovery actions](approval.md) are not on a server. The agent records them itself.
- LangChain's MCP support is in beta, so an update may need changes here.

[The architecture page](architecture.md) shows what each part would become in a company.
