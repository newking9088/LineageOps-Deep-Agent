# Changelog

Changes you would notice as someone who runs this project. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Fixed

- A question spends less time in code: `outlook` plans one case instead of 14, and alternate lookups share one plan.
- The audit log records the token count and model version of the final model call.

## [0.2.0] - 2026-12-31

Stand-in business systems, approval, and an audit log, on invented data. The agent's list of coming stops is now the one that reading every supplier message gives: 84.8% recall on 10 held-out scenarios, against 74.6% for planning data alone. That figure comes from the code that writes the list. The agent as a whole was not run live on those scenarios in this form. See `docs/agent-comparison.md`.

### Changed

- The agent's list of what may stop comes from code that reads every supplier message and replans. New tools `list_messages` and `outlook` serve it, for material managers only. The first question about a scenario reads every message, which costs a few cents.
- The agent has no subagents. Code looks up the shortages, orders, messages, and alternates first, and one model reads them and explains.

### Added

- A comparison of planning data, one extraction pass, one agent, and the planner with subagents, with failures, cost, and latency. Neither of the two agents first measured did better than planning data alone. See [the results](docs/agent-comparison.md).
- An audit log of every question, model call, tool call, answer, and approval, with who asked and through which program. `python -m lineageops.audit` shows it.
- The agent can propose using an alternate part or expediting an order. Nothing is recorded until a person with the right role approves it.
- MCP servers for planning, engineering, and message data, in their own folder so that other programs can use them. Each one checks the person and the program on every call, and can read only its own tables and columns.
- A catalog that lists the servers through the MCP registry's API.
- A local sign-in modeled on Microsoft Entra ID, with made-up people and no password. Set `LINEAGEOPS_SIGN_IN=local` to use it. It was not tested against Entra ID.
- An example report that uses the servers without a model or any of the agent's code.
- A page that maps each local part to its version in a company.

### Fixed

- Every model call is now charged to the spending cap. Summarization of long histories is turned off, and a model from a provider other than OpenAI is refused.
- A split delivery or a named week can be simulated, and every operation that changes is shown with its values before and after. A checked split claim returns both parts.
- An empty list of alternates says why, a shortage window of no days is an error, and a vague delay no longer erases a stated date in the comparison.
- A supplier claim is rejected when its date is negated, or its quote does not say what the claim says. A checked claim states that only the words were matched.
- The agent's answer is checked against what its tools returned. Findings that no tool shows are listed apart, and an empty or cut-off run says it is incomplete.
- Approval reads the records again, the agent stops if a server uses another scenario or day, and the model's reason is shown as one line of printable text.
- Calls to signed-in servers have a deadline, answers list the calls that failed, a tool name offered twice stops the start, and errors say how to resume a saved run.
- The audit log records the run and call ID on both sides of a tool call, the time taken, and model attempts. Agent runs can be exported to OpenTelemetry without message text.
- Operations that are already blocked are listed as overdue, ahead of upcoming shortages. Their orders can be proposed for expediting.
- Orders that are overdue are flagged, with the on-time operations that rely on them.
- Stock committed by an approved action is no longer offered as spare, and covered shortages and orders are marked.
- A run has limits on model calls, tool calls, and time.
- Many tool calls at once no longer fail a run because the audit log is busy.

## [0.1.0] - 2026-12-31

The first release. On invented data, reading supplier messages gave about 9 more days of warning than planning data alone, at a 15% false-alert target. The method, the limits, and the errors found along the way are in `docs/comparison.md`.

### Added

- A generator for an invented assembly line, its supplier messages, and a separate answer key.
- A calculation of which operations cannot start, and which approved substitutes with spare stock could cover them.
- A forecast of when an order will arrive, with a range, and a command that scores it. It gives no date when nothing supports one.
- Claim extraction from supplier messages, with a check against the quoted text and a spending cap that holds across overlapping runs.
- A command that replays scenarios and compares warnings with and without supplier messages.
- An early preview of an agent with two subagents that recommends which part to chase, which you can open in LangSmith Studio. It has not been compared with the baselines.
- LangSmith tracing with common personal data masked, and optional OpenTelemetry traces, metrics, and logs.
- A proposal and the rules for judging results.
- An MIT license, issue and pull request templates, CI, a release workflow, and a contributing guide.
