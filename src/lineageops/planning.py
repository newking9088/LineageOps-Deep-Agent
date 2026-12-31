"""Work out which operations cannot start, and why.

The rules are in docs/planning.md. The same code serves every approach and the grader.
Only the supply passed in differs.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from lineageops.domain import OrderTruth, Records, Stock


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
    remaining_stock: tuple[Stock, ...] = ()

    def shortages(self, from_day: date = date.min) -> list[Line]:
        """Short lines needed on or after `from_day`, earliest first."""
        return [x for x in self.lines if x.short and x.need_date >= from_day]

    def first_stop(self, from_day: date = date.min) -> Line | None:
        return next(iter(self.shortages(from_day)), None)


def planned_supply(records: Records, day: date) -> list[Supply]:
    """What the planning system expects, using only what was known on `day`."""
    known = records.as_of(day)
    known.validate()
    promised: dict[str, date] = {}
    for commitment in sorted(known.commitments, key=lambda c: c.known_on):
        promised[commitment.order_id] = commitment.promised_date

    received: dict[str, list] = defaultdict(list)
    for receipt in known.receipts:
        received[receipt.order_id].append(receipt)

    supply = []
    for order in known.orders:
        outstanding = order.quantity
        receipts = received[order.order_id]
        outstanding -= sum(r.quantity for r in receipts)
        supply.extend(_receipt_supply(known, order.order_id, receipts))
        if outstanding > 0:
            # Something not yet received cannot arrive before tomorrow.
            expected = max(
                promised.get(order.order_id, order.contract_date),
                day + timedelta(days=1),
            )
            supply.append(Supply(order.order_id, outstanding, expected))
    return supply


def _receipt_supply(records, order_id, receipts):
    """Split receipt lots into free/held segments and replay quantity releases."""
    holds = [h for h in records.holds if h.order_id == order_id]
    releases = [r for r in records.releases if r.order_id == order_id]
    if len(holds) > 1 and (
        any(not h.hold_id for h in holds)
        or len({h.hold_id for h in holds}) != len(holds)
    ):
        raise ValueError("multiple holds require unique hold IDs")
    events = [(r.received_date, 0, i, r) for i, r in enumerate(receipts)]
    events += [(h.held_on, 1, i, h) for i, h in enumerate(holds)]
    events += [(r.released_on, 2, i, r) for i, r in enumerate(releases)]
    # [receipt identity, quantity, last usable date, active hold identity]
    segments = []
    seen_holds = set()
    for when, kind, index, row in sorted(events):
        if kind == 0:
            segments.append(
                [row.receipt_id or f"receipt:{index}", row.quantity, when, None]
            )
            continue
        if kind == 1:
            if not row.receipt_id and len(receipts) != 1:
                raise ValueError("hold must identify its receipt when ambiguous")
            receipt_id = row.receipt_id or receipts[0].receipt_id or "receipt:0"
            hold_id = row.hold_id or "legacy"
            if hold_id in seen_holds:
                raise ValueError("duplicate hold_id")
            seen_holds.add(hold_id)
            eligible = [s for s in segments if s[0] == receipt_id and s[3] is None]
            quantity = row.quantity
        else:
            if not row.hold_id and len(holds) != 1:
                raise ValueError("release must identify its hold when ambiguous")
            hold_id = row.hold_id or (holds[0].hold_id if holds else "") or "legacy"
            if hold_id not in seen_holds:
                raise ValueError("release references unknown or future hold")
            eligible = [s for s in segments if s[3] == hold_id]
            quantity = (
                row.quantity
                if row.quantity is not None
                else sum(s[1] for s in eligible)
            )
        if type(quantity) is not int or quantity <= 0:
            raise ValueError("hold/release quantity must be positive")
        if sum(s[1] for s in eligible) < quantity:
            raise ValueError("hold/release quantity exceeds eligible stock")
        for segment in eligible:
            taken = min(quantity, segment[1])
            if taken:
                segment[1] -= taken
                segments.append(
                    [
                        segment[0],
                        taken,
                        max(segment[2], when),
                        hold_id if kind == 1 else None,
                    ]
                )
                quantity -= taken
    return [
        Supply(order_id, q, None if held else usable)
        for _, q, usable, held in segments
        if q
    ]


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
    records.validate()
    orders = {o.order_id: o for o in records.orders}
    totals = defaultdict(int)
    for item in supply:
        if (
            item.order_id not in orders
            or type(item.quantity) is not int
            or item.quantity <= 0
        ):
            raise ValueError("invalid supply identity or quantity")
        totals[item.order_id] += item.quantity
        if totals[item.order_id] > orders[item.order_id].quantity:
            raise ValueError("supply exceeds ordered quantity")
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
    remaining_stock = tuple(
        Stock(number, entry[1], revision)
        for (number, revision), pool in pools.items()
        for entry in pool
        if entry[2] is None and entry[1]
    )
    return Plan(tuple(lines), remaining_stock)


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
    return [option.part_number for option in alternate_options(records, line)]


@dataclass(frozen=True)
class AlternateOption:
    part_number: str
    revision: str
    available_quantity: int
    required_quantity: int
    requires_approval: bool = True


def alternate_options(records: Records, line: Line) -> list[AlternateOption]:
    """Offer only free stock left after all base demand and reservations.

    Offers do not reserve stock; an approved action must replan all affected units.
    """
    free = {
        (s.part_number, s.revision): s.quantity
        for s in plan(records, []).remaining_stock
    }
    return [
        AlternateOption(
            a.alternate_number,
            a.alternate_revision,
            free[a.alternate_number, a.alternate_revision],
            line.short_quantity,
        )
        for a in records.alternates
        if a.part_number == line.part_number
        and a.revision == line.revision
        and a.first_unit <= line.unit <= a.last_unit
        and free.get((a.alternate_number, a.alternate_revision), 0)
        >= line.short_quantity
        > 0
    ]
