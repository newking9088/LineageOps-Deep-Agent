"""Check what OpenTelemetry and LangSmith receive, without calling either."""

import logging
import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, ToolMessage

from lineageops import telemetry, tracing
from lineageops.budget import Budget
from lineageops.claims import Unsupported
from lineageops.extract import MODEL, Extractor
from tests.test_claims import ORDER, FakeModel, message, reading

try:
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import InMemoryMetricReader
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )
except ImportError:
    TracerProvider = None

SECRET = "PO-1 SECRET-PHRASE is on schedule."


class SwitchTests(unittest.TestCase):
    def test_off_until_an_endpoint_is_set(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(telemetry.enabled())
            os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"] = "http://collector:4318"
            self.assertTrue(telemetry.enabled())
            os.environ["OTEL_SDK_DISABLED"] = "true"
            self.assertFalse(telemetry.enabled())


class MaskTests(unittest.TestCase):
    def test_handler_drops_exception_payload_on_supported_python_versions(self):
        captured = []

        class Capture(logging.Handler):
            def emit(self, record):
                captured.append(self.format(record))

        handler = Capture()
        handler.addFilter(telemetry.without_exception_text)
        try:
            raise ValueError("SECRET-EXCEPTION")
        except ValueError:
            record = logging.LogRecord(
                "lineageops", logging.ERROR, "", 1, "request failed", (), sys.exc_info()
            )
        handler.handle(record)
        self.assertEqual(captured, ["request failed"])
        self.assertEqual(getattr(record, "exception.type"), "ValueError")

    def test_personal_data_is_masked_and_order_text_is_kept(self):
        self.assertEqual(
            tracing.mask({"text": "Ask ann@example.com or (555) 010-0199"}),
            {"text": "Ask [email] or [phone]"},
        )
        text = {"text": "PO-1: 8 units land 2027-06-20"}
        self.assertEqual(tracing.mask(dict(text)), text)


@unittest.skipUnless(TracerProvider, "install the otel extra to run these tests")
class ExportTests(unittest.TestCase):
    def setUp(self):
        self.spans = InMemorySpanExporter()
        provider = TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(self.spans))
        self.reader = InMemoryMetricReader()
        meter = MeterProvider(metric_readers=[self.reader]).get_meter("test")
        telemetry.install(provider.get_tracer("test"), meter)
        self.addCleanup(telemetry.install, None, None)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def claim(self, answer):
        budget = Budget(self.folder / "spend.json", 1.0, MODEL)
        extractor = Extractor(FakeModel(answer), budget, self.folder / "cache")
        return extractor.claim(message(SECRET), ORDER)

    def test_a_rejected_claim_is_not_an_error_and_no_text_is_exported(self):
        with self.assertRaises(Unsupported):
            self.claim(reading("new_date", SECRET, date="2027-06-20"))
        (span,) = self.spans.get_finished_spans()
        self.assertEqual(span.attributes["app.outcome"], "rejected")
        self.assertEqual(span.status.status_code.name, "UNSET")
        self.assertNotIn("SECRET-PHRASE", span.to_json())

    def test_an_accepted_claim_is_counted(self):
        self.claim(reading("on_schedule", SECRET))
        (span,) = self.spans.get_finished_spans()
        self.assertEqual(span.attributes["app.outcome"], "accepted")
        (scope,) = self.reader.get_metrics_data().resource_metrics[0].scope_metrics
        self.assertIn("app.claims.checked", [m.name for m in scope.metrics])

    def test_an_agent_run_is_one_trace_without_message_text(self):
        handler = telemetry.AgentSpans()
        ids = [uuid.uuid4() for _ in range(5)]
        run, tool, sub, chat, failed = ids
        config = {"thread_id": "person-id:thread-1"}
        handler.on_chain_start(None, {}, run_id=run, metadata=config)
        handler.on_tool_start(
            {"name": "task"},
            SECRET,
            run_id=tool,
            parent_run_id=run,
            inputs={"subagent_type": "engineering", "description": SECRET},
        )
        handler.on_chain_start(None, {}, run_id=sub, parent_run_id=tool)
        handler.on_chat_model_start(
            None, [], run_id=chat, parent_run_id=sub, metadata={}
        )
        handler.on_llm_error(ValueError(SECRET), run_id=chat)
        handler.on_tool_start(
            {"name": "find_alternates"}, SECRET, run_id=failed, parent_run_id=sub
        )
        answer = ToolMessage(SECRET, tool_call_id="c1", status="error")
        handler.on_tool_end(answer, run_id=failed, parent_run_id=sub)
        handler.on_chain_end({}, run_id=sub)
        handler.on_tool_end(SECRET, run_id=tool)
        handler.on_chain_end({}, run_id=run)

        found = {s.name: s for s in self.spans.get_finished_spans()}
        root = found["invoke_agent lineageops"]
        delegated = found["invoke_agent engineering"]
        self.assertEqual(delegated.parent.span_id, root.context.span_id)
        for name in ("chat unknown", "execute_tool find_alternates"):
            self.assertEqual(found[name].parent.span_id, delegated.context.span_id)
            self.assertEqual(found[name].status.status_code.name, "ERROR")
        self.assertEqual(root.attributes["app.run.id"], "thread-1")
        for span in found.values():
            self.assertNotIn("SECRET-PHRASE", span.to_json())
            self.assertNotIn("person-id", span.to_json())

    def test_a_model_call_gets_a_child_span_and_token_counts(self):
        usage = {"input_tokens": 7, "output_tokens": 3, "total_tokens": 10}
        answer = AIMessage(SECRET, usage_metadata=usage)
        model = GenericFakeChatModel(messages=iter([answer]))
        with telemetry.workflow("MSG-1"):
            model.invoke(SECRET, tracing.run_config(message(SECRET), MODEL))
        call, run = self.spans.get_finished_spans()
        self.assertTrue(call.name.startswith("chat "))
        self.assertEqual(call.parent.span_id, run.context.span_id)
        self.assertEqual(call.attributes["gen_ai.usage.input_tokens"], 7)
        self.assertNotIn("SECRET-PHRASE", call.to_json())


if __name__ == "__main__":
    unittest.main()
