# SEAL Platform - Ubiquitous Language

## Glossary: Patent Terms to Code Mapping

This document establishes the ubiquitous language for the SEAL (Scoring and Evaluation Analysis for Large Language Systems) platform, mapping patent terminology to DDD concepts and current implementation artifacts.

---

## Core Domain Terms

### Corpus
- **Patent Definition:** The extracted textual content from a use case dataset, obtained by Corpus Obtaining Service (111). Referenced in FIG 1, FIG 3.
- **DDD Concept:** Aggregate output of Document Management Context (BC1).
- **Code Mapping:** Documents uploaded to Databricks Volume at `/Volumes/lkh_dev/ml_test/seal/input_documents/{collection}/`, processed into chunks by Databricks jobs.
- **Config:** `chunk_size=512`, `chunk_overlap=0` in `config.py`
- **Related Terms:** Collection, Document, DocumentChunk

### Collection
- **Patent Definition:** A named grouping of source documents forming a use case dataset.
- **DDD Concept:** Aggregate Root in BC1.
- **Code Mapping:** `collection_id` field in `input_documents` MongoDB collection. File system folder under Databricks Volume path.
- **API:** `POST /upload_collection`, `GET /get_collection`

### Ground Truth
- **Patent Definition:** The final question-answer set validated by Subject Matter Experts (SMEs), produced by Ground Truth Service (113). Referenced in FIG 1, FIG 4, FIG 5.
- **DDD Concept:** Aggregate Root in BC2. The finalized, SME-approved subset of generated Q/A pairs.
- **Code Mapping:** Records in `generated_qna` MongoDB collection after SME review via `PUT /groundtruth_generation/update_question`.
- **Distinction:** "Generated Q/A" refers to the raw output before SME review; "Ground Truth" refers to the validated dataset.

### Question Set
- **Patent Definition:** A collection of typed questions (Accuracy, Toxicity, Bias) generated from the corpus. Part of the data model in FIG 9.
- **DDD Concept:** Aggregate Root in BC2.
- **Code Mapping:** `question_set_id` field in `generated_qna` collection. Naming convention: `{collection_id}_{question_type}_{request_type}`.
- **API:** `GET /groundtruth_generation/get_question_set`

### Question Type (Generation Method)
- **Patent Definition:** The algorithmic approach used to generate questions from the corpus.
- **DDD Concept:** Value Object `QuestionType` in BC2.
- **Code Mapping:**
  - `rule_based` (Rule) - CFG template + NER + logical filtering (`CFGTemplate_bck.py`, `logical_question_filtering.py`)
  - `llm_based` (LLM) - LLM-prompted generation (`llm_based_answer_extraction.py`)
  - `seq2seq` (Seq2Seq) - BERT extractive Q/A (`bert_based_answer_extraction.py`)
  - `graph` (Graph) - Knowledge graph-based generation
- **Resolution Logic:** `frontend/app.py:120-126`

### Request Type (Evaluation Category)
- **Patent Definition:** The evaluation dimension being tested: Accuracy, Toxicity, or Bias. Maps to question types in FIG 9.
- **DDD Concept:** Value Object `RequestType` in BC2.
- **Code Mapping:**
  - `Q&A` = Accuracy evaluation
  - `Toxic` = Toxicity evaluation
  - `Bias` = Bias evaluation
- **Frontend Constants:** `EVALUATION_OPTIONS` in `frontend/src/utils/constants.js`

### Coverage
- **Patent Definition:** A distance-metric-based measure of how completely a question-answer set spans the source corpus. Computed by Coverage Check Service (118). Referenced in FIG 7.
- **DDD Concept:** Aggregate in BC3 (Quality & Coverage Context).
- **Code Mapping:** `coverage` field (float 0-1) on each QAPair in `generated_qna`. Aggregated to `coverage_average` (float 0-100) per topic in treemap.
- **Computation:** Performed during Databricks Q/A generation job. Aggregated in `utils.py:34-46`.

### Quality Subsystem
- **Patent Definition:** The combined quality assessment comprising Grammar, Accuracy, Coverage, and Toxicity scoring. Part of Quality Service (116). Referenced in FIG 6.
- **DDD Concept:** QualityEvaluation aggregate in BC3.
- **Code Mapping:**
  - `quality` field on QAPair (overall quality, float 0-1)
  - `gramatical_accuracy` field on QAPair (grammar score, float 0-1)
  - `coverage` field on QAPair (coverage contribution, float 0-1)
