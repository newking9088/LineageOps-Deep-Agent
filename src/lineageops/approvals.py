"""Recovery actions, and the approval each one needs before it is recorded.

The model can only propose. The run then pauses until a person decides, and code
records the action if it is still exactly what that person saw. Recording an action
changes nothing else: no order is placed and no stock moves.
"""

import json
import sqlite3
from collections import Counter
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from langchain.tools import ToolRuntime, tool
from langchain_core.tools import BaseTool
from langgraph.types import interrupt

from lineageops.audit import Audit
from lineageops.desk import EngineeringDesk
from lineageops.planning import alternate_options
from mcp_servers.access import caller_id, may_act

OPEN, RECORDED, REJECTED, REFUSED = "waiting", "recorded", "rejected", "refused"
OUTCOMES = {
    RECORDED: "A person approved this action, and it is recorded. Nothing was ordered "
    "and no stock moved.",
    REJECTED: "A person did not approve this action. Nothing was recorded.",
    REFUSED: "It was approved, but a check failed. Nothing was recorded.",
}


class NotEligible(ValueError):
    """The action cannot be taken on today's records."""


def use_alternate(
    desk: EngineeringDesk,
    used: Counter,
    unit: int,
    operation_id: str,
    part_number: str,
    alternate_number: str,
) -> tuple[dict, str]:
    """The exact action, and what a person needs to know to decide on it."""
    wanted = (unit, operation_id, part_number)
    line = next(
        (
            x
            for x in desk.open_shortages
            if (x.unit, x.operation_id, x.part_number) == wanted
        ),
        None,
    )
    if line is None:
        raise NotEligible(f"{part_number} is not short for unit {unit} {operation_id}")
    for option in alternate_options(desk.records, line):
        spare = option.available_quantity - used[option.part_number, option.revision]
        if option.part_number == alternate_number and spare >= line.short_quantity:
            break
    else:
        raise NotEligible(
            f"{alternate_number} is not approved for unit {unit} with enough spare "
            f"stock to cover {line.short_quantity}"
        )
    action = {
        "kind": "use_alternate",
        "unit": unit,
        "operation_id": operation_id,
        "part_number": part_number,
        "revision": line.revision,
        "alternate_number": alternate_number,
        "alternate_revision": option.revision,
        "quantity": line.short_quantity,
    }
    return action, (
        f"Use {line.short_quantity} of {alternate_number} revision {option.revision} "
        f"in place of {part_number} revision {line.revision} for unit {unit}, "
        f"{operation_id}, needed {line.need_date}. {spare} are spare, after what every "
        "unit already needs, so no other unit loses stock."
    )


def expedite_order(
    desk: EngineeringDesk, used: Counter, order_id: str
) -> tuple[dict, str]:
    """The exact action, and what a person needs to know to decide on it."""
    blocked = [x for x in desk.open_shortages if order_id in x.order_ids]
    if not blocked:
        raise NotEligible(f"no open shortage waits for order {order_id!r}")
    first = blocked[0]
    return {"kind": "expedite_order", "order_id": order_id}, (
        f"Ask the supplier to bring forward order {order_id} for {first.part_number}. "
        f"{len(blocked)} operations wait for it, first unit {first.unit} "
        f"{first.operation_id}, needed {first.need_date} and expected "
        f"{first.ready_on or 'on an unknown date'}."
    )


KINDS: dict[str, Callable] = {
    "use_alternate": use_alternate,
    "expedite_order": expedite_order,
}


def action_key(desk: EngineeringDesk, request: dict) -> str:
    """What makes two actions the same: one per short line, and one per order."""
    names = ("order_id", "unit", "operation_id", "part_number")
    target = [request["target"].get(name) for name in names]
    return json.dumps([desk.name, request["kind"], *target])


def printable(text: str) -> str:
    """One line with nothing that can move the cursor or reorder what is shown."""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


