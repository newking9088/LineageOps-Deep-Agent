"""An audit log of questions, model calls, tool calls, answers, and approvals.

Each server and the agent write to it. If an event cannot be written, the result it
describes is not handed over. Run `python -m lineageops.audit` to read the log.
"""

import argparse
import asyncio
import json
import sqlite3
import sys
import threading
import time
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from importlib.metadata import version
from pathlib import Path

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.config import get_config
from langgraph.errors import GraphBubbleUp, GraphInterrupt

PATH = Path("data/audit.sqlite3")
COLUMNS = (
    "at",
    "source",
    "event",
    "name",
    "run",
    "caller",
    "program",
    "inputs",
    "outcome",
    "details",
)
MOST = 20_000
"""The longest input kept whole. A caller could otherwise fill the disk."""


CALL: ContextVar[dict] = ContextVar("lineageops_call", default={})
"""The run and call ID of the tool call being made, to send to the server."""


TURN = threading.Lock()
"""Writers in this process take turns. SQLite's own waiting is by polling, so with
many writers and a slow disk, one can wait past its timeout and fail the run."""


def milliseconds(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


def digest(value) -> str:
    """Short proof of what a value was, without keeping the value."""
    return sha256(str(value).encode("utf-8", "replace")).hexdigest()


def as_json(value) -> str:
    text = json.dumps(value, default=str, ensure_ascii=False)
    if len(text) <= MOST:
        return text
    return json.dumps({"cut": text[:MOST], "length": len(text), "digest": digest(text)})


class Audit:
    """Events in one file. They can be added and read, not changed or removed."""

    def __init__(self, path: Path = PATH):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._open()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY "
                f"AUTOINCREMENT, {', '.join(f'{c} TEXT NOT NULL' for c in COLUMNS)})"
            )
            for change in ("UPDATE", "DELETE"):
                db.execute(
                    f"CREATE TRIGGER IF NOT EXISTS no_{change} BEFORE {change} ON "
                    "events BEGIN SELECT RAISE(ABORT, 'audit events are final'); END"
                )

    def _open(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)

    def write(
        self,
        *,
        source: str,
        event: str,
        name: str = "",
        run: str = "",
        caller: str = "",
        program: str = "",
        inputs=None,
        outcome: str = "",
        **details,
    ) -> None:
        row = (
            datetime.now(UTC).isoformat(timespec="milliseconds"),
            source,
            event,
            name,
            run,
            caller,
            program,
            as_json(inputs),
            outcome,
            as_json(details),
        )
        with TURN, closing(self._open()) as db, db:
            marks = ", ".join("?" * len(COLUMNS))
            db.execute(
                f"INSERT INTO events ({', '.join(COLUMNS)}) VALUES ({marks})", row
            )

    def events(self, run: str = "", last: int = 1000) -> list[dict]:
        """The newest events, oldest first. `run` can be the end of a run's name."""
        with closing(self._open()) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                "SELECT * FROM events WHERE substr(run, -length(?)) = ? OR ? = '' "
                "ORDER BY id DESC LIMIT ?",
                (run, run, run, last),
            ).fetchall()
        kept = ("inputs", "details")
        return [
            {k: json.loads(row[k]) if k in kept else row[k] for k in row.keys()}
            for row in reversed(rows)
        ]


@dataclass(frozen=True)
class Trail:
    """The log, and for whom one agent works."""

    log: Audit
    caller: str
    program: str = ""

    @staticmethod
    def run() -> str:
        # The same name that the checkpoints use, so a paused run stays one run.
        return get_config().get("configurable", {}).get("thread_id", "")

    def write(self, **event) -> None:
        self.log.write(
            run=self.run(),
            caller=self.caller,
            program=self.program,
            **event,
        )


