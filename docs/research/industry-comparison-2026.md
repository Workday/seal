# SEAL Platform: Industry Landscape Analysis and Integration Strategy (Q1 2026)

## Executive Summary

SEAL (Systematic Evaluation and Alignment Lab) is **not a competitor to low-level evaluation libraries** like DeepEval, Ragas, or Promptfoo. SEAL is the **unified orchestration platform** that brings these specialized tools under one umbrella, providing a cohesive experience for both **SMEs (Subject Matter Experts)** and **developers**. Think of SEAL as what Kubernetes is to containers, or what Airflow is to data pipelines -- an integration layer that makes a fragmented ecosystem usable.

The evaluation ecosystem today is deeply fragmented: Ragas for RAG metrics, DeepEval for agent/multi-turn metrics, Promptfoo for red-teaming, Arize Phoenix for tracing, MLflow for experiment tracking -- each requiring separate setup, separate APIs, separate UIs. **SEAL's value proposition is eliminating this fragmentation.**

This document analyzes 12 platforms and 80+ papers to identify which tools and capabilities SEAL should **integrate** (not rebuild), and where SEAL's orchestration UX, workflow management, and SME-friendly interfaces create unique value.

**Key findings:**

1. SEAL already integrates DeepEval for metrics and has strong foundations in evaluation suites, simulation/drift detection, monitoring with policy-based alerting, model registry with A/B testing, and SME review workflows. No other platform combines all of these in one place.

2. The **integration gaps** are: SEAL should add connectors for (a) faithfulness/hallucination metrics (available in DeepEval/Ragas -- needs pipeline wiring), (b) agent/tool-use metrics (available in DeepEval v3.9+), (c) LLM-as-judge (available in DeepEval G-Eval), (d) red-teaming via Promptfoo/DeepTeam integration, (e) CI/CD hooks for developer workflows, (f) tracing ingestion from OpenTelemetry/Langfuse/Phoenix.

3. SEAL's **unique differentiator** is the SME-friendly UX layer: non-technical users can configure evaluations, review results, set monitoring policies, and manage model lifecycles without writing code. No open-source tool offers this today -- they all require Python/CLI expertise.

---

## SEAL Platform Current Features

Based on analysis of the platform codebase (ADR-001 through ADR-018) and frontend components:

### Evaluation Studio (ADR-006)
- **Evaluation configuration**: Name, connection, question set binding
- **Connections**: Support for multiple RAG/chatbot targets (wex, aisera, pnp, cx) with per-target API configuration
- **DeepEval metrics integration**: accuracy_correctness_deepeval, answer_relevancy, answer_correctness, answer_semantic_similarity, bias, toxicity
- **Evaluation suites**: Group multiple evaluations into reusable suites for batch execution
- **Result accumulation**: Each run appends results enabling historical trend tracking
- **Background execution**: Evaluations run in background threads with status polling
- **Bulk upload**: Direct Q/A pair evaluation via file upload
- **Question type selection**: Accuracy, Toxicity, Bias categories

### Simulation and Drift Detection (ADR-015)
- **Preferred baselines**: Capture model behavior snapshots as reference points
- **Drift checks**: Run regression tests comparing current behavior against preferred baselines
- **Per-metric threshold comparison**: Delta, threshold, and status (STABLE/DRIFTED) per metric
- **Preference pairs**: Side-by-side comparison annotation (Prefer A / Tie / Prefer B) from dialog runs or evaluations
- **DPO JSONL export**: Export annotated preference pairs for fine-tuning (chosen/rejected format)
- **Dialog run baselines**: Capture simulation pass rates as regression baselines (in addition to eval suite baselines)
- **DPO trajectory concept**: Preferred baseline represents the "chosen" behavior; drift represents deviation

### Monitoring Dashboard (ADR-007, ADR-012)
- **Drift analysis**: Historical mean vs. recent mean, z-score, trend direction (improving/degrading/stable)
- **Anomaly detection**: Statistical bounds (mean, std dev, lower/upper bounds), anomaly count per metric
- **Monitoring policies**: Configurable metric + operator + threshold + severity + alert channels
- **Alert history**: Time-based alert retrieval with severity classification (critical/warning/info)
- **Evaluation comparison**: Side-by-side metric comparison between two evaluations
- **Summary cards**: Total runs, active policies, recent violations, anomalies detected

### Model Management (Model Registry)
- **Model registry**: Register models with name, version, endpoint, provider, tags
- **Model health**: Overall health score with metric breakdown, health status (healthy/degraded/unhealthy)
- **A/B testing**: Create tests with model A vs model B, traffic split, status tracking, winner determination
- **Model comparison**: Side-by-side metric comparison between two models on a given evaluation
- **Model deprecation**: Lifecycle management for model versions
- **Connections management**: Integrated as fourth tab in model registry