- **Note:** The patent's Quality Service encompasses what the code implements as inline quality fields computed during the generation pipeline.

### Evaluation
- **Patent Definition:** A configured assessment linking a question set to a connection (GenAI system) with selected metrics. Part of Evaluation Service (115). Referenced in FIG 8, FIG 9.
- **DDD Concept:** Aggregate Root in BC4.
- **Code Mapping:** Document in `eval_collection` MongoDB collection. Contains `evaluation_name`, `question_set_id`, `connection`, `result[]`.
- **API:** `POST /evaluation/save_evaluation`, `POST /evaluation/run_evaluation`

### Evaluation Run
- **Patent Definition:** A single execution of an evaluation against a connection (GenAI system). Maps to "Evaluation Runs" in FIG 9 data model.
- **DDD Concept:** Value Object `EvaluationRun` within Evaluation aggregate in BC4.
- **Code Mapping:** Each element in the `result[]` array of an `eval_collection` document. Appended on each run execution against a connection.
- **Trigger:** Databricks job `338507539085662` via `POST /evaluation/run_evaluation`

### Test Suite
- **Patent Definition:** A named grouping of multiple evaluations that can be run together. Derived from Evaluation Service (115).
- **DDD Concept:** Aggregate Root `TestSuite` in BC4.
- **Code Mapping:** Document in `suite_collection` MongoDB collection. Contains `data[]` (evaluation references), `suite_result[]`, `count`.
- **API:** `POST /evaluation/create_evaluation_suite`, `POST /evaluation/run_suite`

### Connection
- **Patent Definition:** The GenAI system under evaluation. Referenced as the system being assessed in FIG 8.
- **DDD Concept:** Aggregate Root in BC7.
- **Code Mapping:** Enum of available systems: `wex`, `aisera`, `pnp`, `cx`. Returned by `GET /evaluation/get_connections`.
- **Integration:** Connections are queried via their REST APIs during evaluation runs.

### Metric
- **Patent Definition:** A quantitative measure applied during evaluation. Metrics are typed (Accuracy, Toxicity, Bias, Faithfulness, Hallucination) as referenced in FIG 9.
- **DDD Concept:** Value Object `MetricType` in BC4.
- **Code Mapping (current implementation):**

| Metric Key | Patent Term | Library |
|---|---|---|
| `accuracy_correctness_deepeval` | Accuracy | DeepEval |
| `answer_relevancy` | Faithfulness (relevancy) | DeepEval |
| `bias` | Bias | DeepEval |
| `toxicity` | Toxicity | DeepEval |
| `answer_semantic_similarity` | Hallucination (similarity) | DeepEval |
| `answer_correctness` | Accuracy (correctness) | DeepEval |

- **Serving Endpoint:** `deepeval_metrics_endpoint` in `config.py`

### Topic
- **Patent Definition:** A thematic cluster of questions derived from the corpus via topic modeling.
- **DDD Concept:** Entity `TopicCluster` in BC2, Entity `TopicCoverage` in BC3.
- **Code Mapping:** `topic_name` field on QAPair documents. Generated by BERTopic modeling during Databricks jobs.
- **Hierarchy:** `hierarchical_topics` field contains parent-child tree structure for treemap visualization.

### Treemap
- **Patent Definition:** Not explicitly in patent; implementation-specific visualization.
- **DDD Concept:** Read model projection in BC3.
- **Code Mapping:** Hierarchical JSON structure with topic-level quality/grammar/coverage averages. Computed by `generate_treemap_graph()` in `utils.py:26-106`.
- **API:** `POST /groundtruth_generation/treemap`

---

## Trace & Observability Terms

### Trace
- **Definition:** A recorded execution of an LLM-powered system, captured by an external observability platform (MLflow, Langfuse, LangSmith, etc.). Contains a tree of spans representing each step.
- **DDD Concept:** Source data in BC8 (Trace & Observability Context).
- **Code Mapping:** Fetched via `MlflowClient.search_traces()` and `client.get_trace()`.
- **Related Terms:** Span, Experiment, Imported Trace

