# Agent & LLM Telemetry Formats — Industry Survey (August 2026)

**Purpose.** Establish what data formats major agent/LLM providers natively expose their observability and evaluation data in, so SEAL can align its canonical trace model with industry convention instead of inventing one — and know precisely where no convention exists to align with.

**Baseline being compared against.** [ADR-023](../adr/ADR-023-tracing-observability-layer.md) §"Normalized MongoDB Schema" — the hand-rolled document shape with `trace_id`, `source_platform`, `input`, `actual_output`, `retrieval_context[]`, `tools_called[]`, `reasoning`, `expected_output`, `context[]`, `expected_tools[]`, `model`, `latency_ms`, `ttft_ms`, `cost_usd`, `tokens{}`, `session_id`, `user_id`. Note the ADR's own divergence block: the shipped collection is **`imported_traces`**, not `collected_traces`; the proposed schema is roadmap, not deployed state. SEAL's eval-result envelope is separately implemented in `services/eval_results_service.py` as collection `eval_results`.

**Research date:** 2026-08-31. Anything marked in-flux was moving within the last 4 months.

---

## Confidence convention

Because an incorrect attribute name is worse than an admitted gap — someone will paste it into a schema — every field name below carries provenance:

| Marker | Meaning |
|---|---|
| **[source]** | Read directly from the spec repo, OpenAPI/schema file, or official reference page. |
| **[local]** | Read from installed package source on this machine (`mlflow 3.10.1`). Strongest provenance in this document. |
| **[docs]** | Stated on an official docs page, but that page is prose rather than a schema. |
| **unverified** | Could not be confirmed from a primary source. **Do not put these in a schema.** |

---

## 0. Headline findings

