# How results are judged

These rules are written before the data generator and the agents, so that results cannot shape them. Change them only through a [decision record](decisions/README.md).

## The target

A **stop** is the earliest scheduled assembly operation that cannot start because there is not enough usable material, with the production sequence held fixed.

The calculation accounts for:

- the time each operation needs its parts
- stock reservations
- partial receipts
- inspection holds
- part revision, and which units an alternate is approved for
- a written rule for which unit gets a shared part first

`v0.1.0` does not resequence the build.

## Replay

- Each record has the time the event happened and the time the system learned of it.
- At each decision time, an approach sees only records it had learned by then.
- The forecast is built from earlier events and tested on later ones.
- The answer key is not reachable from any tool or file that an approach can read.

## Scenarios

- Scenario families and message templates are held out, not only random seeds.
- They include vague messages, retracted delays, partial shipments, conflicting updates, and cases with no shortage.
- Some cases are worked by hand and compared with the answer key.

## What is compared

All four approaches use the same planning engine.

| Approach | What it tests |
|---|---|
| Structured planning data only | What existing data gives |
| One extraction pass over messages, then planning | The value of reading messages |
| One agent with tools | The value of investigating |
| Planner with subagents | The value of delegating |

When messages carry no information beyond the planning data, and other inputs are the same, reading them should bring no systematic benefit. A benefit in that case points to a leak or a flaw in the test.

## Measures

| Measure | Meaning |
|---|---|
| Warning lead time | Days from the first correct alert to the stop, compared at the same false-alert rate |
| False-alert rate | Share of operations that are not stopped but get an alert |
| Missed stops | Share of stops with no alert before the operation is due |
| Top-priority accuracy | Whether the first item on the ranked list is the earliest true stop |
| Feasible recommendations | Share that use eligible parts and available stock, meet the date, and state the effect on every unit |
| Supported claims | Share of claims that the cited text supports |
| Latency and cost | Time and model spend for each run |

The false-alert rate used for comparison is set before held-out scenarios are run. Model-based approaches are run more than once, and results show the spread and the number of trials.

Actions are not simulated, so results say whether a recommendation is feasible, not that it would have prevented a stop.