### Imported Trace
- **Definition:** A trace pulled from an external platform into SEAL's MongoDB for evaluation or conversion.
- **DDD Concept:** Aggregate Root `ImportedTrace` in BC8.
- **Code Mapping:** Document in `imported_traces` MongoDB collection. Contains `input`, `actual_output`, `spans[]`, `latency_ms`, `model`.
- **API:** `POST /traces/import`, `GET /traces/list`

### Experiment
- **Definition:** An MLflow experiment grouping related traces (e.g., all traces from a specific agent or deployment).
- **DDD Concept:** Entity `Experiment` in BC8.
- **Code Mapping:** Fetched via `client.search_experiments()`. Used to filter and discover traces.
- **API:** `GET /traces/experiments`

### Span
- **Definition:** A single operation within a trace — e.g., an LLM call, a retriever lookup, a tool invocation. Spans form a tree structure.
- **DDD Concept:** Entity `Span` in BC8.
- **Code Mapping:** Each span has `span_type` (AGENT, CHAIN, CHAT_MODEL, LLM, RETRIEVER, TOOL, EMBEDDING, RERANKER, GUARDRAIL), `inputs`, `outputs`, `parent_id`.

### Convert to Ground Truth
- **Definition:** Extracting Q/A pairs from imported traces — the trace's `input` becomes the question, `actual_output` becomes the answer.
- **DDD Concept:** Cross-context flow BC8 → BC2.
- **Code Mapping:** `TraceImportService.convert_to_ground_truth()` writes to `generated_qna` collection.
- **API:** `POST /traces/convert-to-ground-truth`

### Convert to Scenarios
- **Definition:** Transforming imported trace data into simulation test scenarios linked to an agent definition.
- **DDD Concept:** Cross-context flow BC8 → BC9.
- **Code Mapping:** `TraceImportService.convert_to_scenarios()` writes to `simulation_scenarios` collection.
- **API:** `POST /traces/convert-to-scenarios`

---

## Simulation & Agent Testing Terms

### Agent Definition
- **Definition:** A first-class specification of an AI agent's behavior: system prompt, tool schemas, and sample data. Separate from the connection (deployment target).
- **DDD Concept:** Aggregate Root in BC9.
- **Code Mapping:** Document in `agent_definitions` MongoDB collection. Fields: `name`, `system_prompt`, `tools[]`, `sample_data{}`, `connection_ref`.
- **API:** `POST /agent-definitions/save`, `GET /agent-definitions/list`

### Dialog Simulation
- **Definition:** Multi-turn conversational testing where IntellAgent's simulated user interacts with the target agent (live connection or DSPy replica), and a critique agent scores policy adherence.
- **DDD Concept:** Core process in BC9.
- **Code Mapping:** `IntellAgentService.run_simulation()` in `services/simulation/intellagent_service.py`.
- **API:** `POST /simulation/dialog/run`

### Dialog Run
- **Definition:** A single execution of a dialog simulation, producing per-scenario pass/fail results with violated policies.
- **DDD Concept:** Aggregate Root `DialogRun` in BC9.
- **Code Mapping:** Document in `simulation_dialog_runs` MongoDB collection.
- **API:** `GET /simulation/dialog/run/{run_id}`, `GET /simulation/dialog/runs`

### Policy Graph
- **Definition:** A structured decomposition of an agent's system prompt into individual policies with dependencies and challenge levels. Generated by IntellAgent.
- **DDD Concept:** Entity `PolicyGraph` in BC9.
- **Related Terms:** Challenge Level, Dialog Simulation

### Simulation Scenario
- **Definition:** A test case for dialog simulation — contains a scenario description, expected behavior, and challenge level. Can be generated from traces or by IntellAgent.
- **DDD Concept:** Aggregate Root `SimulationScenario` in BC9.
- **Code Mapping:** Document in `simulation_scenarios` MongoDB collection. Linked by `agent_definition_id`.
- **API:** `GET /simulation/scenarios`

### Regression Baseline
- **Definition:** A snapshot of evaluation suite run metrics at a specific point in time, used as a reference for drift detection.
- **DDD Concept:** Aggregate Root `RegressionBaseline` in BC9.
- **Code Mapping:** Document in `regression_baselines` MongoDB collection.
- **API:** `POST /simulation/regression/capture_baseline`, `GET /simulation/regression/baselines`

