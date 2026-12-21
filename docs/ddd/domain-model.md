# SEAL Platform - Domain Model

## Domain-Driven Design Model for Scoring and Evaluation Analysis for Large Language Systems

This document defines the complete domain model for the SEAL platform, mapping the patent architecture (Model Implementation Service 110, FIG 1-9) to Domain-Driven Design tactical and strategic patterns.

---

## 1. Strategic Design: Bounded Contexts

The SEAL domain is decomposed into ten bounded contexts, each mapping to one or more patent services from Model Implementation Service 110.

| # | Bounded Context | Patent Service(s) | Patent Reference | Status |
|---|---|---|---|---|
| BC1 | Document Management | Corpus Obtaining Service (111) | FIG 1, FIG 3 | Implemented |
| BC2 | Ground Truth Generation | Ground Truth Service (113) | FIG 1, FIG 4, FIG 5 | Implemented |
| BC3 | Quality & Coverage | Quality Service (116), Coverage Check Service (118) | FIG 1, FIG 6, FIG 7 | Implemented |
| BC4 | Evaluation | Evaluation Service (115) | FIG 1, FIG 8, FIG 9 | Implemented |
| BC5 | Reporting & Monitoring | (Cross-cutting, derived from Evaluation Service 115) | FIG 9 | Implemented |
| BC6 | Model Management | Model Training Service (117), Model Deployment Service (119) | FIG 1 | Implemented |
| BC7 | Connection Integration | (External system interface) | FIG 8 | Implemented |
| BC8 | Trace & Observability | Extension of Evaluation Service (115) — trace data sourcing | — | Implemented (Phase 1) |
| BC9 | Simulation & Agent Testing | Extension of Evaluation Service (115) — behavioral testing | — | Implemented |
| BC10 | Administration | Client System (140), Admin System (130) | FIG 1 | Implemented |

---

## 2. Context Map

```
+---------------------+          +---------------------------+
|  BC1: Document       | -------> |  BC2: Ground Truth         |
|  Management          | Upstream |  Generation                |
|  (Corpus Obtaining   |          |  (Ground Truth Service 113)|
|   Service 111)       |          +---------------------------+
+---------------------+              ^               |
                                     |               | Published Language
                                     |               v
+---------------------------+    +---------------------------+
|  BC8: Trace &              |--->|  BC3: Quality & Coverage   |
|  Observability             |    |  (Quality 116 + Coverage   |
|  (MLflow/Databricks)       |    |   Check 118)               |
+---------------------------+    +---------------------------+
         |                                     |
         |                                     | Conformist
         v                                     v
+---------------------------+    +---------------------------+
|  BC9: Simulation &         |<---|  BC4: Evaluation           |
|  Agent Testing             |    |  (Evaluation Service 115)  |
|  (IntellAgent/DSPy)        |    +---------------------------+
+---------------------------+         |              |
         ^                            |              | Published Language
         |                            v              v
+---------------------+    +---------------------------+
|  BC7: Connection     |<---|  BC5: Reporting &          |
|  Integration         |    |  Monitoring                |
+---------------------+    +---------------------------+

+---------------------------+    +---------------------------+
|  BC6: Model Management     |    |  BC10: Administration      |
|  (Registry, A/B Tests,     |    |  (RBAC, Teams, Quotas,     |
|   Health Monitoring)       |    |   Audit Logging)           |
+---------------------------+    +---------------------------+
         |                                |
         v                                v
   BC4 (model selection)           All BCs (access control)
```

### Context Relationships

