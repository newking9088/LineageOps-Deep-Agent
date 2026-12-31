# From a laptop to a large manufacturer

This project runs on one computer, on invented data. It is laid out as it would be in a large manufacturer, where planning, engineering, and supplier data have different owners and many users. Each local part stands in for a company service.

Nothing here was deployed to a cloud or tested against Microsoft Entra ID. The sign-in is modeled on Entra ID's public documentation.

## The idea

An agent that holds its own copy of the data and its own permissions serves one team. The next team starts again. Here, each business system is a shared server with an owner, a catalog lists the servers, and the agent is one program among several that use them.

```mermaid
flowchart LR
    person([Person]) -->|signs in| cli[Command line]
    cli --> agent[Agent]
    report[Buyer report<br/>another team's program]
    client[Any MCP client]
    issuer[Sign-in service]
    catalog[Catalog]
    subgraph servers[Shared MCP servers]
        planning[Planning]
        engineering[Engineering]
        messages[Supplier messages]
    end
    data[(Company data)]
    agent & report & client -->|1. find a server| catalog
    agent & report & client -->|2. get a token| issuer
    agent & report & client -->|3. call a tool| servers
    servers -->|check keys| issuer
    servers -->|own tables only| data
```

[`buyer_report.py`](../examples/buyer_report.py) shows the point. It prints the late orders a buyer should chase, with no model and none of the agent's code. The planning server did not change for it. It needed an entry in the directory and one in `access.json`.

## What each part becomes

| Job | On a laptop | In a company, with Azure as the example |
|---|---|---|
| List the servers | [`catalog.py`](../mcp_servers/catalog.py) | [Azure API Center](https://learn.microsoft.com/en-us/azure/api-center/register-discover-mcp-server), which offers an MCP registry endpoint |
| Enforce shared policies | Nothing. Each server checks its own calls | [Azure API Management](https://learn.microsoft.com/en-us/azure/api-management/mcp-server-overview) in front. The servers still check |
| Sign people and programs in | [`issuer.py`](../mcp_servers/issuer.py) and the made-up people in [`directory.toml`](../mcp_servers/directory.toml) | Microsoft Entra ID, with app registrations |
| Decide who may use a tool | [`access.json`](../mcp_servers/access.json) | App roles and delegated scopes, and each server's list of programs |
| Limit what a server can read | SQLite permissions for each server | A database account for each server |
| Run the servers | One command | Containers, run by the team that owns each system |
| Hold the data | An invented scenario | The planning, engineering, and supplier systems |
| Approve and record actions | [A local file](approval.md). The audit log is [issue 7](../../../issues/7) | A company database and security monitoring |

To move, a company would replace the sign-in address and keys, the directory, the catalog address, and the class that each server reads data with. The permission rule and the tools could stay.

## Who may use a tool

A tool runs for a person only when all three are true:

1. The **program** may use the tool for people.
2. The **token** names the tool as one of its scopes.
3. The **person** has a role that allows it.

So a buyer who uses the agent cannot read supplier messages, although the agent can read them for a material manager. A program with no person, such as the buyer report, needs its own permission and its own role.

The agent never sends a person's sign-in to a server. It exchanges it for a token that works on one server only, through the [on-behalf-of flow](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-on-behalf-of-flow). [How the servers work](servers.md) has the details.

The servers see the agent as one program. They cannot tell the planner from its subagents, so limits on each subagent are the agent's own.

## When a change takes effect

| Change | Takes effect |
|---|---|
| New signing key | When a server first sees a token that names it. A server asks for keys at most every 30 seconds |
| Leaked key removed | Within an hour, because a server keeps the keys it knows that long. Restart the servers to apply it at once |
| Role or person removed | When their tokens expire: one hour here, and [60 to 90 minutes by default](https://learn.microsoft.com/en-us/entra/identity-platform/configurable-token-lifetimes) in Entra ID, or longer for some clients |

For a planned key change, publish the new key first. Remove the old one after its last token has expired.

## Why this direction

- The [Department of War's AI strategy](https://www.afacpo.com/mpm/wp-content/uploads/2026/01/ARTIFICIAL-INTELLIGENCE-STRATEGY-FOR-THE-DEPARTMENT-OF-WAR.pdf) tells its own departments to maintain "federated data catalogs exposing their system interfaces, data assets, and access mechanisms". It covers the department's data and is not a rule for contractors.
- The Defense Intelligence Agency's chief AI officer spoke of MCP as a coming way to reach intelligence data, and said that irreversible work always has a human in the loop, [DefenseScoop reported](https://defensescoop.com/2026/08/13/dia-artificial-intelligence-agent-to-agents/).
- The National Security Agency's MCP guidance asks for least privilege, separation by trust level, and activity logs, according to [Reed Smith's summary](https://www.reedsmith.com/our-insights/blogs/viewpoints/102mvg9/nsa-publishes-security-guidance-on-designing-ai-systems-with-model-context-protoc/). The original was not read for this page.
- The public MCP registry [does not support private servers](https://modelcontextprotocol.io/registry/about) and recommends hosting your own. The catalog here follows the registry's API for that reason.

None of these shows that a manufacturer works this way today.

## Limits

- **No real security.** The local sign-in asks for no password, and traffic is not encrypted. Whoever controls the computer controls everything.
- **Entra ID may differ.** Tokens here have the claims that Microsoft documents, but no real token was compared with them.
- **Azure may not fit.** Microsoft's [API Center overview](https://learn.microsoft.com/en-us/azure/api-center/overview) lists no US Government region. For Container Apps in Azure Government, its [compliance table](https://learn.microsoft.com/en-us/azure/azure-government/compliance/azure-services-in-fedramp-auditscope) marks FedRAMP High and Impact Level 2, not levels 4 to 6. Both were read on December 31, 2026. A regulated company must check for itself.
- **MCP does not improve the warnings.** It changes who can use the data, and how that is controlled.