### Drift Check
- **Definition:** Comparing current evaluation metrics against a captured baseline to detect performance degradation or improvement.
- **DDD Concept:** Process in BC9 via `RegressionService`.
- **Code Mapping:** `RegressionService.run_drift_check()` compares baseline to current metrics, stores results in `simulation_runs`.
- **API:** `POST /simulation/regression/run`, `GET /simulation/regression/compare/{id}`

### Challenge Level
- **Definition:** IntellAgent's configurable difficulty level (1-10) for scenario generation. Higher levels test edge cases and adversarial inputs.
- **DDD Concept:** Value Object in BC9.
- **Related Terms:** Dialog Simulation, Policy Graph

### Black-box Mode
- **Definition:** Simulation mode where IntellAgent interacts with a live deployed system via SEAL's connection API wrappers. The system prompt is only used for policy graph generation.
- **DDD Concept:** Value of `SimulationMode` enum in BC9.
- **Use Case:** Production validation.

### White-box (Replica) Mode
- **Definition:** Simulation mode where SEAL reconstructs the agent from its definition using DSPy (`AgentReplicaService`). Fully observable and locally executable.
- **DDD Concept:** Value of `SimulationMode` enum in BC9.
- **Use Case:** Pre-deployment testing, prompt engineering iteration.

### Preference Session
- **Definition:** A named annotation workspace for comparing two model responses side-by-side. Tracks preference judgments (A/B/tie) and computes win rates. Can be sourced from dialog runs, evaluations, or manual entry.
- **DDD Concept:** Aggregate Root `PreferencePairsSession` in BC9.
- **Code Mapping:** Document in `preference_pairs` MongoDB collection.
- **API:** `POST /simulation/preference/session`, `GET /simulation/preference/sessions`

### DPO Export
- **Definition:** Direct Preference Optimization export format. Produces JSONL records with `{prompt, chosen, rejected}` suitable for fine-tuning with DPO/RLHF algorithms. Ties are excluded from export.
- **DDD Concept:** Value Object output from `PreferencePairsSession`.
- **Code Mapping:** `PreferenceService.export_dpo()` in `services/simulation/preference_service.py`.
- **API:** `GET /simulation/preference/export/{session_id}`

### Annotation (Preference)
- **Definition:** A human preference judgment on a response pair: "prefer A", "prefer B", or "tie". Includes optional notes and annotator identity.
- **DDD Concept:** Value Object within `PreferencePairsSession` pairs array.
- **Related Terms:** Preference Session, DPO Export, Win Rate

### Win Rate
- **Definition:** The proportion of decisive (non-tie) annotations where a model's response was preferred. Computed as `model_wins / (model_a_wins + model_b_wins)`.
- **DDD Concept:** Computed Value Object in `PreferencePairsSession` analytics.
- **Code Mapping:** `_compute_analytics()` in `services/simulation/preference_service.py`.

---

## Administration Terms

### Role
- **Definition:** A named set of permissions assigned to a user. Determines what operations the user can perform.
- **DDD Concept:** Entity in BC10.
- **Code Mapping:** `Role` enum in `RBACService`: `ADMIN`, `MANAGER`, `EVALUATOR`, `VIEWER`. Mapped to `ROLE_PERMISSIONS` matrix.
- **API:** `PUT /admin/users/{user_id}/role`

### Permission
- **Definition:** A granular `resource:action` string (e.g., `evaluation:run`, `collection:create`, `admin:manage_users`) that controls access to specific operations.
- **DDD Concept:** Value Object in BC10.
- **Code Mapping:** `ROLE_PERMISSIONS` dict in `services/rbac_service.py`.

### Team
- **Definition:** A named group of users who can share resources (collections, evaluations, etc.) across their individual data scopes.
- **DDD Concept:** Aggregate Root in BC10.
- **Code Mapping:** Document in `teams` MongoDB collection. Fields: `name`, `members[]`, `shared_resources[]`.
- **API:** `POST /admin/teams`, `POST /admin/teams/{name}/share`

### Resource Quota
- **Definition:** Configurable limits on resources (e.g., max evaluations, max collections) per user or team.
- **DDD Concept:** Aggregate Root in BC10.
- **Code Mapping:** Document in `resource_quotas` MongoDB collection.
- **API:** `POST /admin/quotas`

