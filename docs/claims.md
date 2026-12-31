# Claims from supplier messages

`lineageops.extract` asks a model what each message says. Code then accepts or rejects the answer.

Each claim keeps the message, order, and part it is about, the day it was learned, its kind, the date and quantity stated, whether the date is a day or a week, and the exact words it rests on.

| Kind | Meaning |
|---|---|
| `new_date` | A new arrival date |
| `possible_delay` | A risk, with no date |
| `split_delivery` | Part arrives first and the rest later |
| `on_schedule` | The original date holds, including a withdrawn delay |
| `none` | Nothing about supply |

## What the check does

A claim is rejected when:

- its quoted words are not in the message, or do not state its date or first quantity
- the message negates the date, as in "cannot ship by June 6"
- a claim of no change or of a possible delay quotes no words that say so, or those words are negated
- the message gives a different year for the date
- both parts of a split delivery have the same date, or the second comes first
- the first quantity of a split is only a number inside a date

The check matches words from a fixed list. A supplier who words a claim another way is rejected. It cannot tell whether the model understood what a date means, so scoring against the answer key is still needed.

## Run it

This calls a paid API. Copy `.env.example` to `.env` and add your OpenAI key.

```bash
uv run python -m lineageops.extract --seed 1 --limit 40
```

The command prints how many claims were correct, wrong, or rejected, and what the run cost.

`LINEAGEOPS_BUDGET_USD` caps total spending, 5 by default. Before each call, the most it could cost is reserved against the cap, so runs at the same time cannot pass it together. A call that fails without a known cost is counted at that highest cost. Temporary failures are tried up to three times, and each attempt is counted. The total is kept in `data/spend.sqlite3` and is estimated from token counts and list prices. The provider's bill is the authority. An older `data/spend.json` is carried over once. Answers are saved in `data/extractions/`, so a repeated run does not pay twice. A saved answer that cannot be read stops the run and names the file to delete. `--cache-only` never calls the API.

If LangSmith tracing is on, messages and answers are sent to the `lineageops` project. See [OpenTelemetry and LangSmith](opentelemetry.md).

## Results

Small samples with `gpt-6-luna`, seed 1, measured on December 30, 2026:

| Messages | Correct | Wrong | Rejected | Estimated cost |
|---|---|---|---|---|
| 40 development, first prompt | 25 | 13 | 2 | $0.004 |
| 40 development, revised | 40 | 0 | 0 | $0.004 |
| 40 held-out, revised | 40 | 0 | 0 | $0.004 |

All 13 wrong answers read a short "nothing new" message as saying nothing about supply. The prompt was revised for that, and the check was changed to ignore dates on kinds that carry none. The held-out messages were run once, after the revision.

These results say little about real mail. The messages come from a few invented templates, most in the samples only confirm the schedule (29 of the 40 held-out ones), and 40 messages cannot measure rare failures.
