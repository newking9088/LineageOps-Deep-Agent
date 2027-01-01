# Look up the fixed things in code, and drop both subagents

Status: accepted, December 31, 2026

## Context

Most of the planner's steps happened for every question, and the `engineering` subagent wrapped two lookups. The [comparison](../agent-comparison.md) found that the planner with subagents cost about 1.6 times as much as one agent with the same tools, took longer, ended with no answer more often, and listed fewer of the coming stops.

## Options

| Option | Result |
|---|---|
| Keep both subagents | The comparison shows no benefit from either |
| One agent that decides what to look up | Cheaper than the planner, and still spends model turns on steps that never change |
| **Code looks up, then one agent reads and explains** | Chosen |
| Extract every message and replan in code, then explain | The extraction pass did best in the comparison. It needs a different design for access to messages, and is left for later |

## Decision

Before the model's first turn, code calls the tools as the signed-in person: the shortages, the earliest 10 short lines, their orders and messages, and approved alternates. The agent has the same tools for anything else. It has no subagents.

## Consequences

- Neither subagent stays.
- The lookups are logged like any call, and failed ones are listed in the answer.
- Each question sends more text to the model at once.
- The agent still reads messages only for orders behind shortages that the planning system shows, so this does not fix what it misses early.
- Measured afterward on the same seeds, the new agent listed 68.4% of coming stops, against 50.6% for one agent and 37.7% for the planner before. It cost less and failed less often. It still did not beat planning data alone, at 74.6%. See [the comparison](../agent-comparison.md#after-the-redesign).