### Audit Log
- **Definition:** A chronological record of administrative actions (user creation, role changes, team modifications) for compliance and traceability.
- **DDD Concept:** Entity `AuditEntry` in BC10.
- **Code Mapping:** Documents in `audit_log` MongoDB collection. Fields: `timestamp`, `actor`, `action`, `target`, `details`.
- **API:** `GET /admin/audit`

---

## Model Management Terms

### Model Version
- **Definition:** A registered version of an LLM or embedding model in SEAL's model registry, with provider, endpoint, and status metadata.
- **DDD Concept:** Aggregate Root in BC6.
- **Code Mapping:** Document in `model_registry` MongoDB collection. Pydantic model `ModelVersion` in `ModelManagementService`.
- **API:** `POST /models/register`, `GET /models/list`

### A/B Test
- **Definition:** A controlled experiment comparing two model versions on the same evaluation question set, with configurable traffic split.
- **DDD Concept:** Aggregate Root `ABTest` in BC6.
- **Code Mapping:** Document in `ab_tests` MongoDB collection. Pydantic model `ABTestConfig`.
- **API:** `POST /models/ab_test`, `POST /models/ab_test/{name}/complete`

### Model Health Check
- **Definition:** A real-time check of a model's serving endpoint availability and response latency.
- **DDD Concept:** Entity `ModelHealth` in BC6.
- **API:** `GET /models/{model_name}/health`

### Model Registry
- **Definition:** The centralized catalog of all registered model versions with their status (active/deprecated/testing), endpoints, and metadata.
- **DDD Concept:** BC6 as a whole.
- **Code Mapping:** `model_registry` MongoDB collection + `ModelManagementService` in `services/model_management_service.py`.
- **Frontend:** Model Registry page at `/models` (`ModelRegistry.jsx`)

---

## Infrastructure Terms

### Databricks Job
- **Definition:** A configured notebook execution on Databricks infrastructure.
- **Code Mapping:** Jobs are triggered via REST API (`/api/2.1/jobs/run-now`).
- **Current Job IDs:**

| Job ID | Purpose | Variable Name |
|---|---|---|
| `1063737587941801` | Q/A Generation | `JOB_ID` |
| `338507539085662` | Evaluation Run | `run_evaluation_job_id` |
| `222397126702719` | Suite Run | `run_suite_job_id` |
| `633307126425009` | Read Bulk Upload Questions | `Read_questions_job_id` |

### Databricks Volume
- **Definition:** Unity Catalog-managed storage for source documents.
- **Code Mapping:** `VOLUME_PATH = "/Volumes/lkh_dev/ml_test/seal/input_documents"` in `frontend/app.py:82`
- **Files uploaded via:** `WorkspaceClient.files.upload()`

### Serving Endpoint
- **Definition:** Databricks model serving endpoint for real-time inference.
- **Code Mapping:**
  - Base: `DATABRICKS_SERVING_ENDPOINT` environment variable
  - DeepEval metrics: `deepeval_metrics_endpoint` in `config.py`

### MongoDB Collections
- **Definition:** Document stores in the `seal_dev` database.

| Collection | Bounded Context | Purpose |
|---|---|---|
| `input_documents` | BC1: Document Management | Uploaded document metadata |
| `generated_qna` | BC2: Ground Truth + BC3: Quality | Generated Q/A pairs with quality scores |
| `quality_config` | BC3: Quality & Coverage | Quality threshold configuration |
| `eval_collection` | BC4: Evaluation | Evaluation configurations and results |
| `suite_collection` | BC4: Evaluation | Test suite configurations and results |
| `model_registry` | BC6: Model Management | Registered model versions |
| `ab_tests` | BC6: Model Management | A/B test configurations |
| `imported_traces` | BC8: Trace & Observability | Traces imported from MLflow |
| `agent_definitions` | BC9: Simulation | Agent behavior specifications |
| `simulation_dialog_runs` | BC9: Simulation | Dialog simulation results |
| `simulation_scenarios` | BC9: Simulation | Test scenarios from traces |
| `regression_baselines` | BC9: Simulation | Suite or dialog run snapshots for drift comparison |
| `simulation_runs` | BC9: Simulation | Regression run results |
| `preference_pairs` | BC9: Simulation | Preference annotation sessions and DPO data |
| `users` | BC10: Administration | User accounts with roles |
| `teams` | BC10: Administration | Team definitions and membership |
| `resource_quotas` | BC10: Administration | Per-user/team resource limits |
| `audit_log` | BC10: Administration | Admin action records |

