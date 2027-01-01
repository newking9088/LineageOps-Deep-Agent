"""Compare warnings from planning data alone with warnings that also read messages.

Run `python -m lineageops.compare`. This calls a paid API for messages not read
before. `--reader key` reads messages from the answer key instead, which costs
nothing and shows the most that perfect reading could add.

The method is in docs/comparison.md.
"""

import argparse
import hashlib
import json
import os
import pickle
import platform
import statistics
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import timedelta
from importlib.metadata import version
from pathlib import Path

from lineageops.budget import PRICE_VERSION, Budget, OverBudget
from lineageops.claims import Claim, Unsupported
from lineageops.desk import HORIZON_DAYS
from lineageops.extract import MODEL, SYSTEM, WORKERS, Extractor, matches, openai_model
from lineageops.forecast import fit
from lineageops.generate import TEMPLATES, Scenario, generate
from lineageops.metrics import Run, lead_by_scenario, measure, threshold_for
from lineageops.planning import actual_supply, plan
from lineageops.replay import scores

# Set from development scenarios before the held-out comparison was run. See
# docs/comparison.md, and change only through a decision record.
FALSE_ALERT_RATE = 0.15
OTHER_RATES = (0.20, 0.25)
STEP_DAYS = 7
"""Model calls in flight at once."""


def decision_days(scenario: Scenario):
    offsets = [o.day_offset for o in scenario.records.operations]
    starts = [u.start_date for u in scenario.records.units]
    day = min(starts) - timedelta(days=HORIZON_DAYS)
    while day < max(starts) + timedelta(days=max(offsets)):
        yield day
        day += timedelta(days=STEP_DAYS)


def replay(scenario: Scenario, claims: list[Claim]) -> Run:
    records = scenario.records
    days = list(decision_days(scenario))
    model = fit(records.as_of(days[0]).history)
    daily = {day: scores(records, model, claims, day, HORIZON_DAYS) for day in days}
    truth = plan(records, actual_supply(scenario.truth))
    stops = {
        (line.unit, line.operation_id): line.need_date for line in truth.shortages()
    }
    return Run(daily, stops)


def digest(value) -> str:
    return hashlib.sha256(repr(value).encode()).hexdigest()


def code_version() -> str:
    """Changes when any code changes, so that saved replays are not reused."""
    files = sorted(Path(__file__).parent.glob("*.py"))
    return hashlib.sha256(b"".join(f.read_bytes() for f in files)).hexdigest()


def timed_replay(job: tuple[Scenario, list[Claim], Path]) -> tuple[Run, float]:
    """Replay a scenario, or load the result if this replay was finished before."""
    scenario, claims, folder = job
    asked = repr((code_version(), scenario, claims)).encode()
    saved = folder / f"{hashlib.sha256(asked).hexdigest()}.pickle"
    if saved.exists():
        # Written by this function on this machine, never taken from elsewhere.
        return pickle.loads(saved.read_bytes())
    started = time.perf_counter()
    done = replay(scenario, claims), time.perf_counter() - started
    folder.mkdir(parents=True, exist_ok=True)
    part = saved.with_suffix(".tmp")
    part.write_bytes(pickle.dumps(done))
    part.replace(saved)
    return done


def key_claims(scenario: Scenario) -> list[Claim]:
    """What a perfect reader would take from each message."""
    orders = {o.order_id: o for o in scenario.records.orders}
    messages = {m.message_id: m for m in scenario.records.messages}
    return [
        Claim(
            message_id=t.message_id,
            order_id=t.order_id,
            part_number=orders[t.order_id].part_number,
            known_on=messages[t.message_id].known_on,
            kind=t.kind,
            date=t.date,
            precision=t.precision,
            first_date=t.first_date,
            first_quantity=t.first_quantity,
            evidence=messages[t.message_id].text,
        )
        for t in scenario.message_truth
    ]


def model_claims(
    scenario: Scenario, extractor: Extractor
) -> tuple[list[Claim], dict[str, int]]:
    orders = {o.order_id: o for o in scenario.records.orders}
    truth = {t.message_id: t for t in scenario.message_truth}

    def read(message):
        try:
            return extractor.claim(message, orders[message.order_id])
        except Unsupported:
            return None

    with ThreadPoolExecutor(WORKERS) as pool:
        read_all = list(pool.map(read, scenario.records.messages))
    claims = [c for c in read_all if c]
    counts = {
        "messages": len(read_all),
        "rejected": len(read_all) - len(claims),
        "wrong": sum(not matches(c, truth[c.message_id]) for c in claims),
    }
    return claims, counts


def report(results: dict[str, list[list[Run]]]) -> dict:
    """`results` holds, for each approach, one list of scenario runs per trial."""
    summary: dict = {}
    for rate in (FALSE_ALERT_RATE, *OTHER_RATES):
        for name, trials in results.items():
            rows = [measure(runs, threshold_for(runs, rate)) for runs in trials]
            summary[f"{name} at {rate:.0%}"] = {
                key: [
                    statistics.mean(r[key] for r in rows),
                    min(r[key] for r in rows),
                    max(r[key] for r in rows),
                ]
                for key in rows[0]
            }
    return summary