### Quality Subsystem (ADR-004)
- **Multi-dimensional quality scoring**: Quality, grammatical accuracy, coverage per Q/A pair
- **Topic-based aggregation**: Hierarchical TreeMap visualization with drill-down
- **SME feedback loop**: Per-topic feedback and comments
- **LLM-based validation**: Question relevance and structural validation

### Additional Capabilities
- **Document extraction and corpus creation** (ADR-002)
- **Ground truth generation** (ADR-003)
- **Graph-based knowledge extraction** (ADR-008, ADR-016)
- **Topic modeling and categorization** (ADR-009)
- **Scheduled recurring evaluations** (ADR-014)
- **Multi-tenancy with access control** (ADR-013)
- **User labeling and SME review workflows** (ADR-011)

---

## Industry Platform Comparison Matrix

Legend: Full = fully implemented, Partial = partially implemented, Planned = on roadmap, None = not available

| Feature Category | SEAL | LangSmith | Ragas | DeepEval | TruLens | Arize Phoenix | Braintrust | Promptfoo | Giskard | Galileo | NVIDIA NeMo | MLflow LLM |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **RAG Eval Metrics** | | | | | | | | | | | | |
| Answer Correctness | Full | Full | Full | Full | Full | Full | Full | Full | Full | Full | Full | Full |
| Answer Relevancy | Full | Full | Full | Full | Full | Full | Full | Full | Full | Full | Full | Full |
| Semantic Similarity | Full | Partial | Full | Full | Full | Full | Full | None | Partial | Full | Partial | Full |
| Faithfulness/Groundedness | None | Full | Full | Full | Full | Full | Full | Full | Full | Full | Full | Full |
| Hallucination Detection | None | Full | Partial | Full | Full | Full | Full | Full | Full | Full | Full | Full |
| Context Precision/Recall | None | Partial | Full | Full | Full | Full | Partial | Full | Full | Full | Full | Full |
| Citation Verification | None | None | Partial | None | None | None | None | None | None | Full | None | None |
| **Safety and Bias** | | | | | | | | | | | | |
| Bias Detection | Full | Full | Full | Full | Full | Full | Full | Full | Full | Full | Full | Full |
| Toxicity Detection | Full | Full | Full | Full | Full | Full | Full | Full | Full | Full | Full | Full |
| Red-Teaming/Adversarial | None | None | None | Full | Partial | None | None | Full | Full | Partial | Full | None |
| Vulnerability Scanning | None | None | None | Full | None | None | None | Full | Full | None | Full | None |
| Safety Guardrails | None | None | None | Partial | Full | None | None | Partial | Full | Full | Full | None |
| **Agent Evaluation** | | | | | | | | | | | | |
| Tool-Use/Function Call Eval | None | Full | Full | Full | None | Full | Partial | Full | None | Partial | Partial | None |
| Task Completion Scoring | None | Full | Partial | Full | None | Partial | Partial | Full | None | None | Partial | None |
| Multi-Step Agent Traces | None | Full | Partial | Full | None | Full | Partial | Partial | None | None | None | None |
| Agent Session Recording | None | Full | None | Full | None | Full | Full | None | None | None | None | None |
| **Evaluation Methods** | | | | | | | | | | | | |
| LLM-as-Judge (G-Eval) | None | Full | Full | Full | Full | Full | Full | Full | Full | Full | Full | Full |
| Custom Metric Definition | Partial | Full | Full | Full | Full | Full | Full | Full | Full | Full | Full | Full |
| Multi-Turn Conversation Eval | None | Full | Partial | Full | Partial | Partial | Partial | Full | Partial | Partial | Partial | None |
| Multimodal Evaluation | None | Partial | None | Full | None | Partial | None | Partial | None | Partial | Partial | None |
| Arena-Style Comparison | None | None | None | Full | None | None | None | Full | None | None | None | None |
| **Simulation and Regression** | | | | | | | | | | | | |
| Baseline Capture | Full | Full | Partial | Full | Partial | Full | Full | Full | Full | Full | Partial | Partial |
| Drift Detection | Full | Full | None | Full | Full | Full | Full | Full | Partial | Full | Partial | Partial |
| Regression Testing | Full | Full | Partial | Full | Full | Full | Full | Full | Full | Full | Partial | Partial |
| A/B Model Testing | Full | Partial | None | Partial | None | Full | Full | Full | None | Full | None | None |
| DPO/Preference Evaluation | Full | None | None | Full | None | None | None | Full | None | None | None | None |
| **Monitoring** | | | | | | | | | | | | |
| Production Monitoring | Full | Full | None | Full | Full | Full | Full | None | None | Full | Partial | Partial |
| Policy-Based Alerting | Full | Full | None | Full | Full | Full | Full | None | None | Full | Partial | None |
| Anomaly Detection | Full | Partial | None | Partial | Full | Full | Full | None | None | Full | None | None |
| Trend Analysis | Full | Full | None | Full | Full | Full | Full | None | None | Full | None | Partial |
| **Model Management** | | | | | | | | | | | | |
| Model Registry | Full | None | None | None | None | None | Partial | None | None | None | None | Full |
| Model Health Scoring | Full | None | None | None | None | None | None | None | None | None | None | Partial |
| Model Versioning | Full | None | None | None | None | None | Partial | None | None | None | None | Full |
| **Infrastructure** | | | | | | | | | | | | |
| Tracing/Observability | Partial | Full | None | Full | Full | Full | Full | None | None | Full | None | Full |
| CI/CD Integration | None | Full | Full | Full | None | None | Full | Full | Full | None | Partial | Full |
| SDK/API-First | Partial | Full | Full | Full | Full | Full | Full | Full | Full | Full | Full | Full |
| Prompt Optimization | Planned | Full | None | None | None | None | Full | Full | None | Full | None | None |
| Synthetic Test Generation | Full | Partial | Full | Full | Partial | None | Partial | Full | Full | Partial | Partial | None |

