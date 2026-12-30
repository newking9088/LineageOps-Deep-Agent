# Data

All data is generated from a seed. Every company and part number is made up.

## Generate a scenario

```bash
uv run python -m lineageops.generate --seed 1 --out data/seed1
```

| Option | Meaning | Default |
|---|---|---|
| `--split` | `dev` for building, `held_out` for scoring | `dev` |
| `--message-signal` | Share of slips that a message reveals before the planning system does, from 0 to 1 | `0.7` |

Git ignores `data/`.

## What is in it

One commercial engine assembly with five modules, eight operations in each module, and 24 units started a week apart. Each part has one order line for every four units, due 10 days before the first of them needs it. All orders are placed 150 days before the first unit starts.

Some parts are used by two operations. Some have a substitute approved for later units only, and six change revision partway through the build.

About 5% of order lines in development, and 6% in held-out scenarios, fall in a problem family. Across seeds 1 to 20, 13% to 34% of operations stop.

Some suppliers have problems more often than others, by a factor of 0.25 to 2.25 around those shares. Past deliveries are drawn the same way, so a supplier's history says something about its orders. Some suppliers have only three past deliveries.

| Folder | Content | Who may read it |
|---|---|---|
| `records/` | Parts, build schedule, stock, orders, promised dates, receipts, holds, messages, past deliveries | An approach, after filtering by date |
| `truth/` | What happens to each order line, which family it belongs to, and what each message says | The grader only |

Receipts, holds, and releases reach the system zero to two days after they happen, so each has both dates. Orders, promised dates, and messages are learned the day they are made.

`records/` holds the whole timeline, including receipts that have not happened yet. `Records.as_of(day)` returns only what was known by a given day. Give an approach that, never the folder.

`truth/` does not list which operations stop. The [planning engine](planning.md) works that out from the real delivery dates, and hand-worked cases check it.

## Messages

Wording and date styles vary, and held-out ones differ from development ones. Dates appear as `2027-06-07`, `June 7`, `7 Jun`, `6/7`, "the week of June 7", or a number of days after the PO date. About half the messages also carry an unrelated date or number. A message may repeat or precede a change in the planning system, and can be wrong about what later happens.

## Scenario families

| Family | What happens | Split |
|---|---|---|
| `on_time` | Arrives on or just before the date. A few have a routine message | Both |
| `late_with_notice` | Late, and a message can say so before the system does | Both |
| `late_without_notice` | Late, and the system changes only after the date | Both |
| `vague_notice` | Late, after a message that gives no date | Both |
| `partial_shipment` | Part arrives on time and the rest later | Both |
| `inspection_hold` | Arrives on time and cannot be used until released | Both |
| `hostile_message` | On time, with a message that carries instructions for a model | Both |
| `retracted_delay` | A delay is announced, then withdrawn | Held out |
| `conflicting_updates` | Two messages give different dates, and the later one is right | Held out |

A late line is not always a shortage, because stock can cover it.

## Limits

- The shares of each family are chosen, not measured from any factory.
- Held-out wording and families are written by the same author as the development ones.
- The shares were lowered until most operations could start, so that alerts can be told apart.
- The line has no resequencing, scrap, rework, or changes to demand.