| Upstream | Downstream | Relationship | Description |
|---|---|---|---|
| BC1: Document Management | BC2: Ground Truth Generation | Customer-Supplier | Documents provide corpus for Q/A generation |
| BC2: Ground Truth Generation | BC3: Quality & Coverage | Published Language | Question sets are assessed for quality and coverage |
| BC2: Ground Truth Generation | BC4: Evaluation | Published Language | Finalized ground truth feeds evaluation creation |
| BC4: Evaluation | BC7: Connection Integration | Customer-Supplier | Evaluations send queries to and receive responses from connections |
| BC4: Evaluation | BC5: Reporting & Monitoring | Published Language | Evaluation runs produce data consumed by reports |
| BC3: Quality & Coverage | BC2: Ground Truth Generation | Conformist (feedback loop) | Coverage gaps trigger regeneration requests |
| BC6: Model Management | BC4: Evaluation | Partnership | Model versions are selectable for evaluation runs |
| BC8: Trace & Observability | BC2: Ground Truth Generation | Published Language | Traces converted to Q/A pairs in `generated_qna` |
| BC8: Trace & Observability | BC9: Simulation & Agent Testing | Published Language | Traces converted to simulation scenarios |
| BC4: Evaluation | BC9: Simulation & Agent Testing | Published Language | Suite run results feed regression baselines |
| BC7: Connection Integration | BC9: Simulation & Agent Testing | Shared Kernel | Connection definitions linked to agent definitions for black-box mode |
| BC9: Simulation & Agent Testing | BC6: Model Management | Partnership | Model versions tracked for A/B simulation comparisons |
| BC10: Administration | All BCs | Anti-Corruption Layer | RBAC enforces permissions at all endpoint boundaries |

---

## 3. Aggregates, Entities, and Value Objects

### BC1: Document Management Context

**Aggregates:**

- **Collection** (Aggregate Root)
  - Identity: `collection_id` (string)
  - Contains: list of `Document` entities
  - Invariant: Collection names are unique per user
  - MongoDB: `input_documents` collection

- **FileUpload** (Aggregate Root)
  - Identity: `file_id` (UUID)
  - Represents a single file upload operation
  - Invariant: File must be stored in Databricks Volume before metadata persists

**Entities:**

- **Document**
  - Identity: `file_id` (UUID)
  - Attributes: `file_name`, `folder_name`, `file_timestamp`, `user_name`, `flag` (bulk/normal), `eval_collection`
  - Lifecycle: Created on upload, immutable after creation (delete only)

- **DocumentChunk**
  - Identity: composite (`collection_id` + chunk index)
  - Attributes: `chunk_text`, `chunk_size`, `chunk_overlap`
  - Created during corpus extraction (Databricks job)

**Value Objects:**

- `FilePath` - Databricks volume path (`/Volumes/lkh_dev/ml_test/seal/input_documents/{collection}/{filename}`)
- `FileTimestamp` - datetime of upload
- `UserId` - extracted from `x-forwarded-preferred-username` header

**Domain Events:**

- `CollectionCreated` - New collection folder established
- `DocumentUploaded` - File stored in Databricks Volume + metadata in MongoDB
- `BulkDocumentUploaded` - Multiple files uploaded with `flag: "bulk"` and associated `eval_collection`
- `DocumentDeleted` - File metadata removed from collection
- `CorpusExtracted` - Databricks job completes text extraction and chunking

---

### BC2: Ground Truth Generation Context

**Aggregates:**

- **QuestionSet** (Aggregate Root)
  - Identity: `question_set_id` (string, naming convention: `{collection_id}_{question_type}_{request_type}`)
  - Contains: list of `QAPair` entities
  - Invariant: One active question set per (collection_id, question_type, request_type, user) combination
  - MongoDB: `generated_qna` collection

- **GroundTruth** (Aggregate Root)
  - Identity: composite (`question_set_id` + finalization timestamp)
  - Represents the SME-validated, finalized Q/A dataset
  - Invariant: Ground truth is immutable after finalization

**Entities:**

- **QAPair**
  - Identity: `_id` (ObjectId)
  - Attributes: `question`, `answer`, `question_type`, `request_type`, `topic_name`, `quality`, `gramatical_accuracy`, `coverage`, `feedback`, `comments`
  - Mutable: SME can edit question/answer, provide feedback

- **TopicCluster**
  - Identity: `topic_name` (string)
  - Attributes: `hierarchical_topics` (tree structure with Parent_ID, Parent_Name, Child_Left_ID, Child_Right_ID)
  - Generated by BERTopic modeling

**Value Objects:**

- `QuestionType` - Enum: `rule_based`, `llm_based`, `seq2seq`, `graph`
  - `rule_based` maps to CFG template generation (CFGTemplate_bck.py, logical_question_filtering.py)
  - `llm_based` maps to LLM generation (llm_based_answer_extraction.py)
  - `seq2seq` maps to BERT-based extraction (bert_based_answer_extraction.py)
- `RequestType` - Enum: `Q&A` (Accuracy), `Toxic` (Toxicity), `Bias` (Bias)
- `QualityScore` - float [0.0, 1.0], computed by Quality Service
- `GrammaticalAccuracy` - float [0.0, 1.0]
- `CoverageScore` - float [0.0, 1.0]
- `CreationDate` - datetime of generation

