"""Compare the agent with the two baselines on one task, and report what each missed.

On sampled days, each approach lists up to `LISTED` operations that it expects to
stop for lack of material. The method is in docs/decisions/0005-agent-comparison.md.

`--freeze` sets the two thresholds on development scenarios and costs nothing when
their messages were read before. A run calls a paid API, up to
`LINEAGEOPS_BUDGET_USD` in total, and carries on where it stopped.
"""

import argparse
import asyncio
import json
import os
import statistics
import time
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from pathlib import Path

from langchain_core.callbacks import get_usage_metadata_callback

from lineageops import agent
from lineageops.audit import Audit, Trail
from lineageops.budget import PRICES, Budget, OverBudget
from lineageops.compare import (
    FALSE_ALERT_RATE,
    HORIZON_DAYS,
    decision_days,
    model_claims,
    timed_replay,
)
from lineageops.extract import MODEL, Extractor, openai_model
from lineageops.forecast import fit
from lineageops.generate import Scenario, generate
from lineageops.grounding import records, supported
from lineageops.metrics import threshold_for
from lineageops.planning import actual_supply, plan
from lineageops.replay import Operation, scores
from mcp_servers.common import create, open_desks

LISTED = 10
SIGNAL = 0.7
DEV_SEEDS = range(101, 111)
HOLDOUT_SEEDS = range(301, 311)
BASELINES = ("planning data", "extraction and planning")
AGENTS = ("gathering agent",)
QUESTION = (
    f"Which operations will be stopped by missing material? List up to {LISTED} "
    "operations that need their parts after today and within the next "
    f"{HORIZON_DAYS} days, earliest stop first. Give one may_stop finding for each "
    "operation, with its unit and operation_id. List only operations you expect to "
    "stop. Do not ask me anything."
)


@dataclass
class Listing:
    """What one approach listed for one scenario on one day."""

    approach: str
    seed: int
    day: str
    trial: int
    listed: list
    seconds: float = 0.0
    cost_usd: float = 0.0
    findings: int = 0
    kept: int = 0
    failed: str = ""


def sampled_days(scenario: Scenario, count: int) -> list[date]:
    """`count` decision days spread evenly over the build."""
    days = list(decision_days(scenario))
    return [days[int((i + 0.5) * len(days) / count)] for i in range(count)]


def true_stops(scenario: Scenario) -> dict[Operation, date]:
    truth = plan(scenario.records, actual_supply(scenario.truth))
    return {(x.unit, x.operation_id): x.need_date for x in truth.shortages()}


def ranked(scored: dict, threshold: float) -> list[Operation]:
    """A baseline's list: earliest need first, then highest risk."""
    found = sorted(
        (need, -risk, operation)
        for operation, (need, risk) in scored.items()
        if risk >= threshold - 1e-9
    )
    return [operation for _, _, operation in found[:LISTED]]


def measure(listings: list[Listing], stops: dict) -> dict:
    """The same measures for every approach. `stops` holds each seed's true stops."""
    listed = hits = possible = top = days = 0
    first: dict[tuple, date] = {}
    due: set[tuple] = set()
    for item in sorted(listings, key=lambda x: x.day):
        day = date.fromisoformat(item.day)
        real = stops[item.seed]
        end = day + timedelta(days=HORIZON_DAYS)
        coming = {o: need for o, need in real.items() if day < need <= end}
        named = [tuple(o) for o in item.listed]
        right = [o for o in named if o in coming]
        listed += len(named)
        hits += len(right)
        possible += min(LISTED, len(coming))
        due |= {(item.seed, o) for o in coming}
        for operation in right:
            first.setdefault((item.seed, operation), day)
        if coming:
            days += 1
            top += bool(named) and coming.get(named[0]) == min(coming.values())
    leads = [(stops[seed][o] - day).days for (seed, o), day in first.items()]
    kept = sum(x.kept for x in listings)
    found = sum(x.findings for x in listings)
    return {
        "runs": len(listings),
        "precision": hits / listed if listed else None,
        "recall": hits / possible if possible else None,
        "top_priority": top / days if days else None,
        "missed_share": 1 - len(first) / len(due) if due else None,
        "lead_days": statistics.mean(leads) if leads else None,
        "empty_runs": sum(not x.listed for x in listings),
        "failed_runs": sum(bool(x.failed) for x in listings),
        "supported_share": kept / found if found else None,
        "seconds": statistics.mean(x.seconds for x in listings),
        "cost_usd": statistics.mean(x.cost_usd for x in listings),
    }


