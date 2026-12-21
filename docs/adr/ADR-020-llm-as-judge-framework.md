# ADR-020: LLM-as-Judge Evaluation Framework

## Status
Accepted — Phase 1, Phase 2, pairwise + self-consistency reliability (Decisions #5 and #6) delivered 2026-04-27. Judge-vs-judge inter-annotator agreement (Decision #6 extension) and judge prompt versioning / A/B testing (Phase 3) delivered 2026-04-28. All planned phases complete.

## Context

SEAL is a unified evaluation orchestration platform that integrates specialized tools (DeepEval, Ragas, etc.) under one umbrella for SMEs and developers. This ADR describes surfacing DeepEval's existing LLM-as-judge capabilities through SEAL's UX -- not reimplementing them.

SEAL currently uses DeepEval's fixed metrics endpoint. Users cannot define custom evaluation criteria, configure judge prompts, or select judge models. DeepEval's G-Eval already supports all of this -- it just needs a SEAL UI layer.

Every major evaluation platform provides LLM-as-judge evaluation with customizable criteria. DeepEval's G-Eval, Arena-GEval, and MultimodalGEval represent the state of the art. LangSmith allows fully custom judge prompts. Promptfoo and Braintrust support arbitrary evaluator definitions.

**Industry precedent:**
- DeepEval G-Eval: custom criteria via natural language description, scored by LLM judge
- DeepEval Arena-GEval: blinded pairwise comparison (v3.7.2)
- LangSmith: custom evaluator functions with LLM-backed scoring
- Braintrust: scoring functions with template-based judge prompts
- Promptfoo: YAML-defined evaluation criteria with custom providers

**Research precedent (2025-2026):**
- Security in LLM-as-Judge SoK (2603.29403): systematic vulnerabilities and defense strategies
- Temperature sensitivity (2603.28304): optimal judge configuration guidance
- AdaRubric (2603.21362): task-adaptive rubric generation
- REAL (2603.17145): regression-aware RL for better judge training
- Case-Aware Enterprise RAG Judge (2602.20379): enterprise-specific evaluation

## Decision

Implement an LLM-as-Judge framework that allows users to define custom evaluation criteria:

1. **Custom evaluation criteria**: Users can define evaluation dimensions in natural language (e.g., "Does the response cite specific policy numbers?" or "Is the tone professional and empathetic?"). Each criterion produces a score (0-1) and a reason.

2. **Judge model selection**: Allow users to select the judge model (e.g., GPT-4, Claude, Llama) independently from the target model being evaluated. Support both external API-based judges and self-hosted models.

3. **Evaluation templates**: Provide pre-built evaluation templates for common use cases (customer support quality, technical accuracy, regulatory compliance, creative writing quality) that users can customize.

4. **Rubric-based evaluation**: Support structured rubrics with score descriptions for each level (1-5 scale with criteria descriptions), aligning with the AdaRubric approach.

5. **Pairwise comparison**: Enable Arena-style evaluation where two model outputs are compared side-by-side with blinded presentation to the judge. This integrates with the planned DPO/preference pairs feature in the Simulation module.

6. **Judge reliability scoring**: Track inter-judge agreement across evaluations and flag cases where judge reliability is low.

## Consequences

**Benefits:**
- Enables domain-specific evaluation without requiring ground truth labels
- Supports unlimited custom evaluation dimensions
- Pairwise comparison enables preference-based evaluation for DPO workflows
- Judge reliability scoring provides confidence in evaluation results

**Tradeoffs:**
- LLM-as-judge evaluation incurs additional LLM API costs per evaluation
- Judge reliability depends on the judge model's capabilities and the quality of the criteria prompt
- Custom criteria may be poorly specified, leading to inconsistent evaluation
- Pairwise comparison doubles the evaluation cost (two outputs per comparison)

## Implementation Notes

**Phase 1 (1.5 sprints):**
- Add custom criteria configuration UI (natural language criteria, model selection, scoring scale)
- Implement backend judge evaluation service that calls the selected judge model
- Store judge results alongside standard metric results
- Add custom metrics to monitoring policy configuration

**Phase 2 (1 sprint):**
- Implement evaluation templates library
- Add rubric-based evaluation with structured scoring levels
- Add pairwise comparison mode (integrating with Simulation module's Preference Pairs tab)

**Phase 3 (0.5 sprint):**
- Implement judge reliability scoring (track variance, inter-judge agreement)
- Add judge prompt versioning and A/B testing of judge configurations

## Phase 1 Implementation (Delivered 2026-04-27)

**Deviation from plan**: We did NOT wrap DeepEval's G-Eval. The platform's judge calls
go through the same Databricks Claude serving endpoint used elsewhere (`core.config.api_base_serving_endpoint`),
keeping the infrastructure surface minimal. DeepEval remains the path for Phase 2
templates and rubric-based scoring.

**Backend** (`services/llm_judge_service.py`):
- `LLMJudgeService.score(request, response, criterion, *, judge_prompt?, model?)` — single pair.
- `LLMJudgeService.score_traces(traces, criterion, ...)` — bulk, persists to MongoDB.
- `LLMJudgeService.list_runs(limit)` / `get_run(run_id)` — history.
- Default judge: `antropic_llm` from `core.config` (currently `global-anthropic-claude-sonnet-4-6`).
- Prompts `temperature=0.0`, `max_tokens=200`; returns `{score 0-1, reason, criterion, model, raw}`.
- Tolerant JSON extraction (`_parse_verdict`) — strips code fences and picks the first
  balanced `{...}` object, since judges occasionally wrap output in prose.

**Storage** (MongoDB collection `llm_judge_results`):
```
{ run_id, run_name, criterion, model, total, scored, failed, mean, pass_rate,
  created_at, results: [{ trace_id, score, reason, request_preview, response_preview, raw }] }
```
`request_preview`/`response_preview` (≤500 chars) are stored on each result so the UI
can drill down without a second fetch and so the probe-filter rule can distinguish
MLflow health-check probes from real queries.

**Enrichment on read**: `get_run` joins historical results (persisted before preview
storage existed) against `imported_traces` by `trace_id` to backfill previews — so
older runs also surface correctly in the UI without a migration.

**REST endpoints** (`app.py`):
- `POST /llm-judge/score` — single request/response/criterion.
- `POST /llm-judge/score-traces` — bulk sweep by `import_id` or explicit `trace_ids`.
- `GET  /llm-judge/runs` — list summaries.
- `GET  /llm-judge/runs/{run_id}` — full run with per-trace results (auto-enriched).

**UI** (`/monitoring/judge`):
- `frontend/src/Redux/Slice/JudgeSlice.js` — thunks `fetchJudgeRuns`, `fetchJudgeRunDetail`,
  `scoreTraces`, `scoreSingle`, `scoreFaithfulness`, `fetchImportsForJudge`.
- `frontend/src/Components/Monitoring/JudgeDashboard.jsx` — run history table, per-run
  detail dialog with pie chart bucket distribution (excellent ≥0.8 / ok ≥0.5 / weak ≥0.25 /
  fail / unscored), per-trace drill-down with judge reasons, **probe-filter toggle**, and
  "New Run" dialog (picks an imported batch + criterion).
- Nav: Monitoring group now contains "Dashboard" and "LLM-as-Judge".

**Probe-filter rule** (operational detail worth baking into the ADR — MLflow experiments
contain `request_preview='{}', response_preview='null'` health-check probes that
distort pass rates by 5–15pp):
```
is_probe(trace) := trace.request_preview.strip() in ('{}', '', '""', 'null')
                   AND trace.response_preview.strip() in ('{}', '', '""', 'null')
```
Judge runs must strip probes before interpreting summary statistics. The Judge page
applies this filter via a toggle (default on) that also reports how many probes were
filtered.

**Validation**: First production use against the GTM Companion agent (2026-04-16 → 2026-04-27):
- Sweep `judge-2782e4d5a6` on `imp-20260416133341` (50 traces, 41 real): 36.6% pass, mean 0.513.
- Sweep `judge-abc3142c05` on `imp-20260427184228` (50 traces, 35 real): 54.3% pass, mean 0.703.
- Cost: ~$0.50 per 50-trace sweep, latency ~130–160 s.
- Surfaced a persistent deterministic regression ("How does the talent product work?" fails 3× in
  a row) — now a candidate for inclusion in the regression test set.

## Phase 2 Implementation (Delivered 2026-04-27)

**Scope delivered**: Decisions #3 (evaluation templates library) and #4 (rubric-based
evaluation). Decision #5 (pairwise comparison) and Decision #6 (judge reliability
scoring) remain for a later phase.

