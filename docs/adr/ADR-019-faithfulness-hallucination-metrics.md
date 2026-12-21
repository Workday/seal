# ADR-019: Faithfulness and Hallucination Detection Metrics

## Status
Implemented — Phase 1 faithfulness + hallucination (2026-04-27), Phase 2 context precision
(2026-04-27), batch eval_collection write-through for drift monitoring (2026-04-28),
Phase 3 hierarchical claim verification (2026-04-28), and auto-schedule-on-import
(2026-04-28) all delivered via the LLM-as-Judge infrastructure. Context recall is currently
treated as overlapping with faithfulness and is not implemented as a separate metric.
DeepEval-library-parity faithfulness remains a Phase 2 option if benchmarking demands it.

## Context

SEAL is a unified evaluation orchestration platform that integrates specialized tools (DeepEval, Ragas, etc.) under one umbrella, making them accessible to both SMEs and developers. SEAL does not reimplement metrics -- it wires existing libraries into a cohesive workflow with a visual UX.

SEAL currently uses DeepEval for accuracy_correctness, answer_relevancy, answer_correctness, answer_semantic_similarity, bias, and toxicity. However, DeepEval's faithfulness and hallucination metrics are **not yet wired into SEAL's pipeline** despite being available in the library.

This is the most impactful integration gap. Faithfulness addresses the most fundamental failure mode of RAG systems: generating answers not supported by the retrieved context. The metrics already exist in our dependency -- they just need to be surfaced.

**Industry precedent:**
- Ragas: faithfulness metric decomposes answers into claims and checks each against context
- DeepEval: faithfulness and hallucination as separate metrics with configurable thresholds
- TruLens: groundedness as part of the "RAG triad" (groundedness, relevance, context relevance)
- Galileo: ChainPoll multi-judge aggregation for robust hallucination detection

**Research precedent (2025-2026):**
- Retromorphic Testing (2603.27752): hierarchical claim verification for RAG hallucinations
- Semantic Entropy (2603.22812): adaptive Bayesian estimation for cost-efficient detection
- KGHaluBench (2602.19643): knowledge graph-based hallucination benchmarks
- SpikeScore (2601.19245): cross-domain hallucination detection
- Tool Receipts (2603.10060): verifiable proof of tool execution for agents

## Decision

Implement faithfulness and hallucination detection as first-class metrics in the SEAL evaluation pipeline:

1. **Faithfulness metric**: Decompose generated answers into atomic claims. For each claim, verify whether it is supported by the retrieved context. Compute a faithfulness score as the ratio of supported claims to total claims. Use DeepEval's faithfulness metric implementation via the existing metrics endpoint.

2. **Hallucination metric**: Detect claims in the generated answer that contradict the retrieved context or are fabricated (not present in any context). This differs from faithfulness in that it specifically looks for contradictions, not just unsupported claims.

3. **Context precision/recall**: Measure whether the retrieval step returns relevant context (precision) and covers the information needed to answer the question (recall). These are component-level metrics that help diagnose whether evaluation failures originate in retrieval or generation.

4. **Hierarchical claim verification** (advanced): Implement the Retromorphic Testing approach for enterprise use cases requiring fine-grained faithfulness analysis. Break responses into claims at multiple granularity levels and verify each against source documents.

5. **UI integration**: Add faithfulness, hallucination, and context metrics to the monitoring policy configuration dropdown (currently listing accuracy, relevancy, bias, toxicity, semantic similarity, correctness). Display these in all evaluation result views.

## Consequences

**Benefits:**
- Closes the most critical competitive gap with industry platforms
- Enables detection of the most common RAG failure mode (unfaithful generation)
- Provides both end-to-end metrics (faithfulness) and component-level metrics (context precision/recall)
- Leverages existing DeepEval integration, minimizing backend changes

**Tradeoffs:**
- Faithfulness computation requires the retrieved context to be passed alongside the answer. The evaluation pipeline must capture context at evaluation time, which may require changes to connection API calls.
- Hierarchical claim verification is computationally expensive (multiple LLM calls per response). Must be an opt-in advanced feature.
- Hallucination detection may produce false positives when the model uses valid reasoning to derive conclusions not explicitly in the context (inferential answers).

## Implementation Notes

**Phase 1 (1 sprint):**
- Add faithfulness and hallucination to the DeepEval metrics endpoint call
- Update the monitoring policy metric dropdown to include new metrics
- Update evaluation result display tables to show faithfulness/hallucination scores

**Phase 2 (1 sprint):**
- Add context precision and context recall metrics
- Modify connection API integration to capture and store retrieved context alongside answers
- Update drift detection to include faithfulness trend tracking

**Phase 3 (1 sprint, optional):**
- Implement hierarchical claim verification as an advanced evaluation mode
- Add claim-level result display with per-claim faithfulness annotations
- Support multi-judge aggregation (ChainPoll-style) for robust detection