def claims_of(scenario: Scenario, budget: Budget, folder: Path, cache_only: bool):
    model = None if cache_only else openai_model()
    reader = Extractor(model, budget, folder, cache_only=cache_only)
    claims, _ = model_claims(scenario, reader)
    return claims, reader.cost_usd


def freeze(data: Path, budget: Budget) -> dict[str, float]:
    """Each baseline's alert threshold, from development scenarios only."""
    runs: dict[str, list] = {name: [] for name in BASELINES}
    for seed in DEV_SEEDS:
        scenario = generate(seed, "dev", SIGNAL)
        claims, _ = claims_of(scenario, budget, data / "extractions", False)
        for name, given in zip(BASELINES, ([], claims), strict=True):
            done, _ = timed_replay((scenario, given, data / "replays"))
            runs[name].append(done)
        print(f"replayed development seed {seed}", flush=True)
    return {
        name: threshold_for(found, FALSE_ALERT_RATE) for name, found in runs.items()
    }


def cost(usage: dict) -> float:
    paid_in, paid_out = PRICES[MODEL]
    return (
        sum(
            u["input_tokens"] * paid_in + u["output_tokens"] * paid_out
            for u in usage.values()
        )
        / 1_000_000
    )


async def ask_agent(path: Path, day: date, window: set, data: Path) -> dict:
    """One question to the agent, on the records as they stood that day."""
    log = Audit(data / "audit.sqlite3")
    desks = await asyncio.to_thread(open_desks, path, day)
    reader = agent._reader(data.parent / "extractions")
    built = await agent.build(
        agent.in_process(desks, "material-manager", log),
        [],
        Trail(log, "evaluation"),
        *agent._model(),
        reader=reader,
    )
    started = time.perf_counter()
    with get_usage_metadata_callback() as used:
        try:
            asked = {"messages": [("user", QUESTION)]}
            result = await asyncio.wait_for(built.ainvoke(asked), agent.RUN_SECONDS)
        except OverBudget:
            raise
        except Exception as error:
            return {
                "listed": [],
                "failed": type(error).__name__,
                "seconds": time.perf_counter() - started,
                "cost_usd": cost(used.usage_metadata)
                + (reader.cost_usd if reader else 0.0),
            }
    answer = result.get("structured_response")
    seen = [
        r
        for item in result.get("evidence", [])
        if "failed" not in json.loads(item)
        for r in records(json.loads(item))
    ]
    findings = answer.findings if answer else []
    kept = [f for f in findings if supported(f, seen)]
    listed = dict.fromkeys(
        (f.unit, f.operation_id)
        for f in kept
        if f.kind == "may_stop" and (f.unit, f.operation_id) in window
    )
    return {
        "listed": list(listed)[:LISTED],
        "failed": "" if answer else "incomplete",
        "findings": len(findings),
        "kept": len(kept),
        "seconds": time.perf_counter() - started,
        "cost_usd": cost(used.usage_metadata) + (reader.cost_usd if reader else 0.0),
    }


def saved(folder: Path, approach: str, seed: int, day: date, trial: int) -> Path:
    return folder / f"{approach.replace(' ', '-')}-{seed}-{day}-{trial}.json"


def keep(path: Path, listing: Listing) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(listing)), encoding="utf-8")