class AuditTrail(AgentMiddleware):
    """Log what one agent is asked, calls, and answers.

    Put it first, so that it also sees the calls that other middleware refuses.
    """

    def __init__(self, trail: Trail, agent: str):
        super().__init__()
        self.trail, self.agent = trail, agent

    def _write(self, **event) -> None:
        self.trail.write(source=self.agent, **event)

    def before_agent(self, state, runtime):
        self._write(
            event="question",
            inputs=state["messages"][-1].text,
            app_version=version("lineageops"),
        )

    async def abefore_agent(self, state, runtime):
        await asyncio.to_thread(self.before_agent, state, runtime)

    def after_agent(self, state, runtime):
        last = state["messages"][-1]
        answer = last.text
        # The planner's checked answer says itself when there was none to check.
        outcome = last.additional_kwargs.get("incomplete") or (
            "ok" if answer.strip() else "empty"
        )
        self._write(event="answer", outcome=outcome, text=answer)

    async def aafter_agent(self, state, runtime):
        await asyncio.to_thread(self.after_agent, state, runtime)

    def _model(self, request, started, response=None, error=None) -> None:
        model = request.model
        asked = getattr(model, "model_name", None) or type(model).__name__
        event = {
            "event": "model",
            "name": asked,
            # The messages are in this log already, as questions and tool calls.
            "inputs": {
                "messages": len(request.messages),
                "messages_digest": digest([m.content for m in request.messages]),
                "prompt_digest": digest(
                    request.system_message.text if request.system_message else ""
                ),
            },
        }
        event["duration_ms"] = milliseconds(started)
        if error is not None:
            self._write(
                **event,
                outcome=f"failed: {type(error).__name__}",
                attempts=getattr(error, "attempts", 1),
            )
            return
        # A structured answer is followed by a tool message of its own.
        reply = next(m for m in reversed(response.result) if isinstance(m, AIMessage))
        self._write(
            **event,
            outcome="ok",
            model_version=reply.response_metadata.get("model_name", "not reported"),
            usage=getattr(reply, "usage_metadata", None),
            tools_called=[call["name"] for call in getattr(reply, "tool_calls", [])],
            attempts=reply.response_metadata.get("attempts", 1),
        )

    def wrap_model_call(self, request, handler):
        started = time.perf_counter()
        try:
            response = handler(request)
        except Exception as error:
            self._model(request, started, error=error)
            raise
        self._model(request, started, response)
        return response

    async def awrap_model_call(self, request, handler):
        started = time.perf_counter()
        try:
            response = await handler(request)
        except Exception as error:
            await asyncio.to_thread(self._model, request, started, None, error)
            raise
        await asyncio.to_thread(self._model, request, started, response)
        return response

    def _tool(self, request, started, result=None, error=None) -> None:
        call = request.tool_call
        details = {"call": call["id"], "duration_ms": milliseconds(started)}
        if isinstance(error, GraphInterrupt):
            outcome = "waiting for a person"
        elif error is not None:
            outcome = f"failed: {type(error).__name__}"
        elif isinstance(result, ToolMessage):
            outcome = "error" if result.status == "error" else "ok"
            details["result_digest"] = digest(result.text)
        else:
            outcome = "ok"
        self._write(
            event="tool",
            name=call["name"],
            inputs=call["args"],
            outcome=outcome,
            **details,
        )

    @contextmanager
    def _calling(self, request):
        """Name the run and call for whatever sends this call on."""
        ids = {"run": self.trail.run(), "call": request.tool_call["id"]}
        token = CALL.set(ids)
        try:
            yield time.perf_counter()
        finally:
            CALL.reset(token)

    def wrap_tool_call(self, request, handler):
        with self._calling(request) as started:
            try:
                result = handler(request)
            except (Exception, GraphBubbleUp) as error:
                self._tool(request, started, error=error)
                raise
        self._tool(request, started, result)
        return result

    async def awrap_tool_call(self, request, handler):
        with self._calling(request) as started:
            try:
                result = await handler(request)
            except (Exception, GraphBubbleUp) as error:
                await asyncio.to_thread(self._tool, request, started, None, error)
                raise
        await asyncio.to_thread(self._tool, request, started, result)
        return result


def line(event: dict) -> str:
    """One event in short. `--json` shows all of it."""
    shown = event["inputs"]
    if event["event"] == "answer":
        shown = event["details"].get("text", "")
    elif event["event"] == "model":
        shown = {k: event["details"].get(k) for k in ("model_version", "tools_called")}
    text = " ".join(json.dumps(shown, ensure_ascii=False).split())
    return (
        f"{event['at'][:19]}  {event['source']:<19}{event['event']:<10}"
        f"{event['name']:<21}{event['outcome'] or '-':<22}{text[:100]}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="python -m lineageops.audit", description="Show the newest audit events."
    )
    parser.add_argument("--run", default="", help="only this run, by its thread ID")
    parser.add_argument("--last", type=int, default=50, help="how many (default 50)")
    parser.add_argument("--json", action="store_true", help="one JSON event per line")
    args = parser.parse_args()
    if not PATH.exists():
        raise SystemExit("There is no audit log yet.")
    sys.stdout.reconfigure(encoding="utf-8")
    for e in Audit().events(args.run, args.last):
        print(json.dumps(e, ensure_ascii=False) if args.json else line(e))


if __name__ == "__main__":
    main()
