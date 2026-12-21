# SEAL Platform - User Lifecycle Flows

## End-to-End User Journeys Across Bounded Contexts

This document maps the six primary user workflows through SEAL's bounded contexts, identifying the endpoints, MongoDB collections, and frontend components involved at each step. Each flow traces how data moves from creation through evaluation to reporting.

---

## Flow 1: Document Upload → Ground Truth → Evaluation

**Purpose:** The core SEAL workflow — upload documents, generate Q/A pairs, review and finalize as ground truth, run evaluations against a target system, view reports.

```
BC1: Document          BC2: Ground Truth       BC3: Quality         BC4: Evaluation       BC5: Reporting
Management             Generation              & Coverage

Upload docs ──────> Generate Q/A ──────> Score quality ──────> Create eval ──────> Generate report
     │                    │                    │                    │                    │
     v                    v                    v                    v                    v
input_documents      generated_qna        quality_config       eval_collection     (computed)
                                          generated_qna*       suite_collection
```

### Steps

| Step | Action | BC | Endpoint | Collection | Frontend |
|------|--------|----|---------|-----------:|----------|
| 1 | Upload documents to collection | BC1 | `POST /upload_collection` | `input_documents` | DataStudio.jsx |
| 2 | Trigger Q/A generation | BC2 | `POST /qna_generation` | `generated_qna` | DataStudio.jsx |
| 3 | Monitor Databricks job | BC2 | `GET /get_job_run_staus` | — | DataStudio.jsx (polling) |
| 4 | View generated Q/A pairs | BC2 | `POST /get_question_groundtruth` | `generated_qna` | Review.jsx |
| 5 | View quality treemap | BC3 | `POST /groundtruth_generation/treemap` | `generated_qna` | TreeMap.jsx |
| 6 | Score quality (if needed) | BC3 | `POST /groundtruth/score/{qset_id}` | `generated_qna` | Review.jsx |
| 7 | Review quality report | BC3 | `GET /quality/report/{qset_id}` | `generated_qna` | QualityCoveragePanel.jsx |
| 8 | SME review & finalize | BC2 | `PUT /groundtruth_generation/update_question` | `generated_qna` | Review.jsx |
| 9 | Create evaluation | BC4 | `POST /evaluation/save_evaluation` | `eval_collection` | EvalStudio.jsx |
| 10 | Select connection target | BC7 | `GET /evaluation/get_connections` | — | EvalTargetSystem.jsx |
| 11 | Run evaluation | BC4 | `POST /evaluation/run_evaluation` | `eval_collection` | EvalStudio.jsx |
| 12 | View evaluation scores | BC4 | `POST /evaluation/get_evaluation_scores` | `eval_collection` | EvalStudio.jsx |
| 13 | Generate report | BC5 | `POST /groundtruth_generation/report_generation` | `eval_collection` | Report.jsx |

### Key Decision Points
- **Step 2 → Staleness check:** If Q/A already exists and is newer than documents, generation is skipped (`{"status": "Data exist"}`)
- **Step 6 → Quality gates:** `POST /quality/gate_check` can block progression if scores are below configured thresholds
- **Step 9 → Metric selection:** User selects which DeepEval metrics to include (accuracy, relevancy, bias, toxicity, etc.)

---

## Flow 2: Trace Import → Ground Truth → Evaluation

**Purpose:** Use production trace data from MLflow/Databricks as a source for ground truth, enabling evaluation on real-world Q/A pairs instead of synthetic ones.

```
BC8: Trace              BC2: Ground Truth       BC3: Quality         BC4: Evaluation
& Observability         Generation              & Coverage

Search experiments ──> Import traces ──> Convert to Q/A ──> Score quality ──> Create eval
     │                      │                  │                  │               │
     v                      v                  v                  v               v
(MLflow API)          imported_traces      generated_qna     generated_qna   eval_collection
```

### Steps

