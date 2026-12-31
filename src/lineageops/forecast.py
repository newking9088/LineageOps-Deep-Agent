"""Forecast when an order will arrive, from the supplier's earlier deliveries.

The forecast learns delays relative to contract dates. Revised promises require a
different calibrated model; this model abstains instead of applying a delay twice.
"""

import math
from bisect import bisect_right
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
    low: date | None
    expected: date | None
    high: date | None
    late_probability: float | None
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
    if not values or not 0 <= share <= 1:
        raise ValueError("quantile needs observations and a share between zero and one")
    return values[max(0, math.ceil(share * len(values)) - 1)]


def possible_slips(
    model: Model, order: OrderLine, promised: date, day: date
) -> tuple[list[int], str]:
    """Past slips that can still happen after `day`, and whose they are."""
    slips = model.by_supplier.get(order.supplier_id, [])
    basis = "supplier"
    if len(slips) < MIN_HISTORY:
        slips, basis = model.pooled, "all suppliers"
    # The slips are sorted, so those too early to happen now are at the front.
    return slips[bisect_right(slips, (day - promised).days) :], basis


def predict(model: Model, order: OrderLine, promised: date, day: date) -> Forecast:
    """Forecast an order that has not arrived by the end of `day`."""
    if order.known_on > day:
        raise ValueError("order is not known at the forecast date")
    if promised != order.contract_date:
        return Forecast(
            order.order_id,
            None,
            None,
            None,
            1.0 if day >= order.contract_date else None,
            "revised promise: uncalibrated",
            0,
        )
    possible, basis = possible_slips(model, order, promised, day)
    if not possible:
        late = 1.0 if day >= order.contract_date else None
        return Forecast(order.order_id, None, None, None, late, "none", 0)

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
        sample_size=len(possible),
    )
