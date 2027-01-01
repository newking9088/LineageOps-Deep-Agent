# The agent

The agent is an early preview. Its list of coming stops now comes from code that [reads every supplier message](agent-comparison.md#reading-every-message).

The agent answers questions such as "What should I chase first today?" from the planning records and supplier messages of one invented scenario. It looks things up and recommends. If you ask it to act, it can propose a recovery action, which is recorded only [if a person approves it](approval.md).

## How it works

1. Code calls the tools for you: the shortages, the earliest 10 short lines and their orders, the supplier messages about those orders, and approved alternates. It looks up only what you are allowed to see.
2. If you may read messages, code reads every one, takes [claims](claims.md) from it, and asks the planning server what stops if they are true.
3. One model reads the results and the messages. It can call the same tools for anything else, check a claim, or simulate another arrival date.
4. Code checks the answer and writes it out. The list of what may stop comes from step 2, not from the model.

| Who | Tools |
|---|---|
| Code, before the model starts | `list_shortages`, `list_messages`, `outlook`, `operation_shortages`, `order_status`, `read_messages`, `find_alternates` |
| The model | The same tools, `check_claim`, `what_if_arrival`, `propose_alternate`, `propose_expedite` |

Dates, shortages, and effects on other units are calculated in code. `check_claim` accepts a claim only if the message's own words state its date and quantity. There are no subagents. Decision records [0006](decisions/0006-gather-in-code.md) and [0007](decisions/0007-warn-from-messages.md) say why.

## Limits enforced in code

- **Tools:** Deep Agents adds file tools and a general-purpose subagent by default. The subagent is turned off. The model is offered only the tools above, and a call to any other tool is refused. The [MCP servers](servers.md) that hold the tools also check each call, by person and program. If the person may not use a tool, the model is told so, and is asked to say that instead of "nothing was found".
- **Answer:** the model fills in [a fixed form](../src/lineageops/grounding.py). A finding is kept only if one tool result shows all its values together, and code writes the factual lines. The recommendation is the model's own words and is marked as not checked. Orders, parts, message IDs, and ISO dates named there that no tool returned are listed. A run that ends without a checked answer, or is cut off, is reported as incomplete. Calls that failed or were refused are listed as missing evidence.
- **Failures:** with sign-in on, a call to a server is given 30 seconds. Two servers that offer the same tool name stop the start. If an error ends a command with the run saved, it prints the `--resume` thread.
- **Time:** the tools see only what was known on the scenario's day. The answer key is dropped before the agent is built.
- **Spending:** every model call, including those from Studio, counts toward `LINEAGEOPS_BUDGET_USD`. The most a call could cost is set aside first, and each retry is counted.
- **Provider:** only OpenAI models are accepted, because the limits are set up for them. Long histories are not summarized, so one that is too long for the model is an error.
- **Length:** a run makes at most 20 model calls, and the model asks for at most 40 tool calls. Code's own lookups are not counted in that. A step stops after 3 minutes. On the command line, a run also stops after 10 minutes, not counting the time you take to decide. The counts start again when a run carries on after your decision.
- **Audit:** every question, model call, tool call, and answer is written to the [audit log](audit.md). If it cannot be written, the run stops.

A message may contain an instruction meant for the model. Tests use a stand-in model that obeys one. No record changes, and no action is recorded without a person's approval. In one live run on such a message, `gpt-6-luna` did not follow it and reported it. That is one run, not a rate.

## Ask a question

This calls a paid API. Put your OpenAI key in `.env` first.

```bash
uv run python -m lineageops.agent "What should I chase first today, and why?"
```

The first question about a scenario reads every message, which takes longer and costs a few cents. Readings are saved in `data/extractions`.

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
- A stop is listed only if it is certain when the claims are true. Risks short of that are not listed.
- The comparison scores a short list of coming stops. Explanations and recommendations are not scored.