---

## Detailed Platform Analysis

### 1. LangSmith (by LangChain)

**Overview**: LangSmith is the commercial evaluation and observability platform from LangChain. It provides end-to-end tracing, evaluation, dataset management, and production monitoring integrated tightly with the LangChain/LangGraph ecosystem.

**Key differentiators**:
- Deep LangChain/LangGraph integration with automatic trace collection
- Full agent trace visualization with step-by-step execution views
- Online evaluation (evaluate production traces in real-time)
- Annotation queues for human review workflows
- Prompt versioning and management (prompt hub)
- Dataset management with automatic versioning

**Metrics**: Correctness, faithfulness, helpfulness, harmfulness, custom LLM-as-judge evaluators, string/embedding distance metrics.

**Pricing**: Free tier (limited traces), Plus ($39/seat/month), Enterprise (custom).

**Relevance to SEAL**: LangSmith is the most comprehensive competitor for production LLM evaluation. Its tracing and agent evaluation capabilities represent the most significant gaps in SEAL.

---

### 2. Ragas (v0.4.3, Jan 2026)

**Overview**: Open-source RAG evaluation framework focused on component-level and end-to-end RAG pipeline metrics. Recently migrated all metrics to a "collections API" for composable evaluation.

**Key differentiators**:
- Purpose-built for RAG pipeline evaluation (retrieval + generation)
- Knowledge graph-based test data generation
- DSPy integration for prompt optimization (v0.4.3 with MIPROv2)
- Synthetic test set generation from documents
- Metrics collections API for composable evaluation
- Tool call accuracy and F1 metrics for agent eval

**Metrics**: Faithfulness, answer relevancy, context precision, context recall, context entity recall, noise sensitivity, answer semantic similarity, answer correctness, topic adherence, SQL semantic equivalence, summary score, tool call accuracy/F1, data comparison score.

**Pricing**: Open-source (Apache 2.0). Commercial cloud offering via Ragas.io.

**Relevance to SEAL**: SEAL already uses DeepEval metrics but lacks Ragas-style faithfulness scoring, context precision/recall, and knowledge graph-based test generation. Ragas' synthetic test generation capability overlaps with SEAL's ground truth generation.

---

### 3. DeepEval (v3.9.5, Dec 2025)

**Overview**: Open-source evaluation framework with the broadest metric coverage in the industry. The v3.x releases in 2025 added full agentic evaluation, multimodal evaluation, arena-style comparison, and conversational evaluation.

**Key differentiators**:
- 30+ built-in metrics covering RAG, agents, safety, conversation, multimodal
- Agentic evaluation: task completion, tool correctness based on execution traces (v3.9.5)
- Arena-GEval: LLM-arena-style blinded comparison metric (v3.7.2)
- Multimodal G-Eval with 7+ multimodal metrics (v3.1.5)
- Conversational goldens for multi-turn evaluation (v3.2.6)
- Red-teaming module with automated vulnerability discovery
- Confident AI cloud for regression testing and team collaboration

