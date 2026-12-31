"""OpenTelemetry export: off until an OTLP endpoint is set, and no message text.

Set the OTEL_EXPORTER_OTLP_* variables to turn it on; see docs/opentelemetry.md.
LangSmith tracing (tracing.py) is separate and works with or without this.
"""

import logging
import os
import time
import uuid
from contextlib import contextmanager
from importlib.metadata import version

from langchain_core.callbacks import BaseCallbackHandler
from langgraph.errors import GraphBubbleUp

SERVICE_NAME = "lineageops"
# The SDK's default histogram buckets suit milliseconds. These durations are in seconds.
_SECONDS = [0.01 * 2**i for i in range(14)]
_ENDPOINTS = [
    f"OTEL_EXPORTER_OTLP_{signal}ENDPOINT"
    for signal in ("", "TRACES_", "METRICS_", "LOGS_")
]

_tracer = None
_instruments: dict = {}


def enabled() -> bool:
    """Report whether the environment asks for OpenTelemetry export."""
    if os.getenv("OTEL_SDK_DISABLED", "").strip().lower() == "true":
        return False
    return any(os.getenv(name, "").strip() for name in _ENDPOINTS)


def configure() -> None:
    """Start exporting traces, metrics and logs. The SDK reads its OTEL_* settings.

    The SDK sends what is still buffered when the process exits.
    """
    if _tracer is not None or not enabled():
        return
    try:
        from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import (
            OTLPMetricExporter,
        )
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )
        from opentelemetry.instrumentation.logging.handler import LoggingHandler
        from opentelemetry.sdk.logs import LoggerProvider
        from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
        from opentelemetry.sdk.metrics import MeterProvider
        from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError:
        logging.getLogger(__name__).warning(
            "An OTLP endpoint is set but OpenTelemetry is not installed: "
            "uv sync --extra otel"
        )
        return

    # The instance ID keeps the metrics of runs that overlap apart
    attributes = {"service.instance.id": str(uuid.uuid4())}
    # Set the default name only if the environment does not give one
    if "service.name=" not in os.getenv("OTEL_RESOURCE_ATTRIBUTES", ""):
        attributes["service.name"] = os.getenv("OTEL_SERVICE_NAME", SERVICE_NAME)
    if "service.version=" not in os.getenv("OTEL_RESOURCE_ATTRIBUTES", ""):
        attributes["service.version"] = version("lineageops")
    resource = Resource.create(attributes)
    traces = TracerProvider(resource=resource)
    traces.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    metrics = MeterProvider(
        resource=resource,
        metric_readers=[PeriodicExportingMetricReader(OTLPMetricExporter())],
    )
    logs = LoggerProvider(resource=resource)
    logs.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter()))
    install(traces.get_tracer(__name__), metrics.get_meter(__name__))
    export_logs(LoggingHandler(logger_provider=logs))


def export_logs(handler: logging.Handler) -> None:
    """Send this app's log lines, from INFO up, to the handler and the console."""
    # Without a console handler, adding one below would silence warnings
    logging.basicConfig(format="%(levelname)s %(name)s: %(message)s")
    handler.addFilter(without_exception_text)
    logger = logging.getLogger("lineageops")
    if logger.level == logging.NOTSET:
        logger.setLevel(logging.INFO)
    logger.addHandler(handler)


def install(tracer, meter) -> None:
    """Use this tracer and meter. Passing None for both turns telemetry off."""
    global _tracer
    _tracer = tracer
    _instruments.clear()
    if meter is None:
        return
    _instruments.update(
        model_duration=meter.create_histogram(
            "gen_ai.client.inference.duration",
            unit="s",
            explicit_bucket_boundaries_advisory=_SECONDS,
        ),
        input_tokens=meter.create_counter(
            "gen_ai.client.inference.usage.input_tokens", unit="{token}"
        ),
        output_tokens=meter.create_counter(
            "gen_ai.client.inference.usage.output_tokens", unit="{token}"
        ),
        workflow_duration=meter.create_histogram(
            "app.workflow.duration",
            unit="s",
            explicit_bucket_boundaries_advisory=_SECONDS,
        ),
        claims=meter.create_counter("app.claims.checked"),
    )