| Step | Action | BC | Endpoint | Collection | Frontend |
|------|--------|----|---------|-----------:|----------|
| 1 | Search MLflow experiments | BC8 | `GET /traces/experiments` | — | TraceBrowser.jsx |
| 2 | Search traces with filters | BC8 | `POST /traces/search` | — | TraceBrowser.jsx |
| 3 | View trace detail / span tree | BC8 | `GET /traces/detail/{trace_id}` | — | TraceViewerPanel.jsx |
| 4 | Import selected traces | BC8 | `POST /traces/import` | `imported_traces` | TraceBrowser.jsx |
| 5 | Convert traces to Q/A pairs | BC8→BC2 | `POST /traces/convert-to-ground-truth` | `generated_qna` | TraceBrowser.jsx |
| 6 | Score quality of imported Q/A | BC3 | `POST /groundtruth/score/{qset_id}` | `generated_qna` | Review.jsx |
| 7 | Review & finalize | BC2 | `PUT /groundtruth_generation/update_question` | `generated_qna` | Review.jsx |
| 8 | Create evaluation from trace-based Q/A | BC4 | `POST /evaluation/save_evaluation` | `eval_collection` | EvalStudio.jsx |
| 9 | Run evaluation | BC4 | `POST /evaluation/run_evaluation` | `eval_collection` | EvalStudio.jsx |

### Key Decision Points
- **Step 2 → Sampling:** User can apply stratified sampling by duration quartiles to select representative traces
- **Step 5 → Question set ID:** User provides a question set ID; traces without clear input/output are skipped
- **Step 6 → Synthetic hierarchy:** Trace-imported Q/A lacks `hierarchical_topics`, so a flat synthetic treemap is generated

---

## Flow 3: Trace Import → Simulation Scenarios

**Purpose:** Convert production traces into structured simulation test scenarios, then use them for dialog simulation testing against an agent definition.

```
BC8: Trace              BC9: Simulation & Agent Testing
& Observability

Import traces ──> Create agent def ──> Convert to scenarios ──> Run dialog sim ──> View results
     │                  │                      │                      │                │
     v                  v                      v                      v                v
imported_traces    agent_definitions    simulation_scenarios    simulation_dialog_runs  (UI)
```

### Steps

| Step | Action | BC | Endpoint | Collection | Frontend |
|------|--------|----|---------|-----------:|----------|
| 1 | Import traces (same as Flow 2, steps 1-4) | BC8 | `POST /traces/import` | `imported_traces` | TraceBrowser.jsx |
| 2 | Create agent definition | BC9 | `POST /agent-definitions/save` | `agent_definitions` | AgentDefinitionForm.jsx |
| 3 | Select agent definition in convert dialog | BC8→BC9 | — | — | TraceBrowser.jsx (dropdown) |
| 4 | Convert traces to simulation scenarios | BC8→BC9 | `POST /traces/convert-to-scenarios` | `simulation_scenarios` | TraceBrowser.jsx |
| 5 | View imported scenarios | BC9 | `GET /simulation/scenarios` | `simulation_scenarios` | SimulationDashboard.jsx |
| 6 | Run dialog simulation | BC9 | `POST /simulation/dialog/run` | `simulation_dialog_runs` | SimulationDashboard.jsx |
| 7 | View dialog run results | BC9 | `GET /simulation/dialog/run/{run_id}` | `simulation_dialog_runs` | SimulationDashboard.jsx |

### Key Decision Points
- **Step 2 → Agent definition:** Must define system prompt, tools, and optionally sample data before simulation
- **Step 3 → Agent definition selection:** TraceBrowser shows a dropdown of existing agent definitions (not a free-text ID)
- **Step 6 → Mode:** Black-box (live connection) or white-box (DSPy replica) — determined by whether `connection_ref` is set on the agent definition

---

## Flow 4: Simulation & Regression Testing

**Purpose:** After running evaluation suites or dialog simulations, capture a baseline of metrics. When the underlying model or agent changes, run a drift check to detect metric degradation.

```
BC4: Evaluation         BC9: Simulation & Agent Testing
                        (two baseline sources)

Path A (Eval Suite):
Run eval suite ──> Capture baseline ──> [model/agent changes] ──> Run drift check ──> Compare metrics
     │                   │                                              │                   │
     v                   v                                              v                   v
suite_collection    regression_baselines                           simulation_runs      (comparison UI)

Path B (Dialog Simulation):
Run dialog sim ──> Capture baseline ──> [model/agent changes] ──> Re-run sim ──> Compare pass rates
     │                   │                                              │                │
     v                   v                                              v                v
simulation_dialog_runs  regression_baselines                    simulation_dialog_runs  (comparison UI)
```

