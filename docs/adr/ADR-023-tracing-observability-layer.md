# ADR-023: Trace Data Collection from External Observability Platforms

## Status
Implemented (Phase 1 — Databricks/MLflow). Phase 2 *partially delivered* on 2026-04-30: trace ↔ question-set input-similarity matching (`POST /traces/match-question-set`) now bridges imported traces to existing ground-truth via token-Jaccard ranking, closing the "Question set matching by input similarity" item that was previously deferred. Langfuse/LangSmith connectors remain deferred (Phase 2 continuation).

## Context

SEAL is a unified evaluation orchestration platform. SEAL does NOT store or visualize raw traces -- that's what Langfuse, Phoenix, LangSmith, etc. already do well. Instead, SEAL **connects to** these tracing platforms as a data source, **extracts** only the fields needed for evaluation (questions, answers, retrieved contexts, tool calls), **stores** the normalized data in MongoDB, and **runs evaluations** on it.

This is the "trace consumer" pattern: teams keep their existing observability stack, SEAL pulls evaluation-relevant data from it.

**Why not ingest raw traces?**
- Raw traces are large (nested spans, metadata, embeddings) -- storing them duplicates what the tracing platform already stores
- SEAL's value is evaluation, not observability
- Teams already have tracing set up -- SEAL should connect to it, not replace it

**Research findings (Q1 2026):**
Every major tracing platform provides a Python SDK for reading trace data programmatically. No unified adapter library exists across platforms -- SEAL needs per-platform extractors that normalize to a common schema. All platforms require polling (none offer webhooks for new traces).

## Decision

### 1. Connector Architecture

Build per-platform **trace extractors** that connect to external observability platforms, pull evaluation-relevant fields, normalize them to a common schema, and store in MongoDB.

```
┌─────────────┐     ┌──────────────────┐     ┌─────────────────┐     ┌──────────┐
│  Langfuse   │────>│                  │     │                 │     │          │
│  Phoenix    │────>│  Platform-specific│────>│  Normalized     │────>│  MongoDB │
│  LangSmith  │────>│  Extractors      │     │  Trace Document │     │  Store   │
│  Opik       │────>│                  │     │                 │     │          │
│  Braintrust │────>│                  │     │                 │     │          │
└─────────────┘     └──────────────────┘     └─────────────────┘     └──────────┘
                                                      │
                                                      v
                                              ┌───────────────┐
                                              │  DeepEval /   │
                                              │  Ragas Eval   │
                                              └───────────────┘
```

Each extractor is a Python class implementing a common interface:

```python
class BaseTraceExtractor:
    def connect(self, credentials: dict) -> bool
    def fetch_traces(self, since: datetime, limit: int) -> List[NormalizedTrace]
    def test_connection(self) -> bool
```

### 2. Python Libraries to Adopt

| Platform | Package | Version | Read API | Priority |
|----------|---------|---------|----------|----------|
| **Databricks / MLflow** | `mlflow` + `databricks-sdk` | 3.10.x / 0.96.x | `mlflow.search_traces()`, `MlflowClient.search_traces()`, `Trace.search_spans()` | P1 -- enterprise standard, built-in extraction helpers |
| **Langfuse** | `langfuse` | latest | `LangfuseAPI.trace.list()`, `trace.get()` | P2 -- most popular OSS (24K stars) |
| **Arize Phoenix** | `phoenix-client` | latest | `Client.traces.get_traces()`, `Client.spans.get_spans()` | P3 -- OpenInference standard |
| **LangSmith** | `langsmith` | 0.7.x | `Client.list_runs()`, `Client.read_run()` | P3 -- LangChain ecosystem |
| **Opik** | `opik` | latest | `Opik.search_traces()`, `Opik.search_spans()` | P4 -- strong query language |
| **Braintrust** | `braintrust-api` | latest | `Experiments.fetch()`, `Projects.logs.fetch()` | P4 -- eval-first design |
| **Helicone** | `httpx` (direct REST) | -- | `POST /v1/request/query` | P5 -- no Python read SDK |
| **W&B Weave** | `weave` | latest | Trace server API | P5 -- tightly coupled to W&B |