**Backend** (`services/llm_judge_service.py`):
- `score_with_rubric(request, response, rubric, *, criterion, model)` — judge picks a
  level from the provided scale and explains its choice. The chosen level is normalized
  to a 0–1 score (`level / max(scale)`). Returns `{score, level, reason, criterion,
  rubric_scale, model, raw}`.
- `score_traces(..., rubric=?)` — bulk rubric scoring; dispatches to `score_with_rubric`
  when a rubric is provided, otherwise falls back to the flat-criterion judge.
- Template CRUD methods on `LLMJudgeService`:
  - `list_templates()`, `get_template(id)`, `create_template(payload)`,
    `update_template(id, payload)`, `delete_template(id)` — all backed by the
    `llm_judge_templates` MongoDB collection.
  - `ensure_default_templates()` seeds four built-ins on first read (Customer support
    quality, Technical accuracy, Regulatory compliance, Seller utility (B2B sales)).
    Defaults carry `is_default=true`; `delete_template` refuses to delete them.
- Rubric JSON shape:
  ```
  { "scale": [0, 1, 2, 3, 4],
    "levels": { "0": "fabricated / off-topic", "1": "mostly wrong",
                "2": "partial answer", "3": "correct with gaps",
                "4": "complete and cited" } }
  ```

**REST endpoints** (`app.py`):
- `POST /llm-judge/score-traces` — now accepts optional `rubric` in the body.
- `POST /llm-judge/score-rubric` — single-pair rubric scoring.
- `GET  /llm-judge/templates` — list (auto-seeds defaults on first call).
- `POST /llm-judge/templates` — create custom template.
- `PUT  /llm-judge/templates/{id}` — update.
- `DELETE /llm-judge/templates/{id}` — delete (403 for defaults).

