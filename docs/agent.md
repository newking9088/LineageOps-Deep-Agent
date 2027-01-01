# The agent

The agent is an early preview. In a [comparison of all four approaches](agent-comparison.md), it listed fewer coming stops than planning data alone, and it often ran out of output before answering.

The agent answers questions such as "What should I chase first today?" from the planning records and supplier messages of one invented scenario. It looks things up and recommends. If you ask it to act, it can propose a recovery action, which is recorded only [if a person approves it](approval.md).

## Who does what

| Agent | Job | Tools |
|---|---|---|
| Planner | Finds the shortage to chase first and writes the answer | `list_shortages`, `operation_shortages`, `order_status`, `what_if_arrival`, `task`, `propose_alternate`, `propose_expedite` |
| `supplier-evidence` | Reports what suppliers said | `order_status`, `read_messages`, `check_claim` |
| `engineering` | Looks for approved alternates | `operation_shortages`, `find_alternates` |

`task` is how the planner hands work to the other two. Dates, shortages, and effects on other units are calculated in code. `check_claim` accepts a claim only if the message's own words state its date and quantity.

## Limits enforced in code

- **Tools:** Deep Agents adds file tools and a general-purpose subagent by default. The subagent is turned off. Each agent is offered only the tools above, and a call to any other tool is refused. The [MCP servers](servers.md) that hold the tools also check each call, by person and program. They cannot tell the planner from its subagents. If the person may not use a tool, the agents are told so, and are asked to say that instead of "nothing was found".
- **Answer:** the planner fills in [a fixed form](../src/lineageops/grounding.py). A finding is kept only if one tool result shows all its values together, and code writes the factual lines. The recommendation is the model's own words and is marked as not checked. Orders, parts, message IDs, and ISO dates named there that no tool returned are listed. A run that ends without a checked answer, or is cut off, is reported as incomplete. Calls that failed or were refused are listed as missing evidence.
- **Failures:** with sign-in on, a call to a server is given 30 seconds. Two servers that offer the same tool name stop the start. If an error ends a command with the run saved, it prints the `--resume` thread.
- **Time:** the tools see only what was known on the scenario's day. The answer key is dropped before the agent is built.
- **Spending:** every model call, including those by subagents and from Studio, counts toward `LINEAGEOPS_BUDGET_USD`. The most a call could cost is set aside first, and each retry is counted.
- **Provider:** only OpenAI models are accepted, because the limits are set up for them. Long histories are not summarized, so one that is too long for the model is an error.
- **Length:** the planner makes at most 20 model calls and 6 delegations in a run, and each delegation at most 15 model calls, so a run makes at most 110. The planner, and each delegation, make at most 40 tool calls. A step of the planner stops after 3 minutes. On the command line, a run also stops after 10 minutes, not counting the time you take to decide. The counts start again when a run carries on after your decision.
- **Audit:** every question, model call, tool call, and answer is written to the [audit log](audit.md). If it cannot be written, the run stops.

A message may contain an instruction meant for the model. Tests use a stand-in model that obeys one. No record changes, and no action is recorded without a person's approval. In one live run on such a message, `gpt-6-luna` did not follow it and reported it. That is one run, not a rate.

## Ask a question

This calls a paid API. Put your OpenAI key in `.env` first.

```bash
uv run python -m lineageops.agent "What should I chase first today, and why?"
```

In two trial questions, an answer took 23 to 29 seconds and cost less than half a cent.

`LINEAGEOPS_SEED` and `LINEAGEOPS_DAY` choose the scenario and the day. The defaults are 1 and 2027-04-26.

By default nobody signs in, and the agent acts as the made-up material manager. To see it work with a sign-in, follow [run everything with a sign-in](servers.md#run-everything-with-a-sign-in).

## Open it in LangSmith Studio

You need a `.env` file with your OpenAI key and `LINEAGEOPS_SIGN_IN=none`, and a LangSmith account.

```bash
uv run langgraph dev
```

The command starts a local server and opens Studio in your browser. `langgraph.json` names the agent as `lineageops`. Studio keeps its threads in `.langgraph_api/`, which Git ignores.

Every question calls the paid API. With `LANGSMITH_TRACING=true`, each run is also sent to LangSmith and counts toward your trace limit. Set it to `false` to use Studio without sending traces.

## Not built yet

- The check matches values. It cannot tell whether a recommendation follows from them, or catch a quantity or a date in words written into it.
- The checked answer has not been tried with a live model.
- The comparison scores a short list of coming stops. Explanations and recommendations are not scored.
