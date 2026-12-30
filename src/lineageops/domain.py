"""Records for an invented engine assembly line.

Records that change over time carry `known_on`, the day the planning side learned of
them. Replay must not use a record before that day.
"""

from dataclasses import dataclass, field, fields
from datetime import date
from datetime import date as date_type


@dataclass(frozen=True)
class Supplier:
    supplier_id: str
    name: str


@dataclass(frozen=True)
class Part:
    number: str
    description: str
    supplier_id: str


@dataclass(frozen=True)
class BomLine:
    """A purchased part used by one operation, for a range of units."""

    operation_id: str
    part_number: str
    quantity: int
    first_unit: int
    last_unit: int
    revision: str = "A"


@dataclass(frozen=True)
class Operation:
    operation_id: str
    module: str
    day_offset: int


@dataclass(frozen=True)
class Unit:
    number: int
    start_date: date


@dataclass(frozen=True)
class Alternate:
    """An approved substitute, valid only for the units listed."""

    part_number: str
    alternate_number: str
    first_unit: int
    last_unit: int


@dataclass(frozen=True)
class Stock:
    part_number: str
    quantity: int
    revision: str = "A"


@dataclass(frozen=True)
class Reservation:
    """Stock set aside for one operation on one unit."""

    part_number: str
    unit: int
    operation_id: str
    quantity: int
    revision: str = "A"


@dataclass(frozen=True)
class OrderLine:
    order_id: str
    part_number: str
    supplier_id: str
    quantity: int
    contract_date: date
    known_on: date
    revision: str = "A"


@dataclass(frozen=True)
class Commitment:
    """The receipt date the planning system shows, as the supplier last promised it."""

    order_id: str
    promised_date: date
    known_on: date


@dataclass(frozen=True)
class Receipt:
    order_id: str
    quantity: int
    received_date: date
    known_on: date


@dataclass(frozen=True)
class InspectionHold:
    """Received stock that cannot be used until released."""

    order_id: str
    quantity: int
    held_on: date
    known_on: date


@dataclass(frozen=True)
class HoldRelease:
    order_id: str
    released_on: date
    known_on: date


@dataclass(frozen=True)
class Message:
    message_id: str
    supplier_id: str
    order_id: str
    text: str
    known_on: date


@dataclass(frozen=True)
class PastDelivery:
    """A finished order line, for forecasting from earlier events."""

    supplier_id: str
    contract_date: date
    received_date: date


@dataclass
class Records:
    """Everything an approach may read."""

    suppliers: list[Supplier] = field(default_factory=list)
    parts: list[Part] = field(default_factory=list)
    operations: list[Operation] = field(default_factory=list)
    bom: list[BomLine] = field(default_factory=list)
    units: list[Unit] = field(default_factory=list)
    alternates: list[Alternate] = field(default_factory=list)
    stock: list[Stock] = field(default_factory=list)
    reservations: list[Reservation] = field(default_factory=list)
    orders: list[OrderLine] = field(default_factory=list)
    commitments: list[Commitment] = field(default_factory=list)
    receipts: list[Receipt] = field(default_factory=list)
    holds: list[InspectionHold] = field(default_factory=list)
    releases: list[HoldRelease] = field(default_factory=list)
    messages: list[Message] = field(default_factory=list)
    history: list[PastDelivery] = field(default_factory=list)

    def as_of(self, day: date) -> "Records":
        """Return only what was known by the end of `day`.

        The full records hold the whole timeline, including receipts that have not
        happened yet. Give an approach the result of this, never the full records.
        """

        def known(rows: list) -> list:
            return [r for r in rows if getattr(r, "known_on", day) <= day]

        return Records(**{f.name: known(getattr(self, f.name)) for f in fields(self)})


@dataclass(frozen=True)
class MessageTruth:
    """What a message says, for scoring extraction. Only the grader may read it.

    `date` is what the message states, which is not always what happens.
    """

    message_id: str
    order_id: str
    kind: str
    date: date_type | None = None
    precision: str | None = None
    first_date: date_type | None = None
    first_quantity: int | None = None


@dataclass(frozen=True)
class OrderTruth:
    """What really happens to an order line. Only the grader may read it."""

    order_id: str
    family: str
    deliveries: tuple[tuple[date, int], ...]
    held_until: date | None = None