class Actions:
    """Proposals and recorded actions, kept in one file.

    Each step is written to the audit log before it is saved here. So the log can hold
    a step that a crash undid, but no action is saved without an event.
    """

    def __init__(self, path: Path, log: Audit):
        self.path, self.log = path, log
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._transaction() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS proposals (id TEXT PRIMARY KEY, "
                "request TEXT NOT NULL, action TEXT NOT NULL, summary TEXT NOT NULL, "
                "reason TEXT NOT NULL, data_version TEXT NOT NULL, "
                "state TEXT NOT NULL, note TEXT NOT NULL, "
                "decided_by TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS actions (key TEXT PRIMARY KEY, "
                "scenario TEXT NOT NULL, action TEXT NOT NULL, "
                "proposal TEXT NOT NULL UNIQUE, data_version TEXT NOT NULL, "
                "approved_by TEXT NOT NULL, recorded_at TEXT NOT NULL)"
            )

    @contextmanager
    def _transaction(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            # Takes the write lock now, so nothing changes between check and write.
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _log(
        self,
        event: str,
        desk: EngineeringDesk,
        run: str,
        person: str,
        action: dict,
        state: str,
        **details,
    ) -> None:
        self.log.write(
            source="approvals",
            event=event,
            name=action["kind"],
            run=run,
            caller=person,
            inputs=action,
            outcome=state,
            scenario=desk.name,
            data_version=desk.version,
            **details,
        )

    @staticmethod
    def _recorded(db, desk: EngineeringDesk) -> list[dict]:
        rows = db.execute("SELECT action FROM actions WHERE scenario=?", (desk.name,))
        return [json.loads(row["action"]) for row in rows]

    def recorded(self, desk: EngineeringDesk) -> list[dict]:
        with self._transaction() as db:
            return self._recorded(db, desk)

    def _check(self, db, desk: EngineeringDesk, request: dict) -> tuple[dict, str]:
        """Work the action out from today's records, or say why it cannot be taken."""
        key = action_key(desk, request)
        if db.execute("SELECT 1 FROM actions WHERE key=?", (key,)).fetchone():
            raise NotEligible("an action for this is already recorded")
        used = Counter()
        for done in self._recorded(db, desk):
            if done["kind"] == "use_alternate":
                part = done["alternate_number"], done["alternate_revision"]
                used[part] += done["quantity"]
        return KINDS[request["kind"]](desk, used, **request["target"])

    def propose(
        self,
        desk: EngineeringDesk,
        name: str,
        request: dict,
        reason: str,
        person: str,
        run: str = "",
    ) -> dict:
        """Save what the person will be shown. Repeating a call returns the first."""
        reason = printable(reason)
        with self._transaction() as db:
            find = "SELECT * FROM proposals WHERE id=?"
            if not db.execute(find, (name,)).fetchone():
                action, summary = self._check(db, desk, request)
                self._log(
                    "proposal", desk, run, person, action, OPEN, reason=reason, id=name
                )
                saved = (json.dumps(request), json.dumps(action), summary, reason)
                db.execute(
                    "INSERT INTO proposals VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (name, *saved, desk.version, OPEN, "", ""),
                )
            return dict(db.execute(find, (name,)).fetchone())

    def decide(
        self,
        desk: EngineeringDesk,
        name: str,
        approved: bool,
        person: str,
        note: str = "",
        run: str = "",
    ) -> dict:
        """Close a proposal, and record its action if it was approved and still holds.

        The first decision stands. Repeating it changes nothing.
        """
        with self._transaction() as db:
            find = "SELECT * FROM proposals WHERE id=?"
            saved = dict(db.execute(find, (name,)).fetchone())
            if saved["state"] != OPEN:
                return saved
            state = REJECTED
            if approved:
                state, note = self._record(db, desk, saved, person)
            self._log(
                "decision",
                desk,
                run,
                person,
                json.loads(saved["action"]),
                state,
                id=name,
                approved=approved,
                note=note,
                proposed_on=saved["data_version"],
            )
            db.execute(
                "UPDATE proposals SET state=?, note=?, decided_by=? WHERE id=?",
                (state, note, person, name),
            )
            return saved | {"state": state, "note": note, "decided_by": person}

    def _record(
        self, db, desk: EngineeringDesk, saved: dict, person: str
    ) -> tuple[str, str]:
        if saved["data_version"] != desk.version:
            return REFUSED, "the records changed after this was proposed"
        request = json.loads(saved["request"])
        try:
            action, _ = self._check(db, desk, request)
        except NotEligible as error:
            return REFUSED, str(error)
        if action != json.loads(saved["action"]):
            return REFUSED, "the action is no longer the one that was approved"
        db.execute(
            "INSERT INTO actions VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                action_key(desk, request),
                desk.name,
                saved["action"],
                saved["id"],
                saved["data_version"],
                person,
                datetime.now(UTC).isoformat(timespec="seconds"),
            ),
        )
        return RECORDED, ""


