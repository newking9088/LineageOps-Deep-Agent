"""Records for an invented engine assembly line.

Records that change over time carry `known_on`, the day the planning side learned of
them. Replay must not use a record before that day.
"""

from collections import defaultdict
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
    revision: str = "A"
    alternate_revision: str = "A"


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
    receipt_id: str = ""


@dataclass(frozen=True)
class InspectionHold:
    """Received stock that cannot be used until released."""

    order_id: str
    quantity: int
    held_on: date
    known_on: date
    receipt_id: str = ""
    hold_id: str = ""


@dataclass(frozen=True)
class HoldRelease:
    order_id: str
    released_on: date
    known_on: date
    hold_id: str = ""
    quantity: int | None = None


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
    known_on: date | None = None

    def __post_init__(self) -> None:
        # Legacy history was observed on receipt; explicit ingestion lags remain valid.
        if self.known_on is None:
            object.__setattr__(self, "known_on", self.received_date)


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
            return [
                r
                for r in rows
                if (getattr(r, "known_on", None) or getattr(r, "received_date", day))
                <= day
            ]

        return Records(**{f.name: known(getattr(self, f.name)) for f in fields(self)})

    def validate(self) -> None:
        """Validate an input snapshot before planning; static tables are initial state.

        Empty part/supplier catalogs are allowed for small standalone planning cases.
        When supplied, those catalogs must resolve every referenced identity.
        """

        def unique(rows, key):
            values = [getattr(row, key) for row in rows]
            if len(values) != len(set(values)):
                raise ValueError(f"duplicate {key}")
            return set(values)

        orders = unique(self.orders, "order_id")
        parts = unique(self.parts, "number")
        suppliers = unique(self.suppliers, "supplier_id")
        operations = unique(self.operations, "operation_id")
        units = unique(self.units, "number")
        unique(self.messages, "message_id")
        for name in ("bom", "stock", "reservations", "orders", "receipts", "holds"):
            for row in getattr(self, name):
                if type(row.quantity) is not int or row.quantity <= 0:
                    raise ValueError(f"{name}: quantity must be a positive integer")
                if (
                    parts
                    and hasattr(row, "part_number")
                    and row.part_number not in parts
                ):
                    raise ValueError(f"{name}: unknown part")
        by_order = {o.order_id: o for o in self.orders}
        for name in ("commitments", "receipts", "holds", "releases", "messages"):
            for row in getattr(self, name):
                if row.order_id not in orders:
                    raise ValueError(f"{name}: unknown order")
                if row.known_on < by_order[row.order_id].known_on:
                    raise ValueError(f"{name}: event learned before order")
        for row in self.orders + self.parts:
            if suppliers and row.supplier_id not in suppliers:
                raise ValueError("unknown supplier")
        for row in self.messages:
            if row.supplier_id != by_order[row.order_id].supplier_id:
                raise ValueError("message supplier does not match order")
        for row in self.bom:
            if row.operation_id not in operations or row.first_unit > row.last_unit:
                raise ValueError("invalid BOM operation or effectivity")
        for row in self.alternates:
            if row.first_unit > row.last_unit or (
                parts and {row.part_number, row.alternate_number} - parts
            ):
                raise ValueError("invalid alternate")
        for name, event in (
            ("receipts", "received_date"),
            ("holds", "held_on"),
            ("releases", "released_on"),
            ("history", "received_date"),
        ):
            for row in getattr(self, name):
                if row.known_on is not None and row.known_on < getattr(row, event):
                    raise ValueError(f"{name}: learned before event")
        stock = {}
        for row in self.stock:
            key = (row.part_number, row.revision)
            stock[key] = stock.get(key, 0) + row.quantity
        for row in self.reservations:
            if row.unit not in units or row.operation_id not in operations:
                raise ValueError("reservation references unknown unit or operation")
            key = (row.part_number, row.revision)
            stock[key] = stock.get(key, 0) - row.quantity
            if stock[key] < 0:
                raise ValueError("reservations exceed stock")
        receipts = defaultdict(list)
        for receipt in self.receipts:
            receipts[receipt.order_id].append(receipt)
        for order in self.orders:
            rows = receipts[order.order_id]
            if sum(r.quantity for r in rows) > order.quantity:
                raise ValueError("receipts exceed ordered quantity")
            ids = [r.receipt_id for r in rows if r.receipt_id]
            if len(ids) != len(set(ids)):
                raise ValueError("duplicate receipt_id")
        commitments = {}
        for row in self.commitments:
            key = (row.order_id, row.known_on)
            if key in commitments and commitments[key] != row.promised_date:
                raise ValueError("conflicting commitments at the same time")
            commitments[key] = row.promised_date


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
