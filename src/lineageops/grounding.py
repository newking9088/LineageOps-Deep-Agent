"""Check the agent's answer against what the tools returned, and write it out.

The model fills in `Answer`. A finding is kept only if one tool result shows all of
its values together. Code writes the factual lines from those values. The model's own
words are marked as not checked. When code has replanned with supplier statements, the
list of what may stop is taken from that result, not from the model.
"""

import json
import re
from collections.abc import Iterator
from typing import Annotated, Literal, NotRequired

from langchain.agents.middleware import AgentMiddleware, AgentState
from langchain_core.messages import AIMessage, ToolMessage
from pydantic import BaseModel, Field


class Finding(BaseModel):
    """One fact, with values copied from tool results. Leave out what you lack."""

    kind: Literal["may_stop", "supplier_said", "calculated"]
    order_id: str | None = None
    part_number: str | None = None
    alternate_part_number: str | None = None
    unit: int | None = None
    operation_id: str | None = None
    message_id: str | None = None
    quote: str | None = Field(None, description="Words that check_claim supported")
    needed_on: str | None = Field(None, description="ISO date the part is needed")
    ready_on: str | None = Field(
        None, description="ISO date from the planning system or its forecast"
    )
    supplier_date: str | None = Field(None, description="ISO date check_claim returned")
    short_quantity: int | None = None
    quantity: int | None = None


class Answer(BaseModel):
    """Your answer. Put every order, part, date, quantity, and quote in `findings`."""

    findings: list[Finding]
    recommendation: str = Field(description="What a person should decide, and why")
    unknown: str = Field("", description="What the tools could not tell you")


# The keys of a tool result that can show each field of a finding.
KEYS = {
    "order_id": ("order_id", "order_ids", "overdue_order_ids"),
    "part_number": ("part_number",),
    "alternate_part_number": ("part_number", "alternate_number"),
    "unit": ("unit",),
    "operation_id": ("operation_id",),
    "message_id": ("message_id", "message_ids"),
    "needed_on": ("needed_on", "first_needed_on"),
    "ready_on": ("ready_on", "expected", "date", "due_on", "contract_date"),
    "supplier_date": ("date", "first_date"),
    "short_quantity": ("short_quantity",),
    "quantity": ("quantity", "first_quantity", "received_quantity", "held_quantity"),
}
# Arguments that name what was asked about. Others, such as an assumed arrival
# date, are the model's own and prove nothing.
NAMING = ("order_id", "message_id", "unit", "operation_id", "part_number")
ASSUMED = ("assumed_arrival", "assumed_first_part")
IDS = re.compile(r"\b(?:PO|LO|MSG)-\d+\b|\bOP-[a-z]+-\d+\b|\b\d{4}-\d{2}-\d{2}\b")


def merge(old: list[str] | None, new: list[str]) -> list[str]:
    """Keep each result once. Every model call sees the earlier ones again."""
    return list(dict.fromkeys([*(old or []), *new]))


class EvidenceState(AgentState):
    evidence: NotRequired[Annotated[list[str], merge]]


def results(messages: list) -> list[str]:
    """What the tools returned, with each failed call marked."""
    asked = {
        call["id"]: call["args"]
        for message in messages
        if isinstance(message, AIMessage)
        for call in message.tool_calls
    }
    found = []
    for message in messages:
        if not isinstance(message, ToolMessage) or message.name == Answer.__name__:
            continue
        args = asked.get(message.tool_call_id, {})
        named = {k: v for k, v in args.items() if k in NAMING}
        if message.status == "error":
            found.append(json.dumps({"failed": message.name, **named}, sort_keys=True))
            continue
        try:
            result = json.loads(message.text)
        except ValueError:
            continue
        found.append(json.dumps({**named, "result": result}, sort_keys=True))
    return found


def records(node, context: dict | None = None) -> Iterator[dict[str, list]]:
    """Each object in a result, with the values of the objects that hold it."""
    if isinstance(node, list):
        for item in node:
            yield from records(item, context)
    if not isinstance(node, dict):
        return
    here = {k: list(v) for k, v in (context or {}).items()}
    for key, value in node.items():
        if key in ASSUMED:
            continue
        values = value if isinstance(value, list) else [value]
        here.setdefault(key, []).extend(
            v for v in values if not isinstance(v, (dict, list)) and v is not None
        )
    yield here
    for key, value in node.items():
        if key not in ASSUMED:
            yield from records(value, here)


def shows(record: dict, field: str, value) -> bool:
    if field == "quote":
        return any(value in quote for quote in record.get("quote", []))
    # A supplier's date and the planning system's date are different facts.
    if field == "supplier_date" and "quote" not in record:
        return False
    if field == "ready_on" and "quote" in record:
        return False
    if field == "alternate_part_number" and not (
        "spare_quantity" in record or "alternate_number" in record
    ):
        return False
    return any(value in record.get(key, []) for key in KEYS[field])


def supported(finding: Finding, seen: list[dict]) -> bool:
    values = finding.model_dump(exclude={"kind"}, exclude_none=True)
    return bool(values) and any(
        all(shows(record, field, value) for field, value in values.items())
        for record in seen
    )