**Domain Events:**

- `QAGenerationRequested` - Databricks job triggered (job_id: 1063737587941801)
- `QAGenerationCompleted` - Databricks job finished, results stored in MongoDB
- `QADataAlreadyExists` - Generation skipped because existing data is newer than input documents
- `QuestionValidated` - LLM validator confirmed question relevance (LLMQuestionValidator)
- `QuestionFiltered` - Logical filter removed nonsensical questions (QuestionFilter/spaCy)
- `GroundTruthFinalized` - SME approved and finalized Q/A set via bulk update
- `TopicFeedbackProvided` - SME provided feedback on a topic cluster
- `TreemapGenerated` - Hierarchical topic visualization computed

---

### BC3: Quality & Coverage Context

**Aggregates:**

- **QualityAssessment** (Aggregate Root)
  - Identity: composite (`question_set_id` + assessment timestamp)
  - Contains: per-QAPair quality metrics
  - Invariant: Quality scores are computed, not manually set

- **CoverageReport** (Aggregate Root)
  - Identity: composite (`question_set_id` + coverage timestamp)
  - Contains: topic-level coverage metrics
  - Invariant: Coverage is derived from distance metrics between Q/A set and corpus

**Entities:**

- **QualityMetric**
  - Attributes: `quality` (overall), `gramatical_accuracy`, per-question scores
  - Computed during question generation pipeline

- **TopicCoverage**
  - Identity: `topic_name`
  - Attributes: `coverage_average`, `quality_average`, `gramatical_accuracy_average`
  - Aggregated from individual QAPair scores grouped by topic

**Value Objects:**

- `GrammarScore` - float [0.0, 1.0], percentage of grammatically correct questions
- `AccuracyScore` - float [0.0, 1.0], answer correctness relative to corpus
- `CoveragePercentage` - float [0.0, 100.0], scaled for display
- `QualityAverage` - float [0.0, 100.0], mean quality across topic

**Domain Events:**

- `QualityAssessed` - Quality metrics computed for a question set
- `CoverageCalculated` - Coverage metrics computed across topics
- `LowCoverageDetected` - Coverage below threshold for a topic (triggers regeneration feedback)
- `TreemapMetricsAggregated` - Topic-level averages computed for treemap visualization

---

### BC4: Evaluation Context

**Aggregates:**

- **Evaluation** (Aggregate Root)
  - Identity: `_id` (ObjectId)
  - Attributes: `evaluation_name`, `question_set_id`, `connection`, `metrics`, `result` (array of run results), `creation_date`, `user_name`, `schedule`, `timezone`, `is_schedule_active`
  - Invariant: Each run appends to the `result` array; results are append-only
  - MongoDB: `eval_collection`

- **TestSuite** (Aggregate Root)
  - Identity: `_id` (ObjectId)
  - Attributes: `suite_name`, `data` (array of evaluation references), `suite_result` (array of run results), `count` (run counter), `creation_date`, `user_name`, `schedule`, `timezone`, `is_schedule_active`
  - Invariant: Suite aggregates multiple evaluations; count increments on each run
  - MongoDB: `suite_collection`

- **EvaluationRun** (Value Object within Evaluation/TestSuite)
  - Attributes: `run_time`, `result` (array of per-question metric results)
  - Immutable after creation
  - Triggered via Databricks jobs (evaluation: 338507539085662, suite: 222397126702719)

**Entities:**

- **EvaluationResult**
  - Per-question result within a run
  - Attributes: `response_timestamp`, `connection`, `topic_name`, plus metric scores

- **MetricResult**
  - Nested within EvaluationResult
  - One per metric type, contains `score` (float)

**Value Objects:**

- `MetricType` - Enum:
  - `accuracy_correctness_deepeval` - DeepEval accuracy/correctness
  - `answer_relevancy` - Answer relevance to question
  - `bias` - Bias detection score
  - `toxicity` - Toxicity detection score
  - `answer_semantic_similarity` - Semantic similarity between expected and actual
  - `answer_correctness` - Overall answer correctness
- `Score` - float [0.0, 1.0]
- `PassFailStatus` - derived from score threshold
- `CronSchedule` - cron expression for scheduled evaluation runs
- `Timezone` - IANA timezone string