**Why Databricks/MLflow is P1:**
- MLflow 3.x has purpose-built extraction helpers: `extract_retrieval_context_from_trace()`, `extract_tools_called_from_trace()`, `extract_request_from_trace()`, `extract_response_from_trace()` -- these do exactly what SEAL needs
- 15 span types (AGENT, CHAIN, CHAT_MODEL, LLM, RETRIEVER, TOOL, EMBEDDING, RERANKER, GUARDRAIL, etc.) with `trace.search_spans(span_type=SpanType.RETRIEVER)` for direct querying
- Trace-level aggregated `token_usage` and `cost` properties (no manual span walking needed)
- `databricks-sdk` handles unified auth (PAT, OAuth M2M, Azure AD, Google Auth, CLI profiles)
- Enterprise customer base -- most SEAL users will have Databricks

**Semantic conventions referenced:**
- `openinference-semantic-conventions` -- OpenInference span attribute constants (used by Phoenix)
- OpenTelemetry GenAI semantic conventions -- emerging standard for `gen_ai.*` attributes

### 3. Normalized MongoDB Schema

Collection: `collected_traces`

```python
{
    # Identity
    "_id": ObjectId,
    "trace_id": str,                     # Platform's trace ID
    "source_platform": str,              # "databricks" | "langfuse" | "langsmith" | "phoenix" | "opik" | "braintrust"
    "source_project": str,               # Platform project/workspace name
    "connection_id": ObjectId,           # SEAL connection reference (reuse existing connection model)

    # === Evaluation Core Fields (what DeepEval/Ragas need) ===
    "input": str,                        # User question/prompt
    "actual_output": str,                # Model response
    "retrieval_context": [str],          # Retrieved chunk texts (extracted from retriever spans)
    "tools_called": [str],              # Tool names invoked (extracted from tool spans)
    "reasoning": str | None,            # Chain-of-thought if captured

    # === Ground truth (joined from SEAL's question sets, NOT from traces) ===
    "expected_output": str | None,       # Matched from question_collection by input similarity
    "context": [str] | None,            # Reference contexts from ground truth
    "expected_tools": [str] | None,     # From evaluation config
    "question_set_id": str | None,      # Link to matched SEAL question set

    # === Performance Metadata ===
    "model": str | None,                 # Primary model used
    "latency_ms": float | None,         # End-to-end latency
    "ttft_ms": float | None,            # Time to first token
    "cost_usd": float | None,           # Total cost
    "tokens": {
        "input": int | None,
        "output": int | None,
        "total": int | None,
    },

    # === Trace Shape (for filtering, not raw storage) ===
    "has_retrieval": bool,               # Quick filter: had retriever spans
    "has_tool_calls": bool,              # Quick filter: had tool spans
    "span_count": int,                   # Total spans in original trace
    "models_used": [str],               # All models referenced in trace

    # === Context ===
    "session_id": str | None,           # Conversation session
    "user_id": str | None,
    "tags": [str],
    "metadata": dict,                    # Platform-specific metadata passthrough
    "environment": str | None,          # production | staging | dev

    # === SEAL Linkage ===
    "evaluation_ids": [ObjectId],        # Evaluations that used this trace

    # === Timestamps ===
    "trace_timestamp": datetime,         # When trace was created in platform
    "collected_at": datetime,            # When SEAL pulled it
}
```

**Indexes:**
```python
{"connection_id": 1, "trace_timestamp": -1}                          # List by connection, newest first
{"source_platform": 1, "source_project": 1, "trace_id": 1}          # Dedup (unique)
{"connection_id": 1, "collected_at": -1}                             # Sync cursor
{"has_retrieval": 1, "connection_id": 1}                             # Find RAG traces
{"has_tool_calls": 1, "connection_id": 1}                            # Find agent traces
{"session_id": 1}                                                     # Conversation grouping
{"evaluation_ids": 1}                                                 # Traces used in evaluations
{"trace_timestamp": 1, "expireAfterSeconds": 7776000}               # Optional 90-day TTL
```

