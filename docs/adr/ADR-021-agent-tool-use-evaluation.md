# ADR-021: Agent and Tool-Use Evaluation

## Status
Implemented — Phase 1 + Phase 2 + Phase 3 (2026-04-28, session recording/replay completes the deferred Phase 3 item). Phase 1: tool correctness and task completion metrics, agent evaluation strip on the trace viewer, persistent `agent_eval_results` collection. Phase 2: per-TOOL-span judge verdict overlay in the span details panel, and an Agent Evaluation summary card on the monitoring dashboard that aggregates `agent_eval_results` over a rolling window (mean score, hallucination rate, redundancy rate, task sub-score means). Phase 3: (a) multi-step reasoning quality metric (coherence, no-circular-reasoning, minimal-steps, goal-directedness sub-scores + circular/unnecessary step indices + missed-shortcuts list), (b) LangChain / LangSmith / LangGraph / OpenInference (OTLP) trace upload with structural format auto-detection on `POST /traces/import-upload`, and (c) agent session recording & replay — reviewers can bookmark any imported trace as a review session and step through the frozen span order with per-step verdicts (correct / incorrect / ambiguous / flagged) and free-text notes persisted in a separate `agent_sessions` collection. Trace ingestion (`imported_traces`) was already in place from ADR-015.

## Context

SEAL is a unified evaluation orchestration platform that integrates specialized tools under one umbrella for SMEs and developers. This ADR describes adding agent trace ingestion and wiring existing metrics from DeepEval/Ragas into SEAL's visual UX -- becoming the single pane of glass for agent evaluation regardless of which framework built the agent.

SEAL currently evaluates static Q/A pairs. Agent-based architectures (LangGraph, CrewAI, AutoGen, OpenAI Agents) are the dominant deployment pattern, and the metrics for evaluating them already exist in DeepEval and Ragas.

DeepEval v3.9.5 (Dec 2025) introduced task completion and tool correctness metrics. LangSmith provides full agent trace visualization. Ragas v0.4.x added tool call accuracy and F1 metrics. This is the fastest-growing evaluation category.

**Industry precedent:**
- DeepEval: task completion metric (goal completion, intermediate step correctness, error recovery, procedural accuracy) and tool correctness metric (correct usage, argument formatting, avoiding hallucinated tools)
- LangSmith: full agent trace visualization with step-by-step execution views
- Ragas: tool call accuracy and tool call F1 metrics via collections API
- Arize Phoenix: span-level evaluation for fine-grained agent pipeline analysis

**Research precedent (2025-2026):**
- IntellAgent (2501.11067): multi-agent evaluation with dynamic scenario generation
- TapeAgents (2412.08445): structured log "tapes" for agent debugging and replay
- AgentCompass (2509.14647): production monitoring of agentic workflows
- Tool Receipts (2603.10060): verifiable proof of tool execution
- FuncBenchGen (2509.26553): contamination-free function calling benchmarks
- CONFETTI (2506.01859): multi-turn function calling evaluation
- RewardHackingAgents (2603.11337): detecting metric gaming by agents

## Decision

Implement agent and tool-use evaluation as a new evaluation mode in SEAL:

1. **Trace ingestion**: Accept agent execution traces in a structured format (sequence of steps, each with: step type, input, output, tool called, tool arguments, tool result, latency). Support common trace formats (OpenTelemetry/OpenInference, LangChain callbacks, custom JSON).

2. **Task completion metric**: Evaluate whether the agent completed its intended goal. Assess intermediate step correctness, error recovery, and procedural accuracy. Score on a 0-1 scale with detailed per-step annotations.

3. **Tool correctness metric**: Evaluate whether tools were invoked correctly (right tool, right arguments, right order), meaningfully (not redundant), and only when needed. Detect hallucinated tool calls (calling tools that do not exist or with fabricated arguments).

4. **Multi-step reasoning evaluation**: Assess the quality of the agent's reasoning chain across steps. Detect circular reasoning, unnecessary steps, and missed shortcuts.

5. **Agent session recording**: Record and replay agent sessions for evaluation. Enable annotators to review agent behavior step-by-step and provide feedback.

