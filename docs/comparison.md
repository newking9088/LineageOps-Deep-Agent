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

## Limits

- The data and messages are invented, and the messages come from a few templates.
- Risk is a ranking score, not a calibrated probability.
- Deliveries are assumed to slip together at each level, not independently.
- Weekly decisions put lead time in steps of 7 days.

## Results

Not measured yet.