### 4. Field Mapping per Platform

How each platform stores the data SEAL needs to extract:

| Eval Field | Databricks/MLflow | Langfuse | LangSmith | Phoenix (OpenInference) |
|---|---|---|---|---|
| `input` | `root_span.inputs` or `extract_request_from_trace(trace)` | `trace.input` | `root_run.inputs` | `root_span["input.value"]` |
| `actual_output` | `root_span.outputs` or `extract_response_from_trace(trace)` | `trace.output` | `root_run.outputs` | `root_span["output.value"]` |
| `retrieval_context` | `extract_retrieval_context_from_trace(trace)` -- built-in helper extracts `page_content` from RETRIEVER spans | `obs[type=retriever].output` (freeform JSON) | `run[type=retriever].outputs["documents"][N]["page_content"]` | `span[kind=RETRIEVER]["retrieval.documents"][N]["document.content"]` |
| `tools_called` | `extract_tools_called_from_trace(trace)` -- returns `list[FunctionCall]` with name, args, outputs | Collect `obs[type=tool].name` from children | Collect `run[type=tool].name` from children | Collect `span[kind=TOOL]["tool.name"]` from children |
| `model` | `span.model_name` or `span.attributes["mlflow.llm.model"]` | `obs[type=generation].model` | `run[type=llm]` (inferred) | `span["llm.model_name"]` |
| `latency` | `trace.info.execution_duration` (ms) | `trace.latency` | `run.end_time - run.start_time` | `span.duration` |
| `cost` | `trace.info.cost` -> `{"input_cost", "output_cost", "total_cost"}` | `trace.total_cost` | `run.total_cost` | `span["llm.cost.total"]` |
| `tokens` | `trace.info.token_usage` -> `{"input_tokens", "output_tokens", "total_tokens"}` | `obs.usage_details` | `run.prompt_tokens`, `run.completion_tokens` | `span["llm.token_count.*"]` |
| `session_id` | `trace.info.trace_metadata["mlflow.trace.session"]` | `trace.session_id` | `run.session_id` | `span["session.id"]` |

**Why Databricks/MLflow is the easiest to integrate:**
MLflow provides ready-made extraction functions in `mlflow.genai.utils.trace_utils`:
- `extract_retrieval_context_from_trace(trace)` -- walks RETRIEVER spans, extracts `page_content`
- `extract_tools_called_from_trace(trace)` -- walks TOOL spans, returns structured `FunctionCall` objects
- `extract_request_from_trace(trace)` -- gets the user input from root span
- `extract_response_from_trace(trace)` -- gets the model output from root span
- `trace.search_spans(span_type=SpanType.RETRIEVER)` -- typed span search built into the Trace object

These helpers mean the `DatabricksExtractor` is largely a thin wrapper calling existing MLflow functions.

**Critical notes:**
- `expected_output` and `context` (ground truth) are **never in traces** -- they come from SEAL's existing question sets. The collection pipeline should attempt to match traces to question sets by input text similarity. (Exception: MLflow `Assessment` objects with `type='expectation'` can carry ground truth labels if annotated.)
- `retrieval_context` extraction requires walking the span tree to find retriever-type children. MLflow automates this; other platforms require manual tree walking.
- Phoenix has the most structured retrieval data (`retrieval.documents` array with typed fields). Langfuse stores it as freeform JSON.

### 5. Sync Strategy

All platforms require polling (none offer webhooks):

