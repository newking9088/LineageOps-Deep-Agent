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
| Only a week is named | Keeps the planning system's date if it falls in that week. Otherwise the last day of the week is used |
| Split delivery | Divides the open quantity between the two dates |
| Possible delay | Only late outcomes from the history are considered. A date stated earlier is kept |

An operation gets an alert when its risk reaches a threshold. Each approach gets the lowest threshold that keeps its false-alert rate within the target, pooled over all scenarios.

## Settings

The false-alert rate is 15%, with 20% and 25% also shown. It was first set at 5%. On 10 development scenarios neither approach could get below about 13%, because the planner treats stock held for inspection as unavailable until it is released. The rate was changed on that evidence, before the held-out comparison was run.

There are two held-out sets of 10 scenarios:

- **Seeds 201 to 210** are the main result. They were added to check the week-date fix below, and were run once before the other fixes were made.
- **Seeds 101 to 110** gave the results published first, which showed the week-date error. They are run again to show what the fixes changed.

Message reading runs three times, each with its own saved answers.

## Run it

To spend nothing, read messages from the answer key. This shows the most that perfect reading could add:

```bash
uv run python -m lineageops.compare --reader key
```

To read them with the model, which calls a paid API:

```bash
uv run python -m lineageops.compare
```

Both commands use seeds 101 to 110. Add `--first-seed 201` for the main set.

`--message-signal 0` is the control: messages then reveal nothing before the planning system does.

Model calls are not traced unless you add `--trace`, since one trace per message can use up a tracing quota. Finished replays are saved in `data/replays/`, so a stopped run carries on. `--jobs` sets how many replays run at once, 2 by default. Each one needs memory.

A maintainer can also run it from GitHub: open **Actions**, choose **Evaluate**, and run it on `main`. It reads from the answer key unless you choose `model`. A model run uses the `OPENAI_API_KEY` secret of the `evaluation` environment. Its spending cap covers that run only, since each run starts with an empty record of spending.

## Limits

- The data and messages are invented, and the messages come from a few templates.
- Risk is a ranking score, not a calibrated probability.
- Deliveries are assumed to slip together at each level, not independently.
- Weekly decisions put lead time in steps of 7 days.
- The two approaches do not have exactly the same false-alert rate, because risk moves in steps. Compare lead times with that in mind.
- The main set was not left untouched. See [What changed after the first results](#what-changed-after-the-first-results).

## Results

Measured on December 31, 2026 with `gpt-6-luna`, on seeds 201 to 210, which have 2,727 stopped operations. Model figures are the mean of three readings. Lead times differed by at most 0.11 days between readings, and false-alert rates by at most 0.1 points.

At the 15% target:

| Measure | Planning data | Messages read by the model | Messages read from the answer key |
|---|---|---|---|
| Warning lead time, days | 24.6 | 33.85 | 34.1 |
| Missed stops | 0.8% | 0.5% | 0.5% |
| Top-priority accuracy | 79.7% | 83.0% | 83.0% |
| False-alert rate | 12.1% | 13.8% | 13.9% |

Reading messages gave about 9 more days of warning, between 6.0 and 11.5 days in every scenario. It also raised more false alerts at this target. That does not explain the gain: at the 20% target, planning data raised more false alerts than this (18.0%) and still warned only 25.2 days ahead.

Few stops are missed either way: 21 with planning data and 13 with messages.

At the other targets:

| Target | Approach | Lead days | Missed stops | False alerts | Top priority |
|---|---|---|---|---|---|
| 20% | Planning data | 25.2 | 0.6% | 18.0% | 79.7% |
| 20% | Model | 34.85 | 0.4% | 17.3% | 83.0% |
| 25% | Planning data | 26.4 | 0.5% | 23.4% | 79.7% |
| 25% | Model | 35.6 | 0.3% | 20.2% | 83.0% |

### Control

With `--message-signal 0`, messages reveal nothing before the planning system does. The model read them once. On both held-out sets, every measure at every target was the same with and without messages. The gain above therefore does not come from a leak.

### The first held-out set, run again

Seeds 101 to 110 have 2,344 stopped operations. At the 15% target:

| Measure | Planning data | Messages read by the model | Messages read from the answer key |
|---|---|---|---|
| Warning lead time, days | 24.2 | 33.1 | 33.5 |
| Missed stops | 0.6% | 0.4% | 0.4% |
| Top-priority accuracy | 80.5% | 83.6% | 83.6% |
| False-alert rate | 11.7% | 12.7% | 12.8% |

The first published results on this set were 23.5 days with planning data and 32.4 with the model, with about 6% of stops missed by both. The gain in warning time was about 9 days then too.

### What changed after the first results

- A message naming only a week replaced an exact planning date in that week with an earlier one. The control on seeds 101 to 110 showed this.
- Seeds 201 to 210 were then run from the answer key. Reading messages could not get its false-alert rate down to 15% at any threshold, so it gave no alerts at that target. Planning data warned 24.0 days ahead and missed 6.2% of stops.
- A review of the code, not of that run, found errors in inspection holds, alternates, claim checks, and forecasts. Fixing them gave the results above.
- The corrected claim check then rejected claims that were right, because it treated the full stop in "1 Jun." as part of the date. This was found by looking at rejected claims from seeds 201 to 210, so that set influenced this fix. Before the fix, 208 of 11,268 claims were rejected and the model's lead time was 33.4 days. After it, none were rejected and the lead time was 33.9 days.
- The claim check then began to reject negated dates, and claims of no change or delay whose quote does not say so. The saved answers were checked again, with no new model calls. Claims that had been accepted and were wrong are now mostly rejected, and no correct claim was lost. The figures above are from after this change. The word list was written with the wording templates in view, so it may reject more of real suppliers' claims.

### Claims and cost

| Run | Messages read | Wrong | Rejected by the text check |
|---|---|---|---|
| Seeds 201 to 210, three trials | 11,268 | 12 (0.1%) | 114 |
| Seeds 201 to 210, control | 3,618 | 8 (0.2%) | 63 |
| Seeds 101 to 110, three trials | 10,413 | 25 (0.2%) | 111 |
| Seeds 101 to 110, control | 3,384 | 10 (0.3%) | 51 |

Reading the messages of 10 scenarios once cost between $0.35 and $0.39 by token count. Replaying one scenario took between 15 and 43 seconds on a laptop.

The other measures in [How results are judged](evaluation.md) do not apply yet, since neither approach recommends an action.
