# SEAL Platform Architecture: New Features & Developer Experience

## Build Status

| Component | Status | Notes |
|-----------|--------|-------|
| Web UI + Evaluation Studio | **Built** | Suites, metrics, results, background execution |
| Simulation / DPO Drift Detection | **Built** | Preferred baselines, drift checks, under Evaluation tab |
| Monitoring + Alerting | **Built** | Policies, anomalies, alerts |
| Model Registry + A/B Testing | **Built** | Registry, health, connections |
| Ground Truth + SME Review | **Built** | QA generation, review workflows |
| ADR-019: Faithfulness/Hallucination | **Proposed** | Wire existing DeepEval metrics into pipeline |
| ADR-020: LLM-as-Judge UI | **Proposed** | Expose G-Eval config through UI forms |
| ADR-021: Agent Trace Evaluation | **Proposed** | Trace ingestion + agentic metrics |
| ADR-022: Red-Teaming | **Proposed** | Integrate Promptfoo/DeepTeam |
| ADR-023: Trace Collection | **Proposed** | Databricks/Langfuse/LangSmith connectors |
| ADR-024: CI/CD Gates + CLI | **Proposed** | `seal-eval` CLI + GitHub Action (future) |
| ADR-025: Multi-Turn Eval | **Proposed** | Conversation-level metrics from DeepEval |

> Diagrams below show the **target architecture** including proposed features. Sections 7-8 (CLI, GitHub Action, Python SDK) are ADR-024 deliverables -- not yet built.

---

## 1. Platform Overview — SEAL as the Unified Evaluation Umbrella

```mermaid
graph TB
    subgraph USERS["Who Uses SEAL"]
        SME["SME / Domain Expert<br/><i>No code required</i>"]
        DEV["Developer<br/><i>API, CLI, CI/CD</i>"]
        MLENG["ML Engineer<br/><i>Model lifecycle</i>"]
    end

    subgraph SEAL["SEAL Platform — Unified Evaluation Orchestrator"]
        direction TB
        UI["Web UI<br/><i>Visual dashboards, config forms,<br/>result browsers</i>"]
        API["REST API<br/><i>Programmatic access to<br/>all platform features</i>"]
        CLI["seal-eval CLI<br/><i>CI/CD integration,<br/>developer workflows</i>"]

        subgraph CORE["Evaluation Engine"]
            EVAL_RUNNER["Evaluation Runner<br/><i>Orchestrates metric computation</i>"]
            SUITE_MGR["Suite Manager<br/><i>Group evals into reusable suites</i>"]
            TRACE_COLLECTOR["Trace Collector<br/><i>Pulls data from observability platforms</i>"]
            DRIFT_ENGINE["Drift Detection<br/><i>DPO preference baselines</i>"]
            SCHEDULER["Scheduler<br/><i>Recurring evaluations</i>"]
        end

        subgraph STORE["MongoDB"]
            Q_STORE[("Question Sets<br/>& Ground Truth")]
            EVAL_STORE[("Evaluation<br/>Results")]
            TRACE_STORE[("Collected<br/>Traces")]
            BASELINE_STORE[("Preference<br/>Baselines")]
            MODEL_STORE[("Model<br/>Registry")]
            POLICY_STORE[("Monitoring<br/>Policies")]
        end
    end

    subgraph METRICS["Metric Libraries (Integrated, Not Rebuilt)"]
        DEEPEVAL["DeepEval<br/><i>40+ metrics: faithfulness,<br/>hallucination, G-Eval, agentic,<br/>multi-turn, bias, toxicity</i>"]
        RAGAS["Ragas<br/><i>Context precision/recall,<br/>tool call accuracy/F1</i>"]
        PROMPTFOO["Promptfoo / DeepTeam<br/><i>Red-teaming, adversarial<br/>attack generation</i>"]
    end

    subgraph TRACE_SOURCES["Tracing Platforms (Data Sources)"]
        DATABRICKS["Databricks / MLflow"]
        LANGFUSE["Langfuse"]
        LANGSMITH["LangSmith"]
        PHOENIX["Arize Phoenix"]
        OPIK["Opik"]
        BRAINTRUST["Braintrust"]
    end

    subgraph TARGETS["Target Systems (What Gets Evaluated)"]
        RAG["RAG Pipelines<br/><i>WEX, Aisera, PnP, CX</i>"]
        AGENTS["AI Agents<br/><i>LangGraph, CrewAI,<br/>OpenAI Agents</i>"]
        CHATBOTS["Chatbots<br/><i>Any HTTP endpoint</i>"]
    end

    SME --> UI
    DEV --> CLI
    DEV --> API
    MLENG --> UI
    MLENG --> API

    UI --> CORE
    API --> CORE
    CLI --> API

    EVAL_RUNNER --> DEEPEVAL
    EVAL_RUNNER --> RAGAS
    EVAL_RUNNER --> PROMPTFOO

    TRACE_COLLECTOR --> DATABRICKS
    TRACE_COLLECTOR --> LANGFUSE
    TRACE_COLLECTOR --> LANGSMITH
    TRACE_COLLECTOR --> PHOENIX
    TRACE_COLLECTOR --> OPIK
    TRACE_COLLECTOR --> BRAINTRUST

    EVAL_RUNNER --> TARGETS

    CORE --> STORE

    style SEAL fill:#e8f4fd,stroke:#1976d2,stroke-width:2px
    style METRICS fill:#f3e5f5,stroke:#7b1fa2,stroke-width:1px
    style TRACE_SOURCES fill:#fff3e0,stroke:#e65100,stroke-width:1px
    style TARGETS fill:#e8f5e9,stroke:#2e7d32,stroke-width:1px
    style USERS fill:#fce4ec,stroke:#c62828,stroke-width:1px
```