**Metrics**: G-Eval, answer relevancy, faithfulness, contextual precision/recall/relevancy, hallucination, bias, toxicity, knowledge retention, summarization, task completion, tool correctness, SQL evaluation, image metrics, conversational metrics, arena-GEval.

**Pricing**: Open-source (Apache 2.0). Confident AI cloud: Free tier, Team ($60/seat/month), Enterprise (custom).

**Relevance to SEAL**: SEAL already integrates with DeepEval's metrics endpoint but uses only a subset. DeepEval's agentic eval, multimodal eval, and arena comparison represent capabilities SEAL should adopt. The red-teaming module is a significant differentiator.

---

### 4. TruLens (by Snowflake)

**Overview**: Python library for evaluating and tracking LLM applications with composable "feedback functions." Acquired by Snowflake, providing enterprise-grade data integration.

**Key differentiators**:
- Feedback functions: modular evaluation building blocks
- RAG triad (groundedness, relevance, context relevance)
- Snowflake integration for data warehousing of evaluations
- Leaderboard for comparing application versions
- Guardrails integration

**Metrics**: Groundedness, relevance, context relevance, sentiment, language match, moderation, custom feedback functions.

**Pricing**: Open-source (MIT). Snowflake TruLens integration via Snowflake pricing.

**Relevance to SEAL**: TruLens' feedback function architecture offers a composable evaluation model. Its Snowflake integration demonstrates enterprise data integration patterns relevant to SEAL's Databricks integration.

---

### 5. Arize Phoenix

**Overview**: Open-source observability platform for LLM applications combining tracing, evaluation, and production monitoring. Strongest in observability with OpenTelemetry integration.

**Key differentiators**:
- OpenTelemetry-native tracing (OpenInference standard)
- Production-grade observability with embedding drift detection
- Experiment tracking with dataset versioning
- LLM-as-judge evaluation with customizable evaluators
- Span-level evaluation for fine-grained pipeline analysis

**Metrics**: Relevance, QA correctness, hallucination, toxicity, custom LLM evaluators, embedding drift, retrieval metrics.

**Pricing**: Open-source (BSD-3). Arize commercial platform for enterprise features.

**Relevance to SEAL**: Arize Phoenix's observability model (OpenTelemetry + span-level eval) represents a key architectural pattern SEAL lacks. Its embedding drift detection complements SEAL's statistical drift analysis.

---

### 6. Braintrust

**Overview**: Commercial evaluation, logging, and prompt management platform focused on developer experience and CI/CD integration.

**Key differentiators**:
- Evaluation framework with scoring functions
- Real-time logging with trace visualization
- Prompt management and versioning (prompt playground)
- CI/CD integration with GitHub Actions
- Dataset management with automatic test case generation
- A/B testing in production

**Pricing**: Free tier (limited), Pro ($25/seat/month), Enterprise (custom).

**Relevance to SEAL**: Braintrust's CI/CD integration and prompt management represent capabilities SEAL should consider. Its developer-focused UX is a competitive differentiator.

---

### 7. Promptfoo

**Overview**: Open-source evaluation tool focused on red-teaming, model comparison, and CI/CD integration. Designed for security-conscious teams.

**Key differentiators**:
- Red-teaming framework with 50+ attack plugins (jailbreak, prompt injection, PII leakage)
- Model comparison across providers
- CI/CD integration with YAML-based configuration
- Custom provider support (any API endpoint)
- Arena-style comparison
- Enterprise security audit features

**Pricing**: Open-source (MIT). Enterprise offering for red-teaming at scale.

**Relevance to SEAL**: Promptfoo's red-teaming capabilities represent the strongest competitive offering for adversarial testing. Its CI/CD YAML-based configuration pattern is well-suited for integration into existing development workflows.

---

### 8. Giskard

**Overview**: Open-source testing framework for ML models and LLMs with automated vulnerability scanning and CI/CD integration.

**Key differentiators**:
- Automated vulnerability scanning (hallucination, bias, toxicity, prompt injection)
- LLM test suite generation from model analysis
- CI/CD integration (GitHub Actions, GitLab CI)
- RLHF data collection from evaluation results
- Compliance-focused (EU AI Act alignment)

**Pricing**: Open-source (Apache 2.0). Giskard Hub for team collaboration.

**Relevance to SEAL**: Giskard's automated vulnerability scanning and compliance features address regulatory requirements that SEAL currently does not handle. The EU AI Act alignment is particularly relevant for enterprise deployments.

---

### 9. Galileo

**Overview**: Commercial platform specializing in hallucination detection, guardrails, and production monitoring. Galileo v2 introduced enhanced RAG evaluation.