6. **Integration with existing features**: Agent evaluation results integrate with the monitoring dashboard (drift detection on agent metrics), simulation module (baseline agent behavior), and model comparison (compare agent performance across models).

## Consequences

**Benefits:**
- Enables evaluation of the fastest-growing category of LLM applications
- Trace-based evaluation provides detailed per-step analysis for debugging
- Agent session recording enables human review and annotation workflows
- Integrates with existing SEAL monitoring and simulation infrastructure

**Tradeoffs:**
- Requires a new data model for traces and agent sessions (more complex than Q/A pairs)
- Trace ingestion must support multiple formats, increasing integration complexity
- Task completion evaluation requires defining the "intended goal" per test case
- Agent evaluation is computationally expensive (multiple LLM calls for judge evaluation per step)

## Implementation Notes

**Phase 1 (2 sprints):**
- Define trace data model (steps, tools, arguments, results)
- Implement trace ingestion API (JSON format, OpenTelemetry compatible)
- Add agent evaluation tab in Evaluation Studio
- Implement tool correctness metric using DeepEval's tool_correctness

**Phase 2 (1.5 sprints):**
- Implement task completion metric
- Add agent trace visualization (step-by-step view with tool call details)
- Integrate agent metrics into monitoring dashboard

**Phase 3 (1 sprint):**
- Add agent session recording and replay
- Implement multi-step reasoning evaluation
- Support LangChain/LangGraph trace format auto-detection

## Delivery — 2026-04-28 (Phase 1)

### What shipped
- **Backend**
  - `LLMJudgeService.score_tool_correctness(trace, allowed_tools=None, model=None)` — combined programmatic + judge pass. Walks the trace's TOOL-typed spans (plus name-prefix heuristics for `tool_` / `retrie` / `call_` style spans), computes `hallucinated` (when `allowed_tools` is set and the called name is not listed) and `redundant` (duplicate input within the same trace) flags, then asks the judge for per-call correctness + overall score. Falls back to programmatic-only scoring if the judge errors.
  - `LLMJudgeService.score_task_completion(trace, expected_outcome=None, model=None)` — summarises non-LLM/non-embedding steps into a compact trace log and asks the judge for four sub-scores (goal_completion, intermediate_step_correctness, error_recovery, procedural_accuracy) plus missed/unnecessary-step lists.
  - `LLMJudgeService.list_agent_eval_results(trace_id, metric, limit)` — returns persisted runs from the new `agent_eval_results` collection for history views.
  - REST: `POST /agent-eval/tool-correctness`, `POST /agent-eval/task-completion`, `GET /agent-eval/results` (all under the existing `LLMJudgeService` dependency).
- **Frontend**
  - `JudgeSlice` adds `scoreToolCorrectness`, `scoreTaskCompletion`, `fetchAgentEvalResults` thunks plus running-state flags and a per-trace result cache. New `clearAgentEvalResults` action.
  - `TraceViewerPanel.jsx` gets an `AgentEvalStrip` row immediately below the trace summary header: two action buttons ("Score tool correctness", "Score task completion"), an Options collapse with `allowed_tools` and `expected_outcome` inputs, and inline `ScorePill`s that show the score + quick stats ("3/5 ok, 1 hallucinated", "goal 0.75"). Switching traces clears stale scores so the strip never shows a number attached to the wrong trace.

