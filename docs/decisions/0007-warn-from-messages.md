# Read every message in code, and warn from what it states

Status: accepted, December 31, 2026

## Context

The agent read messages only for orders behind shortages that the planning system already showed. In the [comparison](../agent-comparison.md) it listed nothing on the first sampled day. The extraction pass, which reads every message and replans, did better than every other approach.

## Options

| Option | Result |
|---|---|
| Let the model search messages | Spends model turns, and the model still chooses what to miss |
| The messages server takes claims from its own text | A data server would need a model key, and the planning tables to replan |
| **Code reads and extracts, and the planning server replans** | Chosen |

## Decision

- The messages server has `list_messages`, and the planning server has `outlook`.
- Code takes claims from every message with the existing extractor and its check, and sends them to `outlook` without supplier text. The server takes each message's order and date from its own records.
- `outlook` lists an operation if it is short even when every open delivery goes as well as any in the history.
- Code writes that list into the answer. The model explains it.
- Only a person who may read messages may use either tool. The model is offered neither.

## Consequences

- Stops that show only in messages are found before the model's first turn.
- The first question about a scenario reads every message, which costs a few cents. Readings are saved.
- A wrong or planted message can change what is listed for its own order, if its words pass the check.
- The planning server accepts claims from its caller. They change only the answer to that call, as `what_if_arrival` does.
- The list is the extraction pass's list, so the model adds explanation and no accuracy to it.
