# Comparing planning data with message reading

`lineageops.compare` asks whether reading supplier messages improves warnings before any agent is built. The rules it follows are in [How results are judged](evaluation.md).

## Method

Once a week, each approach sees only what was known that day. For every operation due in the next 60 days, it works out a risk from 0 to 1:

1. Take the open deliveries and the slips that the supplier's history says can still happen.
2. Run the planner as if every delivery slipped no more than a small share of past ones did, then a larger share, up to 99%.
3. The risk is higher the better deliveries have to go for the operation to stay short.

The two approaches differ only in what messages change:

| Claim | Effect |
|---|---|
| New date, or on schedule | Replaces the promised date until the planning system records a newer one |
| Split delivery | Divides the open quantity between the two dates |
| Possible delay | Only late outcomes from the history are considered |

An operation gets an alert when its risk reaches a threshold. Each approach gets the lowest threshold that keeps its false-alert rate within the target, pooled over all scenarios.

## Settings

The false-alert rate is 15%, with 20% and 25% also shown. It was first set at 5%. On 10 development scenarios neither approach could get below about 13%, because the planner treats stock held for inspection as unavailable until it is released. The rate was changed on that evidence, before the held-out comparison was run.

Held-out scenarios use seeds 101 to 110. Message reading runs three times, each with its own saved answers.

## Run it

To spend nothing, read messages from the answer key. This shows the most that perfect reading could add:

```bash
uv run python -m lineageops.compare --reader key
```

To read them with the model, which calls a paid API:

```bash
uv run python -m lineageops.compare
```

`--message-signal 0` is the control: messages then reveal nothing before the planning system does.

Model calls are not traced unless you add `--trace`, since one trace per message can use up a tracing quota. Finished replays are saved in `data/replays/`, so a stopped run carries on. `--jobs` sets how many replays run at once, 2 by default. Each one needs memory.

## Limits

- The data and messages are invented, and the messages come from a few templates.
- Risk is a ranking score, not a calibrated probability.
- Deliveries are assumed to slip together at each level, not independently.
- Weekly decisions put lead time in steps of 7 days.
- An overdue delivery can slip again from tomorrow by a whole past slip, which overstates its risk in both approaches.
- A message that names only a week is replayed as that Monday, even when the planning system holds an exact date in the same week. See the control below.

## Results

10 held-out scenarios with 2,344 stopped operations, measured on December 30, 2026 with `gpt-6-luna`. Model figures are the mean of three readings, which differed by 0.3 points or days at most.

At the 15% target:

| Measure | Planning data | Messages read by the model | Messages read from the answer key |
|---|---|---|---|
| Warning lead time, days | 23.5 | 32.4 | 32.6 |
| Missed stops | 6.1% | 5.9% | 6.1% |
| Top-priority accuracy | 77.0% | 80.0% | 80.0% |
| False-alert rate | 12.9% | 14.2% | 14.1% |

Reading messages gave about 9 more days of warning, between 5.7 and 11.0 days in every scenario. It did not find meaningfully more stops, and it raised more false alerts, so the two rates are close but not equal.

At the other targets:

| Target | Approach | Lead days | Missed stops | False alerts | Top priority |
|---|---|---|---|---|---|
| 20% | Planning data | 24.4 | 2.3% | 19.3% | 78.9% |
| 20% | Model | 33.4 | 4.1% | 18.6% | 80.6% |
| 25% | Planning data | 24.4 | 2.3% | 19.3% | 78.9% |
| 25% | Model | 34.6 | 2.1% | 21.4% | 81.9% |

### Control

With `--message-signal 0`, messages reveal nothing before the planning system does. The model read them once.

| Measure at 15% | Planning data | With messages |
|---|---|---|
| Warning lead time, days | 23.5 | 23.5 |
| Missed stops | 6.1% | 6.4% |
| Top-priority accuracy | 77.0% | 76.2% |
| False-alert rate | 12.9% | 14.2% |

No extra warning appears, so the gain above does not come from a leak. The messages do make the other measures slightly worse, which is a flaw. A message such as "the week of June 7" overrides the system's exact date with an earlier one. On two held-out scenarios, leaving out week-only claims made the certain alerts match planning data exactly. The results above include the flaw: it was found after the run and is not fixed.

### Claims and cost

| Run | Readings | Wrong | Rejected by the text check |
|---|---|---|---|
| Held-out, three trials | 10,413 | 136 (1.3%) | 0 |
| Control, one trial | 3,384 | 61 (1.8%) | 0 |

Reading the messages of 10 scenarios once cost about $0.36 by token count. Replaying one scenario took about one minute on a laptop, for either approach.

The other measures in [How results are judged](evaluation.md) do not apply yet, since neither approach recommends an action.
