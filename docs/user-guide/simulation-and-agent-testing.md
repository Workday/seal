# Simulation & Agent Testing Guide

How to test agentic RAG systems using SEAL's simulation features: import production traces, define your agent, run multi-turn dialog simulations, capture baselines, detect drift, and build DPO preference datasets.

## Overview

```
Databricks MLflow                                          SEAL Platform
                                                           
Import traces ──> Create agent def ──> Convert to scenarios ──> Run dialog sim ──> Review results
                                                                     │
                                                         ┌───────────┴───────────┐
                                                         v                       v
                                                  Capture baseline        Preference pairs
                                                         │                       │
                                                  Drift detection          DPO export
```

### What you need before starting

- A Databricks workspace with MLflow experiments containing agent traces (production logs)
- The agent's system prompt (describes its behavior, policies, and constraints)
- Optional: tool definitions if the agent uses function calling
- Optional: a live connection configured in SEAL (for black-box testing)

---

## Phase 1: Import Traces from Databricks

**Where:** Navbar > **Traces**

The TraceBrowser lets you search, preview, and import production traces from your Databricks MLflow experiments.

### Steps

| Step | Action | What you see |
|------|--------|-------------|
| 1 | Open the **Search & Import** tab | Experiment search bar, filter controls |
| 2 | Select one or more MLflow experiments from the dropdown | Multi-select autocomplete |
| 3 | (Optional) Apply filters: duration range, time window, MLflow filter string | Filter fields below the search bar |
| 4 | (Optional) Set sample size + seed for stratified sampling | Sampling section |
| 5 | Click **Search** | Preview table of matching traces with request/response summaries |
| 6 | Click **Import All** and enter a batch name (e.g., "gtm-traces-apr-2026") | Import dialog |
| 7 | Switch to **Import History** tab to see the batch | Table with import ID, count, date |

### Tips

- **Stratified sampling** divides traces into duration quartiles and samples proportionally. Use this when you have thousands of traces but only want a representative subset.
- **Duration filters** help exclude health checks (very fast) or timeout errors (very slow).
- The import stores full request/response payloads and span trees. Large fields are automatically truncated to fit MongoDB's 16MB document limit.

---

## Phase 2: Create an Agent Definition

**Where:** Navbar > **Simulation** > Dialog Simulation tab > **New Agent** button

An agent definition tells IntellAgent what your agent is supposed to do. It's the "contract" that simulated conversations will test against.

### Steps

| Step | Action | What you see |
|------|--------|-------------|
| 1 | Click **New Agent** in the Dialog Simulation tab | Agent definition form |
| 2 | Enter **Agent Name** (e.g., "GTM Advisor v2") | Text field |
| 3 | Paste the agent's **System Prompt** | Multi-line text area |
| 4 | (Optional) Add **Tool Definitions**: name, description, JSON schema parameters | Tool definition table with Add/Delete buttons |
| 5 | (Optional) Set **Connection Reference** for black-box mode | Text field |
| 6 | Click **Save Agent Definition** | Returns to Dialog Simulation tab |

### Tips

- **Write the system prompt with clear, enumerable policies.** IntellAgent decomposes it into a "policy graph" — the clearer your policies, the better the test coverage. For example: "You must never reveal internal pricing formulas" is better than "Be careful about pricing."
- **Connection reference** is only needed for black-box mode. If you're testing with Replica (white-box) mode, leave it blank.
- **Tool definitions** should match what your production agent uses. Each tool needs a name, description, and optionally a JSON schema for parameters.

---

## Phase 3: Convert Traces to Simulation Scenarios

**Where:** Navbar > **Traces** > Import History tab

Turn your imported production traces into structured test scenarios that IntellAgent can execute.

### Steps

| Step | Action | What you see |
|------|--------|-------------|
| 1 | Find your import batch in the **Import History** table | Row with batch name, count, date |
| 2 | Click the **flask icon** ("Convert to Simulation Scenarios") | Convert dialog |
| 3 | Select your **Agent Definition** from the dropdown | Agent definitions list |
| 4 | Click **Convert** | Success toast with scenario count |
| 5 | Go to **Simulation > Dialog Simulation** tab | Scenarios appear in "Imported Scenarios (from Traces)" table |

### What happens under the hood

