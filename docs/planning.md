# How shortages are worked out

`lineageops.planning` decides which operations cannot start. Every approach and the grader use the same code. Only the supply passed in differs.

| Supply | Built from | Used by |
|---|---|---|
| `planned_supply(records, day)` | What was known on `day`: receipts, holds, and the latest promised dates | An approach |
| `actual_supply(truth)` | What really happens | The grader |

## Rules

1. Each operation on each unit needs its parts on the day it is scheduled. The sequence is fixed.
2. Reserved stock is kept for its unit and operation.
3. Everything else goes to operations in schedule order: by date, then unit number, then operation. Each takes the earliest usable supply left.
4. A part counts only if it has the right revision.
5. An inspection hold covers a quantity, not the whole order. The held quantity is unusable until released. If no release is known, it has no usable date.
6. An order that is due and not received cannot arrive before the next day. The plan assumes that day, and the tools [flag the order](decisions/0003-overdue-orders.md) as overdue.
7. A line is short if any of its quantity is not usable by the need date.

One consequence of rule 3: when a lot is late, an early unit takes the next lot, and the shortage moves to a later unit. `changed_lines(before, after)` lists every line, on any unit, that a change affects.

## Approved substitutes

`approved_alternates(records, line)` lists substitutes approved for that unit with enough spare stock. Stock that is reserved, needed by another operation, or of the wrong revision is not spare. A substitute does not remove a shortage, because a person has to approve its use. Two shortages can be offered the same stock, so stock has to be checked again when an action is approved.

## Limits

- A stopped operation does not delay the operations after it.
- There is no resequencing, scrap, or rework.
- Only purchased parts are planned. Modules built in house have no lead time of their own.