### Design rationale
- **Why combine programmatic + judge scoring for tool correctness (not one or the other)**: hallucination checks against `allowed_tools` and duplicate-input detection are cheap, deterministic, and catch the worst failure modes reliably. The judge pass adds semantic assessment (was this the *right* tool for the user's intent? were the arguments sensible?) that a programmatic check can't do. Running both and surfacing programmatic flags even inside the judge's `per_call` means the UI can show "the judge said this was fine, but programmatic caught it as redundant" — a useful contradiction.
- **Why `agent_eval_results` is a new collection (not `llm_judge_results`)**: judge results are free-form `{score, reason}` against a criterion; agent results are structured (`per_call`, `hallucinated_calls`, `goal_completion` sub-score). Putting them in the same collection would force a weak schema and break every aggregate query over the old shape.
- **Why task completion summarises non-LLM steps only**: the final response already captures the LLM output; feeding every CHAT_MODEL/LLM/EMBEDDING span into the prompt would push the context past 8K tokens on medium traces without adding information the judge doesn't already have from `response`. TOOL/CHAIN/RETRIEVER spans are what the judge actually needs to reason about procedural accuracy.
- **Why the UI lives on `TraceViewerPanel` rather than a new "Agent Eval" tab**: agent evaluation is always *about* a specific trace. Putting the buttons beside the span tree means the user can score, inspect the flagged span, and re-score with different `allowed_tools` without navigating away. A separate tab would force a trace-picker and duplicate functionality.
- **Why `allowed_tools` is optional and empty-by-default**: many imported traces come from agents whose tool inventory isn't declared in the trace. Forcing the user to enumerate tools before scoring would block the common "I just want to see if this looks right" path. When omitted, the hallucination flag is skipped (not defaulted to true), so absence is treated as "unknown" rather than "invalid".
- **Why programmatic-fallback instead of hard-failing when the judge errors**: the Databricks serving endpoint occasionally rate-limits or times out; returning *no* score on transient failures would hide the hallucination signal we *can* compute deterministically. Fallback makes the button always produce something actionable, and the `reason` field surfaces the judge error so the user knows the scores are partial.

## Delivery — 2026-04-28 (Phase 2)

### What shipped
- **Backend**
  - `LLMJudgeService.aggregate_agent_eval(window_days)` — scans `agent_eval_results` for the rolling window and returns `{tool_correctness, task_completion}` blocks. Tool block: `runs`, `mean_score`, `total_calls`, `correct_calls`, `hallucinated_calls`, `redundant_calls`, `hallucination_rate`, `redundancy_rate`, `traces_with_hallucination`, `traces_with_hallucination_rate`. Task block: `runs`, `mean_score`, and the four sub-score means (`goal_completion`, `intermediate_step_correctness`, `error_recovery`, `procedural_accuracy`). Returns `None` blocks when the window has no matching runs so the UI can render a "no evaluations yet" hint instead of misleading zeros.
  - REST: `GET /agent-eval/summary?window_days=N` (clamped to 1..90).
- **Frontend**
  - `JudgeSlice.fetchAgentEvalSummary({windowDays})` thunk + `agentEvalSummary` / `agentEvalSummaryLoading` state; refetched on window change and on the monitoring refresh button.
  - `MonitoringDashboard.jsx` — new "Agent Evaluation (ADR-021)" Paper between the subsystem health strip and the evaluation selector. Window dropdown (24h / 7d / 30d / 90d). Two summary cards (tool correctness / task completion) with mean score hero, run count chip, and a stats column showing call ratios, hallucination/redundancy percentages, and task sub-score means. When the window is empty, renders a helper pointing the user to the trace viewer buttons.
  - `TraceViewerPanel.jsx` — `buildToolCallIndex(rawSpans)` computes `span_id → tool-call-index` using the same TOOL + `tool_/retrie/call_` heuristic as the backend `_extract_tool_calls`, so the order matches. `SpanDetails` now accepts `toolCallIndex`, pulls `toolCorrectnessResult.per_call[idx]` for the selected span, and renders a `ToolCallVerdict` Paper in the span header showing the label (OK / HALLUCINATED / REDUNDANT / WRONG TOOL / BAD ARGS), a "programmatic" chip when the flag came from the deterministic pass, and the judge's reason text.

### Design rationale
- **Why the monitoring panel is eval-independent (above the "Select evaluation" gate)**: agent eval rows are trace-keyed, not evaluation-keyed. Scoring the same trace twice with different `allowed_tools` produces two rows that don't belong to any single evaluation. Putting the summary above the selector lets the user see agent behaviour across the whole platform without having to pick an evaluation first — and also surfaces the "0 runs" state, which is the most common state early on and should be explicit, not implicit.
- **Why the window is a dropdown (1/7/30/90d), not a free TextField like drift sensitivity**: aggregate queries over `agent_eval_results` are cheap but not free, and arbitrary windows encourage stale-data traps ("why is this showing last year's run?"). Quantised presets match the cadence at which the team actually looks at agent behaviour (daily / weekly / monthly / quarterly) and keep the backend query selective.
- **Why `hallucination_rate` is *per call* but `traces_with_hallucination` is *per run***: one trace with ten correct calls and one hallucinated call should surface differently from ten traces each with one hallucination. Per-call rates answer "how often do tools go wrong"; per-trace counts answer "how often does the *agent* go off-script". The card shows both because the right one depends on whether the user is debugging tool descriptions or prompt design.
- **Why the tool-call index is rebuilt client-side instead of shipped with the score**: the server already returns `per_call` in invocation order. Embedding span_ids on each per_call entry would couple the judge prompt shape to MLflow internals and break replay of historical results after span_id schema changes. Rebuilding the mapping from the current trace on the client keeps the persisted result schema simple and makes the overlay work for older rows without a migration.
- **Why the verdict label is a short enum (OK / HALLUCINATED / REDUNDANT / WRONG TOOL / BAD ARGS) not the full reason**: the span detail panel is already dense with input/output/attributes. A one-word label + color is a scannable anchor — users who want detail expand the reason caption below. Reason-only was the first cut and forced users to read a sentence per span just to figure out which tool calls were problematic.
- **Why the "programmatic" chip appears even when the judge agrees**: the judge's verdict can line up with the programmatic flag, but the signals were computed independently. Showing the chip tells the user "this would have been flagged even if the judge was unavailable", which matters when debugging why a run was rejected — the judge being right isn't the same as the judge being necessary.

## Delivery — 2026-04-28 (Phase 3 — multi-step reasoning quality)

### What shipped
- **Backend**
  - `LLMJudgeService.score_reasoning_quality(trace, model=None, persist=True)` — builds a compact step log that *keeps* CHAT_MODEL / LLM / CHAIN / TOOL / RETRIEVER spans (unlike task-completion, which drops LLM spans) and filters only EMBEDDING / PARSER noise. Asks the judge for four sub-scores — `coherence`, `no_circular_reasoning`, `minimal_steps`, `goal_directedness` — plus an overall `score`, `reason`, and three structured lists: `circular_steps` (indices of steps that revisit earlier state), `unnecessary_steps` (indices that don't move the goal forward), and `missed_shortcuts` (free-text descriptions of paths the agent overlooked). Persists to `agent_eval_results` with `metric="reasoning_quality"` so it lands alongside the other two agent metrics without schema conflict.
  - `aggregate_agent_eval(window_days)` extended with a third `reasoning_quality` block: `runs`, `mean_score`, `mean_coherence`, `mean_no_circular_reasoning`, `mean_minimal_steps`, `mean_goal_directedness`, and `traces_with_circular_reasoning` (count of runs where `circular_steps` was non-empty).
  - REST: `POST /agent-eval/reasoning-quality` accepting `{trace_id, model?, persist?}`.
- **Frontend**
  - `JudgeSlice.scoreReasoningQuality({traceId, model, persist})` thunk with the 120s judge timeout, `reasoningQualityResult` / `reasoningQualityRunning` state, matching extraReducers, and `clearAgentEvalResults` now also clears reasoning state on trace switch.
  - `TraceViewerPanel.jsx` — a third "Score reasoning" button on the `AgentEvalStrip`, and a purple-accented `ScorePill` (`#7c3aed`) that shows the overall score plus a subtitle stat — "2 circular / 1 unnecessary" when issues exist, or "N steps" when clean. Below the pill, the judge's reason caption is followed by a `missed_shortcuts` appendix when non-empty, rendered as a bulleted list so the user can scan for hints without expanding.
  - `MonitoringDashboard.jsx` — third Paper card in the Agent Evaluation section (border `#7c3aed` to match the pill). Renders the mean score hero, runs-count chip, four sub-score rows (Coherence / No circular reasoning / Minimal steps / Goal directedness), and a "Traces w/ circular reasoning" row that switches to `error.main` when > 0. The empty-state helper now mentions "Score reasoning" alongside the other two buttons.

### Design rationale
- **Why reasoning quality is a separate method, not a flag on task completion**: the two metrics answer different questions. Task completion asks "did the agent finish?" — it's a binary-ish outcome check that cares about the final response matching the goal. Reasoning quality asks "was the path the agent took sensible?" — a run can fail task completion but have flawless reasoning (the tools were broken), and a run can pass task completion with terrible reasoning (it stumbled into the answer after six wrong turns). Forcing them into one call would either inflate the prompt to ask both at once (and degrade both scores) or overload one metric's verdict with the other's concerns. Persisting them under distinct `metric` values also means the monitoring aggregate queries stay cleanly separable.
- **Why LLM spans stay in the reasoning-quality prompt (unlike task-completion)**: reasoning quality is *literally* about evaluating the thinking steps — dropping CHAT_MODEL / LLM spans would delete exactly the content the judge needs to assess coherence and goal-directedness. Task-completion can afford to drop them because the final `response` field captures the LLM's output; reasoning evaluation can't, because the intermediate LLM outputs are what branch the path. EMBEDDING and PARSER spans still get filtered because they're mechanical and contribute no planning signal.
- **Why four sub-scores (coherence, no_circular_reasoning, minimal_steps, goal_directedness) and not one blob**: a single "reasoning quality: 0.62" tells the user they have a problem but not where to look. The four we picked each point at a distinct failure mode and a distinct fix — **coherence** debugs prompt structure ("do the steps reference each other consistently?"), **no_circular_reasoning** debugs state tracking ("is the agent forgetting what it already tried?"), **minimal_steps** debugs tool descriptions ("is the agent retrying because tool docs are unclear?"), and **goal_directedness** debugs planner logic ("is the agent getting distracted?"). Five or more sub-scores start overlapping; three collapses one of these axes.
- **Why `missed_shortcuts` is a free-text list rather than structured**: the shortcut space is unbounded and domain-specific — for a research agent it might be "could have used the index", for a GTM agent "could have used the cached account summary", for a codegen agent "could have grepped first". Forcing a schema would require enumerating every possible shortcut ahead of time, which isn't possible; having the judge describe them in prose lets the user spot patterns across runs even when the shortcut taxonomy is still forming. The two other lists (`circular_steps` / `unnecessary_steps`) *are* structured because they're indices into the step array — there's a concrete object they point at.
- **Why the reasoning button is unconditional (no `allowed_tools` / `expected_outcome` equivalent)**: reasoning quality is an intrinsic property of the trace — the steps either make sense or they don't. Adding an options panel would imply "tell me what 'good reasoning' means for this trace", which is exactly what we're paying the judge to decide. A user who has a rubric-shaped preference can encode it in their trace annotations or run a separate eval; the button's job is to return the generic judgment fast.
- **Why `traces_with_circular_reasoning` is a count, not a rate**: circular reasoning is binary per trace (either the agent looped or it didn't), so a rate would divide by runs and mislead when `runs=1`. A raw count paints an honest "in the last 30 days, 4 of your 12 runs loop" picture; the user can compute the ratio themselves if they want one. Turning the row red when > 0 is the real alert — any circular trace warrants attention.

## Delivery — 2026-04-28 (Phase 3 — LangChain/LangGraph/OpenInference auto-detection)

### What shipped
- **Backend**
  - `TraceImportService.detect_trace_format(payload)` — structural sniffer returning `"langchain"` | `"openinference"` | `"mlflow"` | `"unknown"`. Detection is based on shape (presence of `run_type` anywhere in a sampled run tree → LangChain/LangSmith; `attributes["openinference.span.kind"]` or OTLP `resourceSpans` wrappers → OpenInference; SEAL-shaped `{trace_id, spans[*].span_type}` → MLflow), not filename or Content-Type.
  - `TraceImportService.import_uploaded_traces(params)` — accepts a raw uploaded JSON payload, runs detection (or honours a `format` override), converts to SEAL's span schema, and persists to `imported_traces` with `source_format` tag so downstream queries can filter by origin.
  - `TraceImportService._convert_langchain_payload(payload)` — flattens nested `child_runs`, groups by `trace_id` (or walks parent chains to find the root when no trace_id is present), maps `run_type` → `CHAT_MODEL`/`LLM`/`CHAIN`/`TOOL`/`RETRIEVER`/`PARSER`/`PROMPT`/`EMBEDDING`/`AGENT`, parses ISO-8601 `start_time`/`end_time` into nanoseconds, lifts `extra.invocation_params.model_name` into `model_name`, and preserves **LangGraph metadata** (`langgraph_node`, `langgraph_triggers`, `thread_id`) as first-class span attributes so the reasoning judge can reason about graph topology.
  - `TraceImportService._convert_openinference_payload(payload)` — handles both flat `{spans: [...]}` lists and OTLP `resourceSpans[*].scopeSpans[*].spans` nesting; normalises attributes regardless of whether they arrive as a plain dict or the OTLP `[{key, value: {stringValue|intValue|...}}]` list shape; extracts `input.value`/`output.value` and `llm.model_name`.
  - `TraceImportService._normalise_mlflow_payload(payload)` — pass-through guard for users re-importing a previously-exported SEAL trace blob (list, or `{traces: [...]}` wrapper).
  - REST: `POST /traces/import-upload` (commits) and `POST /traces/detect-format` (dry-run preview — the UI uses this to show the detected format chip before the user clicks Import).
- **Frontend**
  - `TraceSlice.detectTraceFormat(payload)` + `importUploadedTraces({payload, importName, format})` thunks; new `detectedFormat` / `detecting` state; `clearDetectedFormat` reducer.
  - `TraceBrowser.jsx` — new "Upload trace file" card on the Search & Import tab between the Databricks search card and the results card. File picker accepts `.json`, parses in-browser, calls `detectTraceFormat` as soon as the file is loaded, surfaces a chip (`Detected: langchain` / `openinference` / `mlflow` / `Unknown format`), then enables the "Import uploaded" button only when detection succeeded. Import name defaults to the filename sans extension. On success, the state is cleared so the user can upload a second file without a page refresh.

### Design rationale
- **Why detection is structural, not by filename / Content-Type**: users rename exports (`trace.json`, `run.json`, `export.json`) and frameworks use overlapping shapes. A filename-based dispatch would misroute LangSmith exports that someone saved as `traces.json`, and a header-based one would fail for copy-pasted payloads through `/traces/detect-format`. Sniffing for `run_type` / `openinference.span.kind` / SEAL's `spans[*].span_type` is cheap (up to 5 top-level candidates plus a 3-level deep walk for nested `child_runs`) and makes the behaviour explainable — the same payload always routes the same way regardless of transport.
- **Why auto-detection is exposed as a dry-run endpoint instead of only inside import**: showing the detected format chip *before* the user clicks Import lets them catch "oh, I grabbed the wrong file" upfront, instead of discovering post-import that their OpenInference spans got silently coerced into the wrong span types. It also gives us a UI affordance to tell the user *why* an upload is refusing to import (the "Unknown format" chip → the button stays disabled), which is better than a post-submit error toast.
- **Why LangChain runs are flattened with depth-first walk rather than stored as a tree**: SEAL's span schema (and every downstream consumer — tool-correctness scoring, reasoning-quality extraction, monitoring aggregate) expects a flat `spans[]` list with `parent_id` links. Keeping the tree in the doc would force a recursive walk on every scoring pass and break the `buildToolCallIndex` client-side logic that assumes flat invocation order. Flattening once at import time is idempotent and matches how MLflow ships traces.
- **Why LangGraph metadata is lifted into top-level span attributes, not left inside `extra.metadata`**: the multi-step reasoning judge needs graph-node visibility ("agent looped between the `retriever` and `planner` nodes") but reading deep into `extra.metadata.langgraph_node` would couple the prompt template to LangChain's internal extra-field layout, which shifts across versions. Promoting `langgraph_node`/`langgraph_triggers`/`thread_id` to first-class attrs gives the judge a stable key to reference and survives LangChain structural churn.
- **Why OTLP-list and dict attribute shapes are both handled, with the same normaliser**: OpenInference emits plain-dict attributes when serialised through LangSmith's SDK, but OTLP-list-of-{key,value} when exported via the OpenTelemetry collector. Forcing users to pre-normalise would turn every upload into "but first run `otlp2dict.py`". One small helper (`_oi_attrs_to_dict`) lets us accept both with zero user friction, and returns the same downstream shape regardless of which path was taken.
- **Why the upload card lives on the existing Search & Import tab rather than a new tab**: uploads and Databricks imports are the same user intent ("get some traces into SEAL so I can evaluate them") — splitting them across tabs forces the user to learn a distinction that doesn't matter to their workflow. Keeping them on the same tab makes the source choice a one-scroll decision, and both paths dispatch through the same `lastImportResult` flow + `fetchImports()` refresh, so the "Imports" tab updates identically regardless of origin.
- **Why the format override stays in the API but the UI never sends it for auto-detected cases**: almost every upload should auto-detect correctly; the override exists for edge cases (an export that happens to have both `run_type` and `openinference.span.kind` tags — rare but possible if someone wraps LangSmith runs in an OTel span). Hiding the override from the default UI keeps the happy path single-click; exposing it via the API means someone scripting a batch import can force `format=langchain` if they know better than the sniffer.

## Delivery — 2026-04-28 (Phase 3 — agent session recording & replay)

### What shipped
- **Backend**
  - New MongoDB collection `agent_sessions` (separate from `imported_traces`) with documents of shape `{session_id, trace_id, session_name, notes, step_order[], annotations{<span_id>: {note, verdict, annotated_at, annotated_by}}, status, created_at, created_by, updated_at}`.
  - `TraceImportService.mark_trace_as_session(trace_id, session_name, notes, user_name)` — resolves the trace, freezes the current span order into `step_order` at mark time (so replay is deterministic even if the trace is later re-imported), and writes an `in_review` session doc.
  - `TraceImportService.list_agent_sessions()` — returns sessions with server-computed `total_steps` and `annotated_steps` so list views can render progress bars without a second fetch; strips the heavy `annotations` map from the list response.
  - `TraceImportService.get_agent_session(session_id)` — hydrates the session with its full `trace` doc for replay.
  - `TraceImportService.annotate_session_step(session_id, span_id, note, verdict, user_name)` — upserts a single per-step annotation with verdict validation against `{correct, incorrect, ambiguous, flagged}` (nullable) so a crash mid-review never wipes earlier work.
  - `TraceImportService.update_session_status(session_id, status, user_name)` — validates against `{in_review, complete, abandoned}`.
  - `TraceImportService.delete_agent_session(session_id)` — deletes the marker only; the underlying trace is untouched.
  - REST: `POST /agent-sessions/mark`, `GET /agent-sessions`, `GET /agent-sessions/{session_id}`, `POST /agent-sessions/{session_id}/annotate`, `POST /agent-sessions/{session_id}/status`, `DELETE /agent-sessions/{session_id}` — all attributing authorship from the `x-forwarded-preferred-username` header.
- **Frontend**
  - New `SessionSlice` (`frontend/src/Redux/Slice/SessionSlice.js`) with six thunks (`markTraceAsSession`, `fetchAgentSessions`, `fetchSessionDetail`, `annotateSessionStep`, `updateSessionStatus`, `deleteAgentSession`) and optimistic annotation merging so the replay UI updates instantly without a re-fetch of the full session.
  - New `SessionReplayPanel.jsx` (`frontend/src/Components/Monitoring/SessionReplayPanel.jsx`) — step-by-step replay with a left step navigator (verdict checkmarks color-coded), transport controls (Prev / Play / Next with autoplay at 1.2 s/step that stops at the end), per-step span summary (inputs/outputs truncated to 2000 chars), and an annotation form with verdict chips + notes TextField + Save / Save & Next buttons. Keyboard shortcuts: ←/→ navigate, 1-4 pick verdict, guarded against input/textarea/contentEditable targets so typing in notes doesn't fire verdict hotkeys.
  - `TraceViewerPanel.jsx` — new optional `onMarkSession` prop on the summary header renders a "Mark as session" button (MUI tooltip + BookmarkAddIcon) so reviewers can bookmark any imported trace straight from its detail view.
  - `TraceBrowser.jsx` — new "Sessions (N)" tab alongside Search & Import / Imports / Evaluations. Table columns: Session / Trace / Status / Progress (annotated / total with progress bar) / Created by / Created at / Actions (Open replay + Delete). Mark-session dialog collects session name + notes; on success the replay opens automatically so the reviewer lands on step 1.
  - Redux store wired: `sessions: sessionSlice` reducer key in `frontend/src/Redux/Store/index.js`.

### Design rationale
- **Why a separate `agent_sessions` collection, not embedded fields on `imported_traces`**: multiple reviewers can mark the same trace as separate sessions with independent verdict streams, and re-importing a trace (same `trace_id`) shouldn't wipe human review work. Embedding would collapse attribution (who annotated what?) into a single mutable blob and force us to merge-on-write every time the upstream trace changes. Separate collection keeps the trace schema read-only from the human-review side and lets list queries filter by `created_by` without parsing nested trace docs.
- **Why `step_order` is frozen at mark time, not computed live from the trace**: the underlying trace may be re-imported, have spans dropped during re-parse, or change ordering when the upstream ingestion pipeline is tweaked — any of which would silently shuffle the reviewer's place in the replay. Capturing the ordered list of `span_id`s at mark time gives replay a deterministic spine. If the trace is re-imported with fewer spans, the missing ones render as plain IDs in the navigator instead of silently disappearing, which makes the drift visible instead of destructive.
- **Why verdicts are a small fixed enum (correct / incorrect / ambiguous / flagged), not free-form**: the monitoring aggregate needs to count verdicts across sessions (e.g. "12% of reviewed steps flagged this week") — free-form text makes that impossible without a secondary classifier. Four values is the smallest set that covers (a) "step is right", (b) "step is wrong", (c) "I can't tell", (d) "something about this step is suspicious but it's not clearly right/wrong". Adding a fifth ("partially correct") tempts reviewers to default to it, which dilutes the signal; three drops either the ambiguity or flag axis, both of which are useful in distinct failure modes.
- **Why notes are free-text alongside the verdict, not either-or**: the verdict gives us the aggregate signal; the note is where the reviewer writes down *why* — which is what a second reviewer or a future debugger actually reads. Forcing one or the other would either strand the rationale (verdict-only) or lose the sortable signal (notes-only). Keeping both means `annotated_steps` can be computed on the presence of either (`verdict || note`), so a reviewer who only writes context still moves the progress bar.
- **Why keyboard shortcuts (←/→, 1-4) live on replay and not the trace viewer**: the trace viewer is an exploratory tool — the reviewer clicks around, expands nodes, scrolls to interesting spans. Keyboard shortcuts would fight with MUI's own focus semantics on the trace tree. Replay is a *sequential* workflow where the reviewer is going to do the same action dozens of times in a row; shaving one hand-to-mouse trip per step compounds fast. The input guard (`tag === "input" || "textarea" || isContentEditable`) is essential because typing "1" in the notes field would otherwise silently mark the step incorrect.
- **Why autoplay stops at the end instead of looping**: a replay that silently wraps would quietly overwrite the reviewer's place if they looked away; stopping forces an explicit re-start and makes "I finished" visible. The 1.2 s/step cadence is slow enough to read short inputs/outputs but fast enough that playing the whole session feels like an actual replay rather than a slideshow. We could add a speed control later, but `1200ms` is a good one-size-fits-most — any faster and you lose track of which step you're on, any slower and autoplay loses its value over plain Next-spamming.
- **Why annotation progress is computed server-side in `list_agent_sessions` but `step_order` still ships on the list**: the session list is the index view — it needs progress bars to show at-a-glance completion, which means knowing `annotated_steps / total_steps`. Computing that client-side would either force every list row to fetch the full session (wasteful) or ship the entire `annotations` map in the list payload (heavy). Returning pre-computed counts keeps the list small and fast, while `step_order` stays because it's lightweight and lets the replay open instantly without waiting for the detail fetch to determine total step count.
- **Why "Mark as session" lives on the trace viewer header, not as a row action in the trace list**: the reviewer's decision to turn a trace into a session is made *after* they've opened and inspected it — the trace list is a navigational surface, not an evaluative one. Putting the button on the detail header follows the natural flow ("I'm reading this trace → this one's worth a deep review → mark it"). A list-level button would encourage marking-before-reading, which produces junk session titles and wastes review slots. The BookmarkAdd icon is a strong visual cue that the action is creating a new object, distinct from the viewer's read-only badges.
- **Why `updated_at` is touched on annotation write but not on status read**: `updated_at` is a "last active" signal used for sorting the session list; a reviewer who just opens the replay to look isn't actively working yet, so touching `updated_at` on read would make idle sessions appear fresh and push actually-in-progress ones down. Writing `updated_at` on annotate/status-change only means the sort reflects real activity, not browsing.