1. **The OpenTelemetry GenAI conventions moved out of the main semconv repo.** They now live at [`open-telemetry/semantic-conventions-genai`](https://github.com/open-telemetry/semantic-conventions-genai). The move merged 2026-05-05 and was announced as a breaking change in [semconv v1.42.0](https://github.com/open-telemetry/semantic-conventions/releases/tag/v1.42.0) (2026-06-12), whose release note reads: *"All `gen_ai.*` attributes, metrics, events, and spans previously defined under `model/gen-ai/` … are deprecated in this repository and have moved."* Any document citing `opentelemetry.io/docs/specs/semconv/gen-ai/` is now citing a redirect stub — including ADR-023's "Semantic conventions referenced" note.
2. **Nothing in `gen_ai.*` is stable.** Every attribute, span, metric and event is `Development`. The new repo has [no tags](https://github.com/open-telemetry/semantic-conventions-genai/tags) and its README still carries a TODO for the Schema URL. OTel's own stability ladder is development → alpha → beta → release_candidate → stable ([source](https://opentelemetry.io/docs/specs/semconv/general/semantic-convention-groups/)); GenAI has not left the first rung.
3. **OTel GenAI has no cost attribute at all.** Verified exhaustively against the [attribute registry](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/registry/attributes/gen-ai.md): no `gen_ai.usage.cost`, no `gen_ai.cost`, nothing. SEAL's `cost_usd` has no standard equivalent to adopt.
4. **OTel GenAI does not standardize retrieved document *content*.** [`gen-ai-retrieval-documents.json`](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/model/gen-ai/gen-ai-retrieval-documents.json) defines only optional `id` and `score`; content is permitted merely because `additionalProperties: true`. This is the single field SEAL most needs (`retrieval_context`) and the standard is silent on it. OpenInference, by contrast, does specify it.
5. **Evaluation results exist in OTel only as one event, and the interesting parts are unmerged.** `gen_ai.evaluation.result` is real; an evaluation *span*, evaluator provenance, and dataset linkage are all open PRs/issues.
6. **No major platform stores `gen_ai.*` as its native schema.** MLflow, Langfuse, LangSmith, Braintrust, Opik, Weave and Phoenix all keep proprietary internal names and translate at the ingest edge. MLflow 3.10.1 ships **eight** such translators. This is the decisive input to the recommendation.

---

## 1. OpenTelemetry GenAI semantic conventions — the anchor

### 1.1 Transport

OTLP, which is the one genuinely stable thing here. OTLP/gRPC and OTLP/HTTP (protobuf and JSON encodings) per the [OTLP spec](https://opentelemetry.io/docs/specs/otlp/). Conventions are transport-agnostic; the transport is stable while the semantics are not.

### 1.2 Span naming, kinds, operations

From [`gen-ai-spans.md`](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-spans.md) and [`gen-ai-agent-spans.md`](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-agent-spans.md) **[source]**:

| Span | Name format | Kind | `gen_ai.operation.name` |
|---|---|---|---|
| Inference | `{gen_ai.operation.name} {gen_ai.request.model}` | `CLIENT` (or `INTERNAL` in-process) | `chat`, `text_completion`, `generate_content` |
| Embeddings | `{gen_ai.operation.name} {gen_ai.request.model}` | `CLIENT` | `embeddings` |
| Retrieval | `{gen_ai.operation.name} {gen_ai.data_source.id}` | `CLIENT` | `retrieval` |
| Execute tool | — | `CLIENT` | `execute_tool` |
| Create agent | `create_agent {gen_ai.agent.name}` | `CLIENT` | `create_agent` |
| Invoke agent (remote) | `invoke_agent {gen_ai.agent.name}` | `CLIENT` | `invoke_agent` |
| Invoke agent (in-process) | `invoke_agent {gen_ai.agent.name}` | `INTERNAL` | `invoke_agent` |
| Invoke workflow | `invoke_workflow {gen_ai.workflow.name}` | `INTERNAL` | `invoke_workflow` |
| Plan | `plan {gen_ai.agent.name}` | `INTERNAL` | `plan` |
| Memory ops | `{gen_ai.operation.name}` | `CLIENT`/`INTERNAL` | `create_memory_store`, `create_memory`, `update_memory`, `upsert_memory`, `delete_memory`, `search_memory`, `delete_memory_store` |
| Fetch response | `{gen_ai.operation.name}` | `CLIENT` | `fetch_response` |

Note the **absence of a retrieval span type in most vendor translators** — see §3.6.

### 1.3 Attributes SEAL cares about

All `Development` stability. From the [registry](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/registry/attributes/gen-ai.md) **[source]**:

| Concern | Attribute | Notes |
|---|---|---|
| Input | `gen_ai.input.messages` (`any`) | **Opt-In**. Structured JSON; JSON string permitted on spans. |
| Output | `gen_ai.output.messages` (`any`) | **Opt-In**. Each message = one output choice/candidate. |
| System prompt | `gen_ai.system_instructions` (`any`) | **Opt-In**. |
| Retrieved context | `gen_ai.retrieval.documents` (`any`), `gen_ai.retrieval.query.text`, `gen_ai.retrieval.top_k` | Documents Opt-In. **Content not standardized** — see §1.5. |
| Tool calls | `gen_ai.tool.name`, `gen_ai.tool.call.id`, `gen_ai.tool.call.arguments`, `gen_ai.tool.call.result`, `gen_ai.tool.type` (`function`\|`extension`\|`datastore`), `gen_ai.tool.description`, `gen_ai.tool.definitions` | |
| Tokens | `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens` | **No total_tokens attribute exists.** Plus `gen_ai.usage.cache_read.input_tokens`, `gen_ai.usage.cache_write.input_tokens`, `gen_ai.usage.reasoning.output_tokens`, and modality variants (`.text.`, `.image.`, `.audio.`). |
| Cost | — | **None. Definitively absent.** |
| Latency | — (span duration) | Plus `gen_ai.response.time_to_first_chunk` (double, seconds) for TTFT. |
| Model | `gen_ai.request.model`, `gen_ai.response.model` | |
| Provider | `gen_ai.provider.name` | Well-known values include `anthropic`, `aws.bedrock`, `azure.ai.inference`, `azure.ai.openai`, `gcp.vertex_ai`, `gcp.gemini`, `openai`, `mistral_ai`, `cohere`, `deepseek`, `groq`, `ibm.watsonx.ai`, `x_ai`, `perplexity`. **Replaces the deprecated `gen_ai.system`.** |
| Session / conversation | `gen_ai.conversation.id` | GenAI-namespaced. General [`session.id`](https://opentelemetry.io/docs/specs/semconv/general/session/) also exists (Development, Opt-In). |
| User | — (no `gen_ai.*` user attribute) | Use general [`user.id`](https://opentelemetry.io/docs/specs/semconv/registry/attributes/user/) (Development). `enduser.role`/`enduser.scope` are deprecated. |
| Agent identity | `gen_ai.agent.id`, `gen_ai.agent.name`, `gen_ai.agent.description`, `gen_ai.agent.version` | |
| Grouping | `gen_ai.workflow.name`, `gen_ai.data_source.id` | |
| Response shape | `gen_ai.output.type` (`text`\|`json`\|`image`\|`speech`), `gen_ai.response.id`, `gen_ai.response.finish_reasons` | |

**Genuine deprecations (not repo-move artifacts):**

| Removed/deprecated | Replacement |
|---|---|
| `gen_ai.prompt` | *No replacement* — removed, use `gen_ai.input.messages` |
| `gen_ai.completion` | *No replacement* — removed, use `gen_ai.output.messages` |
| `gen_ai.system` | `gen_ai.provider.name` |
| `gen_ai.usage.prompt_tokens` | `gen_ai.usage.input_tokens` |
| `gen_ai.usage.completion_tokens` | `gen_ai.usage.output_tokens` |
| `gen_ai.openai.request.response_format` | `gen_ai.output.type` |

The `gen_ai.prompt`/`gen_ai.completion` → events → back-to-attributes journey is worth internalizing: the spec first moved content to an Event API, then landed on `gen_ai.input.messages`/`gen_ai.output.messages` attributes with a JSON schema. Anyone who instrumented against the intermediate event-based design has already been broken once.

### 1.4 Message content JSON schema

From [`gen-ai-input-messages.json`](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/model/gen-ai/gen-ai-input-messages.json) **[source]** — an array of `ChatMessage`, each requiring `role` (`system`\|`user`\|`assistant`\|`tool`, custom strings permitted) and `parts` (array), with optional `name`. Part variants:

- `{"type": "text", "content": "..."}`
- `{"type": "tool_call", "id": string|null, "name": string, "arguments": any}`
- `{"type": "tool_call_response", "id": string|null, "response": any}`
- plus `blob`, `file`, `uri`, `reasoning`, `compaction`, `server_tool_call`, `server_tool_call_response`, and a generic catch-all.

This is well specified and worth mirroring for SEAL's message normalization even if the attribute *names* aren't adopted. Note `reasoning` is a **part type**, not a top-level attribute — so SEAL's flat `reasoning` field has no direct attribute equivalent.

### 1.5 The retrieval-content gap

The prose says each document object "SHOULD contain … `id` (string), `score` (double)". The JSON schema makes both optional and nullable, and [issue #344](https://github.com/open-telemetry/semantic-conventions-genai/issues/344) removed them as required. There is **no standardized field for document text**. `additionalProperties: true` means you may add `content`, but nothing tells two vendors to agree on that name.

For a platform whose core RAG metrics (faithfulness, context precision/recall) are computed *from chunk text*, this means: **the standard cannot currently express SEAL's most important extracted field.** OpenInference can (`retrieval.documents.{i}.document.content`); MLflow can (via `extract_retrieval_context_from_trace`). OTel cannot.

### 1.6 Metrics

From [`gen-ai-metrics.md`](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-metrics.md) **[source]**, all Histograms, all Development:

`gen_ai.client.token.usage` (`{token}`, attribute `gen_ai.token.type`), `gen_ai.client.operation.duration` (`s`), `gen_ai.client.operation.time_to_first_chunk` (`s`), `gen_ai.client.operation.time_per_output_chunk` (`s`), `gen_ai.server.request.duration`, `gen_ai.server.time_to_first_token`, `gen_ai.server.time_per_output_token`, `gen_ai.invoke_workflow.duration`, `gen_ai.invoke_agent.duration`, `gen_ai.invoke_agent.inference_calls` (`{inference_call}`), `gen_ai.invoke_agent.tool_calls` (`{tool_call}`), `gen_ai.execute_tool.duration`.

Not directly useful to SEAL (SEAL stores per-trace facts, not aggregates), but `gen_ai.server.time_to_first_token` is the canonical name for the concept behind `ttft_ms`.

### 1.7 Evaluation results — what exists

One event, defined in [`gen-ai-events.md`](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-events.md) **[source]**:

**Event `gen_ai.evaluation.result`** — Development, Recommended.

| Attribute | Type | Requirement |
|---|---|---|
| `gen_ai.evaluation.name` | string | **Required** |
| `gen_ai.evaluation.score.value` | double | Conditionally Required (if numeric applies) |
| `gen_ai.evaluation.score.label` | string | Conditionally Required (if categorical applies) |
| `gen_ai.evaluation.explanation` | string | Recommended |
| `gen_ai.response.id` | string | Recommended |
| `error.type` | string | Conditionally Required (on evaluation error) |

Correlation: the event SHOULD be parented to the span being evaluated; if that span is unavailable, populate `gen_ai.response.id`.

That is the entirety of the standard's eval vocabulary. **Six attributes.** There is no evaluator identity, no judge model, no dataset/ground-truth linkage, no per-dimension breakdown, no aggregate, no human-vs-machine distinction, no override lineage.

The other event defined in the same file is `gen_ai.client.inference.operation.details`.

### 1.8 Evaluation — direction of travel (all unmerged)

| Item | Proposal | State |
|---|---|---|
| [PR #185](https://github.com/open-telemetry/semantic-conventions-genai/pull/185) | Add `evaluation` to `gen_ai.operation.name` and define a **`gen_ai.evaluate.internal` span** to carry `gen_ai.evaluation.result` events. Would add `gen_ai.evaluation.name`, `gen_ai.provider.name`/`gen_ai.request.model` (judge model), `gen_ai.conversation.id`, `gen_ai.agent.name`. Motivation cites preventing fragmentation from custom usage (OpenSearch already uses the operation name). | **Open** |
| [PR #359](https://github.com/open-telemetry/semantic-conventions-genai/pull/359) | Evaluator provenance — `gen_ai.evaluation.evaluator.*` plus reference-set/scope pointers, to distinguish LLM-judge vs heuristic vs human. | **Open** |
| [Issue #79](https://github.com/open-telemetry/semantic-conventions-genai/issues/79) | Experiments/test cases organized via **generic `test.*` attributes** — new `test.suite.run.id` (globally unique) and `test.case.id` (unique within a suite run) — explicitly *instead of* GenAI-specific keys. Conclusion: "2 new attributes + 4 existing reused. No new events, spans, or model groups." **`gen_ai.dataset.*` explicitly deferred** to a follow-up. | **Open** |
| [Issue #470](https://github.com/open-telemetry/semantic-conventions-genai/issues/470) | Stable pointer from `gen_ai.evaluation.result` to external evidence artifact. | **Open** |

**Read this as a signal, not a roadmap.** The three things SEAL most needs standardized — evaluator identity, ground-truth linkage, dataset/experiment grouping — are exactly the three that are unmerged or deferred. The `test.*` direction in #79 is notable and cheap to pre-adopt.

### 1.9 Consumption model

Push only. OTel is an emission standard; there is no query API. A consumer must either run a collector/OTLP endpoint or read from whatever backend the spans landed in. **SEAL's polling-consumer architecture (ADR-023 §5) is orthogonal to OTel and remains valid.**

---

## 2. OpenInference (Arize Phoenix)

### 2.1 Transport

Rides on OTLP; [the spec](https://github.com/Arize-ai/openinference/blob/main/README.md) states it "is complimentary to OpenTelemetry" and is "transport and file-format agnostic". Phoenix ingest: **OTLP/HTTP protobuf at `http://<host>:6006/v1/traces`** **[docs]**; OTLP/gRPC on `:4317` — *unverified port*. Non-OTLP paths: Phoenix REST (`/v1/span_annotations` etc.), a GraphQL API at `POST {base}/graphql`, and bulk import via `client.spans.log_spans(...)`.

### 2.2 Attributes — the important contrast with OTel

Verified against [`openinference/semconv/trace/__init__.py`](https://github.com/Arize-ai/openinference/blob/main/python/openinference-semantic-conventions/src/openinference/semconv/trace/__init__.py) and [`spec/semantic_conventions.md`](https://github.com/Arize-ai/openinference/blob/main/spec/semantic_conventions.md) **[source]**:

| Concern | OpenInference attribute |
|---|---|
| Input | `input.value`, `input.mime_type` |
| Output | `output.value`, `output.mime_type` |
| **Retrieved context** | `retrieval.documents.{i}.document.id`, **`.document.content`**, `.document.score`, `.document.metadata` |
| Reranker | `reranker.input_documents.{i}.document.*`, `reranker.output_documents.{i}.document.*` |
| Tool metadata | `tool.name`, `tool.description`, `tool.parameters`, `tool.id`, `tool.json_schema` |
| Advertised tools | `llm.tools.{i}.tool.json_schema` |
| Tool calls on output | `llm.output_messages.{i}.message.tool_calls.{j}.tool_call.id`, `.tool_call.function.name`, `.tool_call.function.arguments`, `.tool_call.reasoning_signature` |
| Bare tool-call keys | `tool_call.id`, `tool_call.function.name`, `tool_call.function.arguments`, `tool_call.reasoning_signature` |
| Tool result linkage | `message.tool_call_id`, `message.name` |
| Tokens | `llm.token_count.prompt`, `.completion`, **`.total`**, plus `llm.token_count.prompt_details.cache_read` / `.cache_write` / `.cache_input` / `.audio`, `llm.token_count.completion_details.reasoning` / `.audio` |
| **Cost** | **`llm.cost.prompt`, `llm.cost.completion`, `llm.cost.total`**, plus `llm.cost.prompt_details.{input,cache_read,cache_write,cache_input,audio}`, `llm.cost.completion_details.{output,reasoning,audio}` |
| Model | `llm.model_name`, `llm.request.model_name`, `llm.response.model_name` |
| Provider | `llm.provider` (hosting, e.g. `azure`, `aws`), `llm.system` (product, e.g. `openai`, `anthropic`) |
| Params | `llm.invocation_parameters` (JSON string) |
| Session / user | `session.id`, `user.id` |
| Metadata / tags | `metadata`, `tag.tags` |

**Span kind** on `openinference.span.kind`, enum `OpenInferenceSpanKindValues`: `LLM`, `CHAIN`, `TOOL`, `RETRIEVER`, `EMBEDDING`, `AGENT`, `RERANKER`, `GUARDRAIL`, `EVALUATOR`, `PROMPT`, `UNKNOWN`.

**Why this matters:** OpenInference has *first-class total tokens, first-class cost, and first-class document content* — the three things OTel GenAI lacks. ADR-023's assessment that "Phoenix has the most structured retrieval data" is correct and remains correct.

### 2.3 Evaluation / annotation model

[`spec/annotations.md`](https://github.com/Arize-ai/openinference/blob/main/spec/annotations.md) **[source]** treats "annotation" and "evaluation" as synonyms with identical fields, at three scopes:

| Scope | Annotation key | Evaluation key |
|---|---|---|
| Span | `annotations.{i}.annotation.*` | `evaluations.{i}.evaluation.*` |
| Trace | `trace.annotations.{i}.annotation.*` | `trace.evaluations.{i}.evaluation.*` |
| Session | `session.annotations.{i}.annotation.*` | `session.evaluations.{i}.evaluation.*` |

Fields per object: `name` (required), `score` (int/float), `label` (string), `explanation` (string), `annotator_kind` (`HUMAN`\|`LLM`\|`CODE`), `identifier` (stable producer ID, used as the upsert/dedup key), `metadata` (JSON string). Must carry `name` plus at least one of `score`/`label`/`explanation`.

Post-hoc feedback on an already-closed span uses a **new carrier span with an OTel Span Link** back to the target, ideally with `openinference.span.kind = "EVALUATOR"`. Eval data therefore lives as span attributes at ingest *and* in Phoenix's own annotation tables after ingest.

REST write: `POST /v1/span_annotations` with body `{data: [{span_id, name, annotator_kind, result: {label, score, explanation}, metadata, identifier}]}` **[docs]**. `span_id` is the OTel hex span ID. Same `name` + `span_id` + `identifier` upserts.

GraphQL types (verified against Phoenix's own [`schema.graphql`](https://raw.githubusercontent.com/Arize-ai/phoenix/main/js/app/schema.graphql) **[source]**): `SpanAnnotation`, `TraceAnnotation`, `DocumentAnnotation`; accessors `Span.spanAnnotations`, `Trace.traceAnnotations`, `Project.documentAnnotations`.

**OpenInference publishes an explicit mapping to the OTel event** — and documents what is lost:

| OpenInference | OTel GenAI |
|---|---|
| `name` | `gen_ai.evaluation.name` |
| `score` | `gen_ai.evaluation.score.value` |
| `label` | `gen_ai.evaluation.score.label` |
| `explanation` | `gen_ai.evaluation.explanation` |
| `annotator_kind` | **no equivalent** |
| `identifier` | **no equivalent** |
| `metadata` | **no equivalent** |

This is the cleanest available third-party confirmation of the eval-representation gap, from a vendor who actively wants to converge.

### 2.4 Breaking change to be aware of

Per Phoenix's [`MIGRATION.md`](https://github.com/Arize-ai/phoenix/blob/main/MIGRATION.md) **[source]** — this is not a deprecation, it is a removal:

- `phoenix.trace.SpanEvaluations` and `px.Client().log_evaluations(...)` **removed in Phoenix v14.0.0**. The legacy client raises `ModuleNotFoundError`.
- `POST /v1/evaluations` and `GET /v1/evaluations` **removed**.
- Replacements: `client.spans.log_span_annotations_dataframe(...)`, `client.spans.get_span_annotations(...)`, `client.traces.log_trace_annotations_dataframe(...)`, `client.spans.log_document_annotations_dataframe(...)`.
- Reads: `client.spans.get_spans_dataframe(query=..., start_time=..., end_time=..., limit=..., root_spans_only=..., project_identifier=...)`.
- The convenience helpers `phoenix.trace.dsl.helpers.{get_retrieved_documents, get_qa_with_reference, get_called_tools}` are **removed** — use `SpanQuery` + `get_spans_dataframe(query=...)`.

**ADR-023 Phase 3 plans a `PhoenixExtractor` using `phoenix.client.Client`** — that's the right client, but any code sketched against `SpanEvaluations` or the removed helpers needs rewriting before it is written.

### 2.5 Versioning and relationship to OTel

`openinference-semantic-conventions` is at [0.1.33](https://pypi.org/project/openinference-semantic-conventions/) — pre-1.0, though the core attribute set has been stable in practice for a long time. Phoenix the server is at [v20.4.0](https://pypi.org/project/arize-phoenix/) and versions aggressively. Arize ships a bridging package `@arizeai/openinference-genai` ("OpenInference Support for GenAI conventions"). There is no statement that OpenInference is deprecated, but new OTel-ecosystem instrumentation is being steered toward `gen_ai.*`, with OpenInference positioned as the compatible layer. Pull only for reads (REST/GraphQL/SDK); no OSS Phoenix webhook found — Arize AX monitors/webhooks are a separate commercial product, *unverified*.

---

## 3. Databricks / MLflow 3 — highest relevance

**Everything in this section marked [local] was read from `mlflow 3.10.1` installed at `/opt/homebrew/Caskroom/miniforge/base/lib/python3.10/site-packages/mlflow`,** not from docs. That is the strongest provenance in this document, and it corrects two things.

### 3.1 The health warning at the top of the constants file

`mlflow/tracing/constant.py` line 4 **[local]**:

```
# NB: These keys are placeholders and subject to change
```

That comment sits directly above `TraceMetadataKey`, `TraceTagKey`, `SpanAttributeKey` and friends. MLflow's own maintainers do not consider these literals frozen. Build a mapping layer, not a hard dependency.

Also **[local]**: `TRACE_SCHEMA_VERSION = 3`, exposed under key `mlflow.trace_schema.version` — and the constant carries the comment that it "is also used in Databricks model serving to be careful when modifying it."

### 3.2 TraceInfo

`dataclasses.fields(TraceInfo)` **[local]**, in order:

```
trace_id, trace_location, request_time, state, request_preview,
response_preview, client_request_id, execution_duration,
trace_metadata, tags, assessments
```

This confirms the V2→V3 renames (`request_id`→`trace_id`, `timestamp_ms`→`request_time`, `execution_time_ms`→`execution_duration`) and confirms that **`assessments` is a first-class member of TraceInfo** — eval results ride along with the trace, not in a detached table. That is architecturally significant and is the basis for the recommendation in §9.

Trace ID formats **[local]**: `TRACE_REQUEST_ID_PREFIX = "tr-"`; V4 IDs use `TRACE_ID_V4_PREFIX = "trace:/"` in the form `trace:/<location>/<trace_id>`.

### 3.3 Reserved span attribute keys — exact literals

`SpanAttributeKey` **[local]**:

| Constant | Literal |
|---|---|
| `EXPERIMENT_ID` | `mlflow.experimentId` |
| `REQUEST_ID` | `mlflow.traceRequestId` |
| `INPUTS` | `mlflow.spanInputs` |
| `OUTPUTS` | `mlflow.spanOutputs` |
| `SPAN_TYPE` | `mlflow.spanType` |
| `FUNCTION_NAME` | `mlflow.spanFunctionName` |
| `START_TIME_NS` | `mlflow.spanStartTimeNs` |
| `CHAT_TOOLS` | `mlflow.chat.tools` |
| `CHAT_USAGE` | `mlflow.chat.tokenUsage` |
| `LLM_COST` | `mlflow.llm.cost` |
| `MODEL` | `mlflow.llm.model` |
| `MODEL_PROVIDER` | `mlflow.llm.provider` |
| `MESSAGE_FORMAT` | `mlflow.message.format` |
| `INTERMEDIATE_OUTPUTS` | `mlflow.trace.intermediate_outputs` |
| `LINKED_PROMPTS` | `mlflow.linkedPrompts` |
| `LINKED_GATEWAY_TRACE_ID` | `mlflow.gateway.linkedTraceId` |
| `USER_ID` | **`user.id`** |
| `SESSION_ID` | **`session.id`** |

> **Correction to a plausible assumption: `mlflow.chat.messages` does NOT exist as a `SpanAttributeKey` in 3.10.1.** Only `mlflow.chat.tools` and `mlflow.chat.tokenUsage` are in the `mlflow.chat.*` namespace. Do not put `mlflow.chat.messages` in a schema.

> **Convergence signal:** the last two entries carry the source comment *"User and session IDs copied from trace metadata to root span attributes for OTLP export. Following OTel semantic conventions"* with links to OTel's `user.id` and `session.id` registry pages. MLflow adopts OTel names **at the OTLP egress boundary** while keeping `mlflow.*` names internally. That is exactly the pattern recommended for SEAL in §8.

### 3.4 Trace-level metadata keys

`TraceMetadataKey` **[local]**:

| Constant | Literal |
|---|---|
| `INPUTS` | `mlflow.traceInputs` |
| `OUTPUTS` | `mlflow.traceOutputs` |
| `SOURCE_RUN` | `mlflow.sourceRun` |
| `MODEL_ID` | `mlflow.modelId` |
| `SIZE_STATS` | `mlflow.trace.sizeStats` |
| `TOKEN_USAGE` | `mlflow.trace.tokenUsage` |
| `COST` | `mlflow.trace.cost` |
| `TRACE_USER` | `mlflow.trace.user` |
| `TRACE_SESSION` | `mlflow.trace.session` |
| `SIZE_BYTES` | `mlflow.trace.sizeBytes` (**deprecated**, use `SIZE_STATS`) |
| `GATEWAY_ENDPOINT_ID` | `mlflow.gateway.endpointId` |
| `GATEWAY_REQUEST_TYPE` | `mlflow.gateway.requestType` |
| `AUTH_USER_ID` | `mlflow.auth.userId` |
| `AUTH_USERNAME` | `mlflow.auth.username` |

ADR-023's `trace.info.trace_metadata["mlflow.trace.session"]` is **confirmed correct**. The parallel user key is `mlflow.trace.user`; note the source comment distinguishing it from the `mlflow.user` tag ("who created the trace, i.e. developer or system name") — SEAL's `user_id` maps to `mlflow.trace.user`, not `mlflow.user`.

### 3.5 Tokens and cost — cost is in OSS, not Databricks-only

**[local]**, and this corrects a natural misreading of ADR-023:

`TokenUsageKey` (subkeys of `mlflow.chat.tokenUsage` / `mlflow.trace.tokenUsage`): `input_tokens`, `output_tokens`, `total_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens`.

`CostKey` (subkeys of `mlflow.llm.cost` / `mlflow.trace.cost`): `input_cost`, `output_cost`, `total_cost`. **USD**, per the source comment on `TraceMetadataKey.COST`: *"Aggregated cost information in a single trace, stored as a dumped JSON string (USD)."*

These constants are in **open-source MLflow 3.10.1** — cost is not a Databricks-only field. ADR-023's `trace.info.cost -> {"input_cost", "output_cost", "total_cost"}` is correct. `TraceSizeStatsKey` adds `total_size_bytes`, `num_spans`, `max`, `p25`, `p50`, `p75` — `num_spans` is a direct source for SEAL's `span_count`.

### 3.6 SpanType enum

**[local]**, 15 values: `AGENT`, `CHAIN`, `CHAT_MODEL`, `EMBEDDING`, `EVALUATOR`, `GUARDRAIL`, `LLM`, `MEMORY`, `PARSER`, `RERANKER`, `RETRIEVER`, `TASK`, `TOOL`, `UNKNOWN`, `WORKFLOW`. ADR-023's "15 span types" is exactly right.

### 3.7 MLflow is already a cross-convention normalizer — the most consequential finding

`mlflow/tracing/otel/translation/` **[local]** contains eight translators plus a base class:

```
base.py  genai_semconv.py  open_inference.py  traceloop.py
spring_ai.py  google_adk.py  vercel_ai.py  livekit.py  voltagent.py
```

`OtelSchemaTranslator` (`base.py`) defines the contract: `SPAN_KIND_ATTRIBUTE_KEY`, `SPAN_KIND_TO_MLFLOW_TYPE`, `INPUT_TOKEN_KEY`, `OUTPUT_TOKEN_KEY`, `TOTAL_TOKEN_KEY`, `INPUT_VALUE_KEYS`, `OUTPUT_VALUE_KEYS`, `MODEL_NAME_KEYS`, `LLM_PROVIDER_KEY`.

`GenAiTranslator` **[local]**:

| Slot | Value |
|---|---|
| `SPAN_KIND_ATTRIBUTE_KEY` | `gen_ai.operation.name` |
| `INPUT_TOKEN_KEY` | `gen_ai.usage.input_tokens` |
| `OUTPUT_TOKEN_KEY` | `gen_ai.usage.output_tokens` |
| `TOTAL_TOKEN_KEY` | `None` — source comment: *"GenAI semantic conventions don't define a total_tokens field"* |
| `INPUT_VALUE_KEYS` | `["gen_ai.input.messages", "gen_ai.tool.call.arguments"]` |
| `OUTPUT_VALUE_KEYS` | `["gen_ai.output.messages", "gen_ai.tool.call.result"]` |
| `MODEL_NAME_KEYS` | `["gen_ai.response.model", "gen_ai.request.model"]` |
| `LLM_PROVIDER_KEY` | `gen_ai.provider.name` |

Span-kind map: `chat`→`CHAT_MODEL`, `create_agent`→`AGENT`, `embeddings`→`EMBEDDING`, `execute_tool`→`TOOL`, `generate_content`→`LLM`, `invoke_agent`→`AGENT`, `text_completion`→`LLM`, `response`→`LLM`.

**Two gaps worth flagging.** (a) There is **no `retrieval`→`RETRIEVER` mapping** — an OTel retrieval span does not become an MLflow RETRIEVER span, which means `extract_retrieval_context_from_trace()` will not find it. (b) The translator still reads the **removed** event-based content names `gen_ai.system.message`, `gen_ai.user.message`, `gen_ai.assistant.message`, `gen_ai.choice` in `get_input_value_from_events` / `get_output_value_from_events`. That is spec lag, and concrete evidence that even a well-resourced vendor is trailing the moving `gen_ai.*` target.

`OpenInferenceTranslator` **[local]**: `openinference.span.kind`; tokens `llm.token_count.prompt` / `.completion` / `.total`; values `input.value` / `output.value`; model `["llm.model_name", "embedding.model_name"]`; provider `llm.provider`; span kinds map 1:1 for `TOOL`, `CHAIN`, `LLM`, `RETRIEVER`, `EMBEDDING`, `AGENT`, `RERANKER`, `GUARDRAIL`, `EVALUATOR`, `UNKNOWN`.

**Implication for SEAL:** the platform SEAL already runs on has solved a meaningful part of the multi-convention normalization problem, in-process, with a documented extension contract. SEAL should consider consuming this rather than re-implementing it.

### 3.8 Assessments — the richest eval model surveyed

`AssessmentSourceType` **[local]**: `SOURCE_TYPE_UNSPECIFIED`, `LLM_JUDGE`, `HUMAN`, `CODE` (the enum also exposes `AI_JUDGE`, but `_SOURCE_TYPES` lists only the four).

`Assessment.__init__` **[local]**:

```
name, source, trace_id, run_id, rationale, metadata, span_id,
create_time_ms, last_update_time_ms, assessment_id, error,
expectation, feedback, overrides, valid
```

`Feedback.__init__` **[local]**: `name="feedback"`, `value`, `error`, `source`, `trace_id`, `metadata`, `span_id`, `create_time_ms`, `last_update_time_ms`, `rationale`, `overrides`, `valid=True`.

`Expectation.__init__` **[local]**: `name`, `value`, `source`, `trace_id`, `metadata`, `span_id`, `create_time_ms`, `last_update_time_ms`.

API surface on `mlflow` **[local]**: `log_assessment`, `log_feedback`, `log_expectation`, `update_assessment`, `override_feedback`, `delete_assessment`, `get_assessment`.

`AssessmentMetadataKey` **[local]** — reserved metadata keys that make judge economics first-class:

| Constant | Literal |
|---|---|
| `SOURCE_RUN_ID` | `mlflow.assessment.sourceRunId` |
| `JUDGE_COST` | `mlflow.assessment.judgeCost` |
| `JUDGE_INPUT_TOKENS` | `mlflow.assessment.judgeInputTokens` |
| `JUDGE_OUTPUT_TOKENS` | `mlflow.assessment.judgeOutputTokens` |
| `SCORER_TRACE_ID` | `mlflow.assessment.scorerTraceId` |
| `ONLINE_SCORING_SESSION_ID` | `mlflow.assessment.onlineScoringSessionId` |

Related tag **[local]**: `TraceTagKey.SOURCE_SCORER_NAME = "mlflow.trace.sourceScorer"`, used to identify traces produced *by a scorer* so they can be filtered out of the UI — a real problem SEAL will hit once it runs LLM judges against imported traces, since the judge calls themselves generate traces.

**The Feedback/Expectation duality is the key design idea.** ADR-023 asserts that `expected_output` and `context` "are **never in traces**" with MLflow `Assessment` noted as an exception. Per the installed source, that exception is a fully-fledged, first-class subtype with its own logging API — and `mlflow.genai.utils.trace_utils` **[local]** exposes `extract_expectations_from_trace`, `resolve_expectations_from_trace`, and `resolve_expectations_from_session`. Ground truth *can* live with the trace in MLflow. This is worth more than a parenthetical in the ADR.

### 3.9 Extraction helpers — all four ADR-023 helpers verified to exist

`dir(mlflow.genai.utils.trace_utils)` **[local]** confirms all four named in ADR-023, plus more that are directly useful:

`extract_request_from_trace`, `extract_response_from_trace`, `extract_retrieval_context_from_trace`, `extract_tools_called_from_trace`, `extract_inputs_from_trace`, `extract_outputs_from_trace`, `extract_available_tools_from_trace`, `extract_expectations_from_trace`, `resolve_expectations_from_trace`, `resolve_expectations_from_session`, `resolve_conversation_from_session`, `resolve_inputs_from_trace`, `resolve_outputs_from_trace`, `parse_tool_call_messages_from_trace`, `construct_eval_result_df`, `traces_to_df`, `batch_link_traces_to_run`, `validate_session`, `ExtractedToolsFromTrace`.

`resolve_conversation_from_session` and `validate_session` are directly relevant to ADR-025 multi-turn work.

### 3.10 OTLP interop

**Export: yes** **[local]**. `MLFLOW_ENABLE_OTLP_EXPORTER` is a `_BooleanEnvironmentVariable` defaulting to `True`; `mlflow/tracing/utils/otlp.py` activates OTLP export when `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` (used as-is) or `OTEL_EXPORTER_OTLP_ENDPOINT` (signal path appended) is set, with protocol from `OTEL_EXPORTER_OTLP_TRACES_PROTOCOL` falling back to `OTEL_EXPORTER_OTLP_PROTOCOL`. So the env var exists and behaves as the "disable" switch (`is_enabled = endpoint is not None and MLFLOW_ENABLE_OTLP_EXPORTER.get()`).

**Ingest: yes, via the translation layer** in §3.7 — MLflow accepts OTLP spans emitted with GenAI/OpenInference/Traceloop/Spring-AI/ADK/Vercel-AI/LiveKit/VoltAgent conventions and normalizes them into `mlflow.*`.

Whether **Databricks** exposes a hosted OTLP ingest endpoint for traces: **unverified.** Do not assume.

### 3.11 Reads, and stability

Reads (pull): `mlflow.search_traces()`, `MlflowClient.search_traces(page_token=...)`, `get_trace()`, `Trace.search_spans(span_type=SpanType.RETRIEVER)`. No webhook/push found — consistent with ADR-023 §5. Assessments arrive attached to `TraceInfo.assessments`, so eval results come back on the same pull as the trace: no second round-trip, no join key to maintain. This is a genuine architectural advantage over every vendor in §4 and is why MLflow remains correctly ranked P1.

Stability: MLflow 3 is GA, but `constant.py` self-describes its keys as placeholders (§3.1), and the `gen_ai.*` translator already lags the spec (§3.7). Treat MLflow literals as stable-in-practice, contractually soft.

---

## 4. Eval-tool vendors

### 4.1 LangSmith

**Transport.** Proprietary REST to `api.smith.langchain.com` (regional `eu.`/`apac.`/`aws.` variants). **OTLP supported**: `OTEL_EXPORTER_OTLP_ENDPOINT=https://api.smith.langchain.com/otel`, headers `x-api-key`, optional `Langsmith-Project` ([docs](https://docs.langchain.com/langsmith/trace-with-opentelemetry)). That page states LangSmith maps all three of `gen_ai.*`, OpenInference, and native `langsmith.*` attributes on ingest; the **exact mapping table content is unverified** — read it directly before relying on a specific row.

**Run object** ([run data format](https://docs.langchain.com/langsmith/run-data-format), [SDK schema](https://langsmith-sdk.readthedocs.io/en/stable/schemas/langsmith.schemas.Run.html)) **[source]**: `run_type` (`chain`\|`llm`\|`embedding`\|`prompt`\|`tool`\|`retriever`\|`parser`), `inputs`, `outputs`, `extra`, `serialized`, `start_time`, `end_time`, `parent_run_id`, `trace_id`, `session_id` (— "also known as the tracing project ID", i.e. **not** a conversation ID), `reference_example_id`.

**Note the trap:** LangSmith's `session_id` is a *project* identifier. ADR-023's field-mapping table lists `run.session_id` opposite SEAL's `session_id` (conversation session). **These are different concepts.** Likewise ADR-023 lists `run.total_cost`, `run.prompt_tokens`, `run.completion_tokens` as top-level Run fields; the schema page does not surface them at top level — they live nested in `outputs`/`extra`. **Exact nested key names: unverified.** Both rows need correcting before a `LangSmithExtractor` is written.

**Feedback** ([FeedbackBase](https://langsmith-sdk.readthedocs.io/en/latest/schemas/langsmith.schemas.FeedbackBase.html)) **[source]**: `id`, `key` (metric name), `score` (bool/int/float/None), `value` (dict/str/None), `comment`, `correction`, `feedback_source`, `feedback_group_id`, `run_id`, `trace_id`, `session_id`, `created_at`, `modified_at`, `comparative_experiment_id`, `extra`. The `feedback_source.type` enum is *unverified* (`api`/`app`/`model` reported but unconfirmed). An `error` field was **not** found on the schema page — *unverified, do not assume*.

Pairwise ([docs](https://docs.langchain.com/langsmith/evaluate-pairwise)): evaluator returns `{key, scores: {run_id: score}, comment?}`; docs recommend prefixing keys `pairwise_`/`ranked_`. Stored as ordinary Feedback rows scoped by `comparative_experiment_id`.

**Pull and push.** Pull via v2 REST. **Push genuinely exists** — Automations → Trigger Webhooks ([docs](https://docs.langchain.com/langsmith/webhooks), [rules](https://docs.langchain.com/langsmith/rules)): batched by time window, 5s delivery timeout, ≤2 retries on transport/5xx, no retry on 4xx, large payloads via presigned S3 URLs. **This contradicts ADR-023's claim that "All platforms require polling (none offer webhooks)."** That statement was true in Q1 2026 and is no longer true.

**In-flux.** Legacy v1 runs/read/share endpoints deprecated, **sunset 2027-01-31**. `POST /feedback/eager` **removed 2026-08-10**. Jan 2026: tracing requires `langchain-core >= 1.2.4` or token/cost/inputs may be dropped from traces. Deprecation policy is ≥6 months with `Deprecation`/`Sunset` headers ([changelog](https://changelog.langchain.com/), [release versions](https://docs.langchain.com/langsmith/release-versions)).

### 4.2 Langfuse

**Transport.** Legacy batch `POST /api/public/ingestion` is **deprecated — Cloud sunset 2026-11-16**. Current path is **OTLP/HTTP** at `POST /api/public/otel/v1/traces` (JSON or protobuf; **gRPC unsupported**), Basic Auth `base64(publicKey:secretKey)`, recommended header `x-langfuse-ingestion-version: 4` ([integration](https://langfuse.com/integrations/native/opentelemetry), [v3→v4 guide](https://langfuse.com/self-hosting/upgrade/upgrade-guides/upgrade-v3-to-v4)).

Ingestion event discriminators ([types.ts](https://github.com/langfuse/langfuse/blob/main/packages/shared/src/server/ingestion/types.ts)) **[source]**: `trace-create`, `score-create`, `event-create`, `span-create`, `span-update`, `generation-create`, `generation-update`, `agent-create`, `tool-create`, `chain-create`, `retriever-create`, `evaluator-create`, `embedding-create`, `guardrail-create`, `sdk-log`, `dataset-run-item-create`, plus legacy `observation-create`/`observation-update`.

**Observation model.** Types `SPAN`, `GENERATION`, `EVENT` ([data model](https://langfuse.com/docs/observability/data-model)). Casing differs by surface, which is a real hazard:

| Surface | Usage/cost naming |
|---|---|
| Python SDK | `usage_details`, `cost_details` |
| JS/TS SDK | `usageDetails`, `costDetails` |
| Observations API v2 (`usage` field group) | `usageDetails`, `inputUsage`, `outputUsage`, `totalUsage`, `costDetails`, `inputCost`, `outputCost`, `totalCost`, `usagePricingTierName` |
| Blob export | `usage_details`, `cost_details`, `total_cost` |
| OTel attributes | `langfuse.observation.usage_details`, `langfuse.observation.cost_details` |

There is **no canonical top-level `promptTokens` field**. OpenAI-shaped usage objects are remapped (`prompt_tokens`→`input`, `completion_tokens`→`output`, `total_tokens`→`total`) *only* when the object contains exclusively OpenAI-shaped keys ([token & cost tracking](https://langfuse.com/docs/observability/features/token-and-cost-tracking)). ADR-023's `obs.usage_details` row is correct for the Python SDK specifically.

**Timing** ([Observations API](https://langfuse.com/docs/api-and-data-platform/features/observations-api)) **[docs]**: `startTime`, `completionStartTime` (first streamed token), `endTime`. Derived: `timeToFirstToken = completionStartTime − startTime`; `latency = endTime − startTime`; `streamingLatency = endTime − completionStartTime`. Metrics API v2 returns these in **ms**; blob export uses **seconds** for integrations created on/after 2026-04-01 and ms for older ones — a genuine unit trap. **`completionStartTime` is the correct source for SEAL's `ttft_ms`.**

Remaining camelCase names (`input`, `output`, `model`, `modelParameters`, `latency`, `level`, `statusMessage`) are widely used across Langfuse docs but I could not confirm them from a single authoritative schema page; the OpenAPI `components/schemas` section was not retrievable in this pass. Treat as **high-confidence but not schema-verified**; check `https://api.reference.langfuse.com` before writing the extractor.

**Score object** ([scores data model](https://langfuse.com/docs/evaluation/scores/data-model)) **[source]** — the most disciplined score model surveyed.

Ingestion: `id` (idempotency key), `name` (required), `value` (typed by `dataType`), `dataType` (`NUMERIC`\|`CATEGORICAL`\|`BOOLEAN`\|`TEXT`), `comment`, `configId`, and **exactly one** subject reference from `traceId` / `observationId`+`traceId` / `sessionId` / `datasetRunId`. `source` is system-assigned, not settable on write.

Read (`GET /api/public/v3/scores`): always `id`, `projectId`, `name`, `value`, `dataType`, `source`, `timestamp`, `environment`, `createdAt`, `updatedAt`; field groups `details` (`comment`, `configId`, `metadata`), `subject` (`{kind: trace|observation|session|experiment, id, traceId?}`), `annotation` (`authorUserId`, `queueId`). Read `dataType` enum adds `CORRECTION`. `source` enum: `API` \| `ANNOTATION` \| `EVAL`.

`ScoreConfig`: `id`, `name`, `dataType`, `isArchived`, `minValue`, `maxValue`, `categories`, `description` — a **schema registry for metrics**, which no other vendor here has.

`stringValue` exists but its stated semantics differed between two doc fetches ("numeric/boolean" vs "categorical/text") — **flagged inconsistency, verify before depending on it.**

**Push:** no outbound webhook feature found — *unverified/likely absent*.

**In-flux — significant.** **v4 GA 2026-08-17; Cloud cutover to v4-only 2026-11-16** ([changelog](https://langfuse.com/changelog/2026-08-17-langfuse-v4)). At cutover: `/api/public/ingestion` returns **400** for everything except `score-create`/`sdk-log`; legacy `/traces`, `/spans`, `/generations`, `/events` return **404**; legacy read endpoints removed in favor of v2/v3; **trace-level evaluators removed** in favor of observation-level. SDK majors: Python v4, JS/TS v5. **ADR-023's planned `LangfuseExtractor` using `LangfuseAPI.trace.list()` targets an API surface that is removed in under three months.** Build against Observations API v2 + Scores API v3.

### 4.3 W&B Weave

**Transport.** Proprietary REST at `https://trace.wandb.ai`, plus **two** OTLP endpoints ([OTel](https://docs.wandb.ai/weave/guides/tracking/otel), [agents OTel](https://docs.wandb.ai/weave/guides/tracking/trace-agents-otel)): `POST /otel/v1/traces` (protobuf only, `wandb-api-key` header, project routed via resource attributes `wandb.entity`/`wandb.project`) and `POST /agents/otel/v1/traces` (agent-native rendering, also accepts Basic auth `user=api`). Recognized `gen_ai.*`: `gen_ai.operation.name` (`invoke_agent`/`chat`/`execute_tool`), `gen_ai.conversation.id`, `gen_ai.agent.name`, `gen_ai.request.model`, `gen_ai.usage.*`, `gen_ai.response.model`, `gen_ai.prompt`. Docs note the general Traces view renders OTel tool calls only as raw JSON.

**Call object** ([call schema](https://docs.wandb.ai/weave/guides/tracking/call-schema-reference)) **[source]**: `id`, `project_id`, `trace_id`, `parent_id`, `op_name`, `display_name`, `inputs`, `output`, `attributes` (frozen at start), `started_at`, `ended_at`, `exception`, `wb_user_id`, `wb_run_id`, `deleted_at`, `summary`. Reserved: `summary["usage"]` (raw token counts) and `summary["weave"]` (`status`, `latency_ms`, `costs`, `trace_name`). **Sub-key names inside `summary.usage` and `summary.weave.costs` are unverified** — the schema page names the containers but not their contents.

**Feedback / scorers** ([feedback-create](https://docs.wandb.ai/weave/reference/service-api/feedback/feedback-create), [scorers](https://docs.wandb.ai/weave/guides/evaluation/scorers)) **[source]**: `project_id` (`"entity/project"`), `weave_ref` (subject, e.g. `weave:///entity/project/call/<id>`), `feedback_type` — **namespaced string, confirmed pattern `wandb.runnable.<scorer_name>`** for programmatic scorers and `wandb.annotation.<name>` for human annotation specs — `runnable_ref` (ref to the scorer op, required for runnable feedback), `payload` (must include `inputs` and `output` for runnable feedback), `annotation_ref`, `call_ref`. Attach via `call.apply_scorer(MyScorer())` (Py) or `weaveClient.addScore(...)` (TS).

This is the **least structured** eval model surveyed: the metric identity is encoded in a dotted string and the score lives in a free-form `payload`. There is no typed score field.

Reads: `POST /calls/stream_query` with `filter.op_names`, `include_feedback`, `include_costs` (full parameter schema *unverified*); `client.get_calls(filter=...)`; newer `/trace/usage` and `/calls/usage`. Push: none found — *unverified/likely absent*.

**In-flux.** OTel support landed 2025-04-29; a steady stream of OTel fixes through 2026 ([SDK releases](https://docs.wandb.ai/release-notes/weave-sdk-releases)), notably 2026-04-17 (0.52.37) "OTel integrations realigned to latest gen_ai semconv" and 2026-03-10 (0.52.30/31) adding Claude Agents tracing. No GA date found for the Agents OTLP endpoint.

### 4.4 Braintrust

**Transport.** Proprietary SDK logging plus OTLP at `https://api.braintrust.dev/otel/v1/traces` (EU: `api-eu.`), headers `Authorization: Bearer <key>` and **`x-bt-parent: project_id:<id>`** (or `project_name:`/`experiment_id:`) ([OTel integration](https://www.braintrust.dev/docs/integrations/sdk-integrations/opentelemetry)).

**Span model** ([advanced tracing](https://www.braintrust.dev/docs/instrument/advanced-tracing)) **[docs]**. The canonical field set is **`input`, `output`, `expected`, `scores`, `metadata`, `metrics`**, plus `span_id`, `root_span_id`, `span_parents` (array, direct parent first), `span_attributes` (with `type` ∈ `llm`\|`task`\|`tool`\|`eval`\|`score`\|`function`).

**`expected` is real and is the differentiator SEAL should notice.** It is the ground-truth/target that scorers compare `output` against — a first-class peer of `input`/`output` on every span, settable via SDK or OTel attributes `braintrust.expected` / `braintrust.expected_json`. Historical note: dataset *records'* label field was renamed from `output` to `expected` in a past breaking change.

`metrics` **[docs]**: `metrics.prompt_tokens`, `metrics.completion_tokens`, `metrics.tokens` (raw LLM spans) / `metrics.total_tokens` (SQL/summary rows — docs suggest `COALESCE(metrics.total_tokens, metrics.tokens)`), `metrics.prompt_cached_tokens`, `metrics.prompt_cache_creation_tokens`, and **`metrics.time_to_first_token`** in **seconds**. Cost via the SQL helper `estimated_cost()` rather than a stored field.

Braintrust's published `gen_ai.*` → native mapping **[docs]** is a useful cross-check for the convergence table:

| OTel | Braintrust |
|---|---|
| `gen_ai.input.messages`, `gen_ai.prompt` | `input` |
| `gen_ai.output.messages`, `gen_ai.completion` | `output` |
| `gen_ai.request.*` | `metadata.*` (provider prefix stripped: `openai/gpt-4o`→`gpt-4o`) |
| `gen_ai.usage.*` | `metrics.*` |
| `gen_ai.operation.name` | `span_attributes.type` (`chat`→`llm`, `execute_tool`→`tool`) |
| `gen_ai.tool.name` | `metadata.tools` + sets `span_attributes.type="tool"` |

**Scores — inline, not a side table.** `scores` is a map of score-name → number living directly on the span. Queryable by dot path: `scores.Factuality = 1`, `HAVING avg(scores.foo) > 0.8`, `ANY_SPAN(scores.Factuality IS NOT NULL)` ([SQL reference](https://www.braintrust.dev/docs/reference/sql)). Braintrust also emits dedicated `span_attributes.type = "score"` spans carrying scorer result/rationale. Range is **not** universally fixed — docs say "usually normalized" and support 0–1 or 0–100 depending on scorer; **do not assume strict 0..1.**

Reads: `POST /btql` accepting modern SQL (recommended) or legacy BTQL pipe syntax; SQL lacks `JOIN`, `UNION`/`INTERSECT`/`EXCEPT`, window functions, and subqueries outside `FROM`. Push: none found.

**In-flux — breaking.** **April 2026: OTel attribute deduplication.** Braintrust now keeps only the structured copy of recognized OTel attributes and **no longer duplicates them into `metadata`**. Opt-out `STRIP_OTEL_ATTRIBUTES_FROM_METADATA` (self-hosted) or per-span `braintrust.otel.preserve_attributes=true` ([changelog](https://www.braintrust.dev/docs/changelog)). Anything reading raw OTel attrs out of `metadata` breaks.

### 4.5 Opik (Comet)

**Transport.** Proprietary REST/SDK plus OTLP at `https://www.comet.com/opik/api/v1/private/otel` (self-hosted `http://localhost:5173/api/v1/private/otel`; append `/v1/traces` for signal-specific), headers `Authorization`, `projectName`, `Comet-Workspace` ([OTel integration](https://www.comet.com/docs/opik/integrations/opentelemetry)). **Which conventions Opik's OTLP receiver natively maps (OpenInference / `gen_ai.*` / OpenLLMetry) is unverified** — the integration page documents endpoint and auth only.

**Span/trace fields.** Span `type` enum **[source]** ([SpanData](https://www.comet.com/docs/opik/python-sdk-reference/Objects/SpanData.html)): `general`, `tool`, `llm`, `guardrail`. OQL-queryable fields ([OQL](https://www.comet.com/docs/opik/latest/reference/typescript-sdk/opik-query-language)) **[docs]**: `id`, `name`, `created_by`, `thread_id`, `type`, `model`, `provider`, `status`, `start_time`, `end_time`, `input`, `output`, `environment`, `metadata.<key>`, `feedback_scores.<name>`, `tags`, `usage.total_tokens`, `usage.prompt_tokens`, `usage.completion_tokens`, `duration`, `number_of_messages`, **`total_estimated_cost`**. Caveat: this is a *query-language* reference, so these are confirmed as filter paths; whether the stored object uses identical names is likely but not proven (the REST schema page 404'd).

`thread_id` is Opik's conversation/session key — the natural mapping for SEAL's `session_id`.

**FeedbackScore** ([REST objects](https://www.comet.com/docs/opik/python-sdk-reference/rest_api/objects.html), [add-span-feedback-score](https://www.comet.com/docs/opik/reference/rest-api/spans/add-span-feedback-score)) **[source]**: `name` (required), `category_name` (optional grouping), `value` (number, commonly 0.0–1.0 but the API accepts wider), `reason` (judge rationale), `source` — **enum confirmed as `ui` \| `sdk` \| `online_scoring`**. Read-only additions: `created_at`, `last_updated_at`, `created_by`, `last_updated_by`, `value_by_author` (per-author value map). TS SDK uses camelCase (`categoryName`).

> Correction worth recording: `"model"` is **not** a valid `source` value despite being a natural guess.

Reads: OQL — `"<COLUMN> <OPERATOR> <VALUE> [AND ...]"`, **AND-only, no OR**, double-quoted strings, ISO-8601 datetimes, dot notation for nested. Push: none found.

**In-flux.** 2025-05-23 guardrail span type; 2025-10-21 OTel endpoint gained `thread_id` support; 2026-01-27 Vercel AI SDK integration added thread support and TTFT metrics; 2026-02-10 TS SDK thread search ([changelog](https://www.comet.com/docs/opik/changelog/)).

### 4.6 Vendor eval-model comparison

| Vendor | Pattern | Subject binding | Value model | Ground truth | Provenance |
|---|---|---|---|---|---|
| **MLflow** | `Assessment` on `TraceInfo.assessments` | `trace_id` + optional `span_id`; arrives with the trace | `Feedback.value` (free) + `rationale`; `error` | **`Expectation` subtype** | `source` (`HUMAN`/`LLM_JUDGE`/`CODE`), `overrides`, `valid`, judge cost/token metadata |
| **Langfuse** | separate `Score` | exactly one of trace / observation+trace / session / datasetRun | **`dataType` enum + `ScoreConfig` registry** (min/max/categories) | — | `source` (`API`/`ANNOTATION`/`EVAL`), `authorUserId` |
| **LangSmith** | separate `Feedback` | `run_id` / `trace_id` / `session_id` | `score` **or** `value` (two parallel slots) | `correction` (partial) | `feedback_source`, `feedback_group_id`, `comparative_experiment_id` |
| **Braintrust** | **inline `scores` map on the span** | implicit (same record) | number, range not fixed | **`expected` on the span** | separate `type="score"` spans |
| **Opik** | separate `FeedbackScore` | span / trace | number + `reason`, `category_name` | — | `source` (`ui`/`sdk`/`online_scoring`), `value_by_author` |
| **Phoenix/OI** | span attrs + annotation tables | span / trace / session | `score` + `label` + `explanation` | — | `annotator_kind` (`HUMAN`/`LLM`/`CODE`), `identifier` |

---

## 5. Cloud agent runtimes

### 5.1 AWS Bedrock Agents / AgentCore

Three unrelated mechanisms — do not conflate them.

**(1) InvokeAgent trace stream** — proprietary JSON over the streaming response, `enableTrace=true` ([InvokeAgent](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_agent-runtime_InvokeAgent.html), [trace events](https://docs.aws.amazon.com/bedrock/latest/userguide/trace-events.html)). [`Trace`](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_agent-runtime_Trace.html) is a union of exactly one of: `preProcessingTrace`, `orchestrationTrace`, `postProcessingTrace`, `failureTrace`, `guardrailTrace`, `routingClassifierTrace`, `customOrchestrationTrace`.

[`orchestrationTrace`](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_agent-runtime_OrchestrationTrace.html) = `invocationInput` \| `modelInvocationInput` \| `modelInvocationOutput` \| `observation` \| `rationale`.

| SEAL concern | Bedrock path |
|---|---|
| input | [`modelInvocationInput`](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_agent-runtime_ModelInvocationInput.html)`.text` (+ `foundationModel`, `inferenceConfiguration`, `type` ∈ `PRE_PROCESSING`\|`ORCHESTRATION`\|`KNOWLEDGE_BASE_RESPONSE_GENERATION`\|`POST_PROCESSING`\|`ROUTING_CLASSIFIER`) |
| output | [`modelInvocationOutput`](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_agent-runtime_OrchestrationModelInvocationOutput.html)`.rawResponse` (+ `reasoningContent`, `metadata`) |
| reasoning | `orchestrationTrace.rationale`, `modelInvocationOutput.reasoningContent` |
| tool calls | [`invocationInput`](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_agent-runtime_InvocationInput.html) — `actionGroupInvocationInput`, `knowledgeBaseLookupInput`, `codeInterpreterInvocationInput`, `agentCollaboratorInvocationInput`; `invocationType` ∈ `ACTION_GROUP`\|`KNOWLEDGE_BASE`\|`FINISH`\|`ACTION_GROUP_CODE_INTERPRETER`\|`AGENT_COLLABORATOR` |
| retrieval context | [`observation`](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_agent-runtime_Observation.html)`.knowledgeBaseLookupOutput` |
| tokens | `metadata.usage.inputTokens`, `metadata.usage.outputTokens` ([Metadata](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_agent-runtime_Metadata.html), [Usage](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_agent-runtime_Usage.html)) |
| latency | `metadata.totalTimeMs`, `metadata.operationTotalTimeMs`, `metadata.startTime`/`endTime` |
| cost | **none — no cost field anywhere in the trace** |
| session/user | **not in the trace payload** — `sessionId` is an `InvokeAgent` request parameter |

**(2) AgentCore Observability** — genuine OTLP with `gen_ai.*`, landing in CloudWatch GenAI Observability ([configure](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/observability-configure.html)). Env vars: `AGENT_OBSERVABILITY_ENABLED`, `OTEL_PYTHON_DISTRO=aws_distro`, `OTEL_PYTHON_CONFIGURATOR=aws_configurator`, `OTEL_RESOURCE_ATTRIBUTES`, `OTEL_EXPORTER_OTLP_TRACES_HEADERS` (`x-aws-log-group`, `x-aws-log-stream`), `OTEL_TRACES_EXPORTER=otlp`, `OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf`, `UNIFIED_TRACES_DESTINATION_ENABLED`. Bedrock's own semconv page is now in the GenAI repo: [`aws-bedrock.md`](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/aws-bedrock.md), `gen_ai.provider.name="aws.bedrock"`. The documented ID mapping (`gen_ai.conversation.id` ← Memory `sessionId`; `user.id` ← Memory `actorId`; `session.id` ← `runtimeSessionId`) is **convention, not contract**.

**(3) Model invocation logging** — push to CloudWatch Logs and/or S3, proprietary JSON ([docs](https://docs.aws.amazon.com/bedrock/latest/userguide/model-invocation-logging.html)): `schemaType`, `schemaVersion`, `timestamp`, `accountId`, `region`, `requestId`, `operation`, `modelId`, `identity.arn`, `requestMetadata`, `input.{inputContentType,inputBodyJson,inputTokenCount}`, `output.{outputContentType,outputBodyJson,outputTokenCount}`.

**Eval results** — Bedrock KB RAG Evaluation writes JSONL to S3 ([prompt/retrieve-generate](https://docs.aws.amazon.com/bedrock/latest/userguide/knowledge-base-evaluation-prompt-retrieve-generate.html), [LLM results](https://docs.aws.amazon.com/bedrock/latest/userguide/knowledge-base-eval-llm-results.html)): `conversationTurns[]` → `inputRecord.prompt.content[].text`, `inputRecord.referenceResponses[].content[].text`, `output.retrievedResults.retrievalResults[].content.text`, `results[].{metricName, result, evaluatorDetails[].modelIdentifier, .explanation}`. Metric names are `Builtin.`-prefixed (`Builtin.ContextRelevance`, `Builtin.Correctness`, `Builtin.Faithfulness`). **No trace-ID join field** — results are files, not linked telemetry.

Pull/push: trace = pull (read the InvokeAgent stream); model logging = push (AWS delivers); AgentCore = push (your instrumented code exports); evals = pull (fetch S3 after job). Stability: the `agent-runtime` trace schema is a stable public API (2023-07-26). AgentCore's `gen_ai.*` GA guarantees: **unverified** — treat as evolving.

### 5.2 Google Vertex AI Agent Engine / ADK

**Transport.** ADK emits standard OTel spans; default sink Cloud Trace (`adk web --otel_to_cloud`, `get_gcp_exporters(enable_cloud_tracing=True)`), but arbitrary OTLP works via `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` — **not locked to Cloud Trace** ([ADK traces](https://adk.dev/observability/traces/)).

**Attributes** ([source](https://adk.dev/observability/traces/)) **[docs]** — OTel GenAI conventions, not OpenInference: agent spans `gen_ai.operation.name`, `gen_ai.agent.name`, `gen_ai.agent.description`, `gen_ai.conversation.id`; workflow `gen_ai.workflow.name`, `gen_ai.workflow.nested`; tool `gen_ai.tool.name`, `gen_ai.tool.description`, `gen_ai.tool.type`, `gen_ai.tool.call.id`, `error.type`; model `gen_ai.system`, `gen_ai.request.model`, `gen_ai.response.finish_reasons`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`.

Note ADK still emits the **deprecated `gen_ai.system`** (value `"gcp.vertex.agent"` per [tracing.py](https://github.com/google/adk-python/blob/main/src/google/adk/telemetry/tracing.py)) rather than `gen_ai.provider.name` — another concrete instance of vendor lag behind the spec. Whether ADK offers an OpenInference mode: **unverified**.

**Sessions/Events.** `Event`: `author` (agent name or `"user"`), `content` (`role` ∈ `user`\|`model`; `parts[]` each exactly one of `text`, `functionCall{name,args,id}`, `functionResponse{id,name,parts}`, `inlineData`, `fileData`…), `actions` (`EventActions`: `artifactDelta`, `escalate`, `requestedAuthConfigs`, `skipSummarization`, `stateDelta`, `transferAgent`). Source is a secondary SDK type reference; the full `SessionEvent` envelope (`name`, `timestamp`, `invocationId`) is **unverified**.

**Memory Bank** ([API](https://googleapis.github.io/google-api-python-client/docs/dyn/aiplatform_v1beta1.reasoningEngines.memories.html), [generate](https://docs.cloud.google.com/gemini-enterprise-agent-platform/scale/memory-bank/generate-memories)): request `parent`/`name`, `scope`, `allowedTopics[]`, `vertexSessionSource.session`, `directContentsSource.events[]`, `directMemoriesSource.directMemories[].fact`, `metadataMergeStrategy` ∈ `MERGE`\|`OVERWRITE`\|`REQUIRE_EXACT_MATCH`; response `generatedMemories[].{memory, action ∈ CREATED|UPDATED|DELETED}`; retrieve `retrieval_params.similaritySearchParams.{searchQuery, topK}` → `retrievedMemories[].{memory, distance}`.

**Eval results — two generations.** Older `vertexai.evaluation.EvalTask`/`EvalResult`: `summary_metrics` (`{metric}/mean`, `{metric}/std`, `row_count`), `metrics_table` (per-row `{metric}/score`); trajectory metrics `trajectory_exact_match`, `trajectory_in_order_match`, `trajectory_any_order_match` ([docs](https://docs.cloud.google.com/vertex-ai/generative-ai/docs/models/eval-python-sdk/view-evaluation)). Newer `google-genai` `evals.evaluate()` → `EvaluationResult`: `summary_metrics: list[AggregatedMetricResult]` (`metric_name`, `mean_score`, `stdev_score`, `pass_rate`, `num_cases_total`, `num_cases_valid`, `num_cases_error`), `eval_case_results: list[EvalCaseResult]` (`eval_case_index`, `response_candidate_results[].metric_results{}` → `metric_name`, `score`, `explanation`, `rubric_verdicts`, `raw_output`, `error_message`), plus `evaluation_dataset`, `metadata`, `win_rates` — **field list high-confidence but not directly page-verified.**

**Joinability:** `EvaluateInstances`/`EvaluationRun` have **no trace_id/span_id field** — you must self-populate `labels`/`metadata`. The exception is `OnlineEvaluator`, which reads from Cloud Trace (`agentResource`, `cloudObservability.traceScope`) — the only trace-native eval surface here; its GA/preview status is **unverified**.

Pull/push: traces push; Sessions/Memory Bank pull; evals pull. Stability: Sessions/Memory Bank are **`v1beta1` — preview, not GA**.

### 5.3 Azure AI Foundry

**Transport.** OpenTelemetry, push. Primary sink is Application Insights via `configure_azure_monitor(connection_string=...)` (connection string from `project_client.telemetry.get_application_insights_connection_string()`); generic OTLP/console exporters also work since it's a standard `TracerProvider` ([trace application](https://learn.microsoft.com/en-us/azure/foundry-classic/how-to/develop/trace-application)).

**Attributes.** Confirmed from a verbatim emitted-span block in Microsoft's docs **[docs]**: `gen_ai.operation.name`, `gen_ai.system`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.response.finish_reasons`, `gen_ai.response.id`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`.

Agent-specific attributes are **genuinely ambiguous across doc generations** — flagging rather than asserting:
- `gen_ai.thread.id` / `gen_ai.thread.run.id` appear in **classic** (thread/run) Foundry docs, e.g. KQL `customDimensions["gen_ai.thread.run.id"]` ([continuous evaluation](https://learn.microsoft.com/en-us/azure/foundry-classic/how-to/continuous-evaluation-agents)).
- Newer "conversations"-model docs use `gen_ai.conversation.id` instead ([cloud evaluation](https://learn.microsoft.com/en-us/azure/foundry/observability/how-to/cloud-evaluation-deployed-interactions)).
- `gen_ai.agent.id` is used to match incoming spans to a registered external agent ([register external agent](https://github.com/MicrosoftDocs/azure-ai-docs/blob/main/articles/foundry/agents/how-to/register-external-agent.md)).
- **`gen_ai.message.id`: unverified** — no primary page confirmed this exact name. Do not use it.
- `gen_ai.input.messages` / `gen_ai.output.messages` as attributes Foundry *reads* for evaluation: **unverified.**

This is real drift, not a doc bug: two concurrent Foundry generations name the same concept differently. Pick one and don't mix.

**Content-recording switches** — both confirmed verbatim: `AZURE_TRACING_GEN_AI_CONTENT_RECORDING_ENABLED` ([AIInferenceInstrumentor](https://learn.microsoft.com/en-us/python/api/azure-ai-inference/azure.ai.inference.tracing.aiinferenceinstrumentor?view=azure-python-preview), defaults `False`) and the newer, preferred `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT` ([trace application](https://learn.microsoft.com/en-us/azure/foundry-classic/how-to/develop/trace-application)).

**Eval results.** `azure-ai-evaluation` → `EvaluationResult`: `metrics` (run-level aggregates), `rows` (per-row `inputs`, `outputs`, `evaluations: [{name, score, label, properties}]`), `studio_url`, `oai_eval_run_ids` — field list high-confidence, **not directly page-verified**.

**Continuous/cloud evaluation** is the closest thing to a first-party trace↔eval loop among all five runtimes: Foundry evaluates production traces read out of the linked App Insights resource, selected by agent filter (`agent_id`/name + window + sampling) or explicit trace IDs (`operation_Id`), requiring spans with `gen_ai.operation.name="invoke_agent"`. But it is "evaluate stored traces after the fact," **not** score-write-back onto the original span.

Stability: `azure-ai-inference` tracing is documented under the `azure-python-preview` moniker — **preview, not GA**.

### 5.4 OpenAI Agents SDK + Responses API

**Transport.** Proprietary batched JSON POST to `https://api.openai.com/v1/traces/ingest` — **not OTLP** — via `BackendSpanExporter`/`OpenAITracingExporter` inside a `BatchTraceProcessor`, default-on. Headers `Authorization: Bearer <key>`, `Content-Type: application/json`, **`OpenAI-Beta: traces=v1`**, optional `OpenAI-Organization`/`OpenAI-Project`; body `{"data": [...]}`. Endpoint string is high-confidence but **not byte-verified** ([processors ref](https://openai.github.io/openai-agents-python/ref/tracing/processors/)). Extension point: `add_trace_processor()` / `addTraceProcessor()`. **No built-in OTLP bridge ships from OpenAI.**

**Trace/span objects** ([tracing ref](https://openai.github.io/openai-agents-python/ref/tracing/), [tracing guide](https://openai.github.io/openai-agents-python/tracing/)) **[source]** — all class names and fields confirmed verbatim:

`Trace`: `trace_id` (format `trace_<32 alphanumeric>`, from `util.gen_trace_id()`), `name`/`workflow_name`, `group_id` ("to link multiple traces from the same conversation"), `metadata`, `disabled`.

`span_data` types: `AgentSpanData` (`name`, `handoffs`, `tools`, `output_type`, `metadata`), `GenerationSpanData` (`input`, `output`, `model`, `model_config`, `usage`), `ResponseSpanData` (`response`, `input`, `usage`, `_response_id`), `FunctionSpanData` (`name`, `input`, `output`, `mcp_data`), `HandoffSpanData` (`from_agent`, `to_agent`), `GuardrailSpanData` (`name`, `triggered`), `CustomSpanData` (`name`, `data`).

**No documented read API for traces.** There is no published `GET /v1/traces/{id}`; the only supported access is the dashboard UI. Community references to `/v1/dashboard/traces` are undocumented/internal — **do not build on them.** This makes OpenAI Agents SDK traces effectively **unavailable to SEAL's pull-based connector model** unless the customer registers a custom trace processor that forwards to somewhere SEAL can read.

**Responses API `usage`** **[docs]**: `input_tokens`, `input_tokens_details.cached_tokens`, `output_tokens`, `output_tokens_details.reasoning_tokens`, `total_tokens`. Session linkage: `store=true` (≥30-day default retention; forced `false` under Zero Data Retention), `previous_response_id` (mutually exclusive with `conversation`; instructions are **not** auto-carried), and a `conversation: {id: "conv_..."}` field on the response.

**Evals API** **[docs]**: `eval` object — `object: "eval"`, `id`, `name`, `created_at`, `metadata`, `data_source_config` (`EvalCustomDataSourceConfig` / `LogsDataSourceConfig` / `EvalStoredCompletionsDataSourceConfig` **deprecated**), `testing_criteria[]` (`StringCheckGrader`, `TextSimilarityGrader`, `ScoreModelGrader`, `LabelModelGrader`, `PythonGrader`, `MultiGrader`). `eval.run` — `id`, `eval_id`, `name`, `model`, `status`, `created_at`, `data_source`, `result_counts{total,passed,failed,errored}`, `per_testing_criteria_results`, `per_model_usage[{model_name,invocation_count,prompt_tokens,completion_tokens,cached_tokens,total_tokens}]`, `report_url`, `error`, `metadata`. `eval.run.output_item` — `id`, `eval_id`, `run_id`, `created_at`, `status`, `datasource_item_id`, `datasource_item`, `sample`, `results[{name, passed, score, type, sample}]`.

Note `results[].passed` — a **boolean pass/fail alongside a numeric score**, which most vendors lack and which SEAL's `metrics{score, reason}` shape cannot currently express.

Stability: trace ingest is **beta** (`OpenAI-Beta: traces=v1`) and is not a general-purpose public ingestion API. Responses `usage` is GA. Evals is GA but evolving.

### 5.5 Anthropic Claude Agent SDK

Framing first, because it matters: **the Agent SDK is not an observability product, and it has no eval-result representation of any kind.** What follows is genuinely everything.

**Hooks** ([agent-sdk hooks](https://code.claude.com/docs/en/agent-sdk/hooks)) **[source]** — exact event names, with SDK availability. Python+TypeScript: `PreToolUse`, `PostToolUse`, `PostToolUseFailure`, `UserPromptSubmit`, `Stop`, `SubagentStart`, `SubagentStop`, `PreCompact`, `PermissionRequest`, `Notification`. TypeScript-only: `PostToolBatch`, `UserPromptExpansion`, `MessageDisplay`, `StopFailure`, `PostCompact`, `PreModelSwitch`, `PostModelSwitch`, `PermissionDenied`, `SessionStart`, `SessionEnd`, `Setup`, `TeammateIdle`, `TaskCreated`, `TaskCompleted`, `Elicitation`, `ElicitationResult`, `ConfigChange`, `InstructionsLoaded`, `WorktreeCreate`, `WorktreeRemove`, `CwdChanged`, `FileChanged`, `DirectoryAdded`. Note `SessionStart`/`SessionEnd` are **not** available as Python SDK callbacks — only as shell-command hooks via `settings.json`.

**Hook input JSON** ([hooks reference](https://code.claude.com/docs/en/hooks)) **[source]** — common to all: `session_id`, `prompt_id` (UUID), `transcript_path`, `cwd`, `permission_mode`, `effort.level`, `hook_event_name`; plus `agent_id`/`agent_type` inside a subagent. `PreToolUse`/`PostToolUse` add `tool_name`, `tool_input`, `tool_use_id`; `PostToolUse` also carries `tool_response` (**presence confirmed, exact sub-shape unverified**).

**JSONL transcript.** **No official frozen schema.** Anthropic documents hook inputs/outputs formally but publishes no JSON Schema for the on-disk transcript. Community-observed shape (one JSON object per line; `type` ∈ `user`\|`assistant`\|`tool_result`\|`summary`; `message.role`, `message.content` as string or block array with `{type:"text"}`, `{type:"thinking"}`, `{type:"tool_use", id, name, input}`; tool results standalone or nested in a `user` content array) is **community-sourced, not Anthropic-primary — do not build a hard schema on it.**

**OpenTelemetry** ([monitoring usage](https://code.claude.com/docs/en/monitoring-usage)) **[source]**. Enable with `CLAUDE_CODE_ENABLE_TELEMETRY=1`. Metrics — note the namespace: `claude_code.session.count`, `claude_code.lines_of_code.count`, `claude_code.pull_request.count`, `claude_code.commit.count`, `claude_code.cost.usage` (USD), `claude_code.token.usage` (tokens), `claude_code.code_edit_tool.decision`, `claude_code.active_time.total` (s). Events: `claude_code.user_prompt`, `claude_code.assistant_response`, `claude_code.tool_result`, `claude_code.api_request`, `claude_code.api_error`, `claude_code.api_refusal`, `claude_code.api_request_body`, `claude_code.api_response_body`, `claude_code.tool_decision`, `claude_code.permission_mode_changed`, `claude_code.auth`, `claude_code.mcp_server_connection`, `claude_code.internal_error`. Spans (beta, gated by `CLAUDE_CODE_ENHANCED_TELEMETRY_BETA=1`): `claude_code.interaction`, `claude_code.llm_request`, `claude_code.tool`, `claude_code.tool.blocked_on_user`, `claude_code.tool.execution`, `claude_code.hook`. Standard OTLP exporter env vars apply, plus content switches `OTEL_LOG_USER_PROMPTS`, `OTEL_LOG_ASSISTANT_RESPONSES`, `OTEL_LOG_TOOL_DETAILS`, `OTEL_LOG_TOOL_CONTENT`, `OTEL_LOG_RAW_API_BODIES` and cardinality controls `OTEL_METRICS_INCLUDE_SESSION_ID` (default `true`), `OTEL_METRICS_INCLUDE_ACCOUNT_UUID` (default `true`).

**What is genuinely absent:** no `gen_ai.*` attributes anywhere — Claude Code uses its own `claude_code.*` namespace and is **the one runtime surveyed that does not follow OTel GenAI conventions**; no per-request cost (only the aggregate `claude_code.cost.usage` metric); no retrieved-context concept; no `gen_ai.conversation.id` (`session_id` is a plain Claude-Code string); and **no eval-result/score/judge-verdict representation at all**. Joining eval scores to Claude Code sessions requires SEAL to do it via `session_id`.

Stability: metrics GA; spans **beta** behind a flag; the transcript JSONL has **no stability contract**.

---

## 6. Salesforce Agentforce

Better documented than expected, but with a hard split: the **session/interaction data model is well documented**, while the **2026 "observability" product layer is largely blog-tier or inaccessible**. Findings are marked accordingly; the unverified list at the end of this section is deliberately long.

### 6.1 Agent API — per-turn execution

[Get started](https://developer.salesforce.com/docs/ai/agentforce/guide/agent-api-get-started.html), [examples](https://developer.salesforce.com/docs/ai/agentforce/guide/agent-api-examples.html) **[docs]**. Host `https://api.salesforce.com` (Gov Cloud `api.gov.salesforce.com`), OAuth 2.0 client credentials.

- `POST /einstein/ai-agent/v1/agents/{AGENT_ID}/sessions` — request `externalSessionKey`, `instanceConfig.endpoint`, `streamingCapabilities.chunkTypes`, `bypassUser`; response `sessionId`, `messages[]`, `_links`.
- `POST /einstein/ai-agent/v1/sessions/{SESSION_ID}/messages` — body `{"message": {"sequenceId": int, "type": "Text", "text": "..."}}`, optional `variables[]`. `sequenceId` is client-supplied and must increase monotonically.
- `POST .../messages/stream` — SSE, `Accept: text/event-stream`; event `type` ∈ `ProgressIndicator`, `TextChunk`, `Inform`, `EndOfTurn`; each carries `timestamp`, `originEventId`, **`traceId`**, `offset`, `message`, `id`.
- Response `message` fields: `type`, `id`, `metrics`, `feedbackId`, `planId`, `isContentSafe`, `message`, `result`, `citedReferences` (`type`, `value`, `recordId`, `label`, `inlineMetadata[].{claim, location}`).
- `DELETE /einstein/ai-agent/v1/sessions/{SESSION_ID}` and `POST .../sessions/{SESSION_ID}/feedback`: **known only from search summary, not fetched — unverified.**

`citedReferences` is the closest thing to retrieval context. The exact schemas of `metrics` and `result` are **unverified**, as is whether any explicit reasoning/chain-of-thought field exists distinct from `message`/`result`.

### 6.2 Data Cloud DMOs — Agentforce Session Tracing

Verified by direct fetch of the Data Cloud DMO mapping pages **[source]** (available in v254+):

- **`std__AiAgentSessionDmo__dlm`** — one row/session: `AiAgentChannelType`, `AiAgentSessionEndType`, `ConversationId`, `EndTimestamp`, `Id`, `IndividualId`, `OwnerUserId`, `PreviousSessionId`, `RelatedMessagingSessionId`, `RelatedVoiceCallId`, `SessionOwnerId`, `SessionOwnerObject`, `StartTimestamp`, `VariableText`.
- **`std__AiAgentInteractionDmo__dlm`** — one row/turn: `AiAgentInteractionType`, `AiAgentSessionId` (FK), `EndTimestamp`, `Id`, `PrevInteractionId`, `SessionOwnerId`, `SessionOwnerObject`, `StartTimestamp`, **`TelemetryTraceId`**, **`TelemetryTraceSpanId`**, `TopicApiName`.
- **`std__AiAgentInteractionStepDmo__dlm`** — one row/step: `AiAgentInteractionId`, `AiAgentInteractionStepType` (`UserInputStep`, `LLMExecutionStep`, `FunctionStep`), `SubType`, **`InputValueText`**, **`OutputValueText`**, `ErrorMessageText`, `GenAiGatewayRequestId`, `GenAiGatewayResponseId`, `GenerationId`, `PrevStepId`, `SessionId`, `TelemetryTraceSpanId`, `StartTimestamp`/`EndTimestamp`, `ParticipantUserId`/`ParticipantIndividualId`.
- **`std__AiAgentInteractionMessageDmo__dlm`** — one row/message: `AiAgentInteractionId`, `AiAgentInteractionMessageType`, `AiAgentInteractionMsgContentType`, `AiAgentSessionId`, `AiAgentSessionParticipantId`, `ContentText`, `Modality`, `ParentMessageId`, `MessageStartTimestamp`/`MessageEndTimestamp`/`MessageSentTimestamp`, `ParticipantUserId`.

The presence of `TelemetryTraceId`/`TelemetryTraceSpanId` on the interaction DMO is the join key between Salesforce's own model and OTel span IDs — notable and useful.

Access via **Data Cloud Query API v2** (`POST {instance}/api/v2/query`, body `{"sql": "..."}`, response `data`, `metadata`, `rowCount`, `queryId`, `nextBatchId`, `done`) **[source]**. SOQL against DMOs is reported but with "no joins" — *unverified*. Field-name affix convention (`std__…__c` vs bare) rendered inconsistently across doc pages — likely a rendering artifact, **not proven**.

### 6.3 GenAI audit trail DMOs

- **`std__GenAiGatewayRequestDmo__dlm`** **[source]**: `AiApplicationFeatureName`, `AiApplicationName`, `AiModelName`, `AiPlannerIdentifier`, `AiPromptTemplateName`, `AiPromptVersionName`, `AiProviderName`, `BotVersionIdentifier`, **`CompletionTokenCount`**, **`PromptTokenCount`**, **`TotalTokenCount`**, `FrequencyPenaltyNumber`, `PresencePenaltyNumber`, `GenerationResponseVarianceNumber`, `GenerationStoppingStringText`, `IsInputSafetyScoringEnabled`, `IsOutputSafetyScoringEnabled`, `IsPiiMaskingEnabled`, `MaskedPromptText`, `ModelParametersText`, `ParentAiGatewayRequestId`, `PromptText`, `FeatureSessionIdentifier`, `GenerationGroupIdentifier`, `ExpectedGenerationCount`.
- **`std__GenAiGatewayResponseDmo__dlm`** **[source]**: `AiGatewayRequestId` (FK), `BillToCloudIdentifier`, `ResponseParametersText`. Notably thin — no token/latency/model fields on the response object.
- **`std__GenAiContentQualityDmo__dlm`** **[source]**: `AiApplicationFeatureName`, `ContentTypeId`, `IsToxicityDetected`, `SourceReferenceId`, `SourceReferenceObject`. Only a boolean toxicity flag is verified; per-category scores are said to live in a related object.
- `GenAiContentQualityCategoryDmo`, `GenAiFeedback`, `GenAiFeedbackDetail`, `GenAiGeneration`, `GenAiAppGeneration`: **named in blog/search paraphrase only — field schemas unverified.**

**No cost field verified anywhere.** Token counts exist; monetary cost does not.

### 6.4 Evaluation — Testing Center

[Testing API reference](https://developer.salesforce.com/docs/ai/agentforce/references/testing-api/) **[source]**. Metadata type **`AiEvaluationDefinition`** (Metadata API, min v63.0): `description`, `name`, `subjectName`, `subjectType` (only `AGENT` supported), `subjectVersion`, `testCase[]`; each `testCase` has `number`, `inputs` (`utterance`, `contextVariable`, `conversationHistory`), `expectation[]`.

**Expectation/metric types, verbatim:** `topic_sequence_match`, `action_sequence_match`, `bot_response_rating`, `coherence`, `completeness`, `conciseness`, `output_latency_milliseconds`, `string_comparison`, `numeric_comparison`.

Execution (Connect API): `POST /services/data/v63.0/einstein/ai-evaluations/runs` (body `{"aiEvaluationDefinitionName": "..."}`) → `runId`, `status`; `GET /einstein/ai-evaluations/runs/{runId}` → `status` ∈ `NEW`\|`IN_PROGRESS`\|`COMPLETED`\|`ERROR`, `startTime`, `endTime`, `errorMessage`; `GET /einstein/ai-evaluations/runs/{runId}/results` → `testCases[]` with `testNumber`, `inputs.utterance`, `generatedData` (`actionsSequence`, `outcome`, `topic`), and `testResults[]` per metric: `name`, `actualValue`, `expectedValue`, **`metricScore` ∈ `PASS`\|`FAILED`\|`HIGH`\|`LOW`\|`UNCERTAIN`**, `metricLabel`, `metricExplainability`, `status`, `startTime`, `endTime`, `errorCode`, `errorMessage`.

`AiEvaluationTestSet` / `AiEvaluationSuite` as top-level types: **no public documentation found** — test cases nest inside `AiEvaluationDefinition.testCase[]`. A newer CLI-referenced `AiTestingDefinition` exists; its relationship to `AiEvaluationDefinition` is **unverified** and looks like versioning churn.

Note `metricScore` is an **ordinal enum, not a float** — Salesforce is the only provider surveyed whose primary judge verdict is categorical-only.

### 6.5 OpenTelemetry

**`GET /services/data/v66.0/einstein/audit/otel/{session-id}`** ([OTel API](https://developer.salesforce.com/docs/ai/agentforce/guide/otel-api.html)) **[source]** — **Beta**. Returns a session as OTLP v1.0 `ResourceSpans`, documented as covering "all turns, messages, LLM calls, action executions, metric scores, and feedback signals." Auth via External Client App OAuth. Constraints: **one session ID per call (no bulk)**, standard Connect API rate limits, **only sessions started within the prior 72 hours**.

That 72-hour window plus one-session-per-call is a serious ingestion constraint for a polling consumer, and should be treated as a design input rather than a footnote.

**Whether Salesforce's spans populate community `gen_ai.*` attribute names is unverified** — the doc does not enumerate span attributes. Do not assume alignment. No first-party OTLP *push*/exporter is documented; this is pull-only.

### 6.6 What could not be verified

Explicitly, so nobody treats absence as confirmation: Agent API `metrics`/`result` schemas; the DELETE-session and POST-feedback endpoints; whether `AiAgentSession`/`AiAgentInteraction` exist as core SOQL sObjects independent of Data Cloud; `AiAgentSessionParticipant`; field schemas for `GenAiContentQualityCategoryDmo`, `GenAiFeedback`, `GenAiFeedbackDetail`, `GenAiGeneration`, `GenAiAppGeneration`, `AiAgentGenerativeAiUsage`; whether Salesforce OTel spans use `gen_ai.*`; any named third-party vendor integration mechanism; the Agentforce Observability / "Command Center" rebrand timeline, GA dates and 2026 feature claims (the primary blog page returned **HTTP 403**); Testing Center's UI scorer list and any 0–5 range claim (help.salesforce.com returned only a TOC shell); `AiEvaluationDefinition` vs `AiTestingDefinition` versioning. An "Agent Platform Tracing" developer blog (2026-05) describes `ssot__TelemetryTraceSpan__dlm` with fields `ssot__Id__c`, `ssot__TelemetryParentSpanId__c`, `ssot__OperationName__c`, `ssot__DurationNumber__c`, `ssot__StatusCode__c`, `ssot__StartDateTime__c`, `ssot__EndDateTime__c`, `ssot__TelemetrySpanAttributeText__c` — **blog-tier, AI-summarized, lower confidence than the DMO tables above.**

---

## 7. Convergence table

One row per SEAL canonical field (ADR-023 §3). ⛔ = no equivalent exists in that convention.

### 7.1 Evaluation core

| SEAL field | OTel GenAI | OpenInference | MLflow 3 | Langfuse | LangSmith |
|---|---|---|---|---|---|
| `input` | `gen_ai.input.messages` (Opt-In) | `input.value` + `input.mime_type` | `mlflow.spanInputs` / `mlflow.traceInputs`; `extract_request_from_trace()` | `input` | `Run.inputs` |
| `actual_output` | `gen_ai.output.messages` (Opt-In) | `output.value` + `output.mime_type` | `mlflow.spanOutputs` / `mlflow.traceOutputs`; `extract_response_from_trace()` | `output` | `Run.outputs` |
| `retrieval_context[]` | `gen_ai.retrieval.documents` — **content not standardized (id/score only)** | `retrieval.documents.{i}.document.content` ✅ | `extract_retrieval_context_from_trace()` over `SpanType.RETRIEVER` ✅ | `retriever-create` observation `output` (freeform JSON) | child `run_type="retriever"` `outputs` (freeform) |
| `tools_called[]` | `gen_ai.tool.name`, `gen_ai.tool.call.{id,arguments,result}` | `tool.name`; `llm.output_messages.{i}.message.tool_calls.{j}.tool_call.function.name` | `extract_tools_called_from_trace()`; `mlflow.chat.tools`; `SpanType.TOOL` | `tool-create` observation `name` | child `run_type="tool"` `name` |
| `reasoning` | ⛔ no attribute — `reasoning` is a *message part type* | ⛔ (only `tool_call.reasoning_signature`) | `mlflow.trace.intermediate_outputs` (partial) | ⛔ | ⛔ |

### 7.2 Ground truth — the standards gap

| SEAL field | OTel GenAI | OpenInference | MLflow 3 | Langfuse | LangSmith |
|---|---|---|---|---|---|
| `expected_output` | ⛔ (`gen_ai.dataset.*` **deferred**, issue #79) | ⛔ | **`Expectation` assessment** ✅ | ⛔ (dataset items only) | `Feedback.correction` (partial); `Run.reference_example_id` → dataset |
| `context[]` | ⛔ | ⛔ | `Expectation` (by convention) | ⛔ | ⛔ |
| `expected_tools[]` | ⛔ | ⛔ | `Expectation` (by convention) | ⛔ | ⛔ |
| `question_set_id` | proposed generic `test.case.id` / `test.suite.run.id` (**unmerged**) | ⛔ | `Run`/experiment linkage; `batch_link_traces_to_run()` | `datasetRunId` on Score | `reference_example_id` |

Braintrust is the notable outlier: **`expected` is a first-class span field**, peer to `input`/`output`.

### 7.3 Performance metadata

| SEAL field | OTel GenAI | OpenInference | MLflow 3 | Langfuse | LangSmith |
|---|---|---|---|---|---|
| `model` | `gen_ai.request.model` / `gen_ai.response.model` | `llm.model_name`, `llm.request.model_name`, `llm.response.model_name` | `mlflow.llm.model` | `model` | inferred from `run_type="llm"` |
| `latency_ms` | span duration; `gen_ai.client.operation.duration` | `latencyMs` (Phoenix GraphQL `Span.latencyMs`) | `TraceInfo.execution_duration` | `latency` (**ms in API v2; sec in blob export ≥2026-04-01**) | `end_time − start_time` |
| `ttft_ms` | `gen_ai.response.time_to_first_chunk` (s); metric `gen_ai.server.time_to_first_token` | ⛔ | ⛔ *unverified* | **`completionStartTime`** → `timeToFirstToken` ✅ | ⛔ |
| `cost_usd` | ⛔ **none exists** | `llm.cost.total` ✅ | `mlflow.trace.cost` / `mlflow.llm.cost` → `total_cost` ✅ | `costDetails` / `totalCost` | ⛔ at top level (*nested, unverified*) |
| `tokens.input` | `gen_ai.usage.input_tokens` | `llm.token_count.prompt` | `input_tokens` in `mlflow.chat.tokenUsage` | `usageDetails` / `inputUsage` | *unverified* |
| `tokens.output` | `gen_ai.usage.output_tokens` | `llm.token_count.completion` | `output_tokens` | `outputUsage` | *unverified* |
| `tokens.total` | ⛔ **no total attribute** | `llm.token_count.total` ✅ | `total_tokens` ✅ | `totalUsage` | *unverified* |

### 7.4 Context and identity

| SEAL field | OTel GenAI | OpenInference | MLflow 3 | Langfuse | LangSmith |
|---|---|---|---|---|---|
| `session_id` | `gen_ai.conversation.id`; general `session.id` | `session.id` | `mlflow.trace.session`; also `session.id` on root span at OTLP egress | `sessionId` | ⚠️ **`Run.session_id` is the *project* ID, not a conversation** |
| `user_id` | general `user.id` (no `gen_ai.*` equivalent) | `user.id` | `mlflow.trace.user`; also `user.id` at OTLP egress | `userId` | ⛔ |
| `tags` | ⛔ | `tag.tags` | `TraceInfo.tags` | `tags` | ⛔ (via `extra`) |
| `metadata` | ⛔ | `metadata` | `TraceInfo.trace_metadata` | `metadata` | `Run.extra` |
| `environment` | general `deployment.environment.name` | ⛔ | ⛔ (convention only) | `environment` ✅ | ⛔ |
| `trace_id` | OTel trace ID (16-byte hex) | OTel trace ID | `TraceInfo.trace_id` (`tr-…` / `trace:/<loc>/<id>`) | `traceId` | `Run.trace_id` |

### 7.5 SEAL-only fields

No convention defines these; all are SEAL-derived and should be documented as such rather than hunted for upstream.

| SEAL field | Status |
|---|---|
| `source_platform`, `source_project`, `connection_id` | SEAL connector bookkeeping. No equivalent — nor should there be. |
| `has_retrieval`, `has_tool_calls` | Derived filter flags. |
| `span_count` | Closest upstream: MLflow `mlflow.trace.sizeStats` → `num_spans`. |
| `models_used[]` | Derived by walking spans. |
| `evaluation_ids[]` | SEAL linkage. MLflow's inverse (`TraceInfo.assessments`) is the better direction — see §9. |
| `collected_at` | SEAL ingestion timestamp. |

---

## 8. Recommendation: keep SEAL's names, make the mapping layer a first-class artifact

**Recommendation: keep SEAL's own field names on the trace collection, and invest in a documented, versioned, machine-readable mapping layer. Do not adopt `gen_ai.*` as storage names. Do not dual-write.**

### 8.1 Why not adopt `gen_ai.*` naming

Four reasons, in descending order of weight.

1. **It cannot express half of SEAL's schema.** `retrieval_context` (content unspecified, §1.5), `cost_usd` (no attribute exists, §0.3), `tokens.total` (no attribute exists), `expected_output`/`context[]`/`expected_tools[]` (ground truth absent; `gen_ai.dataset.*` deferred), `reasoning` (no attribute), `environment`/`tags` (not in the GenAI namespace). Adopting `gen_ai.*` would produce a collection with two naming regimes — `gen_ai.usage.input_tokens` next to a bespoke `cost_usd` — which is strictly worse than one coherent regime, because a reader can no longer tell from a field name whether it is standard or invented.
2. **The target is moving and has already broken adopters once.** `gen_ai.prompt`/`gen_ai.completion` → events → `gen_ai.input.messages`; `gen_ai.system` → `gen_ai.provider.name`; a whole-repo migration in May 2026; zero releases; a TODO where the schema URL should be. Storage names are the most expensive thing to change in a MongoDB collection — they imply migrations, index rebuilds, and coordinated frontend edits. Binding the most expensive layer to the least stable vocabulary is backwards.
3. **Semantic conventions exist to make *emitters* interoperable. SEAL is a *consumer*.** A convention's payoff is that two independently-written instrumentations produce spans a third-party backend can read. SEAL is that third-party backend. It gains nothing intrinsic from its *internal storage* matching wire names; it gains from a stable internal contract plus per-source adapters. The place conformance pays for SEAL is **egress**, if SEAL ever exports traces or eval results outward.
4. **No major platform does it.** MLflow, Langfuse, LangSmith, Braintrust, Opik, Weave and Phoenix each keep proprietary internal names and translate at the edge. MLflow — the platform SEAL runs on — ships **eight** translators (§3.7) and adopts OTel names only for `user.id`/`session.id`, only at OTLP egress. Braintrust publishes its `gen_ai.*`→native mapping. This is a unanimous industry verdict, and it is evidence about what works, not merely about what is common.

### 8.2 Why not dual-write

Dual-writing `gen_ai.*` aliases alongside SEAL names doubles document size on a collection that ADR-023 already flags for PII and retention concerns, doubles the index surface, and introduces a class of bug where the two copies disagree after a partial update. Dual-write is justified during a migration with a known end date. There is no migration here — `gen_ai.*` is not a destination anyone can currently arrive at.

### 8.3 What to actually do

1. **Freeze the SEAL canonical names as an explicit contract**, versioned, with the schema-version field the collection currently lacks. Reconcile the ADR's `collected_traces` against the shipped `imported_traces` while doing so — right now the ADR documents a schema that isn't deployed, which is its own hazard.
2. **Make the mapping layer a machine-readable artifact, not prose.** §7 exists in this document; it should exist as a data structure the extractors consume, in the shape MLflow's `OtelSchemaTranslator` uses (`INPUT_VALUE_KEYS`, `MODEL_NAME_KEYS`, `SPAN_KIND_TO_*`, …). One registry, one row per source convention, testable against fixtures. This directly serves ADR-023's own stated tradeoff that "per-platform extractors require maintenance as platform APIs evolve" — a declarative registry is far cheaper to maintain than seven bespoke extractor classes.
3. **Consider consuming MLflow's translators rather than reimplementing them.** MLflow 3.10.1 already normalizes OTel-GenAI, OpenInference, Traceloop, Spring AI, Google ADK, Vercel AI, LiveKit and VoltAgent into `mlflow.*`. Since SEAL already depends on `mlflow` and treats Databricks as P1, routing OTLP-shaped sources through MLflow's translation layer and then applying one `mlflow.* → SEAL` mapping is materially less code than N direct mappings — with the caveat that two gaps must be patched (`retrieval`→`RETRIEVER` is missing; the GenAI event names are stale, §3.7).
4. **Accept `gen_ai.*` and OpenInference names as *input aliases* on ingest.** Cheap, additive, no storage cost: when a source emits `gen_ai.conversation.id` or `session.id`, populate `session_id`. This is conformance where it is free.
5. **Conform on egress, if and when SEAL emits.** If SEAL ever pushes traces or scores outward, emit `gen_ai.*` — including `gen_ai.evaluation.result` for scores. Emission is where conventions pay.
6. **Pre-adopt the `test.*` direction cheaply.** Issue #79 points at generic `test.suite.run.id` / `test.case.id` rather than GenAI-specific dataset keys. SEAL's `question_set_id` and eval-run identity map onto these. Recording the correspondence now costs a table row and hedges the most likely standardization outcome.

### 8.4 Where SEAL extends beyond the standard — say it plainly

Conformance and extension should be labelled differently, because they carry different obligations. SEAL **conforms** (via mapping) on trace ingest: input, output, tool calls, tokens, model, session, user are all expressible in at least one convention. SEAL **extends** on:

- **Ground truth.** `expected_output`, `context[]`, `expected_tools[]`, `question_set_id`. Only MLflow (`Expectation`) and Braintrust (`expected`) have any equivalent. OTel deferred it.
- **Retrieved chunk text.** SEAL needs it; OTel does not define it.
- **Cost.** SEAL stores `cost_usd`; OTel has no cost attribute at all.
- **Eval results.** The whole `eval_results` envelope — see §9.
- **Cross-platform provenance.** `source_platform`, `source_project`, `connection_id` — meaningless to a single-vendor convention, essential to a multi-vendor consumer.
- **Trace↔ground-truth matching.** The similarity-matching machinery from ADR-023's 2026-04-30 delivery has no counterpart anywhere in this survey.

That list *is* the differentiator. It is not a conformance debt to be paid down; it is the product. The honest framing is: **conform where the standard is expressive enough to be worth conforming to, and be explicit that the eval half is a SEAL extension because no standard covers it yet.**

---

## 9. The eval-result representation gap

### 9.1 The gap, quantified

OTel GenAI's entire eval vocabulary is six attributes on one event (§1.7): `gen_ai.evaluation.name`, `.score.value`, `.score.label`, `.explanation`, `gen_ai.response.id`, `error.type`. OpenInference — a vendor actively trying to converge — documents that this event has **no equivalent** for `annotator_kind`, `identifier`, or `metadata` (§2.3).

Against SEAL's existing envelope in `services/eval_results_service.py`:

```
{ result_id, run_id, subject_id, subject_kind, engine, eval_target,
  metrics: { <name>: {score, reason?} }, mean, count, model,
  source_tag, created_at }
```

`engine`, `eval_target`, `subject_kind`, `mean`, `count`, `model`, `source_tag`, and the multi-metric `metrics{}` map all have **no representation in the standard whatsoever**. The standard models one score at a time; SEAL models a scored subject. Those are different shapes, and the standard's is the poorer one.

The service docstring is candid that this envelope exists to converge four engine-specific collections (`eval_collection`, `llm_judge_results`, `agent_eval_results`, `redteam_scans`) so "a score computed by one engine [isn't] invisible on the screen a user expected." That is the same normalization problem this document describes — solved once internally, and worth solving with an eye on the external models rather than in isolation.

### 9.2 Candidate models compared

| Capability | Langfuse `Score` | MLflow `Assessment` | LangSmith `Feedback` |
|---|---|---|---|
| Metric name | `name` | `name` | `key` |
| Numeric value | `value` typed by `dataType` | `Feedback.value` (free-form) | `score` |
| Categorical value | `value` + `dataType=CATEGORICAL` | same field | `value` (separate slot) |
| **Typed value discipline** | ✅ `dataType` enum + `ScoreConfig` (min/max/categories) | ⛔ untyped | ⛔ two parallel slots |
| Rationale | `comment` | `rationale` ✅ | `comment` |
| Producer identity | `source` (`API`/`ANNOTATION`/`EVAL`) + `authorUserId` | `source` = `AssessmentSource(HUMAN`/`LLM_JUDGE`/`CODE)` ✅ | `feedback_source` |
| **Ground truth** | ⛔ | ✅ **`Expectation` subtype, first-class** | `correction` (partial) |
| Span-level scoping | `observationId` | `span_id` ✅ | `run_id` |
| Subject flexibility | ✅ trace / observation / session / datasetRun | trace / span / run | run / trace / session |
| **Human override lineage** | ⛔ | ✅ `overrides`, `valid`, `override_feedback()` | ⛔ |
| **Judge economics** | ⛔ | ✅ `judgeCost`, `judgeInputTokens`, `judgeOutputTokens` metadata | ⛔ |
| Error state | ⛔ | ✅ `error` (`AssessmentError`) | *unverified* |
| Pairwise/comparative | ⛔ | ⛔ | ✅ `feedback_group_id`, `comparative_experiment_id` |
| Delivery with trace | separate API call | ✅ **on `TraceInfo.assessments`** | separate API call |

### 9.3 Recommendation: mirror MLflow `Assessment`, borrow Langfuse's typing

**Mirror MLflow's `Assessment` as the structural model, and adopt Langfuse's `dataType` + score-config discipline for values.**

Why MLflow structurally:

- **The Feedback/Expectation duality solves a problem SEAL currently works around.** ADR-023 states ground truth is "never in traces" and bridges the gap with token-Jaccard similarity matching. MLflow models ground truth as a first-class assessment subtype with its own logging API and extraction helpers (`extract_expectations_from_trace`, `resolve_expectations_from_session`). Mirroring this gives SEAL one envelope for "what the judge said" and "what the right answer was," which is exactly the join the platform is built around.
- **`source` with `HUMAN`/`LLM_JUDGE`/`CODE` is the distinction SEAL's `eval_results` currently lacks.** The envelope has `engine` and `source_tag`, but neither cleanly answers "was this a human, a judge, or a deterministic check?" — the first question anyone asks of a score.
- **`overrides` + `valid` + `override_feedback()` gives audit lineage for human correction of judge output.** For an enterprise eval platform this is not a nicety; it is how disagreement gets resolved without destroying history. No other model surveyed has it.
- **Judge cost/token metadata keys** (§3.8) make LLM-judge economics measurable. SEAL runs judges; it will need this.
- **Assessments arrive attached to `TraceInfo.assessments`** — no second round-trip, no join key to maintain. Contrast SEAL's current `evaluation_ids[]` on the trace, which points *outward* and must be kept consistent. MLflow's direction is better.
- **Substrate alignment.** SEAL runs on Databricks. Mirroring the MLflow model means eval results round-trip natively: SEAL scores can be written back as MLflow assessments and appear in Databricks tooling, and Databricks judge output can be read in without translation.

Why Langfuse for value typing:

- MLflow's `Feedback.value` is free-form, which will produce the same drift `eval_results` was created to fix. Langfuse's `dataType` (`NUMERIC`/`CATEGORICAL`/`BOOLEAN`/`TEXT`) plus `ScoreConfig` (`minValue`, `maxValue`, `categories`) is the only metric-schema registry in the survey. SEAL's `metrics{name: {score, reason?}}` map assumes untyped floats and cannot currently express Salesforce's ordinal `metricScore` (`PASS`/`FAILED`/`HIGH`/`LOW`/`UNCERTAIN`), OpenAI Evals' boolean `results[].passed`, or a categorical judge label.
- Langfuse's **exactly-one-subject-reference** rule is also worth copying — it prevents the ambiguous state where a score names both a trace and a session.

Concrete deltas to `eval_results` implied by this recommendation:

| Add | Purpose |
|---|---|
| `source: {type: HUMAN|LLM_JUDGE|CODE, id?}` | Producer identity — the missing first question |
| `assessment_kind: feedback \| expectation` | Ground truth as a peer of judge output |
| `data_type` per metric | Numeric / categorical / boolean / text |
| `rationale` at envelope level | Currently only per-metric `reason` |
| `overrides`, `valid` | Human-override audit lineage |
| `span_id` | Span-level scoping, not just trace-level |
| `judge_cost_usd`, `judge_tokens` | LLM-judge economics |
| `error` | Distinguish "judge failed" from "scored zero" — currently indistinguishable |

What **not** to copy: LangSmith's split `score`/`value` slots (a design flaw — two fields for one concept guarantees readers check the wrong one), and Weave's dotted-string metric identity with free-form `payload` (the least structured model surveyed).

Finally, on egress: SEAL's envelope should be able to **emit** `gen_ai.evaluation.result` — it is a strict subset of the above (`name`→`gen_ai.evaluation.name`, numeric→`.score.value`, categorical→`.score.label`, `rationale`→`.explanation`). Emitting the standard while storing the richer model is the correct asymmetry, and mirrors what MLflow does with `user.id`/`session.id`.

---

## 10. In-flux watchlist

Anything here can invalidate a connector written today.

| Date | Item | Impact |
|---|---|---|
| **2026-11-16** | **Langfuse Cloud v4-only cutover.** Legacy ingestion returns 400; `/traces`, `/spans`, `/generations`, `/events` return 404; legacy read endpoints removed; trace-level evaluators removed. | **ADR-023's planned `LangfuseExtractor` targets a removed API.** Build on Observations API v2 + Scores API v3. |
| 2027-01-31 | LangSmith legacy v1 runs/read/share endpoints sunset. | Use v2. |
| 2026-08-10 | LangSmith `POST /feedback/eager` removed. | Use `POST /feedback`. |
| Apr 2026 | Braintrust OTel attribute dedup — recognized attrs no longer copied into `metadata`. | Breaks anything reading raw OTel attrs from `metadata`. |
| Phoenix v14 | `SpanEvaluations`, `log_evaluations()`, `/v1/evaluations` **removed**; `phoenix.trace.dsl.helpers` removed. | ADR-023 Phase 3 `PhoenixExtractor` must target the new annotations API. |
| 2026-05-05 / v1.42.0 | GenAI semconv repo split. | All `gen_ai.*` doc links need updating, including ADR-023's. |
| Ongoing | `gen_ai.*` entirely Development, no releases, no schema URL. | Do not treat any attribute name as frozen. |
| Ongoing | OTel eval span (#185), evaluator provenance (#359), dataset keys (#79 — deferred), evidence pointer (#470) all **open**. | The eval standard is not settled; SEAL's extension is not a temporary state. |
| Ongoing | MLflow `constant.py`: "These keys are placeholders and subject to change". | Map, don't hardcode. |
| Ongoing | MLflow `GenAiTranslator` reads removed event names; no `retrieval`→`RETRIEVER` mapping. | Patch if routing OTel sources through MLflow. |
| Ongoing | ADK still emits deprecated `gen_ai.system`. | Accept both it and `gen_ai.provider.name`. |
| Ongoing | Azure Foundry: `gen_ai.thread.id` (classic) vs `gen_ai.conversation.id` (new). | Two live generations; don't mix. |
| Beta | Agentforce OTel API v66.0 — 72-hour window, one session per call. | Hard ingestion constraint. |
| Beta | OpenAI trace ingest (`OpenAI-Beta: traces=v1`), **no documented read API**. | Not pullable; needs a customer-side custom processor. |
| No contract | Claude Code transcript JSONL. | Never build a hard schema on it. |

### Corrections to ADR-023 arising from this research

1. **"All platforms require polling (none offer webhooks)"** — no longer true. LangSmith has Automations→Webhooks with documented retry semantics (§4.1).
2. **LangSmith `run.session_id`** is the *project/tracing-project* ID, not a conversation session. The field-mapping table's `session_id` row is wrong (§4.1).
3. **LangSmith `run.total_cost` / `run.prompt_tokens` / `run.completion_tokens`** are not documented top-level Run fields; they are nested and their exact keys are unverified (§4.1).
4. **MLflow cost is not Databricks-only** — `mlflow.trace.cost` and `mlflow.llm.cost` with `input_cost`/`output_cost`/`total_cost` are in OSS MLflow 3.10.1 (§3.5).
5. **`mlflow.chat.messages` does not exist** as a `SpanAttributeKey` in 3.10.1 (§3.3).
6. **MLflow `Expectation` deserves more than a parenthetical** — ground truth *can* live with the trace, with a logging API and extraction helpers (§3.8).
7. **The `gen_ai.*` doc link** in §2 "Semantic conventions referenced" now points at a redirect stub (§0.1).
8. **Phoenix's eval API named in Phase 3 planning was removed in v14** (§2.4).
9. **Collection-name divergence** (`collected_traces` in the proposal vs shipped `imported_traces`) should be resolved rather than carried indefinitely.

---

## 11. Primary sources

**OpenTelemetry GenAI** — [repo](https://github.com/open-telemetry/semantic-conventions-genai) · [spans](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-spans.md) · [agent spans](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-agent-spans.md) · [events](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-events.md) · [metrics](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-metrics.md) · [attribute registry](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/registry/attributes/gen-ai.md) · [input messages schema](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/model/gen-ai/gen-ai-input-messages.json) · [retrieval documents schema](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/model/gen-ai/gen-ai-retrieval-documents.json) · [aws-bedrock](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/aws-bedrock.md) · [PR #185](https://github.com/open-telemetry/semantic-conventions-genai/pull/185) · [PR #359](https://github.com/open-telemetry/semantic-conventions-genai/pull/359) · [issue #79](https://github.com/open-telemetry/semantic-conventions-genai/issues/79) · [issue #344](https://github.com/open-telemetry/semantic-conventions-genai/issues/344) · [issue #470](https://github.com/open-telemetry/semantic-conventions-genai/issues/470) · [semconv v1.42.0](https://github.com/open-telemetry/semantic-conventions/releases/tag/v1.42.0) · [OTLP](https://opentelemetry.io/docs/specs/otlp/) · [session](https://opentelemetry.io/docs/specs/semconv/general/session/) · [user](https://opentelemetry.io/docs/specs/semconv/registry/attributes/user/) · [requirement levels](https://opentelemetry.io/docs/specs/semconv/general/attribute-requirement-level/) · [convention groups](https://opentelemetry.io/docs/specs/semconv/general/semantic-convention-groups/)

**OpenInference / Phoenix** — [repo](https://github.com/Arize-ai/openinference) · [semantic_conventions.md](https://github.com/Arize-ai/openinference/blob/main/spec/semantic_conventions.md) · [annotations.md](https://github.com/Arize-ai/openinference/blob/main/spec/annotations.md) · [Python constants](https://github.com/Arize-ai/openinference/blob/main/python/openinference-semantic-conventions/src/openinference/semconv/trace/__init__.py) · [Phoenix MIGRATION.md](https://github.com/Arize-ai/phoenix/blob/main/MIGRATION.md) · [schema.graphql](https://raw.githubusercontent.com/Arize-ai/phoenix/main/js/app/schema.graphql) · [create span annotations](https://arize.com/docs/phoenix/sdk-api-reference/rest-api/api-reference/spans/create-span-annotations)

**MLflow / Databricks** — installed source `mlflow 3.10.1`: `tracing/constant.py`, `entities/trace_info.py`, `entities/assessment.py`, `entities/span.py`, `tracing/otel/translation/*`, `tracing/utils/otlp.py`, `environment_variables.py`, `genai/utils/trace_utils.py`

**Vendors** — [LangSmith run format](https://docs.langchain.com/langsmith/run-data-format) · [Run schema](https://langsmith-sdk.readthedocs.io/en/stable/schemas/langsmith.schemas.Run.html) · [FeedbackBase](https://langsmith-sdk.readthedocs.io/en/latest/schemas/langsmith.schemas.FeedbackBase.html) · [LangSmith OTel](https://docs.langchain.com/langsmith/trace-with-opentelemetry) · [webhooks](https://docs.langchain.com/langsmith/webhooks) · [Langfuse data model](https://langfuse.com/docs/observability/data-model) · [Langfuse scores](https://langfuse.com/docs/evaluation/scores/data-model) · [Langfuse OTel](https://langfuse.com/integrations/native/opentelemetry) · [v3→v4](https://langfuse.com/self-hosting/upgrade/upgrade-guides/upgrade-v3-to-v4) · [v4 changelog](https://langfuse.com/changelog/2026-08-17-langfuse-v4) · [Langfuse observations API](https://langfuse.com/docs/api-and-data-platform/features/observations-api) · [ingestion types.ts](https://github.com/langfuse/langfuse/blob/main/packages/shared/src/server/ingestion/types.ts) · [Weave call schema](https://docs.wandb.ai/weave/guides/tracking/call-schema-reference) · [Weave OTel](https://docs.wandb.ai/weave/guides/tracking/otel) · [Weave feedback-create](https://docs.wandb.ai/weave/reference/service-api/feedback/feedback-create) · [Braintrust tracing](https://www.braintrust.dev/docs/instrument/advanced-tracing) · [Braintrust OTel](https://www.braintrust.dev/docs/integrations/sdk-integrations/opentelemetry) · [Braintrust SQL](https://www.braintrust.dev/docs/reference/sql) · [Braintrust changelog](https://www.braintrust.dev/docs/changelog) · [Opik SpanData](https://www.comet.com/docs/opik/python-sdk-reference/Objects/SpanData.html) · [Opik OQL](https://www.comet.com/docs/opik/latest/reference/typescript-sdk/opik-query-language) · [Opik OTel](https://www.comet.com/docs/opik/integrations/opentelemetry)

**Cloud runtimes** — [Bedrock Trace](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_agent-runtime_Trace.html) · [InvokeAgent](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_agent-runtime_InvokeAgent.html) · [AgentCore observability](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/observability-configure.html) · [model invocation logging](https://docs.aws.amazon.com/bedrock/latest/userguide/model-invocation-logging.html) · [Bedrock KB eval results](https://docs.aws.amazon.com/bedrock/latest/userguide/knowledge-base-eval-llm-results.html) · [ADK traces](https://adk.dev/observability/traces/) · [adk-python tracing.py](https://github.com/google/adk-python/blob/main/src/google/adk/telemetry/tracing.py) · [Memory Bank](https://googleapis.github.io/google-api-python-client/docs/dyn/aiplatform_v1beta1.reasoningEngines.memories.html) · [Azure trace application](https://learn.microsoft.com/en-us/azure/foundry-classic/how-to/develop/trace-application) · [AIInferenceInstrumentor](https://learn.microsoft.com/en-us/python/api/azure-ai-inference/azure.ai.inference.tracing.aiinferenceinstrumentor?view=azure-python-preview) · [Azure cloud evaluation](https://learn.microsoft.com/en-us/azure/foundry/observability/how-to/cloud-evaluation-deployed-interactions) · [OpenAI Agents tracing](https://openai.github.io/openai-agents-python/tracing/) · [tracing ref](https://openai.github.io/openai-agents-python/ref/tracing/) · [Claude Code hooks](https://code.claude.com/docs/en/hooks) · [Agent SDK hooks](https://code.claude.com/docs/en/agent-sdk/hooks) · [Claude Code monitoring](https://code.claude.com/docs/en/monitoring-usage)

**Agentforce** — [Agent API](https://developer.salesforce.com/docs/ai/agentforce/guide/agent-api-get-started.html) · [Agent API examples](https://developer.salesforce.com/docs/ai/agentforce/guide/agent-api-examples.html) · [Testing API](https://developer.salesforce.com/docs/ai/agentforce/references/testing-api/) · [OTel API](https://developer.salesforce.com/docs/ai/agentforce/guide/otel-api.html) · Data Cloud DMO mapping reference (`developer.salesforce.com/docs/data/data-cloud-dmo-mapping/`)
