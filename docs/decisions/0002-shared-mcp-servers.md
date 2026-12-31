# Share the data through MCP servers with their own access checks

Status: accepted, December 31, 2026

## Context

The agent needs planning, engineering, and supplier data. In a large manufacturer, each has its own owner and many users. The project should show how an agent would fit there, and still run on a laptop with no account.

## Options

| Option | Result |
|---|---|
| Plain functions inside the agent | Least code. No other program can use them, and the agent checks itself |
| MCP servers inside the agent's package | A standard interface, but still private to one agent |
| **Shared MCP servers with a catalog and sign-in** | Chosen |

For sign-in:

| Option | Result |
|---|---|
| A fixed token for each program | Shows no person and never expires |
| A real Microsoft Entra ID tenant | Closest to a company. Everyone who runs the project would need an account |
| **A local sign-in modeled on Entra ID** | Chosen |

## Decision

Keep each server in its own folder with an owner, a description, and its own data permissions. List them in a catalog that follows the MCP registry's API. Check the person and the program on every call.

By default nobody signs in, and the agent runs the servers in its own process under the same rules. That keeps Studio and the tests simple.

## Consequences

- Another program can use the servers without the agent's code. The buyer report does.
- There is more code than plain functions need, and more to start.
- The sign-in was not tested against Entra ID.
- The servers cannot tell the agent's subagents apart. The agent limits those itself.
- The forecasts and warnings do not change.

[The architecture page](../architecture.md) maps each part to its company version.