---

## 2. Trace Collection Pipeline — How Production Data Flows Into Evaluation

```mermaid
sequenceDiagram
    participant User as End User
    participant App as RAG/Agent App
    participant Trace as Tracing Platform<br/>(Databricks, Langfuse, etc.)
    participant Collector as SEAL Trace Collector<br/>(Background Worker)
    participant Mongo as MongoDB<br/>(collected_traces)
    participant Eval as SEAL Evaluation Engine
    participant UI as SEAL Dashboard

    User->>App: Ask question
    App->>App: Retrieve context, call LLM, use tools
    App->>Trace: Auto-instrumented traces flow to platform

    Note over Collector: Polls every 60s per connection

    Collector->>Trace: fetch traces since last_collected_timestamp
    Trace-->>Collector: Raw traces with spans

    Note over Collector: Extract only eval-relevant fields:<br/>input, output, retrieval_context,<br/>tools_called, model, latency, cost

    Collector->>Mongo: Store normalized trace documents

    alt Auto-Evaluate Enabled
        Eval->>Mongo: Pick up new traces
        Eval->>Eval: Convert to DeepEval LLMTestCase
        Eval->>Eval: Run configured metrics<br/>(faithfulness, hallucination, relevancy, etc.)
        Eval->>Mongo: Store evaluation results
        Eval->>UI: Update dashboards, trigger alerts
    else Manual Evaluation
        UI->>Mongo: SME browses collected traces
        UI->>Eval: "Run Evaluation" on selected traces
        Eval->>Mongo: Store results
    end

    UI-->>User: View scores, drift, alerts
```

---

## 3. New Features Map — ADR-019 through ADR-025

