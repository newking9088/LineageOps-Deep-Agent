"""Chronological paired baseline evaluation. Defaults to cached model readings only.

No answer key is passed to the extraction callable. Actual supply is used only
after generating predictions, to score operation-level alerts.
"""

import argparse
import hashlib
import json
import platform
import time
from dataclasses import asdict
from datetime import timedelta
from importlib.metadata import version
from pathlib import Path

from lineageops.budget import PRICE_VERSION, Budget
from lineageops.claims import Unsupported
from lineageops.evidence import evidence_supply
from lineageops.extract import MODEL, SYSTEM, Extractor, openai_model
from lineageops.generate import generate
from lineageops.planning import actual_supply, plan, planned_supply


def digest(value):
    return hashlib.sha256(
        json.dumps(value, default=str, sort_keys=True).encode()
    ).hexdigest()


def operations(result):
    rows = {}
    for line in result.lines:
        key = (line.unit, line.operation_id)
        need, short = rows.get(key, (line.need_date, False))
        rows[key] = (need, short or line.short)
    return rows


def replay(scenario, extract_claim, *, horizon_days=45):
    if horizon_days < 1:
        raise ValueError("horizon must be positive")
    records = scenario.records
    records.validate()
    scheduled = operations(plan(records, []))
    if not scheduled:
        raise ValueError("replay requires scheduled operations")
    start = min(need for need, _ in scheduled.values()) - timedelta(days=horizon_days)
    end = max(need for need, _ in scheduled.values()) - timedelta(days=1)
    messages = sorted(records.messages, key=lambda m: (m.known_on, m.message_id))
    orders = {o.order_id: o for o in records.orders}
    position, claims, extraction_rows = 0, [], []
    alerts = {"structured": {}, "extraction": {}}
    rankings = {name: [] for name in alerts}
    day = start
    while day <= end:
        while position < len(messages) and messages[position].known_on <= day:
            message = messages[position]
            position += 1
            try:
                claim = extract_claim(message, orders[message.order_id])
                if (
                    claim.message_id != message.message_id
                    or claim.order_id != message.order_id
                    or claim.known_on != message.known_on
                ):
                    raise ValueError("extraction returned mismatched provenance")
                claims.append(claim)
                extraction_rows.append({"status": "accepted", "claim": asdict(claim)})
            except Unsupported:
                extraction_rows.append(
                    {"status": "rejected", "message_id": message.message_id}
                )
        known = records.as_of(day)
        supplies = {
            "structured": planned_supply(known, day),
            "extraction": evidence_supply(known, day, claims),
        }
        for name, supply in supplies.items():
            predicted = operations(plan(known, supply))
            ranked = sorted(
                (need, key)
                for key, (need, short) in predicted.items()
                if short and day < need <= day + timedelta(days=horizon_days)
            )
            for _, key in ranked:
                alerts[name].setdefault(key, day)
            rankings[name].append((day, ranked[0][1] if ranked else None))
        day += timedelta(days=1)
    # The grader sees the answer key only after predictions are complete.
    truth = operations(plan(records, actual_supply(scenario.truth)))
    reports = {}
    for name, first_alerts in alerts.items():
        rows = [
            {
                "unit": key[0],
                "operation_id": key[1],
                "need_date": need,
                "stopped": stopped,
                "first_alert": first_alerts.get(key),
                "warning_days": (
                    (need - first_alerts[key]).days
                    if key in first_alerts and stopped
                    else None
                ),
            }
            for key, (need, stopped) in sorted(truth.items())
        ]
        stops = [r for r in rows if r["stopped"]]
        safe = [r for r in rows if not r["stopped"]]
        leads = [r["warning_days"] for r in stops if r["warning_days"] is not None]
        priority = []
        for decision_day, selected in rankings[name]:
            actual = sorted(
                (need, key)
                for key, (need, stopped) in truth.items()
                if stopped
                and decision_day < need <= decision_day + timedelta(days=horizon_days)
            )
            if actual:
                # Equally early operations all count as a correct first priority.
                priority.append(
                    selected in {key for need, key in actual if need == actual[0][0]}
                )
        reports[name] = {
            "operations": rows,
            "summary": {
                "stops": len(stops),
                "nonstops": len(safe),
                "missed_stops": sum(r["first_alert"] is None for r in stops),
                "false_alerts": sum(r["first_alert"] is not None for r in safe),
                "false_alert_rate": sum(r["first_alert"] is not None for r in safe)
                / len(safe)
                if safe
                else None,
                "mean_warning_days": sum(leads) / len(leads) if leads else None,
                "top_priority_accuracy": sum(priority) / len(priority)
                if priority
                else None,
            },
        }
    return {"baselines": reports, "extractions": extraction_rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--split", choices=("dev", "held_out"), default="held_out")
    parser.add_argument("--message-signal", type=float, default=0.7)
    parser.add_argument("--horizon-days", type=int, default=45)
    parser.add_argument(
        "--live", action="store_true", help="allow paid calls for cache misses"
    )
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--budget-usd", type=float, default=5)
    parser.add_argument("--cache", type=Path, default=Path("data/extractions"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    scenario = generate(args.seed, args.split, args.message_signal)
    budget = Budget(
        Path("data/spend.sqlite3"),
        args.budget_usd,
        args.model,
        legacy_path=Path("data/spend.json"),
    )
    extractor = Extractor(
        openai_model(args.model) if args.live else None,
        budget,
        args.cache,
        model_name=args.model,
        cache_only=not args.live,
    )
    before, started = budget.spent, time.perf_counter()
    report = replay(scenario, extractor.claim, horizon_days=args.horizon_days)
    source = {
        p.name: p.read_text(encoding="utf-8-sig")
        for p in Path(__file__).parent.glob("*.py")
    }
    report["manifest"] = {
        "schema_version": 1,
        "seed": args.seed,
        "split": args.split,
        "message_signal": args.message_signal,
        "horizon_days": args.horizon_days,
        "dataset_sha256": digest(asdict(scenario.records)),
        "source_sha256": digest(source),
        "prompt_sha256": digest(SYSTEM),
        "model": args.model,
        "python": platform.python_version(),
        "app_version": version("lineageops"),
        "dependencies": {
            name: version(name) for name in ("langchain-openai", "pydantic")
        },
        "price_version": PRICE_VERSION,
        "new_calls": extractor.calls,
        "incremental_estimated_usd": budget.spent - before,
        "historical_cache_cost_usd": None,
        "elapsed_seconds": time.perf_counter() - started,
        "comparison": "fixed horizon; actual false-alert rates, not matched rates",
        "extraction_trials": 1,
        "cache_reuse_is_not_an_independent_trial": True,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(report, default=str, indent=2, allow_nan=False), encoding="utf-8"
    )
    print(
        json.dumps(
            {name: value["summary"] for name, value in report["baselines"].items()},
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
