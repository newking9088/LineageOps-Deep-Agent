# Let the planning and engineering servers read approved actions

Status: accepted, December 31, 2026

## Context

The agent records approved actions in its own file. The servers did not read it, so they offered committed alternate stock as spare and showed covered shortages with no mark.

## Options

| Option | Result |
|---|---|
| The agent edits tool results | Other programs that use the servers would still see the old answer |
| Recording an action changes the planning records | It would claim that stock moved or an order changed, which did not happen |
| **The servers read the approved actions** | Chosen |

## Decision

The planning and engineering servers read the actions file on each call, read-only, and only the action itself. Engineering subtracts committed stock. Planning marks a covered line without naming the alternate, since a buyer may not see alternates.

## Consequences

- The servers and the agent must share the file. In a company this would be a service that records actions.
- The planned shortages do not change, because nothing was ordered and no stock moved.
