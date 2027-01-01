# Proposal: line-stop early warning

The structure follows the eight questions of the [Heilmeier Catechism](https://www.darpa.mil/about/heilmeier-catechism), which DARPA uses to judge research programs. This is a personal project, not a submission to any agency.

## What are you trying to do?

Warn a material manager which assembly operation will be blocked first because a part is late, early enough to do something about it.

A **stop** is the earliest scheduled assembly operation that cannot start because there is not enough usable material, with the production sequence held fixed. Usable means on hand or received, not reserved for other work, not held for inspection, and the right revision for that unit. See [How results are judged](evaluation.md).

## How is it done today, and what are the limits?

Planning systems net supply against demand and list exceptions. Buyers chase suppliers and read their messages. Commercial platforms already do more: Palantir [describes](https://www.palantir.com/assets/xrfr7uokpv1b/4rM2L8TANQGcPsLKOzdMJ0/6795f2b89327a87361743319836f0c42/AIPCon_Mar_-24_-_Bootcamp_One-Pager_-_Beyond_Meat.pdf) finding purchase order delays in vendor email and recommending inventory reallocations. That is the vendor's own account.

The limit this project addresses is evidence. My research found no open test, with data and code anyone can rerun, that shows how much reading those messages helps, or whether several agents do it better than one extraction step.

The problem is large. GAO reported more than 4,000 parts shortages in the final stage of F-35 production in February 2025, twice the historical average ([GAO-25-107632](https://files.gao.gov/reports/GAO-25-107632/index.html)). Delivery dates for the first ten Virginia-class Block V submarines slipped by an average of about three years, with workforce, late material, and shipyard infrastructure among the causes ([GAO-27-109418](https://www.gao.gov/assets/gao-27-109418.pdf)).

## What is new in the approach, and why could it succeed?

- Four approaches run on the same planning engine, so a difference comes from the information or the method, not from better arithmetic.
- Scenarios replay in time order. Each approach sees only what was known at that moment.
- Every claim taken from a message keeps the text it came from, and tests check that the text supports it.
- Calculations are code. A model reads messages and investigates.
- A person approves every action, and code enforces it.

It could succeed because the arithmetic is well defined and the open part, reading messages, is something language models can be tested on. It could also fail: a single extraction step may do as well as any agent. That result would be published.

## Who cares, and what difference will it make?

- A material manager gets a ranked list with the evidence and the last date each option still works.
- A buyer sees which supplier statement drives a warning.
- An engineering lead sees which recommendations need an engineer's decision.
- Someone deciding whether to use agents gets a measured comparison with its cost.

## What are the risks?

| Risk | What limits it |
|---|---|
| One author writes the data, the answer key, and the grader, so a good score may mean the system learned the generator | Held-out scenario families and message templates, hand-worked cases, and publishing the generator |
| Made-up data does not match real factories | State it with every result and claim no savings |
| A model reads a message wrongly | Keep what the supplier said apart from what the system infers, and test citations |
| A message contains instructions aimed at the model | Treat messages as data and test for it |
| An action runs without approval or runs twice | Enforce approval and unique actions outside the model |
| The work touches controlled or proprietary information | Invented commercial product, no military program, no employer data |

## How much will it cost?

The cost is model API spend. Building and testing `v0.1.0` used about $2.50, and the total through `v0.2.0` is about $4.90, both estimated from token counts and list prices. Each run records its spend, a configured cap limits it, and each release reports the total.

## How long will it take?

Effort is not estimated yet. Each release depends on the one before it.

| Release | Content | Depends on |
|---|---|---|
| `v0.1.0` | Data generator, planning engine, forecast, claim extraction, two baselines, replay, and an early preview of the agent | [The evaluation rules](evaluation.md) |
| `v0.2.0` | Stand-in business systems over the Model Context Protocol (MCP), agents, approval, audit log | `v0.1.0` results |
| `v0.3.0` | Full comparison and published failures | `v0.2.0` |

## What are the mid-term and final exams?

**Mid-term (`v0.1.0`):** the planning engine matches hand-worked cases, and the structured-data baseline and the extraction baseline are compared on held-out scenarios, with cost.

**Final (`v0.3.0`):** all four approaches are reported on held-out scenarios, with failures. No write happens without a matching approval, which code enforces. Model errors are reported as failures observed in a stated number of tests.

## How it is meant to be built

| Part | Job |
|---|---|
| Planning engine | Netting, allocation, effect on every unit, ranking |
| Forecast | Receipt date with a range, and a fallback for suppliers with little history |
| Claim extraction | Source text, part and order, time, quantity, what the date means, uncertainty |
| MCP servers | Stand-ins for planning, engineering, and supplier messages |
| Agents | A [LangChain Deep Agents](https://docs.langchain.com/oss/python/deepagents/overview) planner with subagents, each limited to the tools it needs. [Decision record 0006](decisions/0006-gather-in-code.md) later dropped the subagents |
| Approval | Bound to the exact action and data version, rechecked before the write |
