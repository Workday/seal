# SEAL — Capability Lifecycle: Validation & Unified Design

> **Why this doc.** We built SEAL feature-by-feature across 30 ADRs (ADR-001 → ADR-030). Each capability is real and mostly implemented — but they don't *come together*. This doc (a) reconstructs the feature→capability map from the work we did, (b) validates it against your mental model of the lifecycle, (c) names exactly where the pieces don't connect, and (d) proposes the full lifecycle so the platform reads as one system.
>
> **Your mental model (the spine we validate against):**
> `collect (upload / trace import / connectors / models)` → `decide what to measure (QA pairs for RAG · trajectories for agents)` → `judge (GEval / LLM-as-judge / DeepEval metrics)` → `simulate (in-development agent testing)` → `converge in reports`.
>
> _Sources: the ADRs, `implementation-audit.md`, and structural passes over the backend and frontend._

---

## 1 · Your model is correct — and it's the right spine

The five stages you named ARE the platform's architecture. Every capability we built maps cleanly onto one of them. Nothing is missing from the *concept*; what's missing is the *wiring between stages*. Validated stage-by-stage:

| Your stage | What we actually built | Verdict |
|---|---|---|
| **Collect** | file upload (ADR-002), bulk CSV, trace import MLflow/Unity Catalog (ADR-023/030), A2A+MCP connectors (iter-195), models registry (ADR-010/018) | ✅ real, 5 distinct entry points |
| **Decide what to measure** | QA-gen LLM/rule/graph (ADR-003/016), topic modeling (ADR-009), coverage (ADR-005), trace→scenario / trace→GT (ADR-023), conversation-gen (ADR-025) | ✅ real, but the RAG-vs-agent *branch* is implicit, not a decision the UI surfaces |
| **Judge** | DeepEval 6-metric (ADR-006), LLM-as-judge single+rubric (ADR-020), faithfulness/hallucination (ADR-019), agent tool-use (ADR-021), conversational (ADR-025) | ✅ real — but **two parallel engines writing to two collections** |
| **Simulate** | IntellAgent replica (ADR-026), regression/drift (ADR-015), red-team (ADR-022), preference/DPO, bias-probes/mutations/personas | ✅ real — but **outputs feed nothing downstream** |
| **Converge in reports** | report_generation (ADR-007), monitoring/drift, alerts (ADR-012), trajectory (ADR-030) | ⚠️ **froze at the ADR-007 contract — 6 DeepEval metrics only** |

**The one-line diagnosis:** the convergence point (Reports) was designed at ADR-007 around the six DeepEval metrics, and then the platform grew five more scoring/simulation capabilities (ADR-015 through ADR-030) that never extended the convergence contract. So the pieces exist and work in isolation, but a user can't follow one thread from collect → report.

---

## 2 · The capability map (what the work produced)

`name — ADR — endpoint — collection — status`. ⚠ = partial; 🔶 = orphaned (built, not wired downstream).

### Stage 1 — COLLECT / ENTRY
- Single-file upload — ADR-002 — `POST /upload_collection` — `input_documents` — ✅
- Bulk CSV QnA — ADR-002/006 — `POST /bulk_upload` — `generated_qna` — ✅
- Trace import (MLflow/Unity) — ADR-023/030 — `POST /traces/import`, `/traces/import-monthly` — `imported_traces` — ✅ (MLflow only; Langfuse/Phoenix/Braintrust deferred; no auto-poll)
- Trace file upload (LangChain/OTLP) — ADR-021 — `POST /traces/import-upload` — `imported_traces` — ✅
- A2A/MCP live connectors — iter-195 — `POST /connections/{register,invoke,health}` — `connections` → `imported_traces` — ✅ 🔶 (question-set orchestrator is CLI-only, not in Eval Studio)
- Agentforce chat import — (this workstream) — `POST /traces/import-agentforce` — `imported_traces` — ✅ (blocked on UC grant for live read; CSV path proven)
- Models registry / A-B — ADR-010/018 — `/models/*` — `model_registry` — ✅ (registry only; ⚠ no supervised/RL training)