### Steps (Path A — from Evaluation Suite)

| Step | Action | BC | Endpoint | Collection | Frontend |
|------|--------|----|---------|-----------:|----------|
| 1 | Create evaluation suite | BC4 | `POST /evaluation/create_evaluation_suite` | `suite_collection` | EvalStudio.jsx |
| 2 | Run suite | BC4 | `POST /evaluation/run_suite` | `suite_collection` | EvalStudio.jsx |
| 3 | View suite scores | BC4 | `POST /suite/get_evaluation_scores` | `suite_collection` | EvalStudio.jsx |
| 4 | Capture regression baseline | BC9 | `POST /simulation/regression/capture_baseline` | `regression_baselines` | SimulationDashboard.jsx (Baselines tab) |
| 5 | List baselines | BC9 | `GET /simulation/regression/baselines` | `regression_baselines` | SimulationDashboard.jsx |
| 6 | *...model or agent is updated...* | — | — | — | — |
| 7 | Re-run suite | BC4 | `POST /evaluation/run_suite` | `suite_collection` | EvalStudio.jsx |
| 8 | Run drift check | BC9 | `POST /simulation/regression/run` | `simulation_runs` | SimulationDashboard.jsx (Drift Checks tab) |
| 9 | Compare baseline to current | BC9 | `GET /simulation/regression/compare/{id}` | `simulation_runs` | SimulationDashboard.jsx |

### Steps (Path B — from Dialog Simulation Run)

| Step | Action | BC | Endpoint | Collection | Frontend |
|------|--------|----|---------|-----------:|----------|
| 1 | Create agent definition | BC9 | `POST /agent-definitions/save` | `agent_definitions` | AgentDefinitionForm.jsx |
| 2 | Run dialog simulation | BC9 | `POST /simulation/dialog/run` | `simulation_dialog_runs` | SimulationDashboard.jsx (Dialog Sim tab) |
| 3 | View simulation results | BC9 | `GET /simulation/dialog/run/{run_id}` | `simulation_dialog_runs` | SimulationDashboard.jsx |
| 4 | Capture baseline from dialog run | BC9 | `POST /simulation/regression/capture_baseline_from_run` | `regression_baselines` | SimulationDashboard.jsx (Baselines tab) |
| 5 | *...model or agent prompt is updated...* | — | — | — | — |
| 6 | Re-run dialog simulation | BC9 | `POST /simulation/dialog/run` | `simulation_dialog_runs` | SimulationDashboard.jsx |
| 7 | Compare pass rates | BC9 | Manual comparison via baselines table | — | SimulationDashboard.jsx |

### Key Decision Points
- **Path choice:** Use Path A (eval suite) when you want to baseline DeepEval quality metrics (accuracy, relevancy, bias). Use Path B (dialog run) when you want to baseline policy compliance metrics (pass_rate, failure_rate).
- **Step 4 → Label:** User provides a human-readable label for the baseline (e.g., "GPT-4o v1 baseline")
- **Step 8 → Baseline selection:** User selects which baseline to compare against
- **Step 9 → Drift threshold:** Significant metric changes are highlighted for review

---

## Flow 5: Model Management & A/B Testing

**Purpose:** Register model versions, compare them on evaluation metrics, and run A/B tests to determine which model performs better.

```
BC6: Model Management                    BC4: Evaluation

Register models ──> Create A/B test ──> Run evals per model ──> Compare & complete
     │                    │                    │                       │
     v                    v                    v                       v
model_registry        ab_tests           eval_collection          ab_tests (updated)
```

### Steps

