"""Measures from docs/evaluation.md, worked out from daily risk scores."""

from dataclasses import dataclass
from datetime import date

from lineageops.replay import Operation

# For each decision day, the need date and risk of each operation coming up.
Daily = dict[date, dict[Operation, tuple[date, float]]]


@dataclass(frozen=True)
class Run:
    """One approach on one scenario, with what really stopped."""

    daily: Daily
    stops: dict[Operation, date]


def highest(run: Run) -> dict[Operation, float]:
    result: dict[Operation, float] = {}
    for day in run.daily.values():
        for operation, (_, risk) in day.items():
            result[operation] = max(risk, result.get(operation, 0.0))
    return result


def threshold_for(runs: list[Run], rate: float) -> float:
    """The lowest alert threshold that keeps the false-alert rate within `rate`."""
    quiet = [
        risk
        for run in runs
        for operation, risk in highest(run).items()
        if operation not in run.stops
    ]
    for threshold in sorted({r for r in quiet if r > 0} | {1.0}):
        if sum(r >= threshold - 1e-9 for r in quiet) <= rate * len(quiet):
            return threshold
    return float("inf")


def first_alerts(run: Run, threshold: float) -> dict[Operation, date]:
    first: dict[Operation, date] = {}
    for day in sorted(run.daily):
        for operation, (_, risk) in run.daily[day].items():
            if risk >= threshold - 1e-9:
                first.setdefault(operation, day)
    return first


def measure(runs: list[Run], threshold: float) -> dict[str, float]:
    stops = missed = quiet = false = top = days = 0
    leads: list[int] = []
    for run in runs:
        first = first_alerts(run, threshold)
        seen = highest(run)
        for operation in seen:
            if operation in run.stops:
                stops += 1
                if operation in first:
                    leads.append((run.stops[operation] - first[operation]).days)
                else:
                    missed += 1
            else:
                quiet += 1
                false += operation in first
        for _day, scored in run.daily.items():
            due = [run.stops[o] for o in scored if o in run.stops]
            if not due:
                continue
            days += 1
            ranked = sorted(
                (need, -risk, operation)
                for operation, (need, risk) in scored.items()
                if risk >= threshold - 1e-9
            )
            if ranked:
                need, _, operation = ranked[0]
                top += operation in run.stops and need == min(due)
    return {
        "stops": stops,
        "missed_share": missed / stops if stops else float("nan"),
        "lead_days": sum(leads) / len(leads) if leads else float("nan"),
        "false_alert_rate": false / quiet if quiet else float("nan"),
        "top_priority": top / days if days else float("nan"),
    }


def lead_by_scenario(runs: list[Run], threshold: float) -> list[float]:
    """Mean warning days in each scenario, at one threshold for all of them."""
    return [measure([run], threshold)["lead_days"] for run in runs]