**Domain Events:**

- `EvaluationCreated` - New evaluation configuration saved
- `EvaluationRunTriggered` - Databricks job submitted
- `EvaluationRunCompleted` - Results appended to evaluation document
- `SuiteCreated` - New test suite created
- `SuiteRunTriggered` - Suite Databricks job submitted, count incremented
- `SuiteRunCompleted` - Suite results appended
- `EvaluationAddedToSuite` - Evaluation linked to suite
- `EvaluationRemovedFromSuite` - Evaluation unlinked from suite
- `ScheduleConfigured` - Cron schedule set for evaluation or suite
- `ScheduleDeactivated` - Scheduled execution disabled
- `EvaluationDeleted` - Evaluation configuration removed
- `SuiteDeleted` - Suite configuration removed

---

### BC5: Reporting & Monitoring Context

**Aggregates:**

- **Report** (Aggregate Root)
  - Identity: transient (computed on demand)
  - Attributes: `report_intent` (evaluation/suite/connection/topic), `tiles` (summary metrics), `bar_graph` (time-series data)
  - Invariant: Report is a read-model projection, never persisted directly

**Entities:**

- **TrendData**
  - Time-series metric data points
  - Attributes: `run_time`, per-metric averages
  - Derived from evaluation/suite result arrays

- **SummaryTile**
  - Attributes: `count` (number of runs), `accuracy_correctness`, `bias`, `toxicity`, `answer_relevancy`, `answer_correctness`, `answer_semantic_similarity`
  - All values are cross-run averages

**Value Objects:**

- `ReportIntent` - Enum: `evaluation`, `suite`, `connection`, `topic`
- `AverageScore` - float, rounded to 2 decimal places
- `RunCount` - integer, total executions

**Domain Events:**

- `ReportGenerated` - Report computed and returned
- `DriftDetected` - Score trend shows significant degradation across runs (future)
- `AlertTriggered` - Metric crosses threshold (future)
- `PolicyViolationDetected` - Bias or toxicity exceeds acceptable limit (future)

---

### BC6: Model Management Context

**Aggregates:**

- **ModelVersion** (Aggregate Root)
  - Identity: composite (`model_name` + `version`)
  - Attributes: `endpoint`, `provider`, `parameters`, `description`, `tags`, `status` (active/deprecated/testing)
  - Invariant: Model name + version must be unique in the registry
  - MongoDB: `model_registry` collection
  - Code: `ModelManagementService` in `services/model_management_service.py`

- **ABTest** (Aggregate Root)
  - Identity: `test_name` (string, unique)
  - Attributes: `model_a`, `model_b`, `traffic_split`, `question_set_id`, `metrics`, `status`
  - Invariant: Traffic split must sum to 1.0; status transitions: pending → running → completed/cancelled
  - MongoDB: `ab_tests` collection

**Entities:**

- **ModelHealth**
  - Attributes: `model_name`, `endpoint_status`, `latency_ms`, `last_checked`

- **ModelComparison**
  - Attributes: `model_a`, `model_b`, `metric_deltas`, `winner`

**Value Objects:**

- `ModelStatus` - Enum: `active`, `deprecated`, `testing`
- `ModelType` - Enum: `llm`, `embedding`, `metrics`, `classifier`
- `TrafficSplit` - dict with model_a/model_b percentages

**Domain Events:**

- `ModelRegistered` - New model version added to registry
- `ModelDeprecated` - Model version marked deprecated
- `ModelHealthChecked` - Health metrics computed
- `ModelsCompared` - Two models compared on metrics
- `ABTestCreated` - A/B test configured
- `ABTestCompleted` - A/B test finished with winner

*Default models remain in `config.py`: Llama 3.3 70B (`generic_model_name`), Mixtral 8x7B (`llm_model`, `faithful_model`), BGE-Large-EN (`embedding_model`), Claude 3.5 Sonnet (`antropic_llm`).*

---

### BC7: Connection Integration Context

**Aggregates:**

- **Connection** (Aggregate Root)
  - Identity: system name (enum: `wex`, `aisera`, `pnp`, `cx`,`gtm_companion_dev`)
  - Attributes: endpoint URL, authentication config (channelId, authorization token)

- **SystemEndpoint**
  - Identity: URL
  - Attributes: `channel_id`, `user_id`, `user_full_name`, `user_email`, `authorization_token`, `url`