| Step | Action | BC | Endpoint | Collection | Frontend |
|------|--------|----|---------|-----------:|----------|
| 1 | Register model version A | BC6 | `POST /models/register` | `model_registry` | ModelRegistry.jsx |
| 2 | Register model version B | BC6 | `POST /models/register` | `model_registry` | ModelRegistry.jsx |
| 3 | Check model health | BC6 | `GET /models/{name}/health` | — | ModelRegistry.jsx |
| 4 | Create A/B test | BC6 | `POST /models/ab_test` | `ab_tests` | ModelRegistry.jsx (A/B Tests tab) |
| 5 | Run evaluations with model A | BC4 | `POST /evaluation/run_evaluation` | `eval_collection` | EvalStudio.jsx |
| 6 | Run evaluations with model B | BC4 | `POST /evaluation/run_evaluation` | `eval_collection` | EvalStudio.jsx |
| 7 | Compare model metrics | BC6 | `POST /models/compare` | — | ModelRegistry.jsx |
| 8 | Complete A/B test with winner | BC6 | `POST /models/ab_test/{name}/complete` | `ab_tests` | ModelRegistry.jsx |
| 9 | Deprecate losing version | BC6 | `PUT /models/{name}/{version}/deprecate` | `model_registry` | ModelRegistry.jsx |

### Key Decision Points
- **Step 4 → Traffic split:** User configures how evaluation traffic is distributed (e.g., 50/50)
- **Step 7 → Metrics:** Comparison shows per-metric deltas between models
- **Step 8 → Winner selection:** User decides winner based on comparison results

---

## Flow 6: Monitoring & Scheduled Evaluations

**Purpose:** Set up recurring evaluation runs on schedules, monitor drift over time, and generate periodic reports.

```
BC4: Evaluation                          BC5: Reporting & Monitoring

Configure schedule ──> [cron fires] ──> Auto-run eval ──> View trends ──> Generate report
     │                                       │                 │                │
     v                                       v                 v                v
eval_collection                         eval_collection    (computed)       (computed)
suite_collection                        suite_collection
```

### Steps

| Step | Action | BC | Endpoint | Collection | Frontend |
|------|--------|----|---------|-----------:|----------|
| 1 | Create evaluation(s) | BC4 | `POST /evaluation/save_evaluation` | `eval_collection` | EvalStudio.jsx |
| 2 | Configure schedule | BC4 | `PUT /evaluation/add_schedule` | `eval_collection` | EvalStudio.jsx |
| 3 | *...cron fires, APScheduler triggers run...* | BC4 | (internal) | `eval_collection` | — |
| 4 | View accumulated scores | BC4 | `POST /evaluation/get_evaluation_scores` | `eval_collection` | EvalStudio.jsx |
| 5 | Generate trend report | BC5 | `POST /groundtruth_generation/report_generation` | `eval_collection` | Report.jsx |
| 6 | (Optional) Create suite schedule | BC4 | `PUT /suite/add_schedule` | `suite_collection` | EvalStudio.jsx |
| 7 | (Optional) Deactivate schedule | BC4 | `PUT /evaluation/add_schedule` (with `is_schedule_active: false`) | `eval_collection` | EvalStudio.jsx |

### Key Decision Points
- **Step 2 → Cron expression + timezone:** User configures when and how often evaluations run
- **Step 5 → Report scope:** User can generate reports by evaluation, suite, connection, or topic
- **Step 7 → Deactivation:** Schedules can be paused without deleting the evaluation

---

## Flow 7: Preference Pairs & DPO Export

**Purpose:** Compare responses from two models or agent configurations side-by-side. Annotate human preferences (A/B/tie) to build a DPO-format dataset for fine-tuning.

```
BC9: Simulation & Agent Testing              (export)

Choose source ──> Import pairs ──> Annotate preferences ──> View analytics ──> Export DPO JSONL
     │                 │                    │                      │                  │
     v                 v                    v                      v                  v
dialog_runs OR     preference_pairs    preference_pairs       preference_pairs    .jsonl file
eval_collection    (pairs populated)   (preferences set)      (analytics)
```

### Steps

| Step | Action | BC | Endpoint | Collection | Frontend |
|------|--------|----|---------|-----------:|----------|
| 1 | Create preference session | BC9 | `POST /simulation/preference/session` | `preference_pairs` | SimulationDashboard.jsx (Preference Pairs tab) |
| 2a | Import from two dialog runs | BC9 | `POST /simulation/preference/import_dialog_runs` | `preference_pairs` | SimulationDashboard.jsx |
| 2b | Import from two evaluations | BC9→BC4 | `POST /simulation/preference/import_evaluations` | `preference_pairs` | SimulationDashboard.jsx |
| 2c | Add pairs manually | BC9 | `POST /simulation/preference/add_pair` | `preference_pairs` | SimulationDashboard.jsx |
| 3 | Annotate each pair (A / B / tie) | BC9 | `POST /simulation/preference/annotate` | `preference_pairs` | SimulationDashboard.jsx |
| 4 | View analytics (win rate, completion) | BC9 | `GET /simulation/preference/analytics/{id}` | `preference_pairs` | SimulationDashboard.jsx |
| 5 | Export DPO JSONL | BC9 | `GET /simulation/preference/export/{id}` | — | SimulationDashboard.jsx (browser download) |