def read_decision(answer) -> tuple[bool, str]:
    """Only one plain `approve` counts. Anything else is not an approval."""
    try:
        [decision] = answer["decisions"]
        kind = decision["type"]
    except (KeyError, TypeError, ValueError):
        return False, "the decision could not be read"
    if kind == "approve":
        return True, ""
    if kind == "reject":
        return False, str(decision.get("message") or "")
    return False, f"{kind!r} is not a decision for this action"


def action_tools(
    desk: EngineeringDesk,
    actions: Actions,
    claims: dict,
    reread: Callable[[], EngineeringDesk] | None = None,
) -> list[BaseTool]:
    """The actions that this person may propose, and so approve.

    `reread` loads the records again, so that approval is checked against what they
    say then, not against what was loaded when the process started.
    """
    person = caller_id(claims)

    def review(runtime: ToolRuntime, kind: str, target: dict, reason: str) -> dict:
        request = {"kind": kind, "target": target}
        thread = runtime.config.get("configurable", {}).get("thread_id", "")
        # LangGraph runs this again from the top after the pause, so the proposal
        # needs a name that stays the same.
        name = json.dumps([thread, runtime.tool_call_id, request], sort_keys=True)
        try:
            saved = actions.propose(desk, name, request, reason, person, thread)
        except NotEligible as error:
            return {"status": "not proposed", "reason": str(error)}
        if saved["state"] == OPEN:
            # The format of LangChain's own approval requests, which Studio can show.
            answer = interrupt(
                {
                    "action_requests": [
                        {
                            "name": kind,
                            "args": json.loads(saved["action"]),
                            "description": (
                                f"{saved['summary']}\n\n"
                                f"The agent's reason, not checked: {saved['reason']}"
                            ),
                        }
                    ],
                    "review_configs": [
                        {
                            "action_name": kind,
                            "allowed_decisions": ["approve", "reject"],
                        }
                    ],
                }
            )
            approved, note = read_decision(answer)
            current = reread() if reread and approved else desk
            saved = actions.decide(current, name, approved, person, note, thread)
        result = {
            "status": saved["state"],
            "outcome": OUTCOMES[saved["state"]],
            "action": json.loads(saved["action"]),
        }
        return result | ({"reason": saved["note"]} if saved["note"] else {})

    @tool
    def propose_alternate(
        unit: int,
        operation_id: str,
        part_number: str,
        alternate_number: str,
        reason: str,
        runtime: ToolRuntime,
    ) -> dict:
        """Ask a person to approve an alternate part for one shortage.

        The result says whether it was recorded, rejected, or refused.
        """
        target = {
            "unit": unit,
            "operation_id": operation_id,
            "part_number": part_number,
            "alternate_number": alternate_number,
        }
        return review(runtime, "use_alternate", target, reason)

    @tool
    def propose_expedite(order_id: str, reason: str, runtime: ToolRuntime) -> dict:
        """Ask a person to approve asking a supplier to bring an order forward.

        The result says whether it was recorded, rejected, or refused.
        """
        return review(runtime, "expedite_order", {"order_id": order_id}, reason)

    offered = propose_alternate, propose_expedite
    return [tool for tool in offered if may_act(tool.name, claims)]
