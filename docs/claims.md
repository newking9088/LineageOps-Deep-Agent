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

A claim is rejected when its quoted words are not in the message, or do not state its date or first quantity. The check cannot tell whether the model understood what a date means, so scoring against the answer key is still needed.

## Run it

This calls a paid API. Copy `.env.example` to `.env` and add your OpenAI key.

```bash
uv run python -m lineageops.extract --seed 1 --limit 40
```

The command prints how many claims were correct, wrong, or rejected, and what the run cost.

`LINEAGEOPS_BUDGET_USD` caps total spending, 5 by default. Before each call, the cap is compared with the most that call could cost. The total is kept in `data/spend.json` and is estimated from token counts and list prices. The provider's bill is the authority. Answers are saved in `data/extractions/`, so a repeated run does not pay twice.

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
