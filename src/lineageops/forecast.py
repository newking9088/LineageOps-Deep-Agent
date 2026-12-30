"""Forecast when an order will arrive, from the supplier's earlier deliveries.

The forecast takes how far past deliveries slipped and applies that to the latest
promised date, dropping outcomes that can no longer happen. It reads only the records
it is given and does not read messages.
"""

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from lineageops.domain import OrderLine, PastDelivery

# A supplier with fewer deliveries than this is forecast from all suppliers together.
MIN_HISTORY = 20
LOW, MIDDLE, HIGH = 0.1, 0.5, 0.9


@dataclass(frozen=True)
class Forecast:
    order_id: str
    low: date
    expected: date
    high: date
    late_probability: float
    """Chance of arriving after the contract date."""
    basis: str
    """`supplier`, `all suppliers`, or `none` when nothing was ever this late."""
    sample_size: int


@dataclass(frozen=True)
class Model:
    by_supplier: dict[str, list[int]]
    pooled: list[int]


def fit(history: list[PastDelivery]) -> Model:
    by_supplier: dict[str, list[int]] = defaultdict(list)
    for delivery in history:
        slip = (delivery.received_date - delivery.contract_date).days
        by_supplier[delivery.supplier_id].append(slip)
    pooled = sorted(s for slips in by_supplier.values() for s in slips)
    return Model({k: sorted(v) for k, v in by_supplier.items()}, pooled)


def quantile(values: list[int], share: float) -> int:
    """The smallest value with at least `share` of the sorted values at or below it."""
    return values[max(0, math.ceil(share * len(values)) - 1)]


def possible_slips(
    model: Model, order: OrderLine, promised: date, day: date
) -> tuple[list[int], str, int]:
    """Past slips that can still happen, their basis, and the sample they came from."""
    slips = model.by_supplier.get(order.supplier_id, [])
    basis = "supplier"
    if len(slips) < MIN_HISTORY:
        slips, basis = model.pooled, "all suppliers"
    earliest = day + timedelta(days=1)
    possible = [s for s in slips if promised + timedelta(days=s) >= earliest]
    return possible, basis, len(slips)


def predict(model: Model, order: OrderLine, promised: date, day: date) -> Forecast:
    """Forecast an order that has not arrived by the end of `day`."""
    earliest = day + timedelta(days=1)
    possible, basis, sample_size = possible_slips(model, order, promised, day)
    if not possible:
        late = 1.0 if earliest > order.contract_date else 0.0
        return Forecast(order.order_id, earliest, earliest, earliest, late, "none", 0)

    def at(share: float) -> date:
        return promised + timedelta(days=quantile(possible, share))

    late = sum(promised + timedelta(days=s) > order.contract_date for s in possible)
    return Forecast(
        order_id=order.order_id,
        low=at(LOW),
        expected=at(MIDDLE),
        high=at(HIGH),
        late_probability=late / len(possible),
        basis=basis,
        sample_size=sample_size,
    )