def without_exception_text(record: logging.LogRecord) -> bool:
    """Keep an exception's type and drop its message, which can quote a message."""
    if record.exc_info and record.exc_info[0]:
        setattr(record, "exception.type", record.exc_info[0].__name__)
    record.exc_info = record.exc_text = record.stack_info = None
    # Mutate in place: Python 3.11 filters cannot replace a LogRecord. Removing
    # exception payloads from downstream console handlers is also intentional.
    return True


class Run:
    """The outcome of one claim, set by the caller."""

    outcome = "done"


@contextmanager
def workflow(message_id: str):
    """Span, time and count the reading of one supplier message."""
    run = Run()
    if _tracer is None:
        yield run
        return
    started = time.perf_counter()
    # An exception's text can quote the message, so the SDK must not record it
    with _tracer.start_as_current_span(
        "invoke_workflow claim_extraction",
        attributes={
            "gen_ai.operation.name": "invoke_workflow",
            "app.message.id": message_id,
        },
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        try:
            yield run
        except BaseException as error:
            run.outcome = "failed"
            _mark_failed(span, error)
            raise
        finally:
            span.set_attribute("app.outcome", run.outcome)
            attributes = {"app.outcome": run.outcome}
            _instruments["workflow_duration"].record(
                time.perf_counter() - started, attributes
            )
            if run.outcome != "failed":
                _instruments["claims"].add(1, attributes)


def trace_id() -> str:
    """Return the current OpenTelemetry trace ID, or an empty string."""
    if _tracer is None:
        return ""
    from opentelemetry import trace

    context = trace.get_current_span().get_span_context()
    return format(context.trace_id, "032x") if context.is_valid else ""


def _mark_failed(span, error: BaseException | str) -> None:
    from opentelemetry.trace import StatusCode

    kind = error if isinstance(error, str) else type(error).__name__
    span.set_attribute("error.type", kind)
    span.set_status(StatusCode.ERROR)


class SpanHandler(BaseCallbackHandler):
    """Make a span for each model call. Inputs and outputs are not read."""

    # Run in the caller's context, so the workflow span is the parent
    run_inline = True

    def __init__(self) -> None:
        """Track open spans by run ID."""
        self._spans: dict = {}  # run ID to (span, start time, model attributes)

    def on_chat_model_start(
        self, serialized, messages, *, run_id, metadata=None, **kwargs
    ):
        """Start a span for a model call."""
        metadata = metadata or {}
        model = metadata.get("ls_model_name", "unknown")
        attributes = {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": metadata.get("ls_provider", "unknown"),
            "gen_ai.request.model": model,
        }
        span = _tracer.start_span(f"chat {model}", attributes=attributes)
        self._spans[run_id] = (span, time.perf_counter(), attributes)

    def on_llm_end(self, response, *, run_id, **kwargs):
        """End a model span and count its tokens."""
        entry = self._spans.get(run_id)
        if entry:
            span, _, model = entry
            message = getattr(response.generations[0][0], "message", None)
            usage = getattr(message, "usage_metadata", None) or {}
            for kind in ("input_tokens", "output_tokens"):
                if kind in usage:
                    span.set_attribute(f"gen_ai.usage.{kind}", usage[kind])
                    _instruments[kind].add(usage[kind], model)
        self._end(run_id)

    def on_llm_error(self, error, *, run_id, **kwargs):
        """End a model span as failed."""
        self._end(run_id, error)

    def _end(self, run_id, error: BaseException | None = None) -> None:
        entry = self._spans.pop(run_id, None)
        if entry is None:
            return
        span, started, model = entry
        failed = {}
        if error is not None:
            _mark_failed(span, error)
            failed = {"error.type": type(error).__name__}
        _instruments["model_duration"].record(
            time.perf_counter() - started, model | failed
        )
        span.end()


class AgentSpans(SpanHandler):
    """Spans for a whole agent run: the planner, its subagents, tools, and models.

    Only names, IDs, counts, and error types are recorded, never text.
    """

    def __init__(self) -> None:
        """Also track which run started which, to nest the spans."""
        super().__init__()
        self._parents: dict = {}
        self._open: dict = {}  # run ID to the span of an agent or a tool

    def _parent(self, run_id):
        """The context of the nearest run above that has a span."""
        from opentelemetry import trace

        while run_id is not None:
            if entry := self._open.get(run_id) or self._spans.get(run_id):
                return trace.set_span_in_context(entry[0])
            run_id = self._parents.get(run_id)
        return None

    def _start(self, name, run_id, parent_run_id, attributes) -> None:
        span = _tracer.start_span(
            name, context=self._parent(parent_run_id), attributes=attributes
        )
        self._open[run_id] = (span,)

    def on_chain_start(
        self, serialized, inputs, *, run_id, parent_run_id=None, metadata=None, **kwargs
    ):
        """Start the span of a run. Steps inside it get none."""
        self._parents[run_id] = parent_run_id
        if parent_run_id is None:
            # The thread's name starts with who asked, which is not exported.
            thread = str((metadata or {}).get("thread_id", "")).split(":")[-1]
            self._start("invoke_agent lineageops", run_id, None, {"app.run.id": thread})

    def on_chain_end(self, outputs, *, run_id, **kwargs):
        """End the run's span, if it has one."""
        self._close(run_id)

    def on_chain_error(self, error, *, run_id, **kwargs):
        """End the run's span as failed."""
        self._close(run_id, error)

    def on_tool_start(
        self,
        serialized,
        input_str,
        *,
        run_id,
        parent_run_id=None,
        inputs=None,
        tool_call_id=None,
        **kwargs,
    ):
        """Start a span for a tool call. A task is a subagent's run."""
        self._parents[run_id] = parent_run_id
        tool = (serialized or {}).get("name", "unknown")
        attributes = {"gen_ai.tool.name": tool}
        if tool_call_id:
            attributes["gen_ai.tool.call.id"] = tool_call_id
        name = f"execute_tool {tool}"
        agent = (inputs or {}).get("subagent_type")
        if tool == "task" and agent in ("supplier-evidence", "engineering"):
            name = f"invoke_agent {agent}"
        self._start(name, run_id, parent_run_id, attributes)

    def on_tool_end(self, output, *, run_id, **kwargs):
        """End a tool span. A tool can fail and still return a message."""
        failed = getattr(output, "status", None) == "error"
        self._close(run_id, "ToolError" if failed else None)

    def on_tool_error(self, error, *, run_id, **kwargs):
        """End a tool span as failed."""
        self._close(run_id, error)

    def on_chat_model_start(
        self, serialized, messages, *, run_id, parent_run_id=None, **kwargs
    ):
        """Start a model span under the agent that made the call."""
        from opentelemetry import context

        self._parents[run_id] = parent_run_id
        parent = self._parent(parent_run_id)
        token = context.attach(parent) if parent else None
        try:
            super().on_chat_model_start(serialized, messages, run_id=run_id, **kwargs)
        finally:
            if token:
                context.detach(token)

    def _close(self, run_id, error: BaseException | str | None = None) -> None:
        entry = self._open.pop(run_id, None)
        if entry is None:
            return
        # A pause for a person is raised as an error, and is not one.
        if error is not None and not isinstance(error, GraphBubbleUp):
            _mark_failed(entry[0], error)
        entry[0].end()


def agent_callbacks() -> list:
    """Return the handlers to attach to the agent."""
    return [AgentSpans()] if _tracer is not None else []


def callbacks() -> list:
    """Return the handlers to attach to a model call."""
    return [SpanHandler()] if _tracer is not None else []