def written(finding: Finding) -> str:
    """One finding as a line, written by code."""
    labels = {
        "order_id": "order {}",
        "part_number": "part {}",
        "alternate_part_number": "alternate {}",
        "unit": "unit {}",
        "operation_id": "{}",
        "message_id": "message {}",
        "quote": '"{}"',
        "needed_on": "needed {}",
        "ready_on": "expected {}",
        "supplier_date": "supplier says {}",
        "short_quantity": "short {}",
        "quantity": "quantity {}",
    }
    values = finding.model_dump(exclude={"kind"}, exclude_none=True)
    return "- " + ", ".join(labels[k].format(v) for k, v in values.items())


def missing(evidence: list[str]) -> str:
    """The calls that failed, so a reader knows what the answer lacks."""
    lines = []
    for item in map(json.loads, evidence):
        if name := item.pop("failed", None):
            about = "".join(f", {k} {v}" for k, v in item.items())
            lines.append(f"- {name}{about}")
    if not lines:
        return ""
    return "Evidence missing, because these calls failed\n" + "\n".join(lines)


def with_outlook(answer: Answer, evidence: list[str]) -> Answer:
    """Replace the model's list of stops with the one that code worked out."""
    found = [json.loads(item).get("result") for item in evidence]
    outlooks = [r for r in found if isinstance(r, dict) and "may_stop" in r]
    if not outlooks:
        return answer
    stops = [
        Finding(
            kind="may_stop",
            unit=x["unit"],
            operation_id=x["operation_id"],
            needed_on=x["needed_on"],
        )
        for x in outlooks[-1]["may_stop"]
    ]
    others = [f for f in answer.findings if f.kind != "may_stop"]
    return answer.model_copy(update={"findings": stops + others})


def render(answer: Answer, evidence: list[str], asked: str) -> str:
    """The checked answer as text."""
    read = [e for e in evidence if "failed" not in json.loads(e)]
    seen = [r for item in read for r in records(json.loads(item))]
    kept = [f for f in answer.findings if supported(f, seen)]
    parts = [lost] if (lost := missing(evidence)) else []
    for kind, title in (
        ("may_stop", "What may stop, and when"),
        ("supplier_said", "What the supplier said"),
        ("calculated", "What the planning system calculated"),
    ):
        if lines := [written(f) for f in kept if f.kind == kind]:
            parts.append(f"{title}\n" + "\n".join(lines))
    if not kept:
        parts.append("No finding could be checked against a tool result.")
    done = dict.fromkeys(
        f"- {r['status'][0]}: {r['outcome'][0]}"
        for r in seen
        if r.get("status") and r.get("outcome")
    )
    if done:
        parts.append("Actions\n" + "\n".join(done))
    parts.append(
        f"Recommendation (the model's words, not checked)\n{answer.recommendation}"
    )
    if answer.unknown:
        parts.append(f"Unknown\n{answer.unknown}")
    if left := [written(f) for f in answer.findings if f not in kept]:
        parts.append(
            "Left out, because no tool result shows these together\n" + "\n".join(left)
        )
    text = f"{answer.recommendation} {answer.unknown}"
    known = set(IDS.findall(" ".join(read) + " " + asked))
    if strange := [x for x in dict.fromkeys(IDS.findall(text)) if x not in known]:
        parts.append("Named above but in no tool result: " + ", ".join(strange))
    return "\n\n".join(parts)


class Evidence(AgentMiddleware):
    """Keep what the tools returned."""

    state_schema = EvidenceState

    def before_model(self, state, runtime):
        if found := results(state["messages"]):
            return {"evidence": found}

    async def abefore_model(self, state, runtime):
        return self.before_model(state, runtime)


class CheckedAnswer(Evidence):
    """End the run with an answer that code checked and wrote."""

    def before_agent(self, state, runtime):
        # An earlier question in this thread must not answer this one.
        return {"structured_response": None}

    async def abefore_agent(self, state, runtime):
        return self.before_agent(state, runtime)

    def after_agent(self, state, runtime):
        messages = state["messages"]
        answer = state.get("structured_response")
        last = next(m for m in reversed(messages) if isinstance(m, AIMessage))
        cut = last.response_metadata.get("finish_reason") == "length"
        problem = None
        if answer is None or cut:
            problem = "incomplete" if last.text.strip() else "empty"
            said = last.text.strip() or "The model returned no text."
            text = (
                "Incomplete run: there is no checked answer. The following was not "
                f"checked.\n\n{said}"
            )
            if lost := missing(state.get("evidence", [])):
                text += f"\n\n{lost}"
        else:
            asked = " ".join(m.text for m in messages if m.type == "human")
            answer = with_outlook(answer, state.get("evidence", []))
            text = render(answer, state.get("evidence", []), asked)
        marked = {"incomplete": problem} if problem else {}
        return {
            "structured_response": answer,
            "messages": [AIMessage(text, additional_kwargs=marked)],
        }

    async def aafter_agent(self, state, runtime):
        return self.after_agent(state, runtime)