```mermaid
graph LR
    subgraph NEW_METRICS["New Metric Integrations"]
        ADR019["ADR-019<br/><b>Faithfulness &<br/>Hallucination</b><br/><i>Wire DeepEval's<br/>FaithfulnessMetric,<br/>HallucinationMetric</i>"]
        ADR020["ADR-020<br/><b>LLM-as-Judge</b><br/><i>Expose DeepEval G-Eval<br/>via UI. SMEs write criteria<br/>in natural language</i>"]
    end

    subgraph NEW_EVAL_TYPES["New Evaluation Types"]
        ADR021["ADR-021<br/><b>Agent & Tool-Use<br/>Evaluation</b><br/><i>Task completion, tool<br/>correctness from traces</i>"]
        ADR022["ADR-022<br/><b>Red-Teaming</b><br/><i>Promptfoo/DeepTeam<br/>adversarial scans</i>"]
        ADR025["ADR-025<br/><b>Multi-Turn<br/>Conversation</b><br/><i>Session-level metrics<br/>from DeepEval</i>"]
    end

    subgraph NEW_INFRA["New Infrastructure"]
        ADR023["ADR-023<br/><b>Trace Collection</b><br/><i>Connect to Databricks,<br/>Langfuse, LangSmith,<br/>Phoenix, Opik</i>"]
        ADR024["ADR-024<br/><b>CI/CD Gates</b><br/><i>seal-eval CLI +<br/>GitHub Action</i>"]
    end

    ADR023 -->|"feeds traces to"| ADR021
    ADR023 -->|"feeds traces to"| ADR025
    ADR023 -->|"feeds traces to"| ADR019
    ADR024 -->|"triggers"| ADR019
    ADR024 -->|"triggers"| ADR020
    ADR024 -->|"triggers"| ADR022

    style NEW_METRICS fill:#e8f5e9,stroke:#2e7d32
    style NEW_EVAL_TYPES fill:#fff3e0,stroke:#e65100
    style NEW_INFRA fill:#e8f4fd,stroke:#1976d2
```

---

## 4. Developer Experience — How Developers Use SEAL

```mermaid
graph TB
    subgraph DEV_WORKFLOW["Developer Workflow"]
        direction TB

        subgraph SETUP["1. Setup (One-Time)"]
            S1["pip install seal-eval"]
            S2["seal-eval connect add databricks \<br/>  --host https://workspace.databricks.com \<br/>  --token dapi..."]
            S3["seal-eval connect add langfuse \<br/>  --public-key pk-... \<br/>  --secret-key sk-... \<br/>  --host https://cloud.langfuse.com"]
        end

        subgraph DAILY["2. Daily Development"]
            D1["Write/update RAG pipeline or agent"]
            D2["Traces auto-flow to Databricks/Langfuse"]
            D3["SEAL polls and collects eval-ready data"]
        end

        subgraph EVAL_MANUAL["3a. Manual Evaluation"]
            E1["seal-eval run \<br/>  --suite my-rag-suite \<br/>  --source databricks \<br/>  --since 24h"]
            E2["Returns JSON: per-metric scores,<br/>pass/fail vs thresholds"]
        end

        subgraph EVAL_CI["3b. CI/CD Evaluation"]
            CI1["# .github/workflows/eval.yml<br/>- uses: seal-eval/action@v1<br/>  with:<br/>    suite: my-rag-suite<br/>    source: databricks<br/>    threshold: 0.8<br/>    fail-on-drift: true"]
            CI2["PR blocked if faithfulness < 0.8<br/>or drift detected from baseline"]
        end

        subgraph REDTEAM["3c. Red-Team Scan"]
            R1["seal-eval redteam \<br/>  --connection my-chatbot \<br/>  --attacks jailbreak,pii,injection"]
            R2["Returns vulnerability report:<br/>17/50 attacks succeeded"]
        end

        subgraph RESULTS["4. Review Results"]
            RES1["Open SEAL UI → Evaluation tab"]
            RES2["See scores, drift trends,<br/>per-question breakdowns"]
            RES3["SME reviews flagged items,<br/>adds feedback"]
        end
    end

    SETUP --> DAILY
    DAILY --> EVAL_MANUAL
    DAILY --> EVAL_CI
    DAILY --> REDTEAM
    EVAL_MANUAL --> RESULTS
    EVAL_CI --> RESULTS
    REDTEAM --> RESULTS

    style SETUP fill:#f3e5f5,stroke:#7b1fa2
    style DAILY fill:#e8f4fd,stroke:#1976d2
    style EVAL_MANUAL fill:#e8f5e9,stroke:#2e7d32
    style EVAL_CI fill:#fff3e0,stroke:#e65100
    style REDTEAM fill:#fce4ec,stroke:#c62828
    style RESULTS fill:#f5f5f5,stroke:#616161
```