## Phase 1 Implementation (Delivered 2026-04-27)

**Deviation from plan**: Phase 1 faithfulness was NOT wired through DeepEval's
metrics endpoint as originally proposed. Instead it was implemented as a second
mode of the ADR-020 LLM-as-Judge service, using a direct Claude-backed claim
decomposition prompt. Rationale:
- DeepEval's faithfulness metric requires restructuring the evaluation pipeline
  to pass `retrieval_context` through the existing DeepEval entrypoint — a larger
  refactor than a one-prompt implementation.
- The LLM-as-Judge service already hosts the Claude client, tolerant JSON parser,
  and MongoDB persistence needed for faithfulness output.
- The prompt returns structured per-claim classification
  (`supported` / `unsupported` / `contradicted`), which aligns with the ADR's
  Decision #1 and gives us the data needed for Phase 2 drill-downs.

DeepEval-backed faithfulness remains a valid Phase 2 option if we need
library-parity benchmarking.

**Backend** (`services/llm_judge_service.py`):
- `LLMJudgeService.score_faithfulness(request, response, context, *, model?)`.
- System prompt decomposes the response into atomic factual claims and classifies
  each as `supported` / `unsupported` / `contradicted` against the provided context.
  Score = `supported / total_claims` (1.0 if no factual claims present).
- Returns: `{score 0-1, total_claims, supported, unsupported, contradicted, reason, model, raw}`.
- Cost budget: `max_tokens=400` (higher than ad-hoc judge scoring because output
  includes four counts plus reason).
- Edge cases:
  - Empty response → `score=0.0, total_claims=0, reason="empty response"`.
  - Missing context → `score=None, reason="no retrieval context supplied"`
    (explicitly null so callers can distinguish "no data" from "zero supported claims").

**REST endpoint** (`app.py`):
- `POST /faithfulness/score` — body `{request, response, context, model?}`.