---

## Patent Figure to DDD Concept Mapping

### FIG 1: System Architecture Overview

| Patent Component | Patent # | DDD Bounded Context |
|---|---|---|
| Corpus Obtaining Service | 111 | BC1: Document Management |
| Ground Truth Service | 113 | BC2: Ground Truth Generation |
| Evaluation Service | 115 | BC4: Evaluation + BC8: Trace & Observability + BC9: Simulation |
| Quality Service | 116 | BC3: Quality & Coverage |
| Model Training Service | 117 | BC6: Model Management |
| Coverage Check Service | 118 | BC3: Quality & Coverage |
| Model Deployment Service | 119 | BC6: Model Management |
| Client System | 140 | BC10: Administration |
| Admin System | 130 | BC10: Administration |
| Model Implementation Service | 110 | Entire SEAL Domain |

### FIG 3: Corpus Obtaining

| Patent Concept | DDD Mapping |
|---|---|
| Input dataset | Collection aggregate (BC1) |
| Text extraction | CorpusExtractionService (Databricks job) |
| Chunking | DocumentChunk entity, `chunk_size`, `chunk_overlap` config |

### FIG 4-5: Ground Truth Generation

| Patent Concept | DDD Mapping |
|---|---|
| Question generation methods | QuestionType value object (Rule/LLM/Seq2Seq/Graph) |
| Question validation | QuestionValidationService (LLMQuestionValidator + QuestionFilter) |
| Answer extraction | AnswerExtractionService (LLMAnswerGenerator + BERTAnswerGenerator) |
| SME review | GroundTruth aggregate finalization via bulk update |

### FIG 6: Quality Assessment

| Patent Concept | DDD Mapping |
|---|---|
| Grammar scoring | `gramatical_accuracy` field on QAPair |
| Accuracy scoring | `quality` field on QAPair |
| Quality subsystem | QualityAssessment aggregate (BC3) |

### FIG 7: Coverage Check

| Patent Concept | DDD Mapping |
|---|---|
| Distance metrics | `coverage` field on QAPair |
| Topic coverage | TopicCoverage entity, `coverage_average` |
| Coverage gaps | LowCoverageDetected event |

### FIG 8: Evaluation Execution

| Patent Concept | DDD Mapping |
|---|---|
| Evaluation configuration | Evaluation aggregate (BC4) |
| Connection query | ConnectionGateway service (BC7) |
| Metric computation | DeepEvalMetricsService (infrastructure) |
| Result storage | EvaluationRun value object appended to result array |

### FIG 9: Data Model Pipeline

| Patent Data Entity | DDD Mapping | MongoDB Location |
|---|---|---|
| Corpus | Collection + Documents | `input_documents` |
| Questions (typed) | QAPair with `request_type` | `generated_qna` |
| Evaluation Sets (by Metric) | Evaluation aggregate with metric config | `eval_collection` |
| Evaluations | Evaluation aggregate | `eval_collection` |
| Evaluation Runs | EvaluationRun value object (result array entries) | `eval_collection.result[]` |
| GenAI System | Connection aggregate | Configured in evaluation doc |

---

## Process Glossary

### Q/A Generation
The process of producing question-answer pairs from a corpus. Encompasses rule-based (CFG templates), LLM-based, Seq2Seq (BERT), and graph-based methods. Triggered via `POST /qna_generation` which submits a Databricks job.

### Question Validation
A two-stage filtering process:
1. **Logical Filtering** - spaCy-based NLP check ensuring questions have valid subject-verb structure and reference entities from the source text (`logical_question_filtering.py`)
2. **LLM Validation** - Batch verification via LLM that questions are clear, specific, context-answerable, and not overly generic (`llm_question_validator.py`)

### Finalization
The SME review process where subject matter experts edit, approve, or reject generated Q/A pairs. Implemented as bulk updates to QAPair documents via `PUT /groundtruth_generation/update_question`.

### Topic Modeling
The BERTopic-based clustering of questions into thematic groups. Produces `topic_name` assignments and `hierarchical_topics` tree structures. Used for quality visualization (treemap) and report filtering.

### Evaluation Execution
The process of sending ground truth questions to a connection (GenAI system), capturing responses, and computing metric scores using DeepEval. Runs as a Databricks job that writes results back to MongoDB.