---

## 5. SME vs Developer — Two Personas, One Platform

```mermaid
graph TB
    subgraph SME_PATH["SME Path (No Code)"]
        direction TB
        SME_1["Open SEAL Web UI"]
        SME_2["Configure evaluation suite<br/><i>Pick metrics from dropdown:<br/>faithfulness, hallucination,<br/>relevancy, bias, toxicity</i>"]
        SME_3["Define LLM-as-Judge criteria<br/><i>'Does the response cite<br/>specific policy numbers?'</i>"]
        SME_4["Set monitoring policies<br/><i>Alert if faithfulness < 0.85<br/>on production traces</i>"]
        SME_5["Review results & provide feedback<br/><i>Per-question drill-down,<br/>approve/reject, add comments</i>"]
        SME_6["Capture preferred baseline<br/><i>Lock current behavior as<br/>the gold standard</i>"]

        SME_1 --> SME_2 --> SME_3 --> SME_4 --> SME_5 --> SME_6
    end

    subgraph DEV_PATH["Developer Path (Code-First)"]
        direction TB
        DEV_1["Install seal-eval CLI"]
        DEV_2["Connect trace sources<br/><i>seal-eval connect add<br/>databricks --host ... --token ...</i>"]
        DEV_3["Run eval from terminal<br/><i>seal-eval run --suite prod-rag<br/>--source databricks --since 1h</i>"]
        DEV_4["Add to CI/CD pipeline<br/><i>GitHub Action with<br/>pass/fail thresholds</i>"]
        DEV_5["Run red-team scan<br/><i>seal-eval redteam<br/>--attacks jailbreak,injection</i>"]
        DEV_6["Query results via API<br/><i>GET /api/evaluations/{id}/results<br/>for custom dashboards</i>"]

        DEV_1 --> DEV_2 --> DEV_3 --> DEV_4 --> DEV_5 --> DEV_6
    end

    subgraph SHARED["Shared Evaluation Engine"]
        ENGINE["Same suites, same metrics,<br/>same thresholds, same results<br/><br/><i>SME configures it.<br/>Developer triggers it.<br/>Both see the same data.</i>"]
    end

    SME_PATH --> ENGINE
    DEV_PATH --> ENGINE

    style SME_PATH fill:#e8f5e9,stroke:#2e7d32,stroke-width:2px
    style DEV_PATH fill:#e8f4fd,stroke:#1976d2,stroke-width:2px
    style SHARED fill:#fff3e0,stroke:#e65100,stroke-width:2px
```

---

## 6. Trace Collection Detail — Per-Platform Extractors