**Value Objects:**

- `ConnectionType` - Enum: `wex`, `aisera`, `pnp`, `cx`
- `QueryPayload` - question text formatted for connection API
- `SystemResponse` - parsed answer from connection

**Domain Events:**

- `ConnectionRegistered` - System endpoint configured
- `ConnectionTested` - Test query sent and response received
- `QueryExecuted` - Question sent to connection during evaluation run
- `ResponseReceived` - Connection returned an answer
- `ConnectionError` - Connection returned an error

---

### BC8: Trace & Observability Context

**Aggregates:**

- **TraceImportBatch** (Aggregate Root)
  - Identity: `_id` (ObjectId)
  - Attributes: `experiment_id`, `source_platform`, `trace_ids`, `sampling_config`, `created_at`
  - Invariant: Traces deduplicated by `(source_platform, experiment_id, trace_id)`
  - MongoDB: `imported_traces` collection

- **ImportedTrace** (Aggregate Root)
  - Identity: `_id` (ObjectId)
  - Attributes: `trace_id`, `experiment_id`, `input`, `actual_output`, `spans[]`, `latency_ms`, `model`
  - Behavior: Can be converted to ground truth (Q/A pairs) or simulation scenarios
  - MongoDB: `imported_traces` collection

**Entities:**

- **Span**
  - Identity: `span_id` (from MLflow)
  - Attributes: `name`, `span_type` (AGENT/CHAIN/CHAT_MODEL/LLM/RETRIEVER/TOOL), `inputs`, `outputs`, `parent_id`

- **Experiment**
  - Identity: `experiment_id` (from MLflow)
  - Attributes: `name`, `artifact_location`, `lifecycle_stage`

**Value Objects:**

- `TracePlatform` - Enum: `databricks` (future: `langfuse`, `langsmith`, `phoenix`, `opik`)
- `SpanType` - Enum: `AGENT`, `CHAIN`, `CHAT_MODEL`, `LLM`, `RETRIEVER`, `TOOL`, `EMBEDDING`
- `DurationQuartile` - Enum: `Q1`, `Q2`, `Q3`, `Q4` (sampling stratification)

**Domain Events:**

- `TracesImported` - Traces pulled from MLflow into MongoDB
- `TracesConvertedToGroundTruth` - Traces converted to Q/A pairs in `generated_qna`
- `TracesConvertedToScenarios` - Traces converted to simulation scenarios

---

### BC9: Simulation & Agent Testing Context

**Aggregates:**

- **AgentDefinition** (Aggregate Root)
  - Identity: `_id` (ObjectId)
  - Attributes: `name`, `system_prompt`, `tools[]`, `sample_data{}`, `connection_ref`
  - Invariant: Must have system_prompt and name; tool schemas must be valid JSON Schema
  - MongoDB: `agent_definitions` collection

- **DialogRun** (Aggregate Root)
  - Identity: `_id` (ObjectId)
  - Attributes: `agent_definition_id`, `challenge_level`, `num_scenarios`, `cost_limit`, `results`, `status`
  - Invariant: Challenge level 1-10; cost limit constrains LLM spend
  - MongoDB: `simulation_dialog_runs` collection

- **RegressionBaseline** (Aggregate Root)
  - Identity: `_id` (ObjectId)
  - Attributes: `suite_id`, `run_index`, `label`, `metrics_snapshot`, `created_at`
  - Invariant: Baseline metrics are immutable once captured
  - MongoDB: `regression_baselines` collection

- **SimulationScenario** (Aggregate Root)
  - Identity: `_id` (ObjectId)
  - Attributes: `agent_definition_id`, `scenarios[]`, `source` (trace_import/manual), `created_at`
  - MongoDB: `simulation_scenarios` collection

**Entities:**

- **PolicyGraph** - Decomposed from agent system prompt by IntellAgent
- **SimulationResult** - Per-scenario pass/fail with violated policies and dialog transcript
- **DriftCheckResult** - Baseline vs. current metric deltas

**Value Objects:**

- `ChallengeLevel` - int [1-10]
- `SimulationMode` - Enum: `black_box`, `white_box`
- `CostLimit` - float (max LLM spend per run)

**Domain Events:**

