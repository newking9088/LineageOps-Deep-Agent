# Audit log

The log answers who asked, what the agent looked up, which model answered, and who approved an action. It is one file, `data/audit.sqlite3`, which Git ignores.

## Read it

```bash
uv run python -m lineageops.audit
```

This shows the newest 50 events. Use `--last 200` for more, `--run <thread>` for one run, and `--json` for every field.

## What is logged

| Event | Written by | Holds |
|---|---|---|
| `question` | The agent, and each subagent when it gets a task | The full text and the project's version |
| `model` | The agent and each subagent | The model asked for, the version that the provider reports, token counts, and which tools the model called |
| `tool` | The agent or subagent that called it | The tool, its inputs, and `ok`, `error`, or `waiting for a person` |
| `tool` | The server that ran it | The same call as the server saw it, and `ok`, `refused`, or `failed` |
| `answer` | The agent and each subagent | The full text, or `empty`. `incomplete` when the planner had no checked answer |
| `proposal` | The approval code | The exact action, the agent's reason, and the version of the records |
| `decision` | The approval code | The exact action, and `recorded`, `rejected`, or `refused` with the reason |

Each event also has the time, the person's or program's permanent ID, the program they came through, and the run. The ID says so if [nobody signed in](servers.md#two-ways-to-run).

A tool call by the agent appears twice, once from each side. The server's event does not depend on what the agent says about itself.

## What code enforces

- **No event, no result.** If an event cannot be written, a server keeps back its result, the agent stops, and an approval records nothing.
- **Events are final.** The database refuses to change or delete one.
- **Results are not copied.** An event holds a digest of the result, a fingerprint that shows whether two results are equal. A server's event also names the scenario, the version of the records, and a digest of the approved actions, so a change in any of them is visible. Supplier messages stay in their own server.

## Limits

- Questions, tool inputs, and answers are kept in full, up to 20,000 characters. They can hold personal data if someone types it, and an answer can quote a supplier.
- Someone who controls the computer can replace the file. A company would send events to a system that the agent's owners cannot change.
- A server's event has no run name, because the agent does not send it one. Match the two sides by time, person, tool, and inputs.
- A request with no valid token is refused before it names a tool, so it is not logged here.
- An event is written before an approved action is saved. After a crash between the two, the log can hold a decision that was not saved. Repeating the decision logs it again.
- A failed model call that is tried again is one event. The spending record counts each attempt.
- Nothing deletes old events.
