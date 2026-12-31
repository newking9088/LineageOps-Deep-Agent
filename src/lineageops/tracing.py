"""LangSmith tracing: mask personal data and label each run."""

from importlib.metadata import version

import langsmith
from langsmith import Client
from langsmith.anonymizer import create_anonymizer
from langsmith.utils import tracing_is_enabled

from lineageops import telemetry
from lineageops.domain import Message

# Patterns catch common formats only. Names and free-form details still get through.
MASKS = [
    {"pattern": r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", "replace": "[email]"},
    {"pattern": r"(?<![\w-])(?:\d[ -]?){12,18}\d(?![\w-])", "replace": "[card]"},
    {"pattern": r"(?<![\w-])\d{3}-\d{2}-\d{4}(?![\w-])", "replace": "[ssn]"},
    {
        "pattern": (
            r"(?<![\w-])(?:\+\d{1,3}[ .-]?)?\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}(?![\w-])"
        ),
        "replace": "[phone]",
    },
]

mask = create_anonymizer(MASKS)


def configure() -> None:
    """Send every trace from this process through a client that masks it first."""
    if tracing_is_enabled():
        langsmith.configure(client=Client(anonymizer=mask))


def run_config(message: Message, model: str) -> dict:
    """Label the model call for one supplier message."""
    # Lets you find the OpenTelemetry trace from the LangSmith run
    trace_id = telemetry.trace_id()
    otel = {"otel_trace_id": trace_id} if trace_id else {}
    return {
        "callbacks": telemetry.callbacks(),
        "metadata": {
            "message_id": message.message_id,
            "order_id": message.order_id,
            "model": model,
            "app_version": version("lineageops"),
            **otel,
        },
    }