- `AgentDefinitionCreated` - Agent specification saved
- `DialogSimulationStarted` - IntellAgent simulation triggered
- `DialogSimulationCompleted` - Simulation finished with pass/fail results
- `BaselineCaptured` - Suite run snapshot saved for drift comparison
- `DriftCheckRun` - Baseline compared to current metrics
- `ScenariosImported` - Traces converted to simulation scenarios

---

### BC10: Administration Context

**Aggregates:**

- **User** (Aggregate Root)
  - Identity: `user_name` (from proxy header)
  - Attributes: `email`, `role`, `status` (active/deactivated), `created_at`
  - Invariant: Exactly one role per user; deactivated users cannot operate
  - MongoDB: `users` collection

- **Team** (Aggregate Root)
  - Identity: `name` (string, unique)
  - Attributes: `members[]`, `shared_resources[]`
  - MongoDB: `teams` collection

- **ResourceQuota** (Aggregate Root)
  - Identity: `entity_id` (user or team ID)
  - Attributes: `limits{}`, `usage{}`
  - MongoDB: `resource_quotas` collection

**Entities:**

- **Role** - Enum: `ADMIN`, `MANAGER`, `EVALUATOR`, `VIEWER` with permission matrix
- **Permission** - Format: `resource:action` (e.g., `evaluation:run`, `admin:manage_users`)
- **AuditEntry** - Attributes: `timestamp`, `actor`, `action`, `target`, `details`
  - MongoDB: `audit_log` collection

**Value Objects:**

- `RoleName` - Enum: `admin`, `manager`, `evaluator`, `viewer`
- `PermissionString` - `resource:action` format
- `UserStatus` - Enum: `active`, `deactivated`

**Domain Events:**

- `UserCreated` - User registered with role
- `UserRoleUpdated` - Role changed
- `UserDeactivated` - Account disabled
- `TeamCreated` - Team established
- `TeamMemberAdded` / `TeamMemberRemoved` - Membership changed
- `ResourcesShared` - Resources shared with team
- `QuotaConfigured` - Resource limits set
- `AuditEntryRecorded` - Admin action logged

---

## 4. Domain Services

| Service | Bounded Context | Responsibility |
|---|---|---|
| `CorpusExtractionService` | BC1 | Orchestrates document upload to Databricks Volume and metadata persistence |
| `QuestionGenerationService` | BC2 | Dispatches generation jobs by type (Rule/LLM/Seq2Seq/Graph) |
| `QuestionValidationService` | BC2 | Validates questions via LLM (LLMQuestionValidator) and logical filtering (QuestionFilter) |
| `AnswerExtractionService` | BC2 | Routes to BERT or LLM answer generation based on question type |
| `TopicModelingService` | BC2/BC3 | Runs BERTopic to cluster questions into hierarchical topics |
| `QualityAssessmentService` | BC3 | Computes quality, grammar, and coverage scores per Q/A pair |
| `QualityService` | BC3 | LLM-based toxicity/bias scoring, quality gates, trends (`services/quality_service.py`) |
| `CoverageAnalysisService` | BC3 | Calculates distance-based coverage metrics across topics |
| `GroundTruthService` | BC2/BC3 | Retroactive LLM scoring of existing Q/A pairs (`services/ground_truth_service.py`) |
| `EvaluationOrchestrationService` | BC4 | Triggers Databricks evaluation jobs and collects results |
| `SuiteOrchestrationService` | BC4 | Manages suite lifecycle and multi-evaluation runs |
| `SchedulingService` | BC4 | Manages cron-based scheduled evaluation execution (APScheduler) |
| `MetricAggregationService` | BC5 | Computes cross-run averages and time-series projections for reports |
| `ModelManagementService` | BC6 | Model registry, versioning, A/B testing, health monitoring (`services/model_management_service.py`) |
| `ConnectionGateway` | BC7 | Sends queries to external GenAI systems (Aisera, WEX, PnP, CX) and parses responses |
| `TraceImportService` | BC8 | Connects to MLflow, imports traces, converts to ground truth or scenarios (`services/trace_import_service.py`) |
| `IntellAgentService` | BC9 | Orchestrates dialog simulation via IntellAgent framework (`services/simulation/intellagent_service.py`) |
| `AgentReplicaService` | BC9 | Builds DSPy replicas from agent definitions (`services/simulation/agent_replica_service.py`) |
| `RegressionService` | BC9 | Captures baselines, runs drift checks, compares metrics (`services/simulation/regression_service.py`) |
| `RBACService` | BC10 | Role-based access control, permission checks, team management (`services/rbac_service.py`) |

