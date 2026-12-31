# Keep planning an overdue order for tomorrow, and flag it

Status: accepted, December 31, 2026

## Context

An order can be past its promised date and not received. The plan needs some arrival date for it, and uses the next day. Operations that wait for it then show as on time, although nobody promised that date.

## Options

| Option | Result |
|---|---|
| Treat the order as having no date | Every operation that waits for it is short, which can flood the list with orders that are one day late |
| Use the forecast date | The forecast gives no date for revised promises, and the comparison results would change |
| **Keep the next day and flag the order** | Chosen |

## Decision

The calculation does not change. The tools name each overdue order, the date it was due, and the operations that are on time only if it arrives.

## Consequences

- Recorded comparison results stay valid.
- A shortage can still appear a day at a time while an order stays late. The flag is what warns a person.