```mermaid
graph LR
    subgraph PLATFORMS["Tracing Platforms"]
        DB["Databricks/MLflow<br/><i>mlflow.search_traces()<br/>Built-in extraction helpers</i>"]
        LF["Langfuse<br/><i>LangfuseAPI.trace.list()<br/>Observation tree walking</i>"]
        LS["LangSmith<br/><i>Client.list_runs()<br/>Child run iteration</i>"]
        PH["Phoenix<br/><i>Client.traces.get_traces()<br/>OpenInference structured docs</i>"]
        OP["Opik<br/><i>Opik.search_traces()<br/>OQL filter language</i>"]
    end

    subgraph EXTRACTORS["Per-Platform Extractors"]
        direction TB
        EX_DB["DatabricksExtractor<br/><i>Uses mlflow.genai.utils:<br/>extract_retrieval_context()<br/>extract_tools_called()<br/>extract_request/response()</i>"]
        EX_LF["LangfuseExtractor<br/><i>Walks obs[type=retriever]<br/>Parses freeform JSON output</i>"]
        EX_LS["LangSmithExtractor<br/><i>Walks run[type=retriever]<br/>Extracts documents[].page_content</i>"]
        EX_PH["PhoenixExtractor<br/><i>Reads retrieval.documents[]<br/>.document.content (structured)</i>"]
        EX_OP["OpikExtractor<br/><i>search_spans() with filters</i>"]
    end

    subgraph NORMALIZE["Normalized Output"]
        DOC["collected_traces document<br/><br/>input: 'What is the refund policy?'<br/>actual_output: 'Our policy states...'<br/>retrieval_context: ['Policy doc p.3...']<br/>tools_called: ['search_kb']<br/>model: 'gpt-4o'<br/>latency_ms: 1240<br/>cost_usd: 0.003<br/>tokens: {in: 150, out: 89}"]
    end

    subgraph EVAL["Evaluation"]
        TC["Convert to DeepEval<br/>LLMTestCase"]
        METRICS["Run metrics:<br/>faithfulness, hallucination,<br/>relevancy, correctness,<br/>tool_correctness, bias, toxicity"]
    end

    DB --> EX_DB
    LF --> EX_LF
    LS --> EX_LS
    PH --> EX_PH
    OP --> EX_OP

    EX_DB --> DOC
    EX_LF --> DOC
    EX_LS --> DOC
    EX_PH --> DOC
    EX_OP --> DOC

    DOC --> TC --> METRICS

    style PLATFORMS fill:#fff3e0,stroke:#e65100
    style EXTRACTORS fill:#e8f4fd,stroke:#1976d2
    style NORMALIZE fill:#f5f5f5,stroke:#616161
    style EVAL fill:#e8f5e9,stroke:#2e7d32
```

---

## 7. End-to-End Feature Flow — From Existing to New

```mermaid
graph TB
    subgraph EXISTING["Existing Features (Built)"]
        E_DATA["Data Studio<br/><i>Document extraction,<br/>corpus creation</i>"]
        E_GT["Ground Truth<br/><i>QA generation,<br/>SME review</i>"]
        E_EVAL["Evaluation Studio<br/><i>Suites, DeepEval metrics,<br/>background execution</i>"]
        E_SIM["Simulation<br/><i>DPO baselines,<br/>drift detection</i>"]
        E_MON["Monitoring<br/><i>Policies, anomalies,<br/>alerts</i>"]
        E_MODEL["Model Registry<br/><i>A/B testing, health,<br/>connections</i>"]
    end

    subgraph NEW["New Features (ADR-019 to ADR-025)"]
        N_FAITH["Faithfulness &<br/>Hallucination<br/><i>ADR-019</i>"]
        N_JUDGE["LLM-as-Judge<br/><i>ADR-020</i>"]
        N_AGENT["Agent Eval<br/><i>ADR-021</i>"]
        N_RED["Red-Teaming<br/><i>ADR-022</i>"]
        N_TRACE["Trace Collection<br/><i>ADR-023</i>"]
        N_CICD["CI/CD Gates<br/><i>ADR-024</i>"]
        N_MULTI["Multi-Turn<br/><i>ADR-025</i>"]
    end

    subgraph INTEGRATIONS["Libraries Integrated"]
        I_DE["DeepEval<br/><i>faithfulness, hallucination,<br/>G-Eval, agentic metrics,<br/>multi-turn metrics</i>"]
        I_RA["Ragas<br/><i>context precision/recall,<br/>tool call accuracy</i>"]
        I_PF["Promptfoo / DeepTeam<br/><i>50+ attack plugins</i>"]
        I_ML["MLflow<br/><i>trace extraction helpers</i>"]
        I_LF["Langfuse SDK<br/><i>trace reading API</i>"]
        I_LS["LangSmith SDK<br/><i>run reading API</i>"]
    end

    %% Existing connections
    E_GT -->|"provides ground truth"| E_EVAL
    E_EVAL -->|"results feed"| E_MON
    E_EVAL -->|"baselines captured from"| E_SIM
    E_MODEL -->|"connections used by"| E_EVAL

    %% New features enhance existing
    N_FAITH -.->|"adds metrics to"| E_EVAL
    N_JUDGE -.->|"adds custom criteria to"| E_EVAL
    N_AGENT -.->|"new eval type in"| E_EVAL
    N_RED -.->|"safety scans feed"| E_MON
    N_TRACE -.->|"production data into"| E_EVAL
    N_CICD -.->|"automates"| E_EVAL
    N_MULTI -.->|"session eval in"| E_EVAL
    N_TRACE -.->|"enables"| N_AGENT
    N_TRACE -.->|"enables"| N_MULTI

    %% Library integrations
    I_DE -.-> N_FAITH
    I_DE -.-> N_JUDGE
    I_DE -.-> N_AGENT
    I_DE -.-> N_MULTI
    I_RA -.-> N_FAITH
    I_RA -.-> N_AGENT
    I_PF -.-> N_RED
    I_ML -.-> N_TRACE
    I_LF -.-> N_TRACE
    I_LS -.-> N_TRACE

    style EXISTING fill:#e8f5e9,stroke:#2e7d32,stroke-width:2px
    style NEW fill:#e8f4fd,stroke:#1976d2,stroke-width:2px
    style INTEGRATIONS fill:#f3e5f5,stroke:#7b1fa2,stroke-width:1px
```