---

## 5. Infrastructure Services (Anti-Corruption Layer)

| Service | Purpose | Implementation |
|---|---|---|
| `DatabricksJobService` | Triggers and monitors Databricks job runs | REST API calls to `/api/2.1/jobs/run-now`, `/api/2.2/jobs/runs/get` |
| `DatabricksVolumeService` | File storage in Unity Catalog Volumes | `WorkspaceClient.files.upload()` |
| `DatabricksAuthService` | OAuth token management | Token refresh with expiry tracking (`app.state.token`, `app.state.token_expiry`) |
| `MongoDBRepository` | Document persistence | PyMongo client with `seal_dev` database |
| `DeepEvalMetricsService` | Evaluation metric computation | Databricks serving endpoint (`deepeval_metrics`) |

---

## 6. Data Flow: Patent FIG 9 Mapping

The patent defines a data pipeline from Corpus to GenAI System evaluation:

```
Corpus (BC1)
  --> Questions [typed: Accuracy, Toxicity, Bias] (BC2)
    --> Evaluation Sets [by Metric] (BC3 quality gate -> BC4)
      --> Evaluations (BC4)
        --> Evaluation Runs (BC4)
          --> Connection GenAI System (BC7)
            --> Results (BC4 -> BC5)
```

### MongoDB Collection to Bounded Context Mapping

| MongoDB Collection | Bounded Context | Aggregate |
|---|---|---|
| `input_documents` | BC1: Document Management | Collection, Document |
| `generated_qna` | BC2: Ground Truth Generation + BC3: Quality & Coverage | QuestionSet, QAPair |
| `quality_config` | BC3: Quality & Coverage | QualityThresholds |
| `eval_collection` | BC4: Evaluation | Evaluation, EvaluationRun |
| `suite_collection` | BC4: Evaluation | TestSuite |
| `model_registry` | BC6: Model Management | ModelVersion |
| `ab_tests` | BC6: Model Management | ABTest |
| `imported_traces` | BC8: Trace & Observability | TraceImportBatch, ImportedTrace |
| `agent_definitions` | BC9: Simulation & Agent Testing | AgentDefinition |
| `simulation_dialog_runs` | BC9: Simulation & Agent Testing | DialogRun |
| `simulation_scenarios` | BC9: Simulation & Agent Testing | SimulationScenario |
| `regression_baselines` | BC9: Simulation & Agent Testing | RegressionBaseline |
| `simulation_runs` | BC9: Simulation & Agent Testing | DriftCheckResult |
| `users` | BC10: Administration | User |
| `teams` | BC10: Administration | Team |
| `resource_quotas` | BC10: Administration | ResourceQuota |
| `audit_log` | BC10: Administration | AuditEntry |

---

## 7. Aggregate Relationship Diagram

```
input_documents                    generated_qna
+-------------------+             +----------------------------+
| Document          |             | QAPair                     |
|  collection_id  --|------------>|  collection_id             |
|  file_id          |             |  question_set_id           |
|  file_name        |             |  question_type             |
|  folder_name      |             |  request_type              |
|  file_timestamp   |             |  question                  |
|  user_name        |             |  answer                    |
|  flag             |             |  topic_name                |
+-------------------+             |  quality                   |
                                  |  gramatical_accuracy       |
                                  |  coverage                  |
                                  |  hierarchical_topics       |
                                  |  feedback                  |
                                  |  comments                  |
                                  |  creation_date             |
                                  |  user_name                 |
                                  +----------------------------+
                                             |
                                             | question_set_id
                                             v
eval_collection                   suite_collection
+----------------------------+    +----------------------------+
| Evaluation                 |    | TestSuite                  |
|  _id                       |    |  _id                       |
|  evaluation_name           |    |  suite_name                |
|  question_set_id ----------|--->|  data[] (eval references)  |
|  connection                |    |  suite_result[]            |
|  result[]                  |    |  count                     |
|    [run_time,              |    |  schedule                  |
|     per-question metrics]  |    |  timezone                  |
|  schedule                  |    |  is_schedule_active        |
|  timezone                  |    |  creation_date             |
|  is_schedule_active        |    |  user_name                 |
|  creation_date             |    +----------------------------+
|  user_name                 |
+----------------------------+
```