**Hallucination metric (Decision #2)** — delivered 2026-04-27:
- `LLMJudgeService.score_hallucination(request, response, context, *, model?, mode="contradictions")`
  reuses the same `_decompose_claims` call as faithfulness (no extra LLM cost when
  computing both side-by-side).
- Two modes exposed via the `mode` parameter:
  - `"contradictions"` (default): `score = 1 − contradicted / total_claims` — penalizes
    only claims that actively contradict the context. Accepts inferential answers that
    aren't literally in the context.
  - `"strict"`: `score = 1 − (contradicted + unsupported) / total_claims` — penalizes
    both contradictions and unsupported claims. Use when the domain requires strict
    grounding.
- Convention: higher = fewer hallucinations, so the metric composes with the rest of
  the judge framework (all judge scores treat 1.0 as best).
- Empty response → `score=1.0` (nothing to hallucinate). Missing context → `score=None`.
- Exposed at `POST /hallucination/score` and via the `scoreHallucination` thunk.

**UI integration**:
- Exposed via `scoreFaithfulness` + `scoreHallucination` thunks in
  `frontend/src/Redux/Slice/JudgeSlice.js`.
- Trace-detail drill-down in `JudgeDashboard.jsx` now provides a **Faithfulness /
  Hallucination (ADR-019)** panel: paste retrieved context, pick hallucination mode
  (contradictions / strict), and click either "Score faithfulness" or "Score
  hallucination" to see per-claim breakdown (supported / unsupported / contradicted)
  alongside the 0–1 score.
- **Context auto-population (delivered 2026-04-27)**: when the drill-down opens,
  `JudgeDashboard` calls `GET /trace-context/{trace_id}` which runs
  `TraceImportService.extract_retrieval_context()`. That helper walks the trace's
  MLflow spans and pulls `page_content` out of any `span_type=RETRIEVER` spans
  plus `span_type=TOOL` spans whose name starts with `retrie*` (covers both the
  LangChain `MultiQueryRetriever` / `VectorStoreRetriever` shape and tool-wrapped
  retrievers like `retrieve_document`). The textarea is pre-filled (capped
  at 8000 chars) with a chip showing how many retrieval spans contributed. Users
  can still edit or paste over the auto-filled context.

**Monitoring integration (Decision #5, delivered 2026-04-27)**:
- `MonitoringService.METRIC_KEYS` now includes `faithfulness` and `hallucination`,
  so both participate in drift detection, anomaly scanning, and z-score comparison
  automatically whenever eval documents carry those keys.
- The `MonitoringDashboard` policy dialog dropdown exposes "Faithfulness (ADR-019)"
  and "Hallucination (ADR-019)" options — users can configure alerts and thresholds
  against these metrics like any other.
- Caveat: until the evaluation pipeline writes `faithfulness` / `hallucination`
  scores back into `eval_collection` alongside DeepEval metrics, drift for these
  keys will report `no_data`. The wiring is ready; the data feed is the blocker.
  Today, faithfulness/hallucination scores live in `llm_judge_results` only and
  are surfaced per-trace in the judge drill-down.

**Context precision (Decision #3, delivered 2026-04-27)**:
- `LLMJudgeService.score_context_precision(question, context, *, model?, chunk_separator?)`
  splits the context on `\n\n---\n\n` (the divider produced by
  `TraceImportService.extract_retrieval_context`) and asks the judge to
  classify each chunk as `relevant` / `irrelevant` to the question. Score =
  `relevant_chunks / total_chunks`.
- Unlike faithfulness (which measures whether the ANSWER is grounded), context
  precision diagnoses the retrieval step itself — answering "did we pull the
  right stuff?". This separates retrieval failures from generation failures,
  which is the key value proposition for component-level RAG diagnostics.
- Cost budget: one judge call with `max_tokens=600` to fit per-chunk verdicts.
  Each chunk is truncated to 2000 chars in the prompt, overall prompt capped at
  12000 chars, so a ~5-chunk retrieval comfortably fits.
- Edge cases: empty question → `score=None, reason="empty question"`. Empty or
  all-whitespace context → `score=None, reason="no retrieval context supplied"`.
  Judge errors → `score=None, reason="judge error: …"`.
- Exposed at `POST /context-precision/score` (body: `{question, context, model?}`)
  and via the `scoreContextPrecision` thunk in `JudgeSlice.js`.
- UI: same trace drill-down panel as faithfulness/hallucination now has a third
  button "Score context precision" that reuses the auto-populated retrieval
  context. Results show the 0–1 score, relevant/total count, and per-chunk
  chips (relevant/irrelevant) with a brief justification and preview snippet
  for each chunk.

**Context recall (Decision #3, not implemented as a separate metric)**:
- Context recall asks "does the retrieved context cover the information needed
  to answer the question?". This is effectively what faithfulness already
  answers from the response side: if every claim in a ground-truth-style ideal
  answer is supported by the context, recall is high. Implementing a separate
  recall path would require either (a) a ground-truth answer to decompose — we
  don't have one in the general trace pipeline, or (b) a second judge call that
  compares the *question* to the context looking for missing information — this
  largely duplicates what faithfulness already measures from the other side.
- Decision: skip standalone context recall for now. Revisit if users need it
  specifically for evaluating retrieval on datasets that have reference answers
  (e.g. Ground Truth Studio runs with `expected_answer` populated).

**Batch trace evaluation → eval_collection write-through (delivered 2026-04-28)**:
- `LLMJudgeService.evaluate_import_faithfulness(import_id, *, max_traces?,
  hallucination_mode?, include_precision?, model?, user_name?)` iterates an
  import's traces, extracts retrieval context via `TraceImportService.
  extract_retrieval_context`, scores faithfulness + hallucination +
  (optionally) context precision per trace, and writes a single
  `eval_collection` document keyed `evaluation_name = "trace-faithfulness-
  {import_id}"`.
- The persisted shape matches DeepEval's result cell (`{score, reason, status}`)
  so `MonitoringService._compute_run_means` picks it up transparently without
  any monitoring-service change — the faithfulness/hallucination dropdown
  entries now receive live drift data once a batch runs.
- Re-running for the same `import_id` pushes another run onto the doc's
  `result` array (not a new doc), so drift detection sees a growing time series
  per import.
- Cost-bounded: each trace = 2 judge calls (faithfulness shares the claim
  decomposition with hallucination via `_decompose_claims`, no duplication)
  plus one additional call for context precision when enabled. `max_traces`
  caps the batch. `timeout=600s` on the frontend.
- Exposed at `POST /trace-imports/{import_id}/evaluate-faithfulness` and via
  the `evaluateImportFaithfulness` thunk in `JudgeSlice.js`.
- UI: a new "Score faithfulness" action (FactCheck icon) on each import row
  in `TraceBrowser` runs the batch and surfaces the per-metric means in a
  snackbar. Drift then shows up in Monitoring → drift analysis under the
  `trace-faithfulness-{import_id}` evaluation name.
- Caveat: the standard SEAL evaluation pipeline (`EvaluationService.
  run_evaluation`) still does not capture retrieval context alongside the
  connection's answer, so DeepEval-path runs will not carry faithfulness. The
  trace-based batch path above provides the drift feed and is the intended
  production path for RAG traces going forward.

**Hierarchical claim verification (Phase 3 Decision #4, delivered 2026-04-28)**:
- `LLMJudgeService.score_hierarchical_faithfulness(request, response, context,
  *, model?, level_weights?)` decomposes the response at THREE granularities in
  a single LLM call and scores each independently:
  - **summary**: high-level assertions / the gist (e.g. "the partnership is
    profitable").
  - **atomic**: individual factual claims (the existing flat-faithfulness
    granularity).
  - **entity**: named entities + their attributes (e.g. "Q3 2024",
    "Salesforce", "$2.3M").
- Per-level score = `supported / total` (same convention as flat faithfulness).
  Overall score is a weighted average across non-empty levels; empty levels are
  skipped so an absent entity list does NOT inflate the score. Default weights
  are `summary=atomic=entity=1.0`; callers can shift emphasis via
  `level_weights` (e.g. `{summary: 2}` when the gist matters more than entity
  accuracy).
- Claim shape per level: `[{claim, status, evidence, reason}]` where `status ∈
  {"supported", "unsupported", "contradicted"}`. Claims with unparseable status
  are dropped rather than guessed — keeps the denominator honest.
- Cost: one judge call per scoring (more tokens than flat faithfulness because
  the output carries three claim lists). `max_tokens=1200` fits claim trees
  from multi-paragraph responses; `temperature=0.0`. Same `_guard` early-return
  pattern as flat faithfulness (`empty_response` / `no_context` / `ok` /
  `error`) so the dropdown UI can distinguish "no context" from real zero scores.
- Exposed at `POST /hierarchical-faithfulness/score` and via the
  `scoreHierarchicalFaithfulness` thunk in `JudgeSlice.js`
  (`hierarchicalResult` / `hierarchicalRunning` state; `clearHierarchicalResult`
  reducer).
- UI (`JudgeDashboard` trace-detail drill-down): a **Score hierarchical
  faithfulness** button next to the flat faithfulness / hallucination / context
  precision buttons renders:
  - Bold overall score at the top.
  - Per-level chips colored by band: `supported/total (score)` for each of
    summary / atomic / entity.
  - Per-level claim trees — each claim shown with a status chip
    (supported=green / contradicted=red / unsupported=amber), the claim text,
    the judge's reason, and the cited evidence snippet.
- **When to pick hierarchical over flat**: flat faithfulness answers "is the
  response well-grounded?"; hierarchical answers "*which level* of the response
  is breaking?". Use flat in the eval_collection drift path (cheaper, good
  enough for pass/fail gates); use hierarchical in the trace-detail drill-down
  when investigating a failure, or when the rubric distinguishes "gist
  correct" from "entities correct".

**Auto-schedule-on-import (delivered 2026-04-28)**:
- The `POST /traces/import` endpoint now accepts `auto_evaluate_faithfulness`
  (bool, default false) on the body. When true, after `import_traces` finishes
  the same background task chains a call to
  `LLMJudgeService.evaluate_import_faithfulness(import_id, ...)` — no separate
  task, no separate polling endpoint. The import result doc grows an
  `auto_eval` block:
  ```
  auto_eval: {
    triggered: true,
    summary: { num_traces, num_scored, means: {faithfulness, hallucination, ...} }
  }
  ```
  or `{triggered: true, error: "<message>"}` if the eval raised.
- Tunables (all optional body fields):
  - `auto_eval_max_traces` (int, default 50) — cost cap, passed straight to
    `evaluate_import_faithfulness(max_traces=...)`.
  - `auto_eval_hallucination_mode` (`"contradictions"` | `"strict"`, default
    `"contradictions"`).
  - `auto_eval_include_precision` (bool, default true).
- UI (`TraceBrowser`): "Auto-eval faithfulness" Switch next to the "Import All"
  button in the search-results card. Off by default — users opt in because the
  eval doubles the import runtime and burns ~$0.50 per 50 traces. When on, the
  post-import snackbar now shows per-metric means inline
  (`Imported N traces · auto-eval: faithfulness μ=0.71 · hallucination μ=0.86`),
  with `severity="warning"` if the auto-eval block carries an error so the
  import still shows as imported but the eval failure is visible.
- Why chain instead of trigger a second task: the existing import task already
  uses the 4-worker `task_executor` ThreadPoolExecutor, and the eval is a
  strict ordering dependency (needs the import's `import_id` to exist in
  `imported_traces` first). Chaining in the same closure keeps the single
  `task_id` polling contract that the frontend `importTraces` thunk already
  implements, and surfaces the eval outcome inside the import's completion
  payload instead of requiring a second task handle.
- Timeout headroom: `importTraces` polls for up to 10 minutes (120×5s).
  `evaluate_import_faithfulness` at 50 traces × 2-3 LLM calls stays well inside
  this window in practice (empirical: ~3-4 min for 50 traces). If future usage
  pushes that cap, switch the eval to a second `submit_task` and have the
  frontend kick off polling both handles.

**What remains**:
- Context recall as a distinct metric (see note above — currently treated as
  overlapping with faithfulness).