def lead_gains(results: dict[str, list[list[Run]]]) -> list[float]:
    """Extra warning days from messages in each scenario, averaged over trials."""

    def leads(runs):
        return lead_by_scenario(runs, threshold_for(runs, FALSE_ALERT_RATE))

    base = leads(results["planning data"][0])
    trials = [leads(runs) for runs in results["with messages"]]
    return [statistics.mean(t[i] for t in trials) - b for i, b in enumerate(base)]


def show(summary: dict) -> None:
    for name, values in summary.items():
        print(name)
        for key, (mean, low, high) in values.items():
            spread = f"  ({low:.4g} to {high:.4g})" if high - low > 1e-9 else ""
            print(f"  {key:18} {mean:.4g}{spread}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--split", choices=sorted(TEMPLATES), default="held_out")
    parser.add_argument("--first-seed", type=int, default=101)
    parser.add_argument("--seeds", type=int, default=10)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--message-signal", type=float, default=0.7)
    parser.add_argument("--reader", choices=("model", "key"), default="model")
    parser.add_argument(
        "--trace", action="store_true", help="trace model calls, if .env enables it"
    )
    parser.add_argument(
        "--jobs", type=int, default=2, help="replays at once; each needs memory"
    )
    parser.add_argument("--data", type=Path, default=Path("data"))
    args = parser.parse_args()
    if not args.trace:
        # One trace per message would use up a tracing quota. This wins over .env.
        os.environ["LANGSMITH_TRACING"] = "false"

    started = time.perf_counter()
    scenarios = [
        generate(seed, args.split, args.message_signal)
        for seed in range(args.first_seed, args.first_seed + args.seeds)
    ]
    trials = args.trials if args.reader == "model" else 1
    if args.reader == "model":
        model = openai_model()
        limit = float(os.environ.get("LINEAGEOPS_BUDGET_USD", "5"))
        budget = Budget(
            args.data / "spend.sqlite3",
            limit,
            MODEL,
            legacy_path=args.data / "spend.json",
        )
        before = budget.spent

    folder = args.data / "replays"
    jobs = [(s, [], folder) for s in scenarios]
    reading = []
    spent = cost = 0.0
    for trial in range(1, trials + 1):
        for scenario in scenarios:
            if args.reader == "key":
                claims = key_claims(scenario)
            else:
                cache = args.data / "extractions"
                if trial > 1:
                    cache = cache / f"trial-{trial}"
                extractor = Extractor(model, budget, cache)
                try:
                    claims, counts = model_claims(scenario, extractor)
                except OverBudget as stop:
                    raise SystemExit(f"Stopped at the spending cap: {stop}") from None
                reading.append(counts)
                cost += extractor.cost_usd
            jobs.append((scenario, claims, folder))
    reading_seconds = time.perf_counter() - started
    if args.reader == "model":
        spent = budget.spent - before

    done = []
    with ProcessPoolExecutor(args.jobs) as pool:
        for result in pool.map(timed_replay, jobs):
            done.append(result)
            print(f"replayed {len(done)} of {len(jobs)}", flush=True)
    count = len(scenarios)
    runs = [run for run, _ in done]
    batches = [runs[i : i + count] for i in range(0, len(runs), count)]
    results = {"planning data": batches[:1], "with messages": batches[1:]}

    summary = report(results)
    last = args.first_seed + args.seeds - 1
    print(
        f"{args.split}, seeds {args.first_seed} to {last}, "
        f"message signal {args.message_signal}, reader {args.reader}, {trials} trials"
    )
    show(summary)
    totals = {k: sum(c[k] for c in reading) for k in (reading[0] if reading else {})}
    if totals:
        print(f"claims over all trials: {totals}")
        print(f"cost of these claims ${cost:.4f}, spent this run ${spent:.4f}")
    gains = lead_gains(results)
    print(
        f"extra warning days per scenario at {FALSE_ALERT_RATE:.0%}: "
        + ", ".join(f"{g:.1f}" for g in gains)
    )
    planning = statistics.mean(s for _, s in done[:count])
    messages = statistics.mean(s for _, s in done[count:])
    print(
        f"replay per scenario: {planning:.0f} s planning data, "
        f"{messages:.0f} s with messages; reading took {reading_seconds:.0f} s"
    )
    print(f"{time.perf_counter() - started:.0f} s in total")

    args.data.mkdir(parents=True, exist_ok=True)
    out = args.data / (
        f"compare-{args.split}-{args.reader}-signal{args.message_signal}.json"
    )
    record = {
        "summary": summary,
        "lead_gain_by_scenario": gains,
        "claims": totals,
        "cost_usd": cost,
        "run": {
            "split": args.split,
            "seeds": [args.first_seed, last],
            "message_signal": args.message_signal,
            "reader": args.reader,
            "trials": trials,
            "false_alert_target": FALSE_ALERT_RATE,
            "step_days": STEP_DAYS,
            "horizon_days": HORIZON_DAYS,
            "model": MODEL,
            "price_date": PRICE_VERSION,
            "code_sha256": code_version(),
            "records_sha256": digest([s.records for s in scenarios]),
            "prompt_sha256": digest(SYSTEM),
            "python": platform.python_version(),
            "packages": {n: version(n) for n in ("langchain-openai", "pydantic")},
        },
    }
    out.write_text(json.dumps(record, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
