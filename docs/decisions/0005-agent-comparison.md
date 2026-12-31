# Compare the four approaches on a short list of coming stops

Status: accepted, December 31, 2026

## Context

[How results are judged](../evaluation.md) compares planning data, one extraction pass, one agent, and a planner with subagents. The first two give every operation a risk, so their alerts can be matched at one false-alert rate. An agent answers a question and names a few operations. It has no threshold to tune, and asking it about every operation on every day would cost more than the project's budget.

## Decision

- On sampled decision days, each approach lists up to 10 operations that need their parts within 60 days and that it expects to stop, earliest first. All four are scored from these lists.
- The two baselines rank by need date, then risk, above a threshold. Each threshold is the one that gives a 15% false-alert rate on development seeds 101 to 110. It is set before the held-out run and not changed after it.
- The held-out run uses seeds 301 to 310, which no earlier run or fix has used.
- Four decision days are sampled, spread evenly over each build. The number was chosen from the cost of a pilot on development seed 101, before the held-out run.
- The thresholds that resulted are 0.75 for planning data and 1.0 for the extraction pass.
- Each agent runs twice. The extraction pass reads each message once, since its spread between readings was small in [the earlier comparison](../comparison.md).
- One agent gets every read tool and the planner's instructions, with the same limits as the planner. The planner keeps its subagents.
- A finding counts only if it passes the check that the product applies to the planner's answer.

## Measures

| Measure | Meaning here |
|---|---|
| Precision | Share of listed operations that did stop. One minus this is the false-alert rate of the list |
| Recall | Listed stops out of those coming, counting at most 10 for each day |
| Top-priority accuracy | Whether the first item is a stop with the earliest need date |
| Missed stops | Share of coming stops that no list named |
| Lead days | Days from the first list that named a stop to its need date |
| Supported claims | Share of an agent's findings that a tool result shows |
| Latency and cost | Time and estimated model spend for each list |

## Consequences

- Lead days are not compared at a matched false-alert rate, and they come in steps as large as the gap between sampled days.
- Feasible recommendations are not measured. The agents are not asked to propose actions.
- An agent sees only the messages for orders that it looks up. The extraction pass reads every message. This is a property of the design being measured.