### Stage 2 — DECIDE WHAT TO MEASURE (generate)
- QnA orchestrator (LLM/rule/graph × Q&A/bias/toxic) — ADR-003 — `POST /qna_generation` — `generated_qna` — ✅
- Graph QA-gen (6 strategies) — ADR-003/016 — same — `generated_qna` — ✅
- Topic modeling (BERTopic) — ADR-009 — in-pipeline — `generated_qna` — ✅
- Coverage check (distance metrics, gaps, heatmap, regen) — ADR-005 — `/coverage/*` — `generated_qna`, `quality_config` — ✅
- Trace→scenario / trace→GT — ADR-023 — `/traces/convert-to-{scenarios,ground-truth}` — `simulation_scenarios`, `generated_qna` — ✅
- Conversation-gen — ADR-025 — `/evaluation/conversations/generate-from-*` — `conversation_sets` — ✅
- ⚠ Iterative GT-refinement loop + GT versioning (ADR-003) — NOT built

### Stage 3 — JUDGE (score)
- **DeepEval 6-metric (incl. GEval `accuracy_correctness_deepeval`, bias, toxicity, answer_relevancy/correctness/semantic-sim)** — ADR-006 — `POST /evaluation/run_evaluation` — **`eval_collection`** — ✅
- **LLM-as-judge (custom criterion, single + multi-criterion rubric)** — ADR-020 — `/llm-judge/{score,score-traces,score-rubric,pairwise,reliability,agreement}` — **`llm_judge_results`** — ✅
- Faithfulness / hallucination / context-precision — ADR-019 — `/faithfulness/score` etc. — `llm_judge_results` — ✅ (⚠ context *recall* not built)
- Agent tool-use (task-completion, tool-correctness, reasoning-quality) — ADR-021 — `/agent-eval/*` — **`agent_eval_results`** — ✅
- Conversational (retention, repetition, cross-turn faithfulness) — ADR-025 — `/evaluation/conversations/{id}/evaluate` — `conversation_sets` — ✅
- Monthly trajectory sweep — ADR-030 — `/llm-judge/sweep-monthly-imports` — `llm_judge_results` — ✅

> **GEval clarification (you asked about it):** ADR-020 was *inspired* by DeepEval G-Eval but explicitly did NOT wrap it — SEAL built its own `LLMJudgeService`. So "GEval" today = DeepEval's `accuracy_correctness_deepeval` metric inside the DeepEval engine (`eval_collection`), while custom-criterion + rubric judging is the separate SEAL LLM-judge (`llm_judge_results`). **Two engines, two collections.** This is the core of the scatter.

### Stage 4 — SIMULATE (in-dev agent testing)
- IntellAgent replica dialog — ADR-026 — `/simulation/dialog/run` — `simulation_dialog_runs`, `agent_definitions` — ✅
- Regression / drift baselines — ADR-015/026 — `/simulation/regression*`, `/regression-baselines/*` — `regression_baselines`, `simulation_runs` — ✅
- Preference pairs / DPO — ADR-020/026 — `/simulation/preference/*` — `preference_pairs` — ✅ backend, 🔶 UI "coming soon"
- Red-team (6 strategies, scheduled) — ADR-022 — `/redteam/*` — `redteam_scans` — ✅
- 🔶 Bias-probes / mutations / personas + significance-test — ADR-015 — `/simulation/{bias-probes,mutations,personas}/*` (23 endpoints) — zero UI consumers

### Stage 5 — CONVERGE (reports / monitoring)
- **Report generation (suite/evaluation/connection/topic intents)** — ADR-007 — `POST /groundtruth_generation/report_generation` — **`eval_collection` + `suite_collection` ONLY** — ⚠ blind to everything else
- Monitoring dashboard + drift + anomaly — ADR-007 — `/monitoring/*` — reads `eval_collection` — ✅
- **Observability Overview** — iter-191.1 — `/monitoring/dashboard/{name}` — **UNIONs `eval_collection` + `llm_judge_results` + `quality_results` + `coverage_results`** — ✅ (the *only* place scores reunite)
- Alerts / policy — ADR-012 — `/monitoring/alerts/*` — alert store — ✅
- Judge trajectory — ADR-030 — `/llm-judge/monthly-trajectory` — `llm_judge_results` — ✅

---

## 3 · Where it doesn't come together (the validated breaks)

Confirmed from frontend + backend + live census. Ranked by how badly they break the "one thread" experience:

1. **Reports is blind to the LLM-Judge pipeline.** `report_generation` reads only `eval_collection` + `suite_collection`. Every score from Observability → Judge Runs (`llm_judge_results`) — the primary surface for imported/live-agent traces — **can never appear in Reports.** This is exactly the "why can't I see the score in Reports" you hit with the safety eval. *(Live proof: `suite_collection` doesn't even exist in `seal_dev`; `llm_judge_results` has 10 runs Reports can't read.)*

