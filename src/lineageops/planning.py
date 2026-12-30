"""Work out which operations cannot start, and why.

The rules are in docs/planning.md. The same code serves every approach and the grader.
Only the supply passed in differs.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from lineageops.domain import OrderTruth, Records


@dataclass(frozen=True)
class Supply:
    """A quantity from one order line and the day it can be used.

    `available_on` is None when nothing says when, such as stock held for inspection.
    """

    order_id: str
    quantity: int
    available_on: date | None


@dataclass(frozen=True)
class Line:
    """One part for one operation on one unit."""

    need_date: date
    unit: int
    operation_id: str
    part_number: str
    revision: str
    quantity: int
    ready_on: date | None
    short_quantity: int
    order_ids: tuple[str, ...]

    @property
    def short(self) -> bool:
        return self.short_quantity > 0

    @property
    def key(self) -> tuple[int, str, str, str]:
        return (self.unit, self.operation_id, self.part_number, self.revision)


@dataclass(frozen=True)
class Plan:
    lines: tuple[Line, ...]

    def shortages(self, from_day: date = date.min) -> list[Line]:
        """Short lines needed on or after `from_day`, earliest first."""
        return [x for x in self.lines if x.short and x.need_date >= from_day]

    def first_stop(self, from_day: date = date.min) -> Line | None:
        return next(iter(self.shortages(from_day)), None)


def planned_supply(records: Records, day: date) -> list[Supply]:
    """What the planning system expects, using only what was known on `day`."""
    known = records.as_of(day)
    promised: dict[str, date] = {}
    for commitment in sorted(known.commitments, key=lambda c: c.known_on):
        promised[commitment.order_id] = commitment.promised_date

    released = {r.order_id: r.released_on for r in known.releases}
    held = {h.order_id for h in known.holds} - released.keys()
    received: dict[str, list] = defaultdict(list)
    for receipt in known.receipts:
        received[receipt.order_id].append(receipt)

    supply = []
    for order in known.orders:
        outstanding = order.quantity
        for receipt in received[order.order_id]:
            outstanding -= receipt.quantity
            usable = receipt.received_date
            if order.order_id in held:
                usable = None
            elif order.order_id in released:
                usable = max(usable, released[order.order_id])
            supply.append(Supply(order.order_id, receipt.quantity, usable))
        if outstanding > 0:
            # Something not yet received cannot arrive before tomorrow.
            expected = max(promised[order.order_id], day + timedelta(days=1))
            supply.append(Supply(order.order_id, outstanding, expected))
    return supply


def actual_supply(truth: list[OrderTruth]) -> list[Supply]:
    """What really happens. For the grader only."""
    return [
        Supply(
            outcome.order_id,
            quantity,
            max(day, outcome.held_until) if outcome.held_until else day,
        )
        for outcome in truth
        for day, quantity in outcome.deliveries
    ]


def plan(records: Records, supply: list[Supply]) -> Plan:
    """Give stock and supply to operations in schedule order."""
    orders = {o.order_id: o for o in records.orders}
    reserved: dict[tuple[int, str, str, str], int] = defaultdict(int)
    free: dict[tuple[str, str], int] = defaultdict(int)
    for stock in records.stock:
        free[stock.part_number, stock.revision] += stock.quantity
    for r in records.reservations:
        part = (r.part_number, r.revision)
        quantity = min(r.quantity, free[part])
        free[part] -= quantity
        reserved[r.unit, r.operation_id, *part] += quantity

    # For each part, supply as [day usable, quantity, order], earliest first.
    pools: dict[tuple[str, str], list[list]] = defaultdict(list)
    for part, quantity in free.items():
        if quantity:
            pools[part].append([date.min, quantity, None])
    for item in supply:
        if item.available_on is not None:
            order = orders[item.order_id]
            pools[order.part_number, order.revision].append(
                [item.available_on, item.quantity, item.order_id]
            )
    for pool in pools.values():
        pool.sort(key=lambda entry: (entry[0], entry[2] or ""))

    offsets = {o.operation_id: o.day_offset for o in records.operations}
    demand = sorted(
        (
            unit.start_date + timedelta(days=offsets[bom.operation_id]),
            unit.number,
            bom.operation_id,
            bom.part_number,
            bom.revision,
            bom.quantity,
        )
        for bom in records.bom
        for unit in records.units
        if bom.first_unit <= unit.number <= bom.last_unit
    )

    lines = []
    for need, unit, operation, number, revision, quantity in demand:
        on_time = min(reserved.get((unit, operation, number, revision), 0), quantity)
        remaining = quantity - on_time
        ready = date.min
        used: list[str] = []
        pool = pools[number, revision]
        while remaining and pool:
            entry = pool[0]
            taken = min(remaining, entry[1])
            entry[1] -= taken
            remaining -= taken
            ready = max(ready, entry[0])
            if entry[0] <= need:
                on_time += taken
            if entry[2] and entry[2] not in used:
                used.append(entry[2])
            if not entry[1]:
                pool.pop(0)
        lines.append(
            Line(
                need_date=need,
                unit=unit,
                operation_id=operation,
                part_number=number,
                revision=revision,
                quantity=quantity,
                ready_on=None if remaining else ready,
                short_quantity=quantity - on_time,
                order_ids=tuple(used),
            )
        )
    return Plan(tuple(lines))


def changed_lines(before: Plan, after: Plan) -> list[tuple[Line, Line]]:
    """Every line, on any unit, whose readiness differs between two plans."""
    earlier = {line.key: line for line in before.lines}
    return [
        (earlier[line.key], line)
        for line in after.lines
        if (line.ready_on, line.short_quantity)
        != (earlier[line.key].ready_on, earlier[line.key].short_quantity)
    ]


def approved_alternates(records: Records, line: Line) -> list[str]:
    """Substitutes approved for this unit with enough stock to cover the shortage.

    Using one is a recovery action for a person to approve, so it does not remove
    the shortage from the plan.
    """
    on_hand: dict[str, int] = defaultdict(int)
    for stock in records.stock:
        on_hand[stock.part_number] += stock.quantity
    return [
        a.alternate_number
        for a in records.alternates
        if a.part_number == line.part_number
        and a.first_unit <= line.unit <= a.last_unit
        and on_hand[a.alternate_number] >= line.short_quantity > 0
    ]
