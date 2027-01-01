"""Replay a scenario day by day and score how likely each operation is to stop.

Both approaches use the same planner and forecast. They differ only in the claims
passed in: planning data alone gets none. Nothing here reads the answer key.
"""

from dataclasses import replace
from datetime import date, timedelta

from lineageops.claims import Claim
from lineageops.domain import Commitment, Records
from lineageops.forecast import Model, possible_slips, quantile
from lineageops.planning import Supply, demand, plan, planned_supply

Operation = tuple[int, str]
"""Unit number and operation ID."""

# Shares of past deliveries that slipped no more than the one assumed. An operation
# short at a low level is short even if deliveries go well.
LEVELS = (0, 0.25, 0.5, 0.75, 0.8, 0.85, 0.9, 0.92, 0.94, 0.95, 0.96, 0.97, 0.98, 0.99)


def latest_claims(claims: list[Claim], day: date) -> dict[str, Claim]:
    """The newest statement about each order that was known by `day`."""
    latest: dict[str, Claim] = {}
    for claim in sorted(claims, key=lambda c: (c.known_on, c.message_id)):
        if claim.known_on <= day and claim.kind != "none":
            latest[claim.order_id] = claim
    return latest


def stated_claims(claims: list[Claim], day: date) -> dict[str, Claim]:
    """Like `latest_claims`, but a vague delay does not erase a stated date."""
    dated = ("new_date", "split_delivery")
    stated: dict[str, Claim] = {}
    for claim in sorted(claims, key=lambda c: (c.known_on, c.message_id)):
        if claim.known_on > day or claim.kind == "none":
            continue
        kept = stated.get(claim.order_id)
        if claim.kind == "possible_delay" and kept and kept.kind in dated:
            continue
        stated[claim.order_id] = claim
    return stated


def apply_claims(
    records: Records, claims: list[Claim], day: date
) -> tuple[Records, list[Supply], set[str]]:
    """Return records and supply as the claims describe them, and the doubted orders.

    A claim counts until the planning system records a date on the same day or later.
    """
    changed: dict[str, date] = {}
    system: dict[str, date] = {}
    for commitment in sorted(records.commitments, key=lambda c: c.known_on):
        changed[commitment.order_id] = commitment.known_on
        system[commitment.order_id] = commitment.promised_date

    def newer(found: dict[str, Claim]) -> dict[str, Claim]:
        return {
            order_id: claim
            for order_id, claim in found.items()
            if claim.known_on > changed.get(order_id, date.min)
        }

    current = newer(stated_claims(claims, day))

    contract = {o.order_id: o.contract_date for o in records.orders}
    added = []
    for order_id, claim in current.items():
        if claim.kind in ("new_date", "split_delivery"):
            stated = claim.date
            if claim.precision == "week":
                monday = stated - timedelta(days=stated.weekday())
                sunday = monday + timedelta(days=6)
                if monday <= system.get(order_id, date.min) <= sunday:
                    continue  # The system holds an exact date the words allow.
                stated = sunday  # The latest date the words allow.
            added.append(Commitment(order_id, stated, claim.known_on))
        elif claim.kind == "on_schedule":
            added.append(Commitment(order_id, contract[order_id], claim.known_on))
    records = replace(records, commitments=records.commitments + added)

    supply = planned_supply(records, day)
    received = {r.order_id for r in records.receipts}
    for order_id, claim in current.items():
        if claim.kind != "split_delivery" or order_id in received:
            continue
        if claim.first_date is None or not claim.first_quantity:
            continue
        for index, item in enumerate(supply):
            if item.order_id == order_id and claim.first_quantity < item.quantity:
                first = max(claim.first_date, day + timedelta(days=1))
                supply[index : index + 1] = [
                    Supply(order_id, claim.first_quantity, first),
                    replace(item, quantity=item.quantity - claim.first_quantity),
                ]
                break

    latest = newer(latest_claims(claims, day))
    doubted = {o for o, c in latest.items() if c.kind == "possible_delay"}
    return records, supply, doubted


def scores(
    records: Records,
    model: Model,
    claims: list[Claim],
    day: date,
    horizon: int,
    levels: tuple = LEVELS,
) -> dict[Operation, tuple[date, float]]:
    """Need date and risk of each operation due in the next `horizon` days.

    Risk runs from 0 to 1. It is 1 when the operation is short even if every open
    delivery goes as well as any in the history.
    """
    known, supply, doubted = apply_claims(records.as_of(day), claims, day)
    orders = {o.order_id: o for o in known.orders}
    promised = {o.order_id: o.contract_date for o in known.orders}
    for commitment in sorted(known.commitments, key=lambda c: c.known_on):
        promised[commitment.order_id] = commitment.promised_date

    slips = {}
    for item in supply:
        order_id = item.order_id
        if item.available_on is None or item.available_on <= day or order_id in slips:
            continue
        if promised[order_id] != orders[order_id].contract_date:
            # The history measures delay against contract dates. A revised date
            # already includes the delay, so it is used as given.
            continue
        values = possible_slips(model, orders[order_id], promised[order_id], day)[0]
        if order_id in doubted:
            # A warned delay: assume only the outcomes that are late.
            values = [s for s in values if s > 0] or values
        slips[order_id] = values

    result: dict[Operation, tuple[date, float]] = {}
    last = day + timedelta(days=horizon)
    needs = demand(known, last)
    for level in levels:
        shifted = []
        for item in supply:
            values = slips.get(item.order_id)
            if values and item.available_on and item.available_on > day:
                slip = timedelta(days=quantile(values, level))
                moved = promised[item.order_id] + slip
                item = replace(item, available_on=max(moved, day + timedelta(days=1)))
            shifted.append(item)
        for line in plan(known, shifted, needs).lines:
            if not day < line.need_date <= last:
                continue
            operation = (line.unit, line.operation_id)
            risk = 1 - level if line.short else 0.0
            before = result.get(operation, (line.need_date, 0.0))[1]
            result[operation] = (line.need_date, max(before, risk))
    return result
