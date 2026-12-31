"""Claims taken from supplier messages, and the check that the text supports them.

A model proposes a claim. Code accepts it only when the quoted evidence is in the
message and states the claim's date, quantity, or kind, without negating it. This
matches words. It cannot tell whether the model understood what they mean.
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


# Words that state each kind without a date. A supplier who words it another way is
# rejected, which is the safer mistake.
CUES = {
    "on_schedule": (
        r"on schedule|on track|on time|unchanged|no changes?|nothing new|"
        r"no surprises|tracking to plan|is good|holds?|confirmed"
    ),
    "possible_delay": (
        r"may|might|could|delay\w*|slip\w*|late|risk\w*|tight|pressure|slow|"
        r"backed up|backlog|not promising|will advise|problem|issue|waiting"
    ),
}
NEGATION = r"(?:\b(?:no|not|never|cannot|without|unable)\b|n't\b|\bno longer\b)"


def clause_start(text: str, at: int) -> int:
    """Where the clause that holds position `at` begins."""
    breaks = re.finditer(r"[.;:!?,]\s|\bbut\b|\bnow\b", text[:at])
    return max((m.end() for m in breaks), default=0)


def negated(text: str, at: int) -> bool:
    """Whether a negation before `at`, in its clause, turns the statement round.

    "Will not land until June 6" still states June 6, so "until" and "before" after
    the negation keep the date.
    """
    lead = text[clause_start(text, at) : at]
    found = list(re.finditer(NEGATION, lead, re.IGNORECASE))
    if not found:
        return False
    return not re.search(r"\b(?:until|till|before)\b", lead[found[-1].end() :])


def cued(text: str, kind: str, spans: list[tuple[int, int]]) -> bool:
    """Whether a quote holds words that state `kind`, and they are not negated."""
    for match in re.finditer(rf"\b(?:{CUES[kind]})\b", text, re.IGNORECASE):
        inside = any(a <= match.start() and match.end() <= b for a, b in spans)
        if inside and not negated(text, match.start()):
            return True
    return False


def mentions(
    text: str, day: date, precision: str | None, contract: date
) -> list[tuple[int, int]]:
    """Where the text states `day`. A date with another year next to it is skipped."""
    days = [day]
    if precision == "week":
        # The text may name any day of that week.
        monday = day - timedelta(days=day.weekday())
        days = [monday + timedelta(days=i) for i in range(7)]
    found = []
    for d in days:
        names = (calendar.month_name[d.month], calendar.month_abbr[d.month])
        month = "(?:" + "|".join(names) + r")\.?"
        suffix = "(?:st|nd|rd|th)?"
        other_year = rf"(?![\s,.(]+(?:of\s+)?(?!{d.year}\b)(?:19|20)\d\d\b)"
        patterns = [
            (d.isoformat(), ""),
            (f"{month} {d.day}{suffix}", other_year),
            (f"{d.day}{suffix} (?:of )?{month}", other_year),
            (f"0?{d.month}/0?{d.day}", f"(?:/(?:{d.year}|{d.year % 100:02d}))?"),
        ]
        if d > contract:
            patterns.append((f"{(d - contract).days} days after", ""))
        for words, after in patterns:
            pattern = rf"(?<![\w/-])(?P<words>{words}){after}(?![\w/-])"
            for match in re.finditer(pattern, text, re.IGNORECASE):
                # A full stop after a short month may only end the sentence, so a
                # quote does not have to include it.
                start = match.start("words")
                found.append((start, start + len(match["words"].rstrip("."))))
    return found


def states(text: str, day: date, precision: str | None, contract: date) -> bool:
    return bool(mentions(text, day, precision, contract))


def accept(reading: Reading, message: Message, order: OrderLine) -> Claim:
    """Turn a model's reading into a claim, or raise `Unsupported`."""
    if message.order_id != order.order_id or message.supplier_id != order.supplier_id:
        raise Unsupported("message and order identities do not match")
    if message.known_on < order.known_on:
        raise Unsupported("message predates the known order")
    evidence = reading.evidence.strip()
    if reading.kind != "none" and (not evidence or evidence not in message.text):
        raise Unsupported("the evidence is not in the message")
    quotes = [m.start() for m in re.finditer(re.escape(evidence), message.text)]

    def quoted(day: date, precision: str | None) -> list[tuple[int, int]]:
        """Where the quote states a day, read in the whole message.

        A quote can stop before words that change it, such as another year.
        """
        return [
            (start, end)
            for start, end in mentions(
                message.text, day, precision, order.contract_date
            )
            if any(q <= start and end <= q + len(evidence) for q in quotes)
        ]

    if reading.kind in CUES:
        spans = [(q, q + len(evidence)) for q in quotes]
        if not cued(message.text, reading.kind, spans):
            raise Unsupported(f"the evidence does not say {reading.kind}")

    def read(value: str | None, precision: str | None) -> date | None:
        if value is None:
            return None
        try:
            day = date.fromisoformat(value)
        except ValueError:
            raise Unsupported(f"{value!r} is not a date") from None
        stated = quoted(day, precision)
        if not stated:
            raise Unsupported(f"the evidence does not state {value}")
        if all(negated(message.text, start) for start, _ in stated):
            raise Unsupported(f"the message negates {value}")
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
        if not 0 < quantity < order.quantity or first >= when:
            raise Unsupported("invalid split delivery quantity or date order")
        if reading.precision not in (None, "day"):
            raise Unsupported("split delivery requires exact days")
    elif reading.kind == "new_date" and (first is not None or quantity is not None):
        raise Unsupported("new_date cannot contain split delivery fields")
    if quantity is not None:
        # The 6 in "June 6" is not a quantity.
        dates = quoted(first, None) + quoted(when, None)
        numbers = re.finditer(rf"(?<![\w/-]){quantity}(?![\w/-])", message.text)
        if not any(
            any(q <= n.start() and n.end() <= q + len(evidence) for q in quotes)
            and not any(start <= n.start() < end for start, end in dates)
            for n in numbers
        ):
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