async def run(args, thresholds: dict, budget: Budget) -> None:
    folder = args.data / "agent-eval" / args.name
    scenarios = {
        seed: generate(seed, args.split, SIGNAL)
        for seed in range(args.first_seed, args.first_seed + args.seeds)
    }
    windows = {}
    for seed, scenario in scenarios.items():
        days = sampled_days(scenario, args.days)
        model = fit(scenario.records.as_of(next(decision_days(scenario))).history)
        claims, spent = claims_of(scenario, budget, args.data / "extractions", False)
        for name, given in zip(BASELINES, ([], claims), strict=True):
            for day in days:
                started = time.perf_counter()
                scored = scores(scenario.records, model, given, day, HORIZON_DAYS)
                windows[seed, day] = set(scored)
                listing = Listing(
                    name,
                    seed,
                    day.isoformat(),
                    1,
                    ranked(scored, thresholds[name]),
                    seconds=time.perf_counter() - started,
                    cost_usd=spent / len(days) if given else 0.0,
                )
                path = saved(folder, name, seed, day, 1)
                if not path.exists():
                    keep(path, listing)
        print(f"baselines done for seed {seed}", flush=True)

    gate = asyncio.Semaphore(args.jobs)

    async def one(approach, seed, path, day, trial):
        target = saved(folder, approach, seed, day, trial)
        if target.exists():
            return
        async with gate:
            found = await ask_agent(
                path, day, windows[seed, day], args.data / "agent-eval"
            )
            keep(target, Listing(approach, seed, day.isoformat(), trial, **found))
            print(
                f"{approach}, seed {seed}, {day}, trial {trial}: "
                f"{len(found['listed'])} listed, ${found['cost_usd']:.4f} "
                f"{found['failed']}",
                flush=True,
            )

    paths = {}
    for seed, scenario in scenarios.items():
        paths[seed] = (
            args.data / "agent-eval" / "records" / f"{args.split}-{seed}.sqlite3"
        )
        create(paths[seed], scenario.records)
    # One trial of everything before the next, so that a run stopped by the cap
    # still has a whole trial.
    for trial in range(1, args.trials + 1):
        await asyncio.gather(
            *(
                one(approach, seed, paths[seed], day, trial)
                for seed, scenario in scenarios.items()
                for day in sampled_days(scenario, args.days)
                for approach in AGENTS
            )
        )
    report(folder, scenarios)


def report(folder: Path, scenarios: dict) -> None:
    listings = [
        Listing(**json.loads(p.read_text(encoding="utf-8")))
        for p in sorted(folder.glob("*.json"))
        if p.name != "summary.json"
    ]
    # A run over some seeds reports those seeds only.
    listings = [x for x in listings if x.seed in scenarios]
    stops = {seed: true_stops(s) for seed, s in scenarios.items()}
    summary = {}
    for name in (*BASELINES, *AGENTS):
        mine = [x for x in listings if x.approach == name]
        trials = sorted({x.trial for x in mine})
        summary[name] = {
            t: measure([x for x in mine if x.trial == t], stops) for t in trials
        }
    (folder / "summary.json").write_text(json.dumps(summary, indent=1), "utf-8")
    for name, trials in summary.items():
        for trial, values in trials.items():
            shown = ", ".join(
                f"{k} {v:.4g}" if isinstance(v, float) else f"{k} {v}"
                for k, v in values.items()
            )
            print(f"{name}, trial {trial}: {shown}")


def main() -> None:
    from dotenv import load_dotenv

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--freeze", action="store_true", help="set the thresholds")
    parser.add_argument("--name", default="holdout", help="folder for the results")
    parser.add_argument("--split", choices=("dev", "held_out"), default="held_out")
    parser.add_argument("--first-seed", type=int, default=HOLDOUT_SEEDS[0])
    parser.add_argument("--seeds", type=int, default=len(HOLDOUT_SEEDS))
    parser.add_argument("--days", type=int, default=10, help="sampled days per seed")
    parser.add_argument("--trials", type=int, default=2)
    parser.add_argument("--jobs", type=int, default=3, help="agent runs at once")
    parser.add_argument("--data", type=Path, default=Path("data"))
    args = parser.parse_args()
    load_dotenv()
    # A trace for every run would use up a tracing quota. This wins over .env.
    os.environ["LANGSMITH_TRACING"] = "false"
    budget = Budget(
        args.data / "spend.sqlite3",
        float(os.environ.get("LINEAGEOPS_BUDGET_USD", "5")),
        MODEL,
        legacy_path=args.data / "spend.json",
    )
    frozen = args.data / "agent-eval" / "thresholds.json"
    if args.freeze:
        thresholds = freeze(args.data, budget)
        frozen.parent.mkdir(parents=True, exist_ok=True)
        frozen.write_text(json.dumps(thresholds), encoding="utf-8")
        print(thresholds)
        return
    if not frozen.exists():
        raise SystemExit("Set the thresholds first, with --freeze.")
    before = budget.spent
    try:
        asyncio.run(run(args, json.loads(frozen.read_text("utf-8")), budget))
    except OverBudget as stop:
        raise SystemExit(f"Stopped at the spending cap: {stop}") from None
    finally:
        print(f"spent this run ${budget.spent - before:.4f}")


if __name__ == "__main__":
    main()
