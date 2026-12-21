# ADR-006: Evaluation Studio - Multi-dimensional LLM Testing

## Status
Implemented (v2 — local Python services)
Extended 2026-04-30 (iter 71) — evaluation comparison (side-by-side diff) service added with 6 REST endpoints; persists saved diffs to `evaluation_comparisons` with metric + per-item regression classification.

## Context
The patent describes an Evaluation Studio that performs multi-dimensional testing of LLM/RAG systems across metrics including accuracy, hallucination, faithfulness, bias, and toxicity. Evaluations are configured against specific connections and question sets, grouped into suites, and executed as jobs. Results are stored per-run to enable trend analysis.

**v1 (seal-dev):** Evaluation execution via Databricks notebook jobs with job status polling.

**v2 (current):** Evaluations and suites run as local Python services (`services/evaluation_service.py`, `services/suite_service.py`). Connection API calls and deepeval metrics scoring remain the same. Background task tracking via in-memory `task_store` replaces Databricks job polling.

## Decision
Implement a multi-dimensional evaluation framework:

1. **Evaluation Configuration**: Each evaluation specifies a connection, question set, evaluation name, and metrics to compute.
2. **Connections**: Support multiple RAG/chatbot targets (wex, aisera, pnp, cx) with per-target API configuration (channel_id, authorization, URL).
3. **Evaluation Metrics**: Compute via Databricks serving endpoint (`deepeval_metrics`):
   - `accuracy_correctness_deepeval` - Answer correctness
   - `answer_relevancy` - Response relevance to question
   - `answer_correctness` - Factual correctness
   - `answer_semantic_similarity` - Semantic match to ground truth
   - `bias` - Bias detection score
   - `toxicity` - Toxicity detection score
4. **Evaluation Suites**: Group multiple evaluations into reusable suites for batch execution.
5. **Result Accumulation**: Each run appends results to the evaluation document's `result` array, enabling historical comparison.

## Patent Reference
- Claims: 17 (multi-dimensional evaluation), 18 (accuracy metric), 19 (hallucination detection), 20 (faithfulness scoring), 21 (bias detection), 22 (toxicity scoring)
- Figures: FIG 10 (Evaluation Studio), FIG 11 (metric computation pipeline)

## Implementation Status
- [x] Evaluation creation and management (`/evaluation/save_evaluation`, `/evaluation/delete_eval`)
- [x] Evaluation listing with user filtering (`/evaluation/get_evaluation_list`)
- [x] Connection management (`/evaluation/get_connections` - wex, aisera, pnp, cx)
- [x] Connection testing (`/evaluation/test_connection`)
- [x] Question set selection (`/groundtruth_generation/get_question_set`)
- [x] Evaluation execution via local `EvaluationService.run_evaluation()` in background thread (`/evaluation/run_evaluation`)
- [x] Suite creation and management (`/evaluation/create_evaluation_suite`, `/evaluation/delete_suite`)
- [x] Add/remove evaluations from suites (`/evaluation/add_evaluation_to_suite`, `/evaluation/update_suite`)
- [x] Suite execution via local `SuiteService.run_suite()` with concurrent `ThreadPoolExecutor` (`/evaluation/run_suite`)
- [x] Run count tracking for suites (MongoDB `$inc` on `count` field)
- [x] Evaluation scores retrieval with latest result (`/evaluation/get_evaluation_scores`)
- [x] Suite scores retrieval (`/suite/get_evaluation_scores`)
- [x] Task status polling via `task_store` dict (`/evaluation/get_evaluation_job_run_staus`, `/get_job_run_staus`)
- [x] Frontend: EvalStudio component with tabs, evaluation list, suite management
- [x] Frontend: ConnectionTest component for connection testing (merged into ModelRegistry as 4th "Connections" tab)
- [x] Frontend: Question type selection (Accuracy, Toxicity, Bias)
- [x] Bulk upload for direct Q/A evaluation
- [ ] Hallucination metric (patent-specified but not in current metrics)
- [ ] Faithfulness metric (patent-specified but not in current metrics)
- [ ] Custom metric configuration via UI
- [x] Evaluation comparison (side-by-side) — `EvaluationComparisonService` (`services/evaluation_comparison_service.py`) with `/evaluation/compare{,/save,/list,/get,/delete,/summary}` REST endpoints; per-metric + per-item regression classification with threshold + `lower_is_better` inversion (iter 71, 2026-04-30)
- [ ] Real-time evaluation progress tracking

## Domain Model (DDD)
- **Bounded Context**: Evaluation Management
- **Aggregates**:
  - `Evaluation` (evaluation_id, evaluation_name, connection, question_set_id, metrics_type, results[])
  - `EvaluationSuite` (suite_id, suite_name, evaluations[], suite_results[], count)
- **Entities**:
  - `EvaluationRun` (run_id, timestamp, scores{}, connection)
  - `Connection` (name, channel_id, authorization, url)
  - `QuestionSet` (question_set_id, collection_id)
- **Value Objects**:
  - `MetricScore` (metric_name, score: 0-1, reason)
  - `EvaluationType` (enum: Accuracy, Toxicity, Bias)
  - `RunTimestamp` (response_timestamp, run_time)