---

## 8. Developer Quick Reference (ADR-024 — Proposed, Not Yet Built)

> This section describes the **target developer experience** from ADR-024. The CLI, GitHub Action, and Python SDK are not yet implemented.

### Install & Connect
```bash
pip install seal-eval

# Connect to Databricks (P1)
seal-eval connect add databricks \
  --host https://my-workspace.cloud.databricks.com \
  --token dapi_xxxx \
  --experiment-id 12345

# Connect to Langfuse (P2)
seal-eval connect add langfuse \
  --host https://cloud.langfuse.com \
  --public-key pk-lf-xxxx \
  --secret-key sk-lf-xxxx

# Test connection
seal-eval connect test databricks
```

### Run Evaluations
```bash
# Evaluate last 24h of production traces
seal-eval run \
  --suite production-rag-v2 \
  --source databricks \
  --since 24h \
  --metrics faithfulness,hallucination,relevancy

# Evaluate with pass/fail threshold (for CI/CD)
seal-eval run \
  --suite production-rag-v2 \
  --source databricks \
  --since 1h \
  --threshold 0.85 \
  --exit-code-on-fail

# Run red-team scan
seal-eval redteam \
  --connection my-chatbot \
  --attacks jailbreak,prompt-injection,pii-leakage \
  --max-attacks 50

# Check drift against preferred baseline
seal-eval drift-check \
  --baseline baseline-2026-03-15 \
  --source databricks \
  --since 24h
```

### CI/CD Integration
```yaml
# .github/workflows/eval-gate.yml
name: Evaluation Gate
on:
  pull_request:
    branches: [main]
  schedule:
    - cron: '0 6 * * *'  # Daily 6am

jobs:
  evaluate:
    runs-on: ubuntu-latest
    steps:
      - uses: seal-eval/action@v1
        with:
          host: ${{ secrets.SEAL_HOST }}
          api-key: ${{ secrets.SEAL_API_KEY }}
          suite: production-rag-v2
          source: databricks
          since: 24h
          threshold: 0.85
          fail-on-drift: true
          metrics: faithfulness,hallucination,relevancy,bias
```

### Python SDK
```python
from seal_eval import SealClient

client = SealClient(host="https://seal.internal", api_key="...")

# Run evaluation on collected traces
result = client.evaluate(
    suite_id="production-rag-v2",
    source="databricks",
    since="24h",
    metrics=["faithfulness", "hallucination", "relevancy"],
)

print(f"Overall: {'PASS' if result.passed else 'FAIL'}")
for metric in result.metrics:
    print(f"  {metric.name}: {metric.score:.4f} (threshold: {metric.threshold})")

# Check drift
drift = client.drift_check(
    baseline_id="baseline-2026-03-15",
    source="databricks",
    since="24h",
)
print(f"Drift detected: {drift.has_drift}")
for m in drift.drifted_metrics:
    print(f"  {m.name}: {m.baseline:.4f} -> {m.current:.4f} (delta: {m.delta:+.4f})")
```
