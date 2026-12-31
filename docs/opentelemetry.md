# OpenTelemetry and LangSmith

Claim extraction and the agent command can send data to LangSmith, to any backend that accepts OpenTelemetry, to both, or to neither.

| Question | Look in |
|---|---|
| How long did runs take, how many claims were rejected, how many tokens were used? | OpenTelemetry |
| What did the model read and answer for this message? | LangSmith |

## LangSmith

Set these in `.env`:

```bash
LANGSMITH_TRACING=true
LANGSMITH_API_KEY=your_key
```

Runs go to the `lineageops` project and include the message, the prompt, and the reply. Email addresses, phone numbers, card numbers, and US Social Security numbers are masked first. Names and other text are not. Each run has the message ID, order ID, model, and app version in its metadata.

## OpenTelemetry

Nothing is exported until you set an endpoint. Message text, prompts, and replies are never exported.

To try it with a local Grafana, you need Docker.

1. Install the packages and start Grafana:

   ```bash
   uv sync --extra otel
   docker compose -f compose.otel.yaml up -d
   ```

2. Add this to `.env`:

   ```bash
   OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
   ```

3. Run an [extraction](claims.md#run-it), then open `http://localhost:3001` and select **Explore**.

| To see | Data source | Query |
|---|---|---|
| Logs | Loki | `{service_name="lineageops"}` |
| Traces | Tempo (query type **TraceQL**) | `{resource.service.name="lineageops"}` |
| Claims, by result | Prometheus | `sum by (app_outcome) (app_claims_checked_total)` |
| Input tokens | Prometheus | `sum(gen_ai_client_inference_usage_input_tokens_total)` |

To use your own backend, point the endpoint at it and set `OTEL_EXPORTER_OTLP_HEADERS` if it needs a key. These are [standard variables](https://opentelemetry.io/docs/specs/otel/protocol/exporter/). Data is sent over HTTP, not gRPC. `OTEL_SDK_DISABLED=true` turns export off.

### What is sent

| Signal | Contents |
|---|---|
| Traces | An `invoke_workflow claim_extraction` span for each message, with `app.message.id` and `app.outcome` (`accepted`, `rejected`, or `failed`). A `chat <model>` span inside it, with the model and token counts |
| Metrics | `app.workflow.duration`, `app.claims.checked`, `gen_ai.client.inference.duration`, and input and output token counters |
| Logs | One line for each message with its ID and result. For exceptions, only the type |

An agent run is one trace: an `invoke_agent lineageops` span with the thread ID, a `chat <model>` span for each model call, an `execute_tool <name>` span for each tool call, and an `invoke_agent <subagent>` span around each subagent's work. Failed calls are marked with the error's type. The servers make no spans of their own, so a server call's time includes the trip to it.

A saved answer is reused without a model call, so that message has no `chat` span and no LangSmith run.

When both are on, each LangSmith run has `otel_trace_id` in its metadata, so you can move from a run to the matching trace.
