"""Apply validated supplier claims to future supply without changing receipt facts."""

from collections import defaultdict
from datetime import date, timedelta

from lineageops.claims import Claim
from lineageops.domain import Records
from lineageops.planning import Supply, planned_supply


def evidence_supply(records: Records, day: date, claims: list[Claim]) -> list[Supply]:
    known = records.as_of(day)
    base = planned_supply(known, day)
    orders = {o.order_id: o for o in known.orders}
    latest = {}
    for claim in sorted(claims, key=lambda c: (c.known_on, c.message_id)):
        if claim.known_on > day:
            continue
        if (
            claim.order_id not in orders
            or claim.part_number != orders[claim.order_id].part_number
        ):
            raise ValueError("claim does not match known order")
        if claim.kind != "none":
            latest[claim.order_id] = claim
    commitments = {}
    for row in known.commitments:
        commitments[row.order_id] = max(
            commitments.get(row.order_id, date.min), row.known_on
        )
    received = defaultdict(int)
    for row in known.receipts:
        received[row.order_id] += row.quantity
    replaced = {}
    for order_id, claim in latest.items():
        # Structured commitments win ties and supersede older messages.
        if claim.known_on <= commitments.get(order_id, date.min):
            continue
        order = orders[order_id]
        remaining = order.quantity - received[order_id]
        if remaining <= 0 or claim.kind == "possible_delay":
            continue
        tomorrow = day + timedelta(days=1)
        if claim.kind == "on_schedule":
            replaced[order_id] = [
                Supply(order_id, remaining, max(order.contract_date, tomorrow))
            ]
        elif claim.kind == "new_date":
            if claim.date is None:
                raise ValueError("dated claim has no date")
            # Use the end of the week, not Monday as an exact arrival.
            arrival = claim.date + timedelta(days=6 if claim.precision == "week" else 0)
            replaced[order_id] = [Supply(order_id, remaining, max(arrival, tomorrow))]
        elif claim.kind == "split_delivery":
            if (
                claim.first_quantity is None
                or claim.first_date is None
                or claim.date is None
            ):
                raise ValueError("incomplete split claim")
            first = max(0, claim.first_quantity - received[order_id])
            if first > remaining:
                raise ValueError("split exceeds remaining quantity")
            replaced[order_id] = [
                Supply(order_id, q, max(arrival, tomorrow))
                for q, arrival in (
                    (first, claim.first_date),
                    (remaining - first, claim.date),
                )
                if q
            ]
    # planned_supply emits receipt segments first and the outstanding segment last.
    result = []
    last = {s.order_id: i for i, s in enumerate(base)}
    for i, supply in enumerate(base):
        if supply.order_id in replaced and last[supply.order_id] == i:
            result.extend(replaced[supply.order_id])
        else:
            result.append(supply)
    return result