2. **Two scoring engines on split screens.** DeepEval (`eval_collection`) → Eval Studio + Reports. LLM-judge (`llm_judge_results`) → Observability only. They reunite in exactly one place (Observability Overview's UNION) that neither Reports nor Eval Studio links to.

3. **QA-pair island vs trace island, keyed differently.** GT→generate→DeepEval is keyed by `question_set_id`/`collection_id`. Judge/simulation is keyed by `import_id`/`trace_id`. No screen bridges a `generated_qna` question set into a judge `import_id`. Same lifecycle stage, mutually unreachable data.

4. **Import → Judge is a manual cross-screen jump.** After Ground Truth writes `imported_traces`, nothing hands off to Judge — the user must leave, open Observability → Judge Runs, click New Run, and re-find their import in a dropdown. No "Score this import" button.

5. **Simulation outputs feed nothing downstream.** Dialog pass-rates, DPO preferences, drift results reach neither Reports nor Observability Overview. Baselines flow *in* from an eval suite, but nothing flows *out*.

6. **Orphaned capability, silently.** 23 bias-probe/mutation/persona endpoints + preference-pairs (backend done, UI "coming soon") + `judge_axis_breakdowns` collection + connector question-set orchestrator (CLI-only). Real code, no path to it.

7. **Missing collections referenced by design.** `quality_results`, `coverage_results`, `schedules`, `suite_collection` don't exist in `seal_dev` — so ADR-004/005/014 surfaces and the suite-report path render empty against this data.

---

## 4 · Proposed unified lifecycle

The fix is not new capabilities — it's **three connective contracts** that make the existing pieces flow. Keep every ADR; add the glue.

### 4.1 One canonical result record (`eval_results`)

The root cause is N scoring engines writing N collection shapes. Introduce **one normalized result envelope** every judge writes, regardless of engine:

```
eval_results {
  result_id, run_id, subject_id,      # subject = question_set_id OR import_id OR dialog_run_id
  subject_kind: "qa_pair"|"trace"|"dialog"|"conversation",
  engine: "deepeval"|"llm_judge"|"agent_eval"|"faithfulness"|"redteam",
  eval_target: "rag"|"agent"|"live",  # the RAG-vs-agent branch, made explicit
  metrics: { <name>: {score, reason, scale} },   # DeepEval dims AND rubric dims live here
  created_at, model, source_tag
}
```

- DeepEval, LLM-judge, agent-eval, faithfulness, red-team all **also** emit an `eval_results` row (keep their native collections for detail drill-down; `eval_results` is the convergence index).
- Reports, Observability, and the trajectory all read `eval_results` — **one collection, every score visible everywhere.** This directly fixes breaks #1, #2, #5.

### 4.2 The "what to measure" decision, made explicit

Right now RAG-eval vs agent-eval is implicit in which screen you happen to be on. Make it the **first choice after collect**:

```
COLLECT → [ choose eval_target ]
            ├─ RAG        → generate QA pairs → DeepEval + faithfulness/hallucination + coverage
            └─ AGENT      → generate trajectories/scenarios → agent tool-use + LLM-judge rubric + simulation
```

One selector on the post-collect screen sets `eval_target`, which pre-filters the generation options and the judge menu. This turns the implicit branch (break #3) into a guided path, and makes `subject_kind` a natural key.

### 4.3 Stage hand-offs (kill the cross-screen jumps)

Add a "next step" affordance at each stage boundary so the thread is continuous:

- **Collect → Generate:** on any import/upload, a "Generate ground truth / scenarios" action inline (fixes #4's upstream half).
- **Generate → Judge:** a "Score this set" button that opens the judge pre-scoped to that `subject_id` (fixes #4).
- **Judge/Simulate → Report:** because everything writes `eval_results`, Reports gains a `report_intent: "judge"` and `"simulation"` alongside suite/evaluation/connection/topic — the score you just computed appears where you'd look for it.

### 4.4 Reports as true convergence

Extend `report_generation` to read `eval_results` (not just `eval_collection`/`suite_collection`), with report intents covering all five stages:
`suite · evaluation · connection · topic · **judge-run** · **simulation** · **live-connector**`.
Metric tiles become engine-agnostic (render whatever `metrics{}` keys exist — DeepEval's `bias/toxicity` OR rubric's `helpful/specific/factual/format/safety`).

---

## 5 · The lifecycle, as one diagram

```mermaid
flowchart LR
  subgraph COLLECT
    U[Upload/Bulk] --> C[(input_documents)]
    T[Trace import\nMLflow/Unity] --> IT[(imported_traces)]
    K[Connectors A2A/MCP] --> IT
    M[Models registry] -.entry.-> IT
  end
  subgraph MEASURE[DECIDE WHAT TO MEASURE]
    C --> QG[QA gen: LLM/rule/graph\n+ topic + coverage]
    IT --> SC[trace→scenario / →GT]
    QG --> QA[(generated_qna)]
    SC --> SCEN[(simulation_scenarios)]
    BR{{eval_target:\nRAG vs AGENT}}
    QA --> BR
    SCEN --> BR
  end
  subgraph JUDGE
    BR -->|RAG| DE[DeepEval + faithfulness]
    BR -->|AGENT| LJ[LLM-judge rubric + tool-use]
    DE --> ER[(eval_results\nCANONICAL)]
    LJ --> ER
  end
  subgraph SIMULATE
    SCEN --> SIM[IntellAgent replica\nregression · red-team · DPO]
    SIM --> ER
  end
  subgraph CONVERGE
    ER --> RPT[Reports\nsuite/eval/judge/sim/live intents]
    ER --> OBS[Observability\ndrift · trajectory · alerts]
  end
```

The bold `eval_results` node is the single change that makes "everything comes together in reports" literally true.

---

## 6 · Sequenced remediation — ALL COMPLETE (2026-07-21)

| # | Change | Fixes break | Status | Commit / evidence |
|---|---|---|---|---|
| 1 | `report_intent:"judge"` in `report_generation` reading `llm_judge_results` | #1 | ✅ done | `671f5d5` · verified in UI: safety 0.95 renders as "Avg Safety" tile |
| 2 | Canonical `eval_results` envelope + dual-write + backfill | #1,#2,#5 | ✅ done | `services/eval_results_service.py`; backfill projected 154 rows across engines |
| 3 | "Score this import" hand-off button (Trace Browser → Judge, pre-scoped) | #4 | ✅ done | deep-link `/observability?tab=judge-runs&judge_import_id=…` opens New Run dialog |
| 4 | `eval_target` (RAG vs agent) filter on convergence | #3 | ✅ done | `GET /eval-results/summary?eval_target=…` + Cross-Engine card selector |
| 5 | Observability reads `eval_results` (Cross-Engine Scores card) | #1,#2,#5 | ✅ done | `GET /eval-results/summary` per-engine roll-up |
| 6 | Fold orphaned `judge_axis_breakdowns` into `eval_results` + `/capabilities/shelved` registry | #6 | ✅ done | 7 axis rows queryable via `?subject_kind=axis`; shelved backends discoverable |
| 7 | Guard report intents against missing/empty collections | #7 | ✅ done | suite/evaluation intents return empty report, no 500 |

**Delivered as a smallest-first loop:** R1 (prove the convergence pattern) → R2 (the canonical index that everything else reads) → R5 (Observability convergence) → R3/R4 (UX hand-off + branch filter) → R6/R7 (orphans + robustness). Every step committed and verified against the running local stack.

**New surfaces the platform now has:**
- `POST /eval-results/backfill` — populate the canonical index from all engines (idempotent)
- `GET /eval-results` / `GET /eval-results/summary` — one convergence read for every engine
- `report_intent` `judge` and `eval_results` in `report_generation`
- `GET /capabilities/shelved` — orphaned-backend registry
- Trace Browser "Score with judge" hand-off + Observability "Cross-Engine Scores" card with RAG/agent filter

---

## 7 · Bottom line

- **Your instinct is right and your model is the correct architecture.** The capabilities aren't scattered by *design* — they're scattered because the convergence contract (Reports, ADR-007) never grew to match the scoring/simulation capabilities added in ADR-015→030.
- **Two concrete root causes:** (a) two parallel scoring engines writing two collections; (b) Reports frozen on the DeepEval-6 contract.
- **One connective idea fixes most of it:** a canonical `eval_results` record every engine writes and every convergence surface reads.
- **Fastest proof:** wire `llm_judge_results` into Reports (remediation #1) — that closes the exact "why can't I see the safety score in Reports" gap.
