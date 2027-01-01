# LineageOps

Parts shortages are a critical problem in defense manufacturing. In February 2025, the final stage of F-35 production had more than 4,000 of them, twice the historical average ([GAO-25-107632](https://files.gao.gov/reports/GAO-25-107632/index.html)).

LineageOps is an early warning for parts shortages on an assembly line. It is meant to find the first operation a late part will block, show the evidence, propose a recovery action, and wait for a person to approve it. It is a personal project that runs on made-up data for a commercial product.

The [data generator](docs/data.md), the [shortage calculation](docs/planning.md), the [arrival forecast](docs/forecast.md), [claim extraction](docs/claims.md), a [comparison with and without messages](docs/comparison.md), the [MCP servers](docs/servers.md) that hold the data, and an early preview of an [agent](docs/agent.md) that acts only with [a person's approval](docs/approval.md) are built. In a [comparison](docs/agent-comparison.md), reading supplier messages in code found more coming stops than planning data alone. The [open issues](../../issues) list the rest of the plan.

## The problem

One late part can block an assembly operation. A material manager has many open parts and must choose which to chase today. A supplier message can show a slip before the date in the planning system changes.

## Background

Shortages also affect shipbuilding. The Government Accountability Office (GAO) reported that delivery dates for the first ten Virginia-class Block V submarines had slipped by an average of about three years, and late material was one of several causes ([GAO-27-109418](https://www.gao.gov/assets/gao-27-109418.pdf)).

These figures show that shortages matter. They do not show that this project solves them.

## How it is meant to work

1. Code computes which operations will be short, and what each change does to every unit.
2. A model extracts claims from supplier messages.
3. An agent investigates and drafts a recommendation.
4. A person approves, edits, or rejects it.

## Why it matters

The project tests one question: does evidence in supplier messages improve warning time and recovery decisions, and does splitting the work among several agents add enough to justify its cost?

Finding delays in vendor email is not new. Palantir [describes it for a food producer](https://www.palantir.com/assets/xrfr7uokpv1b/4rM2L8TANQGcPsLKOzdMJ0/6795f2b89327a87361743319836f0c42/AIPCon_Mar_-24_-_Bootcamp_One-Pager_-_Beyond_Meat.pdf), in its own account. LineageOps aims to be an open test that anyone can rerun. If the agents do not beat a simpler approach, the results will say so.

## Limits

- All data is made up. The project claims no savings.
- It connects to no real business system.
- It uses no military product, program, or employer data.
- It is a personal project and speaks for no agency or company.

## Run it

You need [uv](https://docs.astral.sh/uv/) and Python 3.11 to 3.13. The first two steps need no account, no key, and no settings file.

1. Start the local sign-in service, the server catalog, and the three data servers. Leave them running:

   ```bash
   uv run python -m mcp_servers
   ```

2. In another terminal, print the orders to chase this week. This program signs in as itself and uses no model:

   ```bash
   uv run python examples/buyer_report.py
   ```

   ```text
   Late for the line: overdue, or due within 7 days of 2027-04-26
   PO-00966 from S20: 4 of LO-1161 short, needed 2027-04-14, expected 2027-05-02
   PO-00876 from S12: 1 of LO-1146 short, needed 2027-04-15, expected 2027-05-03
   ...
   ```

3. To ask the agent, put `OPENAI_API_KEY` in a `.env` file. Each question calls a paid API:

   ```bash
   uv run python -m lineageops.agent "What should I chase first today, and why?"
   ```

More to try: [the agent in Studio](docs/agent.md#open-it-in-langsmith-studio), [approving an action](docs/approval.md), and [the comparison with and without messages](docs/comparison.md#run-it), which runs without a key in about 90 seconds.

## Data

Use only public or made-up data.

## More

- [Proposal](docs/proposal.md)
- [Data](docs/data.md)
- [How shortages are worked out](docs/planning.md)
- [Arrival forecast](docs/forecast.md)
- [Claims from supplier messages](docs/claims.md)
- [Planning data against message reading](docs/comparison.md)
- [All four approaches compared](docs/agent-comparison.md)
- [OpenTelemetry and LangSmith](docs/opentelemetry.md)
- [The agent, and how to open it in Studio](docs/agent.md)
- [Approving a recovery action](docs/approval.md)
- [Audit log](docs/audit.md)
- [MCP servers, permissions, and sign-in](docs/servers.md)
- [From a laptop to a large manufacturer](docs/architecture.md)
- [How results are judged](docs/evaluation.md)
- [Contributing](CONTRIBUTING.md)
- [How I run this repository](docs/how-i-work.md)
- [Changelog](CHANGELOG.md)
- [Security policy](SECURITY.md)

## License

[MIT](LICENSE)
