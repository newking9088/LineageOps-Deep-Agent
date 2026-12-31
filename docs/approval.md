# Approving a recovery action

The agent can propose two actions. Neither is recorded until a person approves it.

| Action | What is recorded | When it can be proposed |
|---|---|---|
| `use_alternate` | Cover one shortage with an approved alternate part | The part is short, and enough spare stock is left |
| `expedite_order` | Ask a supplier to bring an order forward | An overdue or upcoming shortage waits for that order |

Recording an action changes nothing else. No order is placed, no message is sent, and the planned shortages stay the same.

## Who may approve

The person who asks the agent is the person who approves. Their role decides which actions the agent may propose for them:

| Person | Actions |
|---|---|
| `material-manager` | Both |
| `buyer` | `expedite_order` only, because a buyer may not see alternates |
| A program with no person | None |

The roles are in [`access.json`](../mcp_servers/access.json). Each decision is saved with the person's permanent ID, never a name. By default [nobody signs in](servers.md#two-ways-to-run), and the saved ID says so.

## What happens

1. You ask the agent to act, and it proposes one action.
2. Code works out the exact action from the records and saves it. The run pauses.
3. You see the action, its effect, and the agent's reason. The reason is marked as not checked.
4. You approve or reject it.
5. Code checks the action again and records it, or says why it did not.

The reason shown with a proposal is the model's own words, reduced to one line of printable text.

## What code enforces

- **No approval, no record.** Only one plain approval counts. An answer that cannot be read is a rejection. The model has no tool that approves.
- **The approval covers what you saw.** If the day, or any order, stock, plan, or alternate record has changed since the proposal, the action is refused and has to be proposed again. A new supplier message alone does not change it. The records are read again when you approve.
- **Stock is checked again.** Actions already recorded count as used, so two approvals cannot use the same parts, even at the same moment.
- **Nothing is recorded twice.** There is one action for each short part of an operation, and one for each order. The first decision on a proposal stands.
- **Only you can return to your paused run.** Another person who uses its thread ID finds nothing.
- **A restart loses nothing.** The paused run, the proposal, and the actions are on disk.

The check and the write are one database transaction in `data/actions.sqlite3`. Each proposal and decision is written to the [audit log](audit.md) first, and nothing is recorded without that.

This code runs with the agent and is not a shared server. It reads the records with the same database permissions as the engineering server, so it works from the data and not from what the model says.

## Try it

This calls a paid API. Put your OpenAI key in `.env` first.

```bash
uv run python -m lineageops.agent "Unit 9 is short of LO-1195 for OP-turbine-3. If an approved alternate can cover it, propose that action."
```

The command shows the action and asks `Approve? [y/N]`. Anything except `y` or `yes` rejects it.

To decide later, press Ctrl+C. The command prints a thread ID that takes you back to the same question:

```bash
uv run python -m lineageops.agent --resume <thread>
```

In LangSmith Studio, the run pauses in the same way. To resume it, send `{"decisions": [{"type": "approve"}]}`, or use `reject` with an optional `message`.

## Limits

- One person asks and approves. A company may want a second person for some actions.
- With no sign-in, anyone who can run the project can approve.
- The agent and the servers must use the same `LINEAGEOPS_SEED` and `LINEAGEOPS_DAY`. The command stops if a server says otherwise. It compares the scenario's name and the day, not the records themselves.
- You cannot edit a proposal. Reject it and ask for a different one.
- A recorded action cannot be undone from here.
- The planning and engineering tools mark recorded actions and subtract committed alternate stock. The planned shortages themselves do not change. See [decision record 0004](decisions/0004-recorded-actions.md).
