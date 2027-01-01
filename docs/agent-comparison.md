# Comparing all four approaches

Neither of the first two agents did better than planning data alone, and the planner with subagents did worst. The extraction pass did best. A [redesigned agent](#after-the-redesign) did much better than both, and still did not beat planning data. These results come from invented data, one model (`gpt-6-luna`), and 40 questions.

The protocol was fixed in [decision record 0005](decisions/0005-agent-comparison.md) before the held-out run. Each approach lists up to 10 operations that it expects to stop within 60 days.

## Results

Measured on December 31, 2026, on seeds 301 to 310, four sampled days each. Agent figures are the mean of two trials, with each trial in brackets.

| Measure | Planning data | Extraction pass | One agent | Planner with subagents |
|---|---|---|---|---|
| Recall | 74.6% | 84.8% | 50.6% (55.6, 45.7) | 37.7% (42.4, 33.0) |
| Precision | 98.0% | 98.2% | 99.5% | 98.7% |
| Top-priority accuracy | 75.0% | 85.0% | 53.8% (60.0, 47.5) | 41.3% (47.5, 35.0) |
| Missed stops | 85.8% | 83.9% | 90.4% | 92.8% |
| Lead days | 4.4 | 9.6 | 4.4 | 4.1 |
| Runs with no answer, of all runs | 0 of 40 | 0 of 40 | 16 of 80 | 27 of 80 |
| Supported findings | Not applicable | Not applicable | 85.6% | 81.6% |
| Seconds per list, mean of each trial | Under 2 | Under 2 | 32, 53 | 54, 79 |
| Estimated model cost per list | $0 | $0.009 | $0.006 | $0.009 |

Missed stops are high for every approach because four lists of 10 cover a small part of a build. Use the column differences, not the level. Lead days come in steps as large as the gap between sampled days.

## Failures

- **No answer.** 42 agent runs ended without the answer form. One more stopped on a request that the provider refused as invalid, and its cause was not recorded. In the pilot and the held-out run together, 46 model replies used the whole 4,000-token output limit, 11 of them on reasoning alone. That limit is the likely cause of most of the 42.
- **Nothing found early.** On the first sampled day, neither agent listed an operation in any run. The extraction pass usually did. An agent reads messages only for orders that it looks up, and it finds orders through shortages that the planning system already shows.
- **Delegation added cost and failures.** The planner with subagents cost about 1.6 times as much for each list as one agent, took longer, failed more often, and listed fewer of the coming stops.

## Only the questions that were answered

This view was chosen after the results were seen. It compares the baselines with each agent on only the later-day questions that the agent answered.

| Agent and trial | Questions | Agent recall | Planning data recall | Extraction pass recall |
|---|---|---|---|---|
| One agent, first | 24 | 91.2% | 98.3% | 98.3% |
| One agent, second | 20 | 90.0% | 99.0% | 99.0% |
| Planner with subagents, first | 19 | 87.9% | 98.4% | 98.4% |
| Planner with subagents, second | 14 | 92.9% | 96.4% | 96.4% |

Failed runs do not explain the whole gap. When the agents answered, they still listed fewer of the coming stops than a ranking in code.

## After the redesign

[Decision record 0006](decisions/0006-gather-in-code.md) removed the subagents and moved the fixed lookups into code. The new agent was run on the same seeds, days, and thresholds, with two trials. The baselines gave the same lists as before.

| Measure | One agent, before | Planner with subagents, before | Redesigned agent | Planning data | Extraction pass |
|---|---|---|---|---|---|
| Recall | 50.6% | 37.7% | 68.4% (71.6, 65.0) | 74.6% | 84.8% |
| Precision | 99.5% | 98.7% | 99.1% | 98.0% | 98.2% |
| Top-priority accuracy | 53.8% | 41.3% | 68.8% (70.0, 67.5) | 75.0% | 85.0% |
| Missed stops | 90.4% | 92.8% | 87.0% | 85.8% | 83.9% |
| Lead days | 4.4 | 4.1 | 4.5 | 4.4 | 9.6 |
| Runs with no answer | 16 of 80 | 27 of 80 | 2 of 80 | 0 of 40 | 0 of 40 |
| Supported findings | 85.6% | 81.6% | 91.1% | Not applicable | Not applicable |
| Seconds per list, mean of each trial | 32, 53 | 54, 79 | 30, 30 | Under 2 | Under 2 |
| Estimated model cost per list | $0.006 | $0.009 | $0.004 | $0 | $0.009 |

- **Early stops are still missed.** The agent listed nothing in any run on the first sampled day. Code looks up messages only for orders behind shortages that the planning system shows.
- **On answered, later-day questions** the agent's recall was 94.0% and 91.4% in the two trials, against 97.9% to 98.0% for both baselines. This view was chosen after the results were seen.
- **The seeds were not fresh.** The redesign was decided after seeing results on seeds 301 to 310, so these figures may flatter it.

The 80 runs cost about $0.31.

## Reading every message

[Decision record 0007](decisions/0007-warn-from-messages.md) has code read every message, replan, and write the list of stops. That list is worked out without the agent's model, so it was checked without paying for one: on seeds 301 to 310, with saved readings, it matched the extraction pass's list in 40 of 40 cases. Its figures are therefore the extraction pass's: 84.8% recall, 98.2% precision, and 85.0% top-priority accuracy.

A live run on development seed 101, three questions, gave the same result as the extraction pass (90.0% recall, against 63.3% for planning data). The agent has not been run live on the held-out seeds in this form, so its failure rate, cost, and explanations there are not measured.

## What this does not show

- The task is a short list. The agents can also explain, quote suppliers, and propose actions, and none of that was scored.
- Feasible recommendations were not measured.
- A larger output limit or another model might change the failure rate. Neither was tried.
- Runs were made three or four at a time, which affects latency.

## Cost

The held-out run cost about $1.53: $0.37 to read the messages once and $1.16 for 160 agent runs. Setting the thresholds and the pilot cost about $0.34 more. All figures are estimates from token counts and list prices.

## Run it

Both commands call a paid API. The first reads development messages that are not saved yet and sets the thresholds. The second runs the held-out comparison and carries on where it stopped.

```bash
uv run python -m lineageops.evaluate --freeze
uv run python -m lineageops.evaluate --days 4
```

The command now runs the current agent, which has no subagents ([decision record 0006](decisions/0006-gather-in-code.md)). The two agents measured above are in commit `4e28ecc`.

`LINEAGEOPS_BUDGET_USD` caps total spending. Results are kept in `data/agent-eval/`, which Git ignores.