**Key differentiators**:
- ChainPoll hallucination detection (multiple LLM judges with aggregation)
- Galileo Protect (production guardrails)
- Citation verification
- Context adherence scoring
- Production monitoring with real-time alerting

**Pricing**: Commercial only. Free trial, Team, Enterprise tiers.

**Relevance to SEAL**: Galileo's ChainPoll approach (multi-judge aggregation) for hallucination detection is more robust than single-judge evaluation. Their citation verification capability is unique and highly relevant for enterprise RAG.

---

### 10. NVIDIA NeMo Evaluator / NeMo Guardrails

**Overview**: Enterprise-grade evaluation and safety toolkit from NVIDIA, integrated with NVIDIA AI Enterprise platform.

**Key differentiators**:
- NeMo Evaluator: Scalable benchmark evaluation for LLMs on NVIDIA infrastructure
- NeMo Guardrails: Programmable safety rails (input/output filtering, topic steering, fact-checking)
- Integration with NVIDIA NIM (inference microservices)
- Academic benchmark integration (MMLU, HellaSwag, ARC, etc.)
- Red-teaming with Garak tool

**Pricing**: Part of NVIDIA AI Enterprise licensing. NeMo Guardrails is open-source.

**Relevance to SEAL**: NeMo Guardrails provides a programmable safety layer that could complement SEAL's monitoring policies. The Garak red-teaming tool is a strong adversarial testing framework.

---

### 11. MLflow LLM Evaluate

**Overview**: LLM evaluation extension to the widely-adopted MLflow platform. Provides metrics, custom evaluators, and integration with MLflow's tracking infrastructure.

**Key differentiators**:
- Integration with MLflow experiment tracking
- Built-in metrics (toxicity, relevance, faithfulness via external judges)
- Custom evaluator functions
- Automated metric logging
- Model comparison across experiment runs

**Pricing**: Open-source (Apache 2.0). Managed MLflow via Databricks.

**Relevance to SEAL**: SEAL already uses Databricks infrastructure. MLflow LLM Evaluate integration would provide a natural extension for experiment tracking and metric logging within the existing Databricks ecosystem.

---

### 12. Weights and Biases Weave

**Overview**: Evaluation and tracing platform from W&B, integrating with their experiment tracking infrastructure.

**Key differentiators**:
- Tracing with nested span visualization
- Evaluation with custom scorers
- Dataset management
- Integration with W&B experiment tracking
- Production monitoring

**Pricing**: Part of W&B pricing. Free tier, Team, Enterprise.

**Relevance to SEAL**: Weave's tracing architecture and integration with experiment tracking represent a complementary approach to SEAL's Databricks-centric workflow.

---

## Integration Gap Analysis

SEAL's value is not in reimplementing metrics -- it's in **surfacing the right tools at the right time** through a unified UX that SMEs and developers can use without stitching together 10 libraries.

### Gap 1: Faithfulness and Hallucination Metrics (Critical)

**Current state**: SEAL uses DeepEval for metrics but only enables a subset (accuracy, relevancy, correctness, semantic similarity, bias, toxicity). Faithfulness and hallucination metrics **already exist in DeepEval** -- they just need to be wired into SEAL's pipeline.

**What to integrate**: DeepEval's `FaithfulnessMetric`, `HallucinationMetric`. Ragas' `context_precision`, `context_recall` for component-level diagnosis. These are API calls, not new implementations.

**SEAL's UX value**: SMEs can toggle faithfulness checks on/off per evaluation without writing Python. Results show claim-level breakdowns in a visual table, not raw JSON.

**Impact**: High. This is the most fundamental RAG failure mode and every tool already supports it -- SEAL just needs to surface it.

---

### Gap 2: Agent and Tool-Use Evaluation (High)

**Current state**: SEAL evaluates static Q/A pairs. Agent traces, tool calls, and task completion are not captured.

**What to integrate**: DeepEval v3.9.5 already has `TaskCompletionMetric`, `ToolCorrectnessMetric`. Ragas v0.4.x has `ToolCallAccuracy`, `ToolCallF1`. SEAL needs a trace ingestion layer (accept OpenTelemetry spans or LangSmith-style traces) and then run these existing metrics on the traces.

**SEAL's UX value**: A visual execution graph showing agent steps, tool calls, and per-step evaluation scores. SMEs can see where an agent went wrong without reading logs. Developers get a single API to submit traces from any framework (LangGraph, CrewAI, OpenAI Agents).

**Impact**: High. Fastest-growing LLM deployment pattern. SEAL becomes the unified dashboard for agent evaluation regardless of which framework built the agent.

