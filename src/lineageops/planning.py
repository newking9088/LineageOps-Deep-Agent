"""Work out which operations cannot start, and why.

The rules are in docs/planning.md. The same code serves every approach and the grader.
Only the supply passed in differs.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from lineageops.domain import (
    HoldRelease,
    InspectionHold,
    OrderTruth,
    Receipt,
    Records,
    Stock,
)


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
        arrived, waiting = _receipt_supply(known, order.order_id, receipts)
        supply.extend(arrived)
        if waiting:
            if waiting > outstanding:
                raise ValueError("hold quantity exceeds the order")
            supply.append(Supply(order.order_id, waiting, None))
            outstanding -= waiting
        if outstanding > 0:
            # Something not yet received cannot arrive before tomorrow.
            expected = max(
                promised.get(order.order_id, order.contract_date),
                day + timedelta(days=1),
            )
            supply.append(Supply(order.order_id, outstanding, expected))
    return supply


def _receipt_supply(
    records: Records, order_id: str, receipts: list[Receipt]
) -> tuple[list[Supply], int]:
    """Split receipts into usable and held quantities, by replaying each event.

    Also returns the quantity held under a receipt that is not recorded yet. Systems
    can record a hold before the receipt it belongs to.
    """
    holds = [h for h in records.holds if h.order_id == order_id]
    releases = [r for r in records.releases if r.order_id == order_id]
    names = [h.hold_id for h in holds]
    if len(holds) > 1 and (not all(names) or len(set(names)) != len(names)):
        raise ValueError("multiple holds require unique hold IDs")
    lots = {r.receipt_id or f"receipt:{i}": r for i, r in enumerate(receipts)}
    by_name = {h.hold_id: h for h in holds}

    def held_by(release: HoldRelease) -> InspectionHold | None:
        if release.hold_id:
            return by_name.get(release.hold_id)
        if len(holds) > 1:
            raise ValueError("release must identify its hold when ambiguous")
        return holds[0] if holds else None

    events = [(r.received_date, 0, i, r) for i, r in enumerate(receipts)]
    events += [(h.held_on, 2, i, h) for i, h in enumerate(holds)]
    for i, release in enumerate(releases):
        hold = held_by(release)
        if hold is None:
            continue  # The hold itself is not recorded yet.
        if release.released_on < hold.held_on:
            raise ValueError("release is earlier than its hold")
        # Stock released from an older hold can be held again the same day.
        order = 1 if release.released_on > hold.held_on else 3
        events.append((release.released_on, order, i, release))

    # Each segment is [receipt, quantity, usable from, hold name or None].
    segments: list[list] = []
    waiting: dict[str, int] = {}
    for when, _, index, row in sorted(events, key=lambda e: e[:3]):
        if isinstance(row, Receipt):
            lot = row.receipt_id or f"receipt:{index}"
            segments.append([lot, row.quantity, when, None])
            continue
        if isinstance(row, InspectionHold):
            if not row.receipt_id and len(receipts) > 1:
                raise ValueError("hold must identify its receipt when ambiguous")
            lot = row.receipt_id or next(iter(lots), "")
            if lot not in lots:
                waiting[row.hold_id] = row.quantity
                continue
            eligible = [s for s in segments if s[0] == lot and s[3] is None]
            quantity, name = row.quantity, row.hold_id
        else:
            source = held_by(row).hold_id
            if source in waiting:
                freed = waiting[source] if row.quantity is None else row.quantity
                if not 0 < freed <= waiting[source]:
                    raise ValueError("release quantity exceeds its hold")
                waiting[source] -= freed
                continue
            eligible = [s for s in segments if s[3] == source]
            held = sum(s[1] for s in eligible)
            quantity, name = held if row.quantity is None else row.quantity, None
        if type(quantity) is not int or quantity <= 0:
            raise ValueError("hold/release quantity must be positive")
        if sum(s[1] for s in eligible) < quantity:
            raise ValueError("hold/release quantity exceeds eligible stock")
        for segment in eligible:
            taken = min(quantity, segment[1])
            if taken:
                segment[1] -= taken
                segments.append([segment[0], taken, max(segment[2], when), name])
                quantity -= taken
    supply = [
        Supply(order_id, quantity, usable if name is None else None)
        for _, quantity, usable, name in segments
        if quantity
    ]
    return supply, sum(waiting.values())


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


def demand(records: Records, until: date = date.max) -> list[tuple]:
    """What each operation needs up to a day, in schedule order. Checks the records."""
    records.validate()
    offsets = {o.operation_id: timedelta(days=o.day_offset) for o in records.operations}
    needs = (
        (
            unit.start_date + offsets[bom.operation_id],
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
    return sorted(need for need in needs if need[0] <= until)


def plan(
    records: Records, supply: list[Supply], needs: list[tuple] | None = None
) -> Plan:
    """Give stock and supply to operations in schedule order.

    Pass `needs` from `demand` to plan the same records several times, or only up to
    a day. Later needs never change earlier ones.
    """
    if needs is None:
        needs = demand(records)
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

    lines = []
    for need, unit, operation, number, revision, quantity in needs:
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


def free_stock(records: Records) -> dict[tuple[str, str], int]:
    """Stock of each part left after what every operation and reservation needs."""
    left = plan(records, []).remaining_stock
    return {(s.part_number, s.revision): s.quantity for s in left}


def alternate_options(
    records: Records, line: Line, free: dict | None = None
) -> list[AlternateOption]:
    """Offer only free stock left after all base demand and reservations.

    Offers do not reserve stock; an approved action must replan all affected units.
    """
    free = free_stock(records) if free is None else free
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