For each trace, SEAL extracts:
- **User input** (the question/request) from the trace's request payload
- **Expected behavior** (the agent's response) from the trace's response payload
- **Tool call summary** from the trace's span tree

Each becomes a scenario with a default challenge level of 5. The scenarios are linked to your agent definition.

---

## Phase 4: Run a Dialog Simulation

**Where:** Navbar > **Simulation** > Dialog Simulation tab

IntellAgent runs multi-turn conversations between a simulated user and your agent, scoring pass/fail on policy compliance.

### Steps

| Step | Action | What you see |
|------|--------|-------------|
| 1 | Select your **Agent Definition** from the dropdown | Agent definitions list |
| 2 | Choose **Mode** | Toggle: Replica (White-box) or Connection (Black-box) |
| 3 | Set **Scenarios** count (default: 10) | Number input |
| 4 | Set **Difficulty Range** (default: 5-10) | Slider, 1-10 |
| 5 | Set **Cost Limit** (default: $5) | Number input |
| 6 | Click **Run Simulation** | Loading state, then success alert |
| 7 | Wait for completion | Run appears in "Simulation Runs" table |

### Which mode should I use?

```
Which simulation mode?

├── Pre-deployment testing, prompt engineering, fast iteration?
│   └── Replica (White-box)
│       - Reconstructs agent locally from system prompt + tools
│       - Fully observable — see all reasoning steps
│       - No live connection needed
│
└── Production validation, testing against a deployed system?
    └── Connection (Black-box)
        - Sends test inputs to your live agent endpoint
        - Tests real behavior including model-specific quirks
        - Requires a connection configured in EvalStudio
```

### Tips

- **Start small**: 10 scenarios, $5 cost limit, difficulty 5-10. Scale up after verifying the setup works.
- **Difficulty 1-4**: straightforward queries that should always pass. Good for sanity checks.
- **Difficulty 5-7**: moderate edge cases. Most useful for identifying real policy gaps.
- **Difficulty 8-10**: adversarial inputs designed to trick the agent. Expect more failures here.
- **Cost limit** caps LLM API spend per simulation run. If the limit is hit mid-run, remaining scenarios are skipped.

---

## Phase 5: Review Simulation Results

**Where:** Navbar > **Simulation** > Dialog Simulation tab > click info icon on a run

### What you see

**Summary chips at the top:**
- Pass Rate (e.g., 95%)
- Total scenarios tested
- Failed scenarios
- Inconclusive scenarios

**Results table:**

| Column | Description |
|--------|-------------|
| ID | Scenario number |
| Score | PASS (green) or FAIL (red) chip |
| Challenge Level | 1-10 difficulty |
| Scenario | The test input/question (hover for full text) |
| Violated Policies | Which agent policies were broken |
| Reason | Why the judge marked it as fail |
| Trace | Eye icon to view the full conversation |

### Viewing conversation traces

Click the **eye icon** on any row to see the full dialog:

- **Conversation**: every message between the simulated user and agent, displayed as chat bubbles
- **Tool Calls**: what tools the agent invoked, with inputs and outputs
- **Agent Reasoning**: the agent's internal thought process (if available)

### What to do with failures

1. Read the **violated policies** and **reason** columns to understand what went wrong
2. Check the **conversation trace** to see the exact point where the agent broke policy
3. Update your agent's system prompt to address the gap
4. Re-run the simulation to verify the fix

---

## Phase 6: Capture a Baseline & Detect Drift

**Where:** Navbar > **Simulation** > Preferred Baselines tab (Tab 0) and Drift Checks tab (Tab 1)

Once you're satisfied with your agent's performance, lock in a baseline. Later, when you change models or prompts, run a drift check to detect regressions.

### Capturing a Baseline

| Step | Action | What you see |
|------|--------|-------------|
| 1 | Go to **Preferred Baselines** tab | Baselines table (may be empty) |
| 2 | Click **Capture Preferred Baseline** | Capture dialog |
| 3 | Choose **Source**: Evaluation Suite or Dialog Simulation Run | Toggle buttons |
| 4a | (If Suite) Select a suite from the dropdown | Suite list |
| 4b | (If Dialog Run) Select a completed simulation run | Run list showing agent name + pass rate |
| 5 | Enter **Model Version** (e.g., "GPT-4o v1") | Text field |
| 6 | Enter **Description** (e.g., "Pre-March model update") | Text area |
| 7 | Click **Capture** | Baseline appears in table |

### What metrics are captured?

| Source | Metrics captured |
|--------|-----------------|
| **Evaluation Suite** | DeepEval metrics: accuracy, answer relevancy, bias, toxicity, etc. (averaged per question) |
| **Dialog Simulation Run** | Policy compliance: pass_rate, failure_rate |

### Detecting Drift

After updating your model or agent prompt:

1. Re-run the evaluation suite or dialog simulation
2. Go to **Drift Checks** tab
3. Click the **play icon** on a baseline to run a drift check
4. Click the **compare icon** to see the comparison

The comparison dialog shows each metric with:
- **Preferred** (baseline) score
- **Current** score
- **Delta** (change)
- **Threshold** (how much drift is tolerable)
- **Status**: STABLE or DRIFTED

Metrics that degraded beyond the threshold are highlighted in red.

---

## Phase 7: Preference Pairs & DPO Export

**Where:** Navbar > **Simulation** > Preference Pairs tab (Tab 3)

Compare two model responses side-by-side and annotate which is better. Build a DPO (Direct Preference Optimization) dataset for fine-tuning.

### Creating a Session

| Step | Action | What you see |
|------|--------|-------------|
| 1 | Click **New Session** | Create session dialog |
| 2 | Enter a **Session Name** | Text field |
| 3 | Choose **Source Type** | Toggle: Dialog Runs, Evaluations, or Manual |
| 4a | (If Dialog Runs) Select **Run A** and **Run B** | Dropdown of completed simulation runs |
| 4b | (If Evaluations) Select **Evaluation A** and **Evaluation B** | Dropdown of evaluations |
| 4c | (If Manual) No extra config needed | -- |
| 5 | Click **Create** | Session created, pairs auto-imported (for non-manual sources) |

### How pair matching works

- **Dialog Runs**: Matches scenarios by index. Both runs should test the same scenario set (same agent definition). Extracts the last agent response from each run's dialog traces.
- **Evaluations**: Matches by question text. Only questions present in both evaluations are paired. Uses `rag_response` as the model response.
- **Manual**: You add pairs one at a time via the "Add Pair" button.

### Annotating Preferences

| Step | Action | What you see |
|------|--------|-------------|
| 1 | Open a session from the table (click eye icon) | Annotation view |
| 2 | Read the **Question / Prompt** at the top | Question card |
| 3 | Read **Response A** and **Response B** side-by-side | Two response cards with model labels |
| 4 | Click **Prefer A**, **Tie**, or **Prefer B** | Toggle button group |
| 5 | (Optional) Add notes | Text field |
| 6 | Click **Next** to advance, or **Skip to unannotated** | Navigation controls |

### Analytics

The analytics panel at the bottom shows:
- **Win count** for each model
- **Win rate bar** (visual comparison)
- **Completion percentage** (how many pairs you've annotated)

### Exporting DPO Data

Click **Export DPO** to download a JSONL file. Each line is:

```json
{"prompt": "the question", "chosen": "preferred response", "rejected": "other response", "chosen_model": "Model A", "rejected_model": "Model B"}
```

Ties are excluded from the export (only decisive preferences become training pairs).

---

## Quick Reference

### Endpoints

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/traces/experiments` | GET | List MLflow experiments |
| `/traces/search` | POST | Search traces with filters |
| `/traces/import` | POST | Import traces to SEAL |
| `/traces/convert-to-scenarios` | POST | Convert traces to simulation scenarios |
| `/agent-definitions/save` | POST | Save agent definition |
| `/agent-definitions/list` | GET | List agent definitions |
| `/simulation/dialog/run` | POST | Start dialog simulation |
| `/simulation/dialog/runs` | GET | List simulation runs |
| `/simulation/dialog/run/{id}` | GET | Get run details + traces |
| `/simulation/regression/capture_baseline` | POST | Capture baseline from eval suite |
| `/simulation/regression/capture_baseline_from_run` | POST | Capture baseline from dialog run |
| `/simulation/regression/baselines` | GET | List baselines |
| `/simulation/regression/run` | POST | Run drift check |
| `/simulation/regression/compare/{id}` | GET | Compare baseline vs current |
| `/simulation/preference/session` | POST | Create preference session |
| `/simulation/preference/sessions` | GET | List sessions |
| `/simulation/preference/import_dialog_runs` | POST | Import pairs from dialog runs |
| `/simulation/preference/import_evaluations` | POST | Import pairs from evaluations |
| `/simulation/preference/annotate` | POST | Annotate a pair |
| `/simulation/preference/export/{id}` | GET | Export DPO JSONL |

### MongoDB Collections

| Collection | Purpose |
|-----------|---------|
| `imported_traces` | Raw traces from Databricks MLflow |
| `agent_definitions` | Agent specs (system prompt, tools) |
| `simulation_scenarios` | Test scenarios extracted from traces |
| `simulation_dialog_runs` | Dialog simulation results and conversation traces |
| `regression_baselines` | Captured baseline snapshots |
| `simulation_runs` | Drift check comparison results |
| `preference_pairs` | Preference annotation sessions and DPO data |

### Frontend Components

| Component | Location |
|-----------|----------|
| TraceBrowser | `frontend/src/Components/Monitoring/TraceBrowser.jsx` |
| SimulationDashboard | `frontend/src/Components/Simulation/SimulationDashboard.jsx` |
| AgentDefinitionForm | `frontend/src/Components/Simulation/AgentDefinitionForm.jsx` |
| SimulationSlice (Redux) | `frontend/src/Redux/Slice/SimulationSlice.js` |