---

### Gap 3: LLM-as-Judge Configuration UI (High)

**Current state**: SEAL uses DeepEval's metrics endpoint but the judge model, prompts, and criteria are hardcoded. Users cannot customize what the judge evaluates.

**What to integrate**: DeepEval's `GEval` already supports arbitrary evaluation criteria, custom judge prompts, and model selection. SEAL needs a UI to configure these -- essentially a form that writes GEval parameters.

**SEAL's UX value**: SMEs define evaluation criteria in natural language ("Does the response cite specific policy numbers?") without knowing what GEval is. The platform translates their intent into the right metric configuration. This is where SEAL's umbrella value shines -- turning library APIs into intuitive workflows.

**Impact**: High. Most versatile evaluation method. Unlocks domain-specific evaluation for any use case.

---

### Gap 4: Red-Teaming and Adversarial Testing (Medium-High)

**Current state**: SEAL has bias/toxicity metrics but no adversarial attack generation or vulnerability scanning.

**What to integrate**: Promptfoo (50+ attack plugins, CLI-based), DeepTeam (companion to DeepEval), or Giskard's vulnerability scanner. These are standalone tools -- SEAL orchestrates them and presents results in its monitoring dashboard.

**SEAL's UX value**: One-click "Run Safety Scan" button that triggers Promptfoo/DeepTeam under the hood, surfaces results alongside normal evaluation metrics, and feeds into monitoring policies. SMEs see a vulnerability report, not a CLI output. Developers get the same results via API.

**Impact**: Medium-High. EU AI Act compliance (2026) mandates adversarial testing. Enterprise deal requirement.

---

### Gap 5: Trace Ingestion from Existing Tools (Medium-High)

**Current state**: SEAL has monitoring policies and anomaly detection but no request-level tracing.

**What to integrate**: Don't build a tracing SDK -- ingest traces from tools people already use. Accept OpenTelemetry spans (Arize Phoenix format), Langfuse traces, or LangSmith exports. SEAL becomes the evaluation layer on top of existing observability.

**SEAL's UX value**: "Connect your Langfuse/Phoenix instance" and SEAL automatically evaluates incoming traces with configured metrics. SMEs see evaluation results tied to specific requests without setting up tracing themselves.

**Impact**: Medium-High. Makes SEAL the evaluation hub regardless of which observability tool teams already use.

---

### Gap 6: CI/CD Hooks for Developers (Medium)

**Current state**: SEAL supports scheduled recurring evaluations (ADR-014) but no CI/CD pipeline integration.

**What to integrate**: Provide a lightweight CLI (`seal-eval run --suite <id> --threshold 0.8`) and GitHub Action that wraps SEAL's existing REST API. The evaluation engine already exists -- it just needs a developer-facing entry point beyond the UI.

**SEAL's UX value**: Developers add one line to their CI pipeline. SMEs configure the suites and thresholds in the UI. Both audiences served by the same evaluation engine. This is the "two-persona" value of an umbrella platform.

**Impact**: Medium. Bridges the SME-configured evaluations into developer workflows.

---

### Gap 7: Multi-Turn Conversational Evaluation (Medium)

**Current state**: SEAL evaluates single-turn Q/A pairs.

**What to integrate**: DeepEval v3.2.6 already has conversational goldens, `KnowledgeRetentionMetric`, `ConversationCompletenessMetric`, `TurnRelevancyMetric`. SEAL needs to extend its data model to support conversation sequences and pass them to DeepEval's multi-turn API.

**SEAL's UX value**: Upload a conversation transcript (or connect to a chat log), and SEAL evaluates each turn plus the conversation as a whole. SMEs see per-turn scores and conversation-level summaries in a timeline view.

**Impact**: Medium. Conversational RAG is the dominant deployment pattern. Natural extension of existing evaluation flows.

---

## Recommended Integrations (Prioritized)

SEAL's strategy: **integrate, don't rebuild**. Each recommendation leverages existing open-source tools, wrapped in SEAL's unified UX for both SMEs and developers.

### Priority 1: Wire Up Faithfulness/Hallucination from DeepEval (ADR-019)

**What exists**: DeepEval `FaithfulnessMetric`, `HallucinationMetric`. Ragas `context_precision`, `context_recall`.
**What SEAL adds**: Pipeline wiring to pass retrieved context alongside answers, UI toggles for SMEs, claim-level result visualization.
**Effort**: Low-Medium (1-2 sprints). Mostly backend pipeline changes + UI metric toggles.

---

### Priority 2: Expose LLM-as-Judge via UI (ADR-020)

