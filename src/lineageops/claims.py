"""Claims taken from supplier messages, and the check that the text supports them.

A model proposes a claim. Code accepts it only when the quoted evidence is in the
message and states the claim's date and quantity. The check reads dates the supplier
may write. It cannot tell whether the model understood what a date means.
"""

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, Field

from lineageops.domain import Message, OrderLine

Kind = Literal["new_date", "possible_delay", "split_delivery", "on_schedule", "none"]


class Reading(BaseModel):
    """What the model is asked to return for one message."""

    kind: Kind = Field(
        description=(
            "new_date: a new arrival date. possible_delay: a risk with no date. "
            "split_delivery: part arrives first and the rest later. on_schedule: the "
            "order is fine or unchanged, however briefly that is said, including a "
            "withdrawn delay. none: nothing about whether the order will arrive on "
            "time."
        )
    )
    date: str | None = Field(
        description="ISO date the order, or the rest of it, is now said to arrive"
    )
    precision: Literal["day", "week"] | None = Field(
        description="week when the message names a week; give that week's Monday"
    )
    first_date: str | None = Field(description="ISO date of the first part, if split")
    first_quantity: int | None = Field(description="Quantity in the first part")
    evidence: str = Field(
        description="Exact words copied from the message that support the fields"
    )


@dataclass(frozen=True)
class Claim:
    message_id: str
    order_id: str
    part_number: str
    known_on: date
    kind: str
    date: date | None
    precision: str | None
    """How sure the date is: `day` or `week`."""
    first_date: date | None
    first_quantity: int | None
    evidence: str

    @property
    def date_meaning(self) -> str | None:
        return "supplier's stated arrival" if self.date else None


class Unsupported(ValueError):
    """The quoted text does not support the claim."""


def spellings(day: date, contract: date) -> list[str]:
    """Patterns for the ways a message may state `day`."""
    names = (calendar.month_name[day.month], calendar.month_abbr[day.month])
    month = "(?:" + "|".join(names) + r")\.?"
    year = rf"(?:,?\s+{day.year})?(?!,?\s+\d{{4}})"
    patterns = [
        day.isoformat(),
        rf"{month} {day.day}(?:st|nd|rd|th)?{year}",
        rf"{day.day}(?:st|nd|rd|th)? (?:of )?{month}{year}",
        rf"0?{day.month}/0?{day.day}(?:/{day.year})?",
    ]
    if day > contract:
        patterns.append(rf"{(day - contract).days} days after")
    return [rf"(?<![\w/-]){p}(?![\w/-])" for p in patterns]


def states(evidence: str, day: date, precision: str | None, contract: date) -> bool:
    days = [day]
    if precision == "week":
        # The text may name any day of that week.
        monday = day - timedelta(days=day.weekday())
        days = [monday + timedelta(days=i) for i in range(7)]
    return any(
        re.search(pattern, evidence, re.IGNORECASE)
        for d in days
        for pattern in spellings(d, contract)
    )


def accept(reading: Reading, message: Message, order: OrderLine) -> Claim:
    """Turn a model's reading into a claim, or raise `Unsupported`."""
    if message.order_id != order.order_id or message.supplier_id != order.supplier_id:
        raise Unsupported("message and order identities do not match")
    if message.known_on < order.known_on:
        raise Unsupported("message predates the known order")
    evidence = reading.evidence.strip()
    if reading.kind != "none" and (not evidence or evidence not in message.text):
        raise Unsupported("the evidence is not in the message")

    def read(value: str | None, precision: str | None) -> date | None:
        if value is None:
            return None
        try:
            day = date.fromisoformat(value)
        except ValueError:
            raise Unsupported(f"{value!r} is not a date") from None
        if not states(evidence, day, precision, order.contract_date):
            raise Unsupported(f"the evidence does not state {value}")
        if precision == "week":
            day -= timedelta(days=day.weekday())
        return day

    # Other kinds carry no date, so whatever the model put there is dropped unread.
    dated = reading.kind in ("new_date", "split_delivery")
    when = read(reading.date, reading.precision) if dated else None
    first = read(reading.first_date, None) if dated else None
    quantity = reading.first_quantity if dated else None
    if reading.kind == "split_delivery":
        if first is None or quantity is None or when is None:
            raise Unsupported("split delivery needs both dates and first quantity")
        if not 0 < quantity < order.quantity or first > when:
            raise Unsupported("invalid split delivery quantity or date order")
        if reading.precision not in (None, "day"):
            raise Unsupported("split delivery requires exact days")
    elif reading.kind == "new_date" and (first is not None or quantity is not None):
        raise Unsupported("new_date cannot contain split delivery fields")
    if quantity is not None:
        if not re.search(rf"(?<![\w/-]){quantity}(?![\w/-])", evidence):
            raise Unsupported(f"the evidence does not state quantity {quantity}")
    if dated and when is None:
        raise Unsupported(f"{reading.kind} needs a date")
    return Claim(
        message_id=message.message_id,
        order_id=order.order_id,
        part_number=order.part_number,
        known_on=message.known_on,
        kind=reading.kind,
        date=when,
        precision=(reading.precision or "day") if when else None,
        first_date=first,
        first_quantity=quantity,
        evidence=evidence,
    )