### Key Decision Points
- **Step 1 → Source type:** Dialog Runs (compare two agent configs on same scenarios), Evaluations (compare two connections on same questions), or Manual (ad-hoc pairs)
- **Step 2a → Scenario matching:** Pairs are matched by scenario index — both runs should test the same scenario set
- **Step 2b → Question matching:** Pairs are matched by question text — only questions present in both evaluations are included
- **Step 5 → Tie handling:** Ties are excluded from DPO export (only decisive preferences produce training pairs)

---

## Cross-Context Data Flow Diagram

```
                                    ┌──────────────────┐
                                    │   BC10: Admin     │
                                    │   (RBAC, Teams,   │
                                    │    Quotas, Audit) │
                                    └────────┬─────────┘
                                             │ enforces access
                                             │ across all BCs
                                             v
┌──────────────┐    docs     ┌──────────────────┐   Q/A    ┌────────────────┐
│  BC1: Document├───────────>│  BC2: Ground Truth├────────>│  BC3: Quality   │
│  Management   │            │  Generation       │<────────│  & Coverage     │
└──────────────┘             └────────┬─────────┘ feedback └───────┬────────┘
                                      │                            │
                              Q/A sets│                    quality gates
                                      v                            │
                             ┌──────────────────┐                  │
                             │  BC4: Evaluation  │<────────────────┘
                             │  (Runs, Suites,   │
                             │   Scheduling)     │
                             └──┬───────────┬───┘
                                │           │
                     queries    │           │ results
                                v           v
                  ┌──────────────┐  ┌──────────────────┐
                  │  BC7: Conn.  │  │  BC5: Reporting   │
                  │  Integration │  │  & Monitoring     │
                  └──────┬───────┘  └──────────────────┘
                         │
                  connection_ref
                         │
┌──────────────────┐     │     ┌──────────────────────────┐
│  BC8: Trace &    │     │     │  BC9: Simulation &        │
│  Observability   │─────┼────>│  Agent Testing            │
│  (MLflow import) │     │     │  (IntellAgent, Baselines,  │
└────────┬─────────┘     └────>│   Regression, Scenarios)  │
         │                     └──────────┬───────────────┘
         │ convert to Q/A                 │
         └──────────────────>BC2          │ model tracking
                                          v
                             ┌──────────────────┐
                             │  BC6: Model       │
                             │  Management       │
                             │  (Registry, A/B)  │
                             └──────────────────┘
```

### Data Flow Legend

| Flow | Source BC | Target BC | Data | Trigger |
|------|----------|-----------|------|---------|
| Documents → Q/A Generation | BC1 | BC2 | Document corpus | `POST /qna_generation` |
| Q/A → Quality Scoring | BC2 | BC3 | Question set | Pipeline / manual trigger |
| Quality → Regeneration | BC3 | BC2 | Low coverage feedback | Quality gate failure |
| Q/A → Evaluation | BC2 | BC4 | Finalized ground truth | `POST /evaluation/save_evaluation` |
| Evaluation → Connection | BC4 | BC7 | Questions | During evaluation run |
| Evaluation → Reporting | BC4 | BC5 | Run results | `POST /report_generation` |
| Traces → Q/A | BC8 | BC2 | Converted Q/A pairs | `POST /traces/convert-to-ground-truth` |
| Traces → Scenarios | BC8 | BC9 | Simulation scenarios | `POST /traces/convert-to-scenarios` |
| Evaluation → Baselines | BC4 | BC9 | Suite run metrics | `POST /regression/capture_baseline` |
| Connection → Agent Def | BC7 | BC9 | Connection ref | Agent definition creation |
| Models → Evaluation | BC6 | BC4 | Model version selection | Evaluation configuration |
| Admin → All | BC10 | All | Access control | Every endpoint |