- **Polling interval**: Configurable per connector, default 60 seconds
- **Cursor**: Store `last_collected_timestamp` per connection in MongoDB. Each poll fetches traces with `timestamp > last_collected_timestamp`
- **Dedup**: Unique index on `(source_platform, source_project, trace_id)` prevents duplicates
- **Backfill**: On first connection, allow configurable lookback window (e.g., "import last 7 days")
- **Background worker**: Use SEAL's existing background task infrastructure (same pattern as scheduled evaluations in ADR-014)

### 6. UI Integration

- **Connection setup**: Add "Trace Sources" section to the Connections tab in Model Registry. User provides platform type + credentials (API key, host URL, project name). "Test Connection" button validates access.
- **Trace browser**: New sub-tab in Evaluation showing collected traces with filters (platform, time range, model, has_retrieval, has_tool_calls). Not a span visualizer -- just a table of evaluation-ready data points.
- **Evaluate from traces**: "Run Evaluation" button on selected traces, choosing which metrics to compute. Results stored alongside normal evaluation results.
- **Auto-evaluate**: Option to automatically run configured metrics on newly collected traces (combines with ADR-014 scheduled evaluations).

## Implementation Status (Phase 1 — April 2026)

### Implemented
- [x] `TraceImportService` class in `services/trace_import_service.py`
- [x] Databricks/MLflow connector via `MlflowClient` with `databricks-sdk` WorkspaceClient auth
- [x] Experiment discovery: `list_experiments()` via `client.search_experiments()`
- [x] Trace search with filtering: `search_traces()` with duration/time range filters
- [x] Stratified random sampling by duration quartiles (`_apply_sampling()`)
- [x] Trace import to MongoDB: `import_traces()` stores in `imported_traces` collection
- [x] Trace detail retrieval: `get_trace_detail()` via `client.get_trace()`
- [x] Convert to ground truth: `convert_to_ground_truth()` — extracts Q/A pairs into `generated_qna`
- [x] Convert to simulation scenarios: `convert_to_scenarios()` — creates records in `simulation_scenarios`
- [x] TraceBrowser frontend: `frontend/src/Components/Monitoring/TraceBrowser.jsx`
- [x] TraceViewerPanel: `frontend/src/Components/Monitoring/TraceViewerPanel.jsx`
- [x] 9 API endpoints at `/traces/*`

### Not Yet Implemented
- [ ] Langfuse connector (Phase 2)
- [ ] LangSmith connector (Phase 2)
- [ ] Phoenix connector (Phase 3)
- [ ] Opik / Braintrust connectors (Phase 3)
- [ ] Background polling worker (import is on-demand via TraceBrowser, not auto-polled)
- [ ] Auto-evaluate on new traces
- [x] Question set matching by input similarity (delivered 2026-04-30 — see Delivery block below)

### Implementation Divergences from Proposal
- **Collection name**: `imported_traces` (not `collected_traces` as proposed). The proposed schema serves as roadmap for future connectors.
- **Import pattern**: On-demand user-triggered import via TraceBrowser UI, not background polling. Users search experiments, select traces, and import explicitly.
- **Auth**: Uses `WorkspaceClient(host, token)` for explicit PAT auth (not default SDK auth chain which tries CLI tokens first)
- **No BaseTraceExtractor interface yet**: Phase 1 implements the MLflow connector directly. The extractor interface will be extracted when Phase 2 connectors are added.

### API Endpoints (10)
| Method | Path | Description |
|--------|------|-------------|
| GET | `/traces/experiments` | List MLflow experiments |
| POST | `/traces/search` | Search traces with filters |
| GET | `/traces/detail/{trace_id}` | Get trace detail from MLflow |
| POST | `/traces/import` | Import traces to MongoDB |
| GET | `/traces/imports` | List import batches |
| GET | `/traces/list` | List imported traces |
| POST | `/traces/convert-to-ground-truth` | Convert traces to Q/A pairs |
| POST | `/traces/convert-to-scenarios` | Convert traces to simulation scenarios |
| POST | `/traces/match-question-set` | Rank question-set entries by similarity to a trace's input (ADR-023 Phase 2) |
| GET | `/traces/{trace_id}` | Get single imported trace |