- **Domain Events**:
  - `EvaluationCreated`, `EvaluationDeleted`
  - `EvaluationRunStarted`, `EvaluationRunCompleted`
  - `SuiteCreated`, `SuiteExecuted`
  - `MetricThresholdBreached`

## Consequences
**Benefits:**
- Multi-dimensional metrics provide comprehensive RAG system assessment
- Suite grouping enables batch evaluation of related scenarios
- Result accumulation per evaluation enables trend tracking over time
- Support for multiple connections enables cross-system comparison
- DeepEval integration provides industry-standard evaluation metrics

**Tradeoffs:**
- In-memory `task_store` is lost on server restart (no persistent job queue)
- Connection list is hardcoded in the API (`["wex", "aisera", "pnp", "cx"]`)
- No real-time progress indicator beyond task status polling
- Evaluation results are stored as nested arrays in MongoDB, which can grow unboundedly
- No configurable metric thresholds for pass/fail determination

## Technical Details
- **Evaluation Execution**: `services/evaluation_service.py` — `EvaluationService.run_evaluation(params)` runs in background via `submit_task()`
- **Suite Execution**: `services/suite_service.py` — `SuiteService.run_suite(suite_id)` runs evaluations concurrently with `ThreadPoolExecutor(max_workers=4)`
- **Metrics Endpoint**: Databricks serving endpoint `deepeval_metrics/invocations` (called by `EvaluationService._score_model()`)
- **Connection Testing**: Direct HTTP POST to connection API with channel-based authentication
- **Task Tracking**: In-memory `task_store` dict with states RUNNING/SUCCESS/FAILED, polled by frontend via status endpoints
- **Result Storage**: MongoDB `eval_collection` with `result` array (append per run via `$slice: -1` for latest)
- **Suite Storage**: MongoDB `suite_collection` with `suite_result` array and `count` field
- **Frontend State**: Redux `EvalStudioSlice` managing evaluation list, suite list, connections, question sets, and topic lists

## Delivery — 2026-04-30 (Evaluation comparison)

**What shipped (iter 71):**
- `services/evaluation_comparison_service.py` — `EvaluationComparisonService` with pure helpers `default_diff_metrics`, `default_diff_results`, `default_summarize_comparison` plus six service methods: `compare`, `compare_and_save`, `list_comparisons`, `get_comparison`, `delete_comparison`, `summarize`.
- Status constants exported: `REGRESSION`, `IMPROVEMENT`, `STABLE`, `MISSING` — closed taxonomy evaluated at service boundary.
- Six REST endpoints under `/evaluation/compare/*` (root, `/save`, `/list`, `/get`, `/delete`, `/summary`) — `ValueError → HTTP 400`, `/get` returns `404` when id unknown.
- Persisted collection `evaluation_comparisons` — one document per saved diff, UUID4 `comparison_id`, ISO-Z `created_at`, optional `note` + `created_by` trimmed/nulled.
- 74 unit tests (`tests/test_evaluation_comparison.py`) covering constants, pure helpers, service methods, filter + limit clamping, not-found tolerance — 0.13 s suite, all pass under `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`.

**Design rationale:**
- **Normalised input shape over loading from `eval_collection` directly** — callers (frontend, CI gate) convert once; service + tests never touch Mongo evaluation storage. Keeps the pure helpers exercisable without DB fixtures.
- **Per-metric + per-item diff returned in one call** — frontend renders both aggregate metric table and per-row comparison from a single payload; no round-trip chattiness.
- **`threshold` defaults to 0.05** — matches iter 63's regression_service convention so operators don't need to juggle two mental models. Callers can override per-comparison.
- **`lower_is_better` set supports toxicity/bias/faithfulness-error** — same metric name (e.g. "toxicity") gets inverted classification without forking the function. String normalised lowercase, deduped, blanks dropped.
- **`worst_status` per-item escalation (regression > missing > improvement > stable)** — lets UI color-code rows at a glance without re-aggregating each item's metric list.
- **`presence` field (both/base_only/candidate_only)** — tracks which Q/A pairs were added/removed/kept between runs. Items present only on one side get `worst_status=missing` so they surface in attention but don't trip the overall-pass gate as regressions.
- **`overall_pass` = no metric regressions AND no per-item regressions** — strict: partial wins don't pass the gate. CI gates can wire directly to this boolean.
- **`delete_comparison` returns `skipped_reason=not_found` instead of raising** — idempotent cleanup semantics match iter 70 rate-limit policy delete.
- **`list_comparisons` sorts desc by `created_at` and clamps limit 1..500** — bounded memory on the UI side, recent work first.
- **`summarize` aggregates `regressed_metric_counts` dict** — flags which metrics regress repeatedly across comparisons, feeding into a "chronic regressions" dashboard signal.
- **`compare_and_save` returns the full saved doc** — caller doesn't need a follow-up `get_comparison` round trip to render the result after save.
- **`_coerce_*` helpers reject invalid thresholds/match_keys eagerly** — ValueError surfaces at the endpoint boundary as HTTP 400 with the specific field name.
- **Stdlib-only (datetime, uuid, typing)** — module imports safely even when optional dependencies like `databricks_langchain` are absent, matching the pattern from iters 62-70.
