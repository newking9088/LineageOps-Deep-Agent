"""Test the forecast against what really happens. This reads the answer key.

Run `python -m lineageops.score_forecast`.

Each order is forecast a set number of days before its contract date, from the history
and from what was known that day.
"""

import argparse
import json
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import timedelta
from pathlib import Path

from lineageops.forecast import Model, fit, predict
from lineageops.generate import TEMPLATES, Scenario, generate


@dataclass(frozen=True)
class Case:
    late: bool
    in_range: bool | None
    width: int | None
    error: int | None
    promise_error: int
    late_probability: float | None
    pooled_probability: float | None
    order_id: str = ""
    family: str = ""
    basis: str = ""


def cases(scenario: Scenario, lead_days: int = 30) -> list[Case]:
    records = scenario.records
    models = {}
    truth = {t.order_id: t for t in scenario.truth}
    promises: dict[str, list] = {}
    for commitment in sorted(records.commitments, key=lambda c: c.known_on):
        promises.setdefault(commitment.order_id, []).append(commitment)
    received = defaultdict(list)
    for receipt in records.receipts:
        received[receipt.order_id].append(receipt)

    results = []
    for order in records.orders:
        day = order.contract_date - timedelta(days=lead_days)
        if order.known_on > day:
            continue
        quantity = sum(
            r.quantity for r in received[order.order_id] if r.known_on <= day
        )
        if quantity >= order.quantity:
            continue
        known_promises = [
            c for c in promises.get(order.order_id, []) if c.known_on <= day
        ]
        promised = (
            known_promises[-1].promised_date if known_promises else order.contract_date
        )
        if day not in models:
            models[day] = fit(records.as_of(day).history)
        model = models[day]
        pooled = Model({}, model.pooled)
        arrival = truth[order.order_id].deliveries[-1][0]
        forecast = predict(model, order, promised, day)
        base = predict(pooled, order, promised, day)
        results.append(
            Case(
                late=arrival > order.contract_date,
                in_range=(
                    forecast.low <= arrival <= forecast.high
                    if forecast.low is not None
                    else None
                ),
                width=(
                    (forecast.high - forecast.low).days
                    if forecast.low is not None
                    else None
                ),
                error=(
                    abs((arrival - forecast.expected).days)
                    if forecast.expected is not None
                    else None
                ),
                promise_error=abs((arrival - promised).days),
                late_probability=forecast.late_probability,
                pooled_probability=base.late_probability,
                order_id=order.order_id,
                family=truth[order.order_id].family,
                basis=forecast.basis,
            )
        )
    return results


def summarize(results: list[Case]) -> dict[str, float]:
    def mean(values) -> float:
        values = [value for value in values if value is not None]
        return sum(values) / len(values) if values else None

    late = [c for c in results if c.late]
    on_time = [c for c in results if not c.late]
    return {
        "orders": len(results),
        "date_forecasts": sum(c.error is not None for c in results),
        "abstentions": sum(c.error is None for c in results),
        "late_share": mean(c.late for c in results),
        "coverage": mean(c.in_range for c in results),
        "coverage_on_time": mean(c.in_range for c in on_time),
        "coverage_late": mean(c.in_range for c in late),
        "width_days": mean(c.width for c in results),
        "error_days": mean(c.error for c in results),
        # On the orders that have a forecast, so that the two errors compare.
        "promise_error_days": mean(
            c.promise_error for c in results if c.error is not None
        ),
        "promise_error_without_forecast": mean(
            c.promise_error for c in results if c.error is None
        ),
        # Brier score: mean squared error of a probability. Lower is better.
        "brier": mean(
            (c.late_probability - c.late) ** 2
            for c in results
            if None not in (c.late_probability, c.pooled_probability)
        ),
        "brier_pooled": mean(
            (c.pooled_probability - c.late) ** 2
            for c in results
            if None not in (c.late_probability, c.pooled_probability)
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--split", choices=sorted(TEMPLATES), default="held_out")
    parser.add_argument("--seeds", type=int, default=20)
    parser.add_argument("--lead-days", type=int, default=30)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    results = []
    for seed in range(1, args.seeds + 1):
        results += cases(generate(seed, args.split), args.lead_days)
    print(f"{args.split}, seeds 1 to {args.seeds}, {args.lead_days} days ahead")
    for name, value in summarize(results).items():
        print(f"{name:20} {value}")
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "split": args.split,
                    "seeds": args.seeds,
                    "lead_days": args.lead_days,
                    "summary": summarize(results),
                    "by_family": {
                        family: summarize([c for c in results if c.family == family])
                        for family in sorted({c.family for c in results})
                    },
                    "cases": [asdict(c) for c in results],
                },
                indent=2,
                allow_nan=False,
            ),
            encoding="utf-8",
        )


if __name__ == "__main__":
    main()