**UI** (`/monitoring/judge`):
- New Run dialog: template picker populates criterion + rubric from the selected
  template; the rubric level descriptions are previewed inline before the run starts.
- Trace rows are now click-through — opens a trace-detail drill-down dialog showing
  request/response previews plus the faithfulness/hallucination panel described in
  ADR-019.
- Redux `JudgeSlice.js` — added thunks `fetchTemplates`, `createTemplate`,
  `updateTemplate`, `deleteTemplate`, `scoreHallucination` and reducer
  `clearHallResult`.

**Validation**: Default templates load on page open (confirmed against MongoDB
collection `llm_judge_templates`). Rubric payload round-trips through
`score-traces` without schema drift.

## Pairwise Comparison + Reliability (Delivered 2026-04-27)

Decisions #5 and #6 were both implemented. Neither introduced new
infrastructure — both ride on the existing single-LLM-call judge path.

**Pairwise (Decision #5)** — `services/llm_judge_service.py`:
- `score_pairwise(request, response_a, response_b, criterion, *, model?, blind=True)`
  returns `{preference: "a"|"b"|"tie", reason, blind, swapped}`.
- **Position-bias mitigation**: when `blind=True`, a fair 50/50 random swap
  decides whether response A is shown to the judge as "X" or "Y", and the
  returned preference is mapped back to the original A/B labels. This is the
  single-judge equivalent of Arena's dual-order check and neutralizes the
  "first-position bias" documented in the LLM-as-Judge security SoK
  (2603.29403).

**Preference integration** — `services/simulation/preference_service.py`:
- `PreferenceService.auto_annotate(session_id, criterion, *, model?, overwrite=False)`
  walks a session's pairs, calls `score_pairwise` on each unannotated pair,
  and stamps the annotator as `llm-judge:{model}` with the judge's reason in
  the notes field. Recomputes `analytics` once at the end.
- Human annotations are preserved unless `overwrite=True`.

**Reliability (Decision #6)** — `services/llm_judge_service.py`:
- `score_reliability(request, response, criterion, *, model?, n_samples=5, temperature=0.7)`
  re-scores the same pair N times at elevated temperature and returns
  `{mean, std, variance, min, max, range, stable (bool, std<0.1), samples, n_valid, errors}`.
- Reliability is computed ad-hoc against a specific pair + criterion — not
  as a full judge-vs-judge inter-annotator agreement suite. That broader
  metric remains future work; this version is the "does the judge contradict
  itself on this single pair?" check, which is the one actually actionable
  in the drill-down UI.

**REST endpoints** (`app.py`):
- `POST /llm-judge/pairwise` — single blinded pairwise comparison.
- `POST /llm-judge/reliability` — N-sample variance on a single pair.
- `POST /simulation/preference/auto-annotate` — auto-annotate a whole
  preference session via blinded pairwise judging.

**UI**:
- `frontend/src/Redux/Slice/SimulationSlice.js` — `autoAnnotatePairs` thunk
  (10-minute timeout for long sessions); refreshes the active session on
  success so pair rows show the judge's verdicts immediately.
- `frontend/src/Components/Simulation/SimulationDashboard.jsx` — new
  "Auto-annotate" button in the preference session header opens a dialog
  with editable criterion + "Overwrite existing annotations" toggle. Result
  summary (annotated / skipped / failed counts) displays after the run.
- `frontend/src/Redux/Slice/JudgeSlice.js` — `scoreReliability` thunk +
  `reliabilityResult` / `reliabilityRunning` state + `clearReliabilityResult`
  reducer.
- `frontend/src/Components/Monitoring/JudgeDashboard.jsx` — trace-detail
  drill-down gets a **Judge reliability (ADR-020 #6)** panel: one-click
  "Check judge reliability" button that runs 5 samples at T=0.7 against the
  run's criterion, then shows mean / std / range / stable-flag chip and the
  individual sample scores as chips.

## Inter-Judge Agreement (Delivered 2026-04-28)

Decision #6 extension: judge-vs-judge inter-annotator agreement, which closes
the "does this criterion actually produce consistent verdicts across
different judges?" validation question. Unlike the single-judge reliability
score (which measures self-consistency on one model at elevated temperature),
agreement measures whether *different* judge models converge.

**Backend** (`services/llm_judge_service.py`):
- `score_agreement(request, response, criterion, *, models: List[str],
  n_samples_per_model=1, temperature=0.0, pass_threshold=0.5)` — runs each
  named model on the same pair and returns:
  - `per_model`: `{mean, std, scores, samples, pass_count, n_valid, errors}` per model.
  - `agreements`: pairwise metrics between every pair of valid models:
    - `mean_difference` — absolute difference of per-model mean scores.
    - `pearson_correlation` — linear correlation on raw scores (requires
      n_samples_per_model ≥ 2).
    - `cohen_kappa_binary` — Cohen's kappa on pass/fail binarization at
      `pass_threshold`, chance-corrected agreement.
    - `binary_agreement_rate` — raw pass/fail match rate.
  - `min_kappa` + `agreement_level` — minimum kappa across all pairs mapped
    through Landis & Koch 1977 bands (`worse_than_chance` / `slight` / `fair`
    / `moderate` / `substantial` / `almost_perfect`).
- Requires ≥2 models. Returns structured error `{"error": "need at least 2
  models …"}` otherwise.
- `_pearson()` and `_cohen_kappa()` helpers implemented inline — no scipy /
  sklearn dependency to keep the service lean.
- Cost: `len(models) × n_samples_per_model` judge calls. Default
  `n_samples_per_model=1` at `temperature=0.0` → one call per model is
  sufficient to diagnose disagreement; bump samples only when you also want
  to factor in per-judge noise.

**REST endpoint** (`app.py`):
- `POST /llm-judge/agreement` — body
  `{request, response, criterion, models: [str], n_samples_per_model?,
   temperature?, pass_threshold?}`.

**UI** (`frontend/src/Components/Monitoring/JudgeDashboard.jsx`):
- Trace-detail drill-down now includes an **Inter-judge agreement (ADR-020
  #6)** panel alongside the reliability panel.
- Model list is a comma-separated `TextField`, pre-seeded with the two
  production Claude variants (`sonnet-4-6`, `opus-4-7`). User can add/remove
  any model available on the Databricks serving endpoint.
- Results render as: a bold **min κ** with Landis-Koch chip, per-model
  mean chips, and one line per pair showing Δmean, κ, Pearson r, and
  binary-agreement rate.
- Redux: `scoreAgreement` thunk in `JudgeSlice.js` + `agreementResult`,
  `agreementRunning` state + `clearAgreementResult` reducer. Cleared on
  drill-down open/close.

## Judge Prompt Versioning & A/B Tests (Delivered 2026-04-28)

Phase 3, final decision item: a prompt-version store plus a runner that
scores the same traces with two prompts so teams can compare mean score,
pass-rate, and binary agreement before switching judge prompts in
production.

**Backend** (`services/llm_judge_service.py`):
- New collection `llm_judge_prompt_versions`, document shape:
  `{_id, name, version, prompt_text, model_hint, notes, created_at, updated_at}`.
  `name` groups versions of the same prompt lineage (e.g. `gtm-strict`);
  `version` is a free-form tag (`v1`, `v2-adds-examples`). Version tag is
  auto-generated from timestamp if blank.
- CRUD methods: `list_prompt_versions(name?)`, `get_prompt_version(id)`,
  `create_prompt_version(payload)`, `update_prompt_version(id, payload)`,
  `delete_prompt_version(id)`. Unlike the template collection, there are
  no seeded defaults — teams build their prompt library organically.
  Delete has no is_default guard (all prompt versions are user-owned).
- `compare_prompt_versions(import_id, version_a_id, version_b_id,
  criterion, *, max_traces=20, model=None, pass_threshold=0.5)` — pulls
  the last N traces from the import, scores each pair with both prompts
  via the existing `score(..., judge_prompt=...)` path, and returns:
  - `mean_a`, `mean_b`, `mean_delta` (B−A), `pass_rate_a`, `pass_rate_b`,
    `binary_agreement_rate` (share of traces where both prompts
    agree on pass/fail at `pass_threshold`).
  - `winner`: `"a" | "b" | "tie" | null` (tie = |Δ| < 0.01; null when no
    valid scores).
  - `per_trace`: `[{trace_id, request_preview, response_preview,
    score_a, score_b, reason_a, reason_b, delta}, ...]`.
- Cost: `2 × max_traces` judge calls. Default `max_traces=20` keeps a
  single A/B run under ~2 minutes and well inside a 10-minute request
  budget.

**REST endpoints** (`app.py`):
- `GET /llm-judge/prompt-versions?name=` — list (optionally filtered by
  name lineage).
- `POST /llm-judge/prompt-versions` — create. Returns 400 if
  `prompt_text` is empty.
- `PUT /llm-judge/prompt-versions/{id}` — partial update.
- `DELETE /llm-judge/prompt-versions/{id}`.
- `POST /llm-judge/prompt-versions/compare` — run A/B. Body:
  `{import_id, version_a_id, version_b_id, criterion, max_traces?, model?,
   pass_threshold?}`. Missing required fields → 400; unknown version
   id → 404.

**Redux** (`frontend/src/Redux/Slice/JudgeSlice.js`):
- Thunks `fetchPromptVersions`, `createPromptVersion`,
  `updatePromptVersion`, `deletePromptVersion`, `comparePromptVersions`.
  Compare thunk has `timeout: 600000` to tolerate large `max_traces`.
- State additions: `promptVersions[]`, `promptVersionsLoaded`,
  `promptCompareRunning`, `promptCompareResult`.
- Reducer `clearPromptCompareResult`.

**UI** (`frontend/src/Components/Monitoring/JudgeDashboard.jsx`):
- New **Judge prompt versions** Card below the run-history card. Shows a
  table of versions (name / version tag / model hint / notes / created
  timestamp) with Edit and Delete actions, plus **New version** and
  **Compare A/B** buttons. Compare button is disabled until at least two
  versions exist and at least one import is available.
- **New version / Edit** dialog: name, version tag, system prompt (8-row
  multiline, required), model hint, notes. The CRITERION / REQUEST /
  RESPONSE user template is applied automatically — users only author
  the system prompt.
- **Compare A/B** dialog: import dropdown, version A / version B
  selectors (B disables A's selection to prevent self-compare),
  criterion textarea (pre-seeded from the run form's default), max
  traces (20 default). Result panel shows means, Δ, pass rates, binary
  agreement, a colored winner chip, and a per-trace table with
  color-coded delta column (green positive / red negative).

**Why this design**:
- Keyed by `(name, version)` not `(criterion, prompt_version)` because
  the criterion is the user's evaluation question — it's the thing kept
  constant during A/B, not the thing that changes.
- Binary agreement + Δ chosen over a full-blown kappa because the
  primary question is "does the new prompt change pass/fail verdicts?";
  kappa adds little signal when we already have ground-pair scores on
  the same traces. Inter-judge agreement (Decision #6 extension) is
  where kappa is the right tool because judges are compared *without*
  a ground-truth anchor.
- Each trace is scored twice sequentially; parallel execution would
  halve wall-clock but would also double the peak token usage against
  the Databricks endpoint's rate limits. 2-minute wait for 20 traces
  is an acceptable trade.

**All planned Phase 3 work is now delivered.** Future enhancements
(e.g. automatic prompt-tournament sweeps, prompt regression alerts,
cross-criterion prompt libraries) will be scoped as separate ADRs if
demand emerges.