### Frontend
- TraceBrowser at `/monitoring` tab in MonitoringDashboard (also embeddable in Ground Truth page)
- TraceViewerPanel for trace detail with span tree visualization
- MLflow trace adapter: `frontend/src/Components/Monitoring/mlflowTraceAdapter.js`
- Redux slice: `frontend/src/Redux/Slice/TraceSlice.js`

## Consequences

**Benefits:**
- Teams keep their existing observability stack -- SEAL adds evaluation on top
- Evaluation on production data, not just synthetic test sets
- Enables agent evaluation (ADR-021) by collecting tool call data from traces
- Enables multi-turn evaluation (ADR-025) by grouping traces by session_id
- No new instrumentation required from users -- data already flows to their tracing platform

**Tradeoffs:**
- Per-platform extractors require maintenance as platform APIs evolve
- Polling adds latency (traces appear in SEAL 30-120s after creation in platform)
- Retrieval context extraction is platform-specific and fragile (especially Langfuse's freeform JSON)
- PII in production traces flows into SEAL's MongoDB -- must handle data retention policies

## Implementation Notes

**Phase 1 (2 sprints) -- Databricks/MLflow connector (P1): COMPLETE**
- Implement `BaseTraceExtractor` interface
- Build `DatabricksExtractor` using `mlflow.search_traces()` + `databricks-sdk` for auth
  - Leverages MLflow's built-in helpers: `extract_retrieval_context_from_trace()`, `extract_tools_called_from_trace()`, `extract_request_from_trace()`, `extract_response_from_trace()`
  - Auth via `databricks-sdk` unified auth (PAT, OAuth M2M, Azure AD)
  - `MlflowClient.search_traces(page_token=...)` for cursor-based pagination
  - `trace.search_spans(span_type=SpanType.RETRIEVER)` for typed span filtering
- Create `collected_traces` MongoDB collection with indexes
- Add "Trace Sources" connection UI (platform picker, credentials, test connection)
- Add trace browser table in Evaluation tab
- Background polling worker with cursor-based sync
- "Run Evaluation" on collected traces -- converts to `LLMTestCase` and passes to DeepEval

**Phase 2 (1.5 sprints) -- Langfuse + LangSmith connectors (P2-P3):**
- Build `LangfuseExtractor` using `langfuse.LangfuseAPI` (page-based pagination, observation tree walking for retriever/tool spans)
- Build `LangSmithExtractor` using `langsmith.Client.list_runs()` (iterator-based, `select` for performance, child run walking for retriever/tool spans)
- Auto-evaluate option for new traces
- Question set matching (link traces to ground truth by input similarity)

**Phase 3 (1 sprint) -- Phoenix + additional connectors (P3-P4):**
- Build `PhoenixExtractor` using `phoenix.client.Client` (OpenInference structured `retrieval.documents`)
- Build `OpikExtractor` using `opik.Opik.search_traces()` (OQL filter language)
- Build `BraintrustExtractor` using `braintrust_api` (cursor-based `fetch()`)
- Session grouping for multi-turn evaluation
- Data retention policies (TTL, PII redaction options)

## Delivery — 2026-04-30 (Phase 2 — trace ↔ question-set input-similarity matching)

**What shipped:**
- Pure function `default_match_trace_to_question_set(trace_input, qa_pairs, top_k, min_score, similarity_fn)` in `services/trace_import_service.py` — ranks question-set entries by similarity to a trace's user input. Returns `{matches, top_match, total_candidates, ranked_candidates}` with rank-indexed match dicts.
- Module-level helpers `_tokenize_trace_input` (lowercased alphanumeric bag-of-words) and `_jaccard_similarity` (set-Jaccard) — duplicated rather than imported from `prompt_optimization_service` to avoid coupling the two services.
- Service method `TraceImportService.match_trace_to_question_set(trace_id, question_set_id, top_k, min_score)` — loads the trace from `imported_traces`, fetches rows from `generated_qna` by `question_set_id`, and delegates to the pure function. Raises `ValueError` on missing trace or blank IDs.
- REST endpoint `POST /traces/match-question-set` (body `{trace_id, question_set_id, top_k?, min_score?}`) returning 404 on missing inputs.
- 35 tests in `tests/test_trace_question_set_matching.py` covering blank/non-string inputs, non-dict entries, missing question field, ranking determinism, tie-breaking, `top_k` variants, injectable similarity fn, non-mutation, tokenizer edge cases, service-level integration via `FakeMongoDB`.

**Design rationale:**

- **Why token-Jaccard as the default similarity**: Already the convention in `prompt_optimization_service` (`_tokenize_question` + `_jaccard`). Cheap (no embeddings, no network), deterministic, well-understood. A future iteration can layer `databricks-bge-large-en` embeddings behind the `similarity_fn` hook without changing the contract.
- **Why `similarity_fn` is injectable**: Tests need to prove the ranking, filtering, tie-breaking, and error handling work independently of the scoring heuristic. An injection point also pre-plans Phase 3's embedding-based scorer (pass `similarity_fn=embedding_cosine`) without requiring a new endpoint.
- **Why tokenization duplicated, not shared**: Depending on `prompt_optimization_service` from `trace_import_service` would make the import graph awkward — traces are upstream of optimization, not downstream. Twenty lines of tokenizer is cheaper than the cross-service coupling cost.
- **Why `min_score` is a post-filter and default 0.0**: A zero-overlap trace is still useful information ("none of our curated questions look like what was asked in production") — hiding it behind a threshold by default would mask that signal. Callers who want only strong matches set `min_score=0.5` explicitly.
- **Why tie-break on original index (earlier wins)**: The alternative — breaking by `_id` or `created_at` — would flip arbitrarily between runs when two entries share a score. Earlier-index-wins means the order of the caller's input list is a stable secondary key. Callers who want chronological preference sort their input list first.
- **Why blank trace_input returns `total_candidates=0`, not the qa_pairs length**: A blank input means "we couldn't extract anything to match against," not "we matched against N candidates and none scored well." Reporting 0 lets the UI render "unable to match" distinct from "matched 0 of N," which is a different diagnostic.
- **Why `top_k <= 0` returns matches=[] but keeps ranked_candidates**: Lets the UI show a summary ("147 of 200 questions matched at ≥ 0.5 similarity") without hauling back the actual match list. Cheap diagnostic for progress bars on large sets.
- **Why the service echoes `trace_input`, `trace_id`, `question_set_id` in its response**: The frontend caller already has those three on hand, but rendering "matched trace X against set Y" from the response body (not request echo) is safer when the UI has multiple requests in flight.
- **Why `groundtruth` prefers `groundtruth` then falls back to `response`**: `convert_to_ground_truth` writes `groundtruth`, but older trace-conversion paths wrote `response`. Reading both means the UI's "compare to expected answer" box populates for both vintages without a migration.
- **Why the service raises `ValueError` on trace-not-found but returns an empty-match result on question-set-empty**: A missing trace is a client error (bad `trace_id`). An empty question set is valid state — the user is probably setting up a new set and running match before populating it. The UI should render "no candidates yet" rather than an error toast.
- **Why not compute this during import**: Matching during import would couple two concerns (ingestion, evaluation) and force re-matching every time the question set changes. On-demand matching means the caller always gets the current question set, and a new set can be scored against existing traces without an re-import cycle.
- **Why tokenizer ignores punctuation and case**: Trace inputs from chat interfaces tend to be unpunctuated fragments ("how do I reset password"), while curated question sets are often polished ("How do I reset my password?"). Case and punctuation would artificially deflate Jaccard. Stopword filtering was considered but rejected — the short trace inputs don't have enough non-stopword tokens to survive aggressive filtering.