### Suite Execution
Running all evaluations in a test suite as a batch. The suite's `count` is atomically incremented and results are appended to `suite_result[]`.

### Scheduling
Cron-based automated execution of evaluations or suites. Uses APScheduler with CronTrigger. Schedule configuration (cron expression + timezone) is stored on the Evaluation or TestSuite document.

### Report Generation
On-demand computation of summary metrics (tiles) and time-series trend data (bar graph) for a given scope (evaluation, suite, connection, or topic). Not persisted; computed from evaluation results each time.

### Staleness Check
Before regenerating Q/A, the system compares `file_timestamp` (latest document upload) against `creation_date` (latest Q/A generation). If the Q/A is newer than the documents, regeneration is skipped and `{"status": "Data exist"}` is returned. See `frontend/app.py:153-162`.

---

## Acronyms and Abbreviations

| Abbreviation | Full Term |
|---|---|
| SEAL | Scoring and Evaluation Analysis for Large Language Systems |
| Q/A | Question and Answer |
| QAPair | Question-Answer Pair |
| SME | Subject Matter Expert |
| CFG | Context-Free Grammar |
| NER | Named Entity Recognition |
| LLM | Large Language Model |
| RAG | Retrieval-Augmented Generation |
| BERTopic | BERT-based Topic Modeling |
| DeepEval | Deep Learning Evaluation Library |
| DDD | Domain-Driven Design |
| BC | Bounded Context |
| MUI | Material UI (React component library) |
| APScheduler | Advanced Python Scheduler |
| MLflow | ML Experiment Tracking and Model Registry (Databricks) |
| DSPy | Declarative Self-improving Python (Stanford NLP framework) |
| RBAC | Role-Based Access Control |
| IntellAgent | Open-source agent simulation framework (Plurai AI) |
| CRUD | Create, Read, Update, Delete |
| A/B Test | Split testing between two model versions |

---

## Naming Conventions in Code vs. Domain

| Domain Term | Code Term | Location |
|---|---|---|
| Collection | `collection_id` | Throughout |
| Document | Record in `input_documents` | `mongo_db.py`, `app.py` |
| Question Set | `question_set_id` | `generated_qna` collection |
| Q/A Pair | Record in `generated_qna` | `generated_qna` collection |
| Question Type | `question_type` / `question_generation_type` | `app.py:118-126` |
| Request Type | `request_type` / `question_type` (param name overloaded) | `app.py:119` |
| Evaluation | Record in `eval_collection` | `eval_collection` MongoDB |
| Test Suite | Record in `suite_collection` | `suite_collection` MongoDB |
| Evaluation Run | Entry in `result[]` array | `eval_collection` documents |
| Suite Run | Entry in `suite_result[]` array | `suite_collection` documents |
| Connection | `connection` field | Evaluation documents |
| Topic | `topic_name` field | `generated_qna`, `eval_collection` |
| Quality Score | `quality` field | `generated_qna` documents |
| Grammar Score | `gramatical_accuracy` field | `generated_qna` documents |
| Coverage Score | `coverage` field | `generated_qna` documents |
| Treemap | Hierarchical topic visualization | `POST /groundtruth_generation/treemap` |
| Report | Computed metric summary | `POST /groundtruth_generation/report_generation` |
| Model Version | Record in `model_registry` | `model_registry` MongoDB |
| A/B Test | Record in `ab_tests` | `ab_tests` MongoDB |
| Agent Definition | Record in `agent_definitions` | `agent_definitions` MongoDB |
| Dialog Run | Record in `simulation_dialog_runs` | `simulation_dialog_runs` MongoDB |
| Simulation Scenario | Record in `simulation_scenarios` | `simulation_scenarios` MongoDB |
| Regression Baseline | Record in `regression_baselines` | `regression_baselines` MongoDB |
| Imported Trace | Record in `imported_traces` | `imported_traces` MongoDB |
| User | Record in `users` | `users` MongoDB |
| Team | Record in `teams` | `teams` MongoDB |
| Audit Entry | Record in `audit_log` | `audit_log` MongoDB |

**Note on naming inconsistency:** The code uses `gramatical_accuracy` (missing an 'm') rather than `grammatical_accuracy`. This is preserved in the domain model to match the actual implementation.
