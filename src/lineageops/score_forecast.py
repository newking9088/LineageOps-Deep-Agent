"""Test the forecast against what really happens. This reads the answer key.

Run `python -m lineageops.score_forecast`.

Each order is forecast a set number of days before its contract date, from the history
and from what was known that day.
"""

import argparse
from dataclasses import dataclass
from datetime import timedelta

from lineageops.forecast import Model, fit, predict
from lineageops.generate import TEMPLATES, Scenario, generate


@dataclass(frozen=True)
class Case:
    late: bool
    in_range: bool
    width: int
    error: int
    promise_error: int
    late_probability: float
    pooled_probability: float


def cases(scenario: Scenario, lead_days: int = 30) -> list[Case]:
    records = scenario.records
    model = fit(records.history)
    pooled = Model({}, model.pooled)
    truth = {t.order_id: t for t in scenario.truth}
    promises: dict[str, list] = {}
    for commitment in sorted(records.commitments, key=lambda c: c.known_on):
        promises.setdefault(commitment.order_id, []).append(commitment)
    received = {}
    for receipt in records.receipts:
        first = received.get(receipt.order_id, receipt.known_on)
        received[receipt.order_id] = min(first, receipt.known_on)

    results = []
    for order in records.orders:
        day = order.contract_date - timedelta(days=lead_days)
        if received.get(order.order_id, day + timedelta(days=1)) <= day:
            continue
        promised = [c for c in promises[order.order_id] if c.known_on <= day][-1]
        arrival = truth[order.order_id].deliveries[-1][0]
        forecast = predict(model, order, promised.promised_date, day)
        base = predict(pooled, order, promised.promised_date, day)
        results.append(
            Case(
                late=arrival > order.contract_date,
                in_range=forecast.low <= arrival <= forecast.high,
                width=(forecast.high - forecast.low).days,
                error=abs((arrival - forecast.expected).days),
                promise_error=abs((arrival - promised.promised_date).days),
                late_probability=forecast.late_probability,
                pooled_probability=base.late_probability,
            )
        )
    return results


def summarize(results: list[Case]) -> dict[str, float]:
    def mean(values) -> float:
        values = list(values)
        return sum(values) / len(values) if values else float("nan")

    late = [c for c in results if c.late]
    on_time = [c for c in results if not c.late]
    return {
        "orders": len(results),
        "late_share": mean(c.late for c in results),
        "coverage": mean(c.in_range for c in results),
        "coverage_on_time": mean(c.in_range for c in on_time),
        "coverage_late": mean(c.in_range for c in late),
        "width_days": mean(c.width for c in results),
        "error_days": mean(c.error for c in results),
        "promise_error_days": mean(c.promise_error for c in results),
        # Brier score: mean squared error of a probability. Lower is better.
        "brier": mean((c.late_probability - c.late) ** 2 for c in results),
        "brier_pooled": mean((c.pooled_probability - c.late) ** 2 for c in results),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--split", choices=sorted(TEMPLATES), default="held_out")
    parser.add_argument("--seeds", type=int, default=20)
    parser.add_argument("--lead-days", type=int, default=30)
    args = parser.parse_args()
    results = []
    for seed in range(1, args.seeds + 1):
        results += cases(generate(seed, args.split), args.lead_days)
    print(f"{args.split}, seeds 1 to {args.seeds}, {args.lead_days} days ahead")
    for name, value in summarize(results).items():
        print(f"{name:20} {value:.4g}")


if __name__ == "__main__":
    main()