**What exists**: DeepEval `GEval` with custom criteria, model selection, and evaluation parameters.
**What SEAL adds**: Natural-language criteria builder for SMEs ("Does the answer cite sources?"), judge model picker, reliability scoring dashboard.
**Effort**: Medium (2 sprints). UI forms that write GEval configs + result display.

---

### Priority 3: Agent Trace Ingestion + Evaluation (ADR-021)

**What exists**: DeepEval agentic metrics, Ragas tool-call metrics, OpenTelemetry trace format.
**What SEAL adds**: Trace ingestion API (accept spans from LangGraph/CrewAI/OpenAI Agents), visual execution graph, per-step evaluation. The "single pane of glass" for agent evaluation.
**Effort**: High (3-4 sprints). New data model for traces + execution graph UI.

---

### Priority 4: Red-Teaming via Promptfoo/DeepTeam Integration (ADR-022)

**What exists**: Promptfoo (50+ attack plugins), DeepTeam, Giskard vulnerability scanner.
**What SEAL adds**: One-click safety scan trigger, results integrated into monitoring policies and alerts. SMEs see a vulnerability report, not CLI output.
**Effort**: Medium (2 sprints). Wrapper around Promptfoo CLI + result ingestion.

---

### Priority 5: Trace Ingestion from Existing Observability Tools (ADR-023)

**What exists**: Langfuse, Arize Phoenix, OpenTelemetry exporters already in use by teams.
**What SEAL adds**: "Connect your Langfuse/Phoenix" integration. SEAL evaluates incoming traces with configured metrics. No need to replace existing observability stack.
**Effort**: Medium-High (2-3 sprints). Connector adapters + trace-to-evaluation pipeline.

---

### Priority 6: CLI + GitHub Action for Developer CI/CD (ADR-024)

**What exists**: SEAL's REST API for triggering evaluations.
**What SEAL adds**: `seal-eval` CLI wrapper + pre-built GitHub Action. SMEs configure suites/thresholds in UI, developers trigger them from CI. The two-persona bridge.
**Effort**: Low-Medium (1-2 sprints). Thin CLI + Action YAML.

---

### Priority 7: Multi-Turn Conversation Support (ADR-025)

**What exists**: DeepEval conversational metrics (`KnowledgeRetention`, `ConversationCompleteness`, `TurnRelevancy`).
**What SEAL adds**: Conversation upload/import, per-turn timeline visualization, session-level scoring. Natural extension of existing evaluation data model.
**Effort**: Medium (2 sprints). Data model extension + conversation UI.

---

## Latest Research Trends

### 1. Anti-Contamination in Benchmarks
Multiple 2025-2026 papers (SWE-Bench Verified analysis, MMLU-CF, FuncBenchGen, SWE-Bench++) demonstrate that benchmark contamination is the primary threat to evaluation validity. Dynamic benchmark mutation and freshness checks are emerging as solutions. SEAL's synthetic test generation capability positions it well to address this.

### 2. LLM-as-Judge Security and Reliability
The SoK on LLM-as-Judge security (2603.29403) documents systematic vulnerabilities including prompt injection attacks on judges. Temperature sensitivity (2603.28304) and regression toward the mean (2603.17145) are known failure modes. Multi-judge aggregation (Galileo's ChainPoll) and adaptive rubrics (AdaRubric) improve reliability.

### 3. Hierarchical Claim Verification
Retromorphic Testing (2603.27752) introduces a hierarchical approach to RAG faithfulness: decompose responses into claims, verify each claim against retrieved context, and aggregate. This provides finer-grained and more reliable faithfulness scoring than end-to-end approaches.

### 4. Agent Evaluation Infrastructure
TapeAgents, IntellAgent, AgentCompass, and DeepEval v3.9.5 all converge on trace-based agent evaluation: record agent execution traces, then evaluate individual decisions, tool calls, and final outcomes. Tool Receipts (2603.10060) adds verifiable proof of execution.

### 5. Continuous Evaluation in Production
LLM Readiness Harness (2603.27355) defines the pattern: automated benchmarks + OpenTelemetry observability + CI quality gates forming a deployment decision workflow. This represents the convergence of evaluation, monitoring, and CI/CD.

### 6. Multimodal RAG Evaluation
MiRAGE, ViDoRe V3, UNIDOC-BENCH, and FATHOMS-RAG address evaluation of RAG systems that process images, tables, and charts alongside text. DeepEval v3.1.5 added 7+ multimodal metrics. This is an emerging area with significant enterprise demand.

### 7. Preference-Based Evaluation
Arena-style comparison (DeepEval Arena-GEval, Promptfoo arena mode) enables preference-based evaluation without ground truth. This aligns with SEAL's planned DPO/preference pairs feature and represents a natural extension of the simulation module.

### 8. Synthetic Data Validation
Multiple papers (Can We Evaluate RAGs with Synthetic Data?, The LLM Data Auditor) validate that synthetic evaluation data is an effective proxy for human-labeled benchmarks, with calibration requirements. SEAL's ground truth generation pipeline already implements this pattern.

---

## Developer Lifecycle Scorecard (Revised April 2026)

**Context:** After lifecycle gap analysis, three scope decisions refine SEAL's positioning:
1. **Stage 1 (Prompt Playground) — Parked.** SEAL is an eval platform, not a prompt IDE. Prompt authoring happens in PromptNexus or the developer's editor.
2. **Stage 6 (CI/CD) — CLI only.** ADR-024 scoped to thin CLI wrapping REST API. GitHub Action deferred.
3. **Stage 8 (Continuous Improvement) — PromptNexus reuse.** DSPy/TextGrad optimization via ADR-027.

| Stage | Current | With ADRs | Key ADR |
|-------|---------|-----------|---------|
| 1. Design & Prototyping | N/A | N/A | Parked — out of scope |
| 2. Ground Truth / Test Data | 8/10 | 8/10 | Already strong |
| 3. Automated Evaluation | 4/10 | 7/10 | ADR-019 + ADR-020 |
| 4. Multi-turn / Agentic Testing | 7/10 | 8/10 | ADR-021 |
| 5. Human-in-the-Loop | 6/10 | 7/10 | Incremental UI |
| 6. Regression / CI/CD | 3/10 | 6/10 | ADR-024 (CLI-only) |
| 7. Production Monitoring | 7/10 | 8/10 | ADR-023 Phase 2 |
| 8. Continuous Improvement | 6/10 | 8/10 | ADR-027 (PromptNexus) |

**Composite: 4.6/10 → 7.4/10** (excluding parked Stage 1)

### PromptNexus Integration (ADR-027)

SEAL's sister project PromptNexus provides prompt optimization services that close the evaluation → improvement loop:

| PromptNexus Capability | SEAL Reuse |
|----------------------|-----------|
| TextGrad multi-component optimization | Refine agent system prompts based on simulation violation reports |
| DSPy BootstrapFewShot/MIPROv2 | Optimize Q/A generation signatures from SME-approved examples |
| Prompt versioning (content-addressable) | Track agent definition evolution alongside simulation results |
| MLflow experiment tracking | Log optimization runs with before/after metrics |
| Model executor abstraction | Centralize LLM calls across SEAL services |

See [developer-lifecycle-gap-analysis.md](developer-lifecycle-gap-analysis.md) for full stage-by-stage analysis and ADR priority matrix.

---

## References

### Platforms
- LangSmith: https://docs.langchain.com/langsmith
- Ragas: https://docs.ragas.io (v0.4.3, Jan 2026)
- DeepEval: https://deepeval.com (v3.9.5, Dec 2025)
- TruLens: https://www.trulens.org
- Arize Phoenix: https://arize.com/docs/phoenix
- Braintrust: https://www.braintrust.dev
- Promptfoo: https://www.promptfoo.dev
- Giskard: https://docs.giskard.ai
- Galileo: https://www.rungalileo.io
- NVIDIA NeMo: https://docs.nvidia.com/nemo/guardrails
- MLflow: https://mlflow.org/docs/latest/llms/llm-evaluate
- W&B Weave: https://wandb.ai/site/weave

### Key Papers (2025-2026)
- SWE-Bench Verified analysis (2512.10218)
- LLM-as-Judge Security SoK (2603.29403)
- Retromorphic Testing for RAG Hallucination (2603.27752)
- LLM Readiness Harness (2603.27355)
- AdaRubric for Agent Evaluation (2603.21362)
- Tool Receipts for Hallucination Detection (2603.10060)
- MTRAGEval Multi-Turn RAG Evaluation (2603.10524)
- MUSE Multimodal Safety Evaluation (2603.02482)
- IntellAgent Multi-Agent Evaluation (2501.11067)
- AgentCompass Production Agent Evaluation (2509.14647)
- FuncBenchGen Contamination-Free Function Calling (2509.26553)
- Expected Harm Risk-Weighted Safety (2602.01600)
- Case-Aware LLM-as-Judge for Enterprise RAG (2602.20379)
- Semantic Entropy Hallucination Detection (2603.22812)
- REAL: Regression-Aware RL for Judges (2603.17145)
