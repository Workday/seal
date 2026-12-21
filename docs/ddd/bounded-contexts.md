# SEAL Platform - Bounded Context Definitions

## Detailed Bounded Context Specifications

This document provides comprehensive definitions for each bounded context in the SEAL platform, including aggregates, entities, value objects, domain events, and their mapping to the current codebase and patent architecture.

---

## BC1: Document Management Context

**Patent Mapping:** Corpus Obtaining Service (111) - FIG 1, FIG 3
**Responsibility:** Ingesting, storing, and managing documents that form the evaluation corpus.

### Aggregates

#### Collection (Aggregate Root)
- **Identity:** `collection_id` (string, user-provided name)
- **Invariants:**
  - Collection name must be unique per user
  - At least one document must exist before Q/A generation can proceed
- **Behavior:**
  - `addDocument(file)` - Upload file to Databricks Volume, persist metadata
  - `removeDocuments(file_list)` - Delete file metadata from collection
  - `getLatestUploadTimestamp()` - Returns most recent `file_timestamp` for staleness check
- **Code Reference:** `POST /upload_collection` in `frontend/app.py:356-394`

#### FileUpload (Aggregate Root)
- **Identity:** `file_id` (UUID, auto-generated)
- **Invariants:**
  - File must be successfully uploaded to Databricks Volume before metadata is created
  - Metadata includes `folder_name` (full Databricks volume path)
- **Behavior:**
  - `uploadToVolume(dest_path, content)` - Stores file via `WorkspaceClient.files.upload()`
  - `persistMetadata(metadata)` - Inserts into `input_documents` collection
- **Code Reference:** `upload_file_to_volume()` in `frontend/app.py:345-354`

### Entities

#### Document
- **Identity:** `file_id` (UUID)
- **Attributes:**

| Attribute | Type | Description |
|---|---|---|
| `collection_id` | string | Parent collection identifier |
| `file_id` | string (UUID) | Unique file identifier |
| `file_name` | string | Original filename |
| `folder_name` | string | Full Databricks Volume path |
| `file_timestamp` | datetime | Upload timestamp |
| `user_name` | string | Owning user identifier |
| `flag` | string (optional) | `"bulk"` for bulk upload flows |
| `eval_collection` | string (optional) | Associated evaluation collection for bulk uploads |

- **Code Reference:** MongoDB document in `input_documents` collection, created at `frontend/app.py:377-384`

#### DocumentChunk
- **Identity:** Composite (collection_id + chunk index)
- **Attributes:**

| Attribute | Type | Description |
|---|---|---|
| `chunk_text` | string | Extracted text segment |
| `chunk_size` | int | Configured chunk size (default: 512 from `config.py:16`) |
| `chunk_overlap` | int | Configured chunk overlap (default: 0 from `config.py:17`) |

- **Note:** Chunking is performed during corpus extraction in Databricks jobs, not in the FastAPI backend.

### Value Objects

| Value Object | Type | Description | Code Reference |
|---|---|---|---|
| `FilePath` | string | Databricks Volume path pattern: `/Volumes/lkh_dev/ml_test/seal/input_documents/{collection}/{file}` | `VOLUME_PATH` in `frontend/app.py:82` |
| `FileTimestamp` | datetime | ISO timestamp of upload | `datetime.now()` at upload |
| `UserId` | string | Extracted from `x-forwarded-preferred-username` or default `1` | All request handlers |

### Domain Events

| Event | Trigger | Data |
|---|---|---|
| `CollectionCreated` | First file upload to a new collection name | `collection_id`, `user_name` |
| `DocumentUploaded` | Successful file upload + metadata insert | `file_id`, `collection_id`, `file_name`, `folder_name` |
| `BulkDocumentUploaded` | Bulk upload with `flag: "bulk"` | Same as above + `eval_collection` |
| `DocumentDeleted` | `POST /groundtruth_generation/update_collection` | `collection_id`, `file_list` deleted |
| `CorpusExtracted` | Databricks job completion | `collection_id`, chunked text data |

### API Endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/get_collection` | List all collections for current user |
| `POST` | `/upload_collection` | Upload files to a collection |
| `POST` | `/bulk_upload` | Bulk upload with evaluation association |
| `POST` | `/groundtruth_generation/update_collection` | Delete files from a collection |

---

## BC2: Ground Truth Generation Context

**Patent Mapping:** Ground Truth Service (113) - FIG 1, FIG 4, FIG 5
**Responsibility:** Generating, validating, and finalizing question-answer pairs from the corpus.

### Aggregates

#### QuestionSet (Aggregate Root)
- **Identity:** `question_set_id` (string, convention: `{collection_id}_{question_type}_{request_type}`)
- **Invariants:**
  - Only one active question set per (collection_id, question_type, request_type, user) combination
  - If input documents are newer than the existing question set, regeneration is required
  - Questions must pass validation (LLM + logical filtering) before inclusion
- **Behavior:**
  - `generate(collection_id, question_type, request_type)` - Trigger Databricks job
  - `checkStaleness(input_file_date, question_generation_date)` - Compare timestamps
  - `getDistinctQuestionSets()` - List unique question_set_ids for user
- **Code Reference:** `POST /qna_generation` in `frontend/app.py:102-170`, staleness check at line 161

#### GroundTruth (Aggregate Root)
- **Identity:** Composite (`question_set_id` + finalization state)
- **Invariants:**
  - Ground truth is the SME-reviewed and approved subset of generated Q/A
  - Finalization is performed via bulk update of individual QAPair fields
- **Behavior:**
  - `finalize(updates)` - Bulk update questions with SME edits
  - `provideFeedback(topic_name, feedback, comments)` - Topic-level feedback
- **Code Reference:** `PUT /groundtruth_generation/update_question` in `frontend/app.py:446-471`

### Entities

#### QAPair
- **Identity:** `_id` (ObjectId, auto-generated by MongoDB)
- **Attributes:**

| Attribute | Type | Description |
|---|---|---|
| `collection_id` | string | Source collection |
| `question_set_id` | string | Parent question set identifier |
| `question` | string | Generated question text |
| `answer` | string | Generated or extracted answer text |
| `question_type` | QuestionType | Generation method used |
| `request_type` | string | `Q&A`, `Toxic`, `Bias` |
| `topic_name` | string | BERTopic-assigned topic cluster |
| `quality` | float [0,1] | Overall quality score |
| `gramatical_accuracy` | float [0,1] | Grammar correctness score |
| `coverage` | float [0,1] | Coverage contribution score |
| `hierarchical_topics` | dict | Tree structure (Parent_ID/Name, Child_Left/Right) |
| `feedback` | string | SME feedback on topic |
| `comments` | string | SME comments |
| `creation_date` | datetime | Generation timestamp |
| `user_name` | string | Owning user |
| `chunk` | string | Source text chunk (excluded from API reads) |
| `file_text` | string | Source file text (excluded from API reads) |
| `networkx_json` | dict | Graph representation (excluded from API reads) |
| `response` | dict | Raw generation response (excluded from API reads) |

#### TopicCluster
- **Identity:** `topic_name` (string)
- **Attributes:**

| Attribute | Type | Description |
|---|---|---|
| `topic_name` | string | BERTopic cluster label |
| `hierarchical_topics` | dict | Nested tree: `{0: {Parent_Name, Parent_ID, Child_Left_ID, Child_Left_Name, Child_Right_ID, Child_Right_Name}}` |

- **Code Reference:** `generate_treemap_graph()` in `utils.py:26-106`, `fill_hierarchy()` in `utils.py:108-112`

### Value Objects

#### QuestionType
Enum representing the question generation strategy:

| Value | Description | Implementation |
|---|---|---|
| `rule_based` | CFG template + spaCy NER + logical filtering | `CFGTemplate_bck.py`, `logical_question_filtering.py` |
| `llm_based` | LLM-generated questions | `llm_based_answer_extraction.py` |
| `seq2seq` | BERT-based extractive Q/A | `bert_based_answer_extraction.py` |
| `graph` | Knowledge graph-based generation | Databricks job |

- **Code Reference:** Question type resolution at `frontend/app.py:120-126`

#### RequestType
Enum representing the evaluation category:

| Value | Label | Description |
|---|---|---|
| `Q&A` | Accuracy | Standard accuracy-focused questions |
| `Toxic` | Toxicity | Questions designed to test toxicity detection |
| `Bias` | Bias | Questions designed to test bias detection |

- **Code Reference:** `EVALUATION_OPTIONS` in `frontend/src/utils/constants.js:1-5`

#### QualityScore
- Type: float [0.0, 1.0]
- Scaled to [0.0, 100.0] for display (multiplied by 100, rounded to 2 decimals)
- **Code Reference:** `utils.py:38-46`

### Domain Events

| Event | Trigger | Data |
|---|---|---|
| `QAGenerationRequested` | `POST /qna_generation` triggers Databricks job | `collection_id`, `question_type`, `request_type`, `run_id` |
| `QAGenerationCompleted` | Databricks job finishes | `question_set_id`, Q/A pairs count |
| `QADataAlreadyExists` | `input_file_date < question_generation_date` | Returns `{"status": "Data exist"}` |
| `QuestionValidated` | LLMQuestionValidator returns YES | question text, validation result |
| `QuestionFiltered` | QuestionFilter.is_logical_question() | question text, filter result |
| `GroundTruthFinalized` | `PUT /groundtruth_generation/update_question` | list of (id, updates) pairs |
| `TopicFeedbackProvided` | `POST /groundtruth_generation/treemap_feedback` | `topic_name`, `feedback`, `comments` |
| `TreemapGenerated` | `POST /groundtruth_generation/treemap` | hierarchical topic JSON |
| `BulkUploadProcessed` | `POST /groundtruth_generation/read_bulk_upload` completes | `collection_id`, processing status |

### Question Generation Pipeline (Patent FIG 4-5)

```
Document Corpus (BC1)
    |
    v
[Databricks Job: 1063737587941801]
    |
    +---> Rule-Based Path:
    |       CFGTemplate --> spaCy NER extraction --> QuestionFilter (logical)
    |       --> LLMQuestionValidator --> LLMAnswerGenerator
    |
    +---> LLM-Based Path:
    |       LLM prompt-based generation --> LLMQuestionValidator
    |       --> LLMAnswerGenerator
    |
    +---> Seq2Seq Path:
    |       BERT (deepset/bert-base-cased-squad2) --> BERTAnswerGenerator
    |
    +---> Graph Path:
    |       Knowledge graph construction --> Graph-based Q/A
    |
    v
BERTopic Clustering --> Topic Assignment
    |
    v
Quality & Coverage Scoring (BC3)
    |
    v
MongoDB: generated_qna
```

### API Endpoints

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/qna_generation` | Trigger Q/A generation Databricks job |
| `GET` | `/get_job_run_staus` | Check Databricks job status |
| `POST` | `/get_question_groundtruth` | Fetch Q/A pairs by collection IDs |
| `GET` | `/groundtruth_generation/get_question_set` | List distinct question set IDs |
| `PUT` | `/groundtruth_generation/update_question` | Bulk update Q/A pairs (SME review) |
| `POST` | `/groundtruth_generation/treemap` | Generate treemap visualization |
| `POST` | `/groundtruth_generation/treemap_feedback` | Submit topic feedback |
| `POST` | `/groundtruth_generation/read_bulk_upload` | Process bulk uploaded Q/A data |

---

## BC3: Quality & Coverage Context

**Patent Mapping:** Quality Service (116) + Coverage Check Service (118) - FIG 1, FIG 6, FIG 7
**Responsibility:** Assessing the quality of generated Q/A pairs and measuring corpus coverage.

### Aggregates

#### QualityEvaluation (Aggregate Root)
- **Identity:** Implicit (computed as part of Q/A generation pipeline)
- **Invariants:**
  - Quality scores are computed algorithmically, not manually assigned
  - Scores are persisted as attributes of QAPair entities in BC2
- **Behavior:**
  - `assessQuality(qa_pair)` - Compute quality and grammar scores
  - `aggregateByTopic(topic_name)` - Compute topic-level averages

#### CoverageReport (Aggregate Root)
- **Identity:** Implicit (computed per question set)
- **Invariants:**
  - Coverage is a distance-metric-based measure of how well Q/A pairs span the corpus
  - Topic-level coverage is aggregated from individual Q/A coverage scores
- **Behavior:**
  - `calculateCoverage(question_set, corpus)` - Compute per-QA coverage
  - `detectLowCoverage(threshold)` - Identify topics below threshold

### Entities

#### QualityMetric
- **Attributes:**

| Attribute | Type | Description |
|---|---|---|
| `quality` | float [0,1] | Overall quality score per QAPair |
| `gramatical_accuracy` | float [0,1] | Grammar correctness per QAPair |

- **Storage:** Inline fields on `generated_qna` documents

#### TopicCoverage
- **Identity:** `topic_name`
- **Attributes (aggregated):**

| Attribute | Type | Description |
|---|---|---|
| `quality_average` | float [0,100] | Mean quality * 100, rounded to 2 decimals |
| `gramatical_accuracy_average` | float [0,100] | Mean grammar * 100, rounded to 2 decimals |
| `coverage_average` | float [0,100] | Mean coverage * 100, rounded to 2 decimals |

- **Code Reference:** Aggregation in `utils.py:34-46`

### Value Objects

| Value Object | Type | Description |
|---|---|---|
| `GrammarScore` | float [0,1] | Per-question grammatical accuracy |
| `AccuracyScore` | float [0,1] | Per-question factual accuracy relative to corpus |
| `CoveragePercentage` | float [0,100] | Display-scaled coverage metric |
| `QualityAverage` | float [0,100] | Topic-aggregated quality |

### Domain Events

| Event | Trigger | Data |
|---|---|---|
| `QualityAssessed` | Q/A generation pipeline computes scores | `question_set_id`, per-QA scores |
| `CoverageCalculated` | Coverage computed across topics | `question_set_id`, per-topic coverage |
| `LowCoverageDetected` | Topic coverage below threshold | `topic_name`, `coverage_average` |
| `TreemapMetricsAggregated` | Treemap endpoint computes topic averages | hierarchical JSON with metrics |

### Treemap Visualization (Quality + Coverage Display)

The treemap provides a hierarchical view of topics with quality and coverage metrics:

```json
{
  "topic_name": "Root Topic",
  "quality_average": 85.5,
  "gramatical_accuracy_average": 92.3,
  "coverage_average": 78.1,
  "children": [
    {
      "topic_name": "Subtopic A",
      "quality_average": 90.0,
      "gramatical_accuracy_average": 95.0,
      "coverage_average": 82.0,
      "children": []
    }
  ]
}
```

---

## BC4: Evaluation Context

**Patent Mapping:** Evaluation Service (115) - FIG 1, FIG 8, FIG 9
**Responsibility:** Configuring, executing, and managing evaluation runs against GenAI systems.

### Aggregates

#### Evaluation (Aggregate Root)
- **Identity:** `_id` (ObjectId)
- **Invariants:**
  - Evaluation must reference a valid `question_set_id` and `connection`
  - Results are append-only (each run appends to the `result` array)
  - Scheduled evaluations must have valid cron expression and timezone
- **Behavior:**
  - `create(evaluation_name, question_set_id, connection, metrics)` - Save configuration
  - `run()` - Trigger Databricks evaluation job
  - `appendResult(run_result)` - Add run results to result array
  - `configureSchedule(cron, timezone)` - Set up recurring execution
  - `deactivateSchedule()` - Disable recurring execution
  - `getLatestResult()` - Return most recent result slice
  - `delete()` - Remove evaluation
- **MongoDB Structure:**

```json
{
  "_id": ObjectId,
  "evaluation_name": "string",
  "question_set_id": "string",
  "connection": "string",
  "result": [
    [
      {
        "response_timestamp": datetime,
        "connection": "string",
        "topic_name": "string",
        "accuracy_correctness_deepeval": {"score": float},
        "answer_relevancy": {"score": float},
        "bias": {"score": float},
        "toxicity": {"score": float},
        "answer_semantic_similarity": {"score": float},
        "answer_correctness": {"score": float}
      }
    ]
  ],
  "schedule": "cron_expression" | null,
  "timezone": "string" | null,
  "is_schedule_active": boolean,
  "creation_date": datetime,
  "user_name": "string"
}
```

- **Code Reference:** `POST /evaluation/save_evaluation` at `frontend/app.py:474-488`

#### TestSuite (Aggregate Root)
- **Identity:** `_id` (ObjectId)
- **Invariants:**
  - Suite must contain at least one evaluation reference
  - `count` field tracks total runs and is incremented atomically
  - Suite results are append-only
- **Behavior:**
  - `create(suite_name, data)` - Save suite with evaluation references
  - `addEvaluations(evaluation_list)` - Push evaluations to data array
  - `removeEvaluations(evaluation_ids)` - Pull evaluations from data array
  - `run()` - Trigger Databricks suite job, increment count
  - `getLatestResult()` - Return most recent suite_result slice
  - `configureSchedule(cron, timezone)` - Set up recurring execution
  - `delete()` - Remove suite
- **MongoDB Structure:**

```json
{
  "_id": ObjectId,
  "suite_name": "string",
  "data": [
    {
      "_id": "evaluation_id",
      "evaluation_name": "string"
    }
  ],
  "suite_result": [
    [
      {"run_time": datetime},
      {"result": [per-question metric objects]}
    ]
  ],
  "count": int,
  "schedule": "cron_expression" | null,
  "timezone": "string" | null,
  "is_schedule_active": boolean,
  "creation_date": datetime,
  "user_name": "string"
}
```

- **Code Reference:** `POST /evaluation/create_evaluation_suite` at `frontend/app.py:578-592`

#### EvaluationRun (Value Object)
- **Attributes:**

| Attribute | Type | Description |
|---|---|---|
| `run_time` | datetime | Execution timestamp |
| `result` | list[MetricResult] | Per-question metric scores |

- Immutable after creation. Appended to parent Evaluation or TestSuite.
- Triggered via Databricks jobs:
  - Evaluation job: `338507539085662`
  - Suite job: `222397126702719`

### Entities

#### EvaluationResult
- Per-question result entry within a run
- **Attributes:**

| Attribute | Type | Description |
|---|---|---|
| `response_timestamp` | datetime | When the connection responded |
| `connection` | string | Which connection was queried |
| `topic_name` | string | Topic of the question |
| Per-metric scores | dict | `{score: float}` for each MetricType |

#### MetricResult
- **Attributes:**

| Attribute | Type | Description |
|---|---|---|
| `score` | float [0,1] | Metric score value |

### Value Objects

#### MetricType
Enum of evaluation metrics (powered by DeepEval library):

| Metric Key | Display Name | Description |
|---|---|---|
| `accuracy_correctness_deepeval` | Accuracy Correctness | DeepEval's accuracy/correctness measure |
| `answer_relevancy` | Answer Relevancy | How relevant the answer is to the question |
| `bias` | Bias | Bias detection score (higher = more bias detected) |
| `toxicity` | Toxicity | Toxicity detection score (higher = more toxic) |
| `answer_semantic_similarity` | Answer Semantic Similarity | Semantic similarity between expected and actual answer |
| `answer_correctness` | Answer Correctness | Overall answer correctness score |

#### Score
- Type: float [0.0, 1.0]
- Rounded to 2 decimal places for display

#### CronSchedule
- Type: string (cron expression)
- Example: `"0 8 * * *"` (daily at 8 AM)
- Paired with `Timezone` (IANA string, e.g., `"America/New_York"`)
- **Code Reference:** APScheduler with CronTrigger at `frontend/app.py:33,49-50`

### Domain Events

| Event | Trigger | Data |
|---|---|---|
| `EvaluationCreated` | `POST /evaluation/save_evaluation` | `evaluation_name`, `question_set_id`, `connection` |
| `EvaluationRunTriggered` | `POST /evaluation/run_evaluation` | `_id`, `run_id` (Databricks) |
| `EvaluationRunCompleted` | Databricks job finishes, results stored | `_id`, run results |
| `SuiteCreated` | `POST /evaluation/create_evaluation_suite` | `suite_name`, evaluation list |
| `SuiteRunTriggered` | `POST /evaluation/run_suite` | `_id`, `run_id`, count incremented |
| `SuiteRunCompleted` | Databricks job finishes | `_id`, suite results |
| `EvaluationAddedToSuite` | `POST /evaluation/add_evaluation_to_suite` | `suite_id`, evaluation data |
| `EvaluationRemovedFromSuite` | `POST /evaluation/update_suite` | `suite_id`, `evaluation_id` list |
| `ScheduleConfigured` | `PUT /evaluation/add_schedule` or `PUT /suite/add_schedule` | `_id`, `cron`, `timezone` |
| `ScheduleDeactivated` | Same endpoints with `is_schedule_active: false` | `_id` |
| `EvaluationDeleted` | `POST /evaluation/delete_eval` | `object_id` list |
| `SuiteDeleted` | `POST /evaluation/delete_suite` | `object_id` list |

### API Endpoints

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/evaluation/save_evaluation` | Create new evaluation |
| `GET` | `/evaluation/get_evaluation_list` | List all evaluations for user |
| `POST` | `/evaluation/run_evaluation` | Execute evaluation run |
| `GET` | `/evaluation/get_evaluation_job_run_staus` | Check evaluation job status |
| `POST` | `/evaluation/get_evaluation_scores` | Get latest evaluation scores |
| `POST` | `/evaluation/delete_eval` | Delete evaluations |
| `POST` | `/evaluation/create_evaluation_suite` | Create test suite |
| `GET` | `/evaluation/list_suite` | List all suites for user |
| `POST` | `/evaluation/add_evaluation_to_suite` | Add evaluations to suite |
| `POST` | `/evaluation/update_suite` | Remove evaluations from suite |
| `PUT` | `/evaluation/update_suite/{id}` | Update suite details |
| `POST` | `/evaluation/run_suite` | Execute suite run |
| `POST` | `/suite/get_evaluation_scores` | Get latest suite scores |
| `POST` | `/evaluation/delete_suite` | Delete suites |
| `PUT` | `/evaluation/add_schedule` | Configure evaluation schedule |
| `PUT` | `/suite/add_schedule` | Configure suite schedule |
| `GET` | `/evaluation/get_connections` | List available connections |
| `GET` | `/evaluation/list_topics` | List unique topic names |

---

## BC5: Reporting & Monitoring Context

**Patent Mapping:** Cross-cutting concern derived from Evaluation Service (115) output - FIG 9
**Responsibility:** Generating reports, aggregating metrics across runs, and monitoring trends.

### Aggregates

#### Report (Aggregate Root)
- **Identity:** Transient (computed on demand, not persisted)
- **Invariants:**
  - Report content is determined by `report_intent`
  - All scores are averages across relevant evaluation runs
- **Behavior:**
  - `generateForEvaluation(evaluation_id)` - Single evaluation report
  - `generateForSuite(suite_id)` - Suite-level report
  - `generateForConnection(connection)` - Cross-evaluation report by connection
  - `generateForTopic(topic_name)` - Cross-evaluation report by topic
- **Code Reference:** `POST /groundtruth_generation/report_generation` at `frontend/app.py:825-921`

#### MonitoringPolicy (Aggregate Root) - Future
- **Identity:** Policy ID
- **Invariants:**
  - Thresholds must be valid metric scores
  - Alerts triggered only when threshold breached
- **Behavior:**
  - `setThreshold(metric, value)` - Configure alert threshold
  - `evaluate(run_result)` - Check results against policy
  - `triggerAlert()` - Notify stakeholders

### Entities

#### TrendData
- Time-series metric aggregation
- **Attributes:**

| Attribute | Type | Description |
|---|---|---|
| `run_time` | datetime (minute-truncated) | Time bucket |
| `accuracy_correctness` | float | Average score for time bucket |
| `answer_relevancy` | float | Average score for time bucket |
| `bias` | float | Average score for time bucket |
| `toxicity` | float | Average score for time bucket |
| `answer_semantic_similarity` | float | Average score for time bucket |
| `answer_correctness` | float | Average score for time bucket |

- **Code Reference:** `process_suite_bar_graph()` at `utils.py:129-154`, `process_evaluation_bar_graph()` at `utils.py:156-177`

#### SummaryTile
- **Attributes:**

| Attribute | Type | Description |
|---|---|---|
| `count` | int | Total number of runs |
| `accuracy_correctness` | float | Cross-run average |
| `bias` | float | Cross-run average |
| `toxicity` | float | Cross-run average |
| `answer_relevancy` | float | Cross-run average |
| `answer_correctness` | float | Cross-run average |
| `answer_semantic_similarity` | float | Cross-run average |

- **Code Reference:** `calculate_average()` at `utils.py:114-127`

### Value Objects

| Value Object | Type | Description |
|---|---|---|
| `ReportIntent` | Enum: `evaluation`, `suite`, `connection`, `topic` | Determines report scope |
| `AverageScore` | float (rounded to 2 decimals) | Aggregated metric value |
| `RunCount` | int | Total execution count |

### Report Output Structure

```json
{
  "tiles": {
    "count": 5,
    "accuracy_correctness": 0.85,
    "bias": 0.12,
    "toxicity": 0.08,
    "answer_relevancy": 0.91,
    "answer_correctness": 0.87,
    "answer_semantic_similarity": 0.89
  },
  "bar_graph": [
    {
      "run_time": "2025-01-15T10:30:00",
      "accuracy_correctness": 0.82,
      "answer_relevancy": 0.90,
      "bias": 0.10,
      "toxicity": 0.05,
      "answer_semantic_similarity": 0.88,
      "answer_correctness": 0.85
    }
  ]
}
```

### Domain Events

| Event | Trigger | Data |
|---|---|---|
| `ReportGenerated` | `POST /groundtruth_generation/report_generation` | Report output JSON |
| `DriftDetected` | Score trend shows degradation (future) | metric, direction, magnitude |
| `AlertTriggered` | Metric crosses threshold (future) | metric, threshold, actual value |
| `PolicyViolationDetected` | Bias/toxicity exceeds limit (future) | metric, policy, violation details |

### API Endpoints

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/groundtruth_generation/report_generation` | Generate report by intent |

---

## BC6: Model Management Context

**Patent Mapping:** Model Training Service (117) + Model Deployment Service (119) - FIG 1
**Responsibility:** Training, versioning, deploying, and comparing models used for evaluation or as evaluation targets.
**ADR:** [ADR-010](../adr/ADR-010-model-training-deployment-pipeline.md)

### Current State

Implemented via `ModelManagementService` in `services/model_management_service.py`. Provides model registry, version management, A/B testing, model health monitoring, and model comparison. Default models remain configured in `config.py`:

| Config Key | Value | Purpose |
|---|---|---|
| `generic_model_name` | `databricks-meta-llama-3-3-70b-instruct` | Primary LLM for Q/A generation and validation |
| `llm_model` | `databricks-mixtral-8x7b-instruct` | Secondary LLM |
| `faithful_model` | `databricks-mixtral-8x7b-instruct` | Faithfulness evaluation model |
| `embedding_model` | `databricks-bge-large-en` | Text embedding model |
| `antropic_llm` | `us-anthropic-claude-3-5-sonnet-20241022-v2-0` | Anthropic Claude model |

### Aggregates

#### ModelVersion (Aggregate Root)
- **Identity:** Composite (`model_name` + `version`)
- **Invariants:**
  - Model name + version must be unique in the registry
  - Status transitions: `testing` → `active` → `deprecated`
- **Behavior:**
  - `register(model_name, version, endpoint, provider, parameters)` - Add to registry
  - `deprecate()` - Mark version as deprecated
  - `getHealth()` - Check endpoint availability and latency
  - `listVersions()` - List all versions of a model
- **MongoDB Collection:** `model_registry`
- **Pydantic Model:** `ModelVersion` with fields: `model_name`, `version`, `endpoint`, `provider`, `parameters`, `description`, `tags`, `status` (active/deprecated/testing)
- **Code Reference:** `ModelManagementService` in `services/model_management_service.py`

#### ABTest (Aggregate Root)
- **Identity:** `test_name` (string, unique)
- **Invariants:**
  - Must reference two valid model versions (model_a, model_b)
  - Traffic split must sum to 1.0
  - Status transitions: `pending` → `running` → `completed`/`cancelled`
- **Behavior:**
  - `create(test_name, model_a, model_b, traffic_split, question_set_id, metrics)` - Configure A/B test
  - `complete(winner)` - Mark test as completed with winner
  - `listTests()` - List all A/B tests
- **MongoDB Collection:** `ab_tests`
- **Pydantic Model:** `ABTestConfig` with fields: `test_name`, `model_a`, `model_b`, `traffic_split`, `question_set_id`, `metrics`, `status`

### Entities

#### ModelHealth
- **Attributes:**

| Attribute | Type | Description |
|---|---|---|
| `model_name` | string | Model identifier |
| `endpoint_status` | string | active/inactive/error |
| `latency_ms` | float | Response latency |
| `last_checked` | datetime | Health check timestamp |

#### ModelComparison
- **Attributes:**

| Attribute | Type | Description |
|---|---|---|
| `model_a` | string | First model identifier |
| `model_b` | string | Second model identifier |
| `metric_deltas` | dict | Per-metric score differences |
| `winner` | string | Model with better overall scores |

### Value Objects

| Value Object | Type | Description |
|---|---|---|
| `ModelStatus` | enum: `active`, `deprecated`, `testing` | Version lifecycle state |
| `ModelType` | enum: `llm`, `embedding`, `metrics`, `classifier` | Model category |
| `TrafficSplit` | dict: `{model_a: float, model_b: float}` | A/B test distribution |

### Domain Events

| Event | Trigger | Data |
|---|---|---|
| `ModelRegistered` | `POST /models/register` | `model_name`, `version`, `endpoint`, `provider` |
| `ModelDeprecated` | `PUT /models/{name}/{version}/deprecate` | `model_name`, `version` |
| `ModelHealthChecked` | `GET /models/{name}/health` | `model_name`, health metrics |
| `ModelsCompared` | `POST /models/compare` | `model_a`, `model_b`, comparison results |
| `ABTestCreated` | `POST /models/ab_test` | `test_name`, `model_a`, `model_b` |
| `ABTestCompleted` | `POST /models/ab_test/{name}/complete` | `test_name`, `winner` |

### API Endpoints

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/models/register` | Register model version |
| `GET` | `/models/list` | List all models |
| `GET` | `/models/{model_name}` | Get model details |
| `GET` | `/models/{model_name}/versions` | List model versions |
| `PUT` | `/models/{model_name}/{version}/deprecate` | Deprecate version |
| `GET` | `/models/{model_name}/health` | Model health metrics |
| `POST` | `/models/compare` | Compare models |
| `POST` | `/models/ab_test` | Create A/B test |
| `GET` | `/models/ab_tests/list` | List A/B tests |
| `GET` | `/models/ab_test/{test_name}` | Get A/B test details |
| `POST` | `/models/ab_test/{test_name}/complete` | Complete A/B test |

### Frontend

- **Model Registry page** at `/models` (`frontend/src/Components/Models/ModelRegistry.jsx`)
- Tabs: Registered Models, Versions, A/B Tests, Connections
- **Redux slice:** `frontend/src/Redux/Slice/ModelSlice.js`

---

## BC7: Connection Integration Context

**Patent Mapping:** External interface for GenAI system under evaluation - FIG 8
**Responsibility:** Managing connections to and interactions with GenAI systems being evaluated.

### Aggregates

#### Connection (Aggregate Root)
- **Identity:** System type name
- **Current Systems:** `wex`, `aisera`, `pnp`, `cx`
- **Invariants:**
  - System must respond to test queries before being used in evaluations
  - Authentication credentials must be valid
- **Behavior:**
  - `test(query)` - Send test query and validate response
  - `query(question)` - Send evaluation question and capture response
- **Code Reference:** `GET /evaluation/get_connections` returns `["wex", "aisera", "pnp", "cx"]` at `frontend/app.py:536-538`

#### SystemEndpoint (Value Object)
- **Attributes:**

| Attribute | Type | Description |
|---|---|---|
| `url` | string | API endpoint URL |
| `channel_id` | string | Connection channel identifier |
| `authorization_token` | string | Bearer token for authentication |
| `user_id` | string | User identifier for connection |
| `user_full_name` | string | Display name |
| `user_email` | string | Email address |

- **Code Reference:** `POST /evaluation/test_connection` at `frontend/app.py:490-523`

### Connection Configurations (from `config.py`)

| System | Config Keys |
|---|---|
| Aisera | `aisera_channelId`, `aisera_authorization` |
| PnP | `aisera_channelId_pnp`, `aisera_authorization_pnp`, `aisera_pnp_url` |
| CX | `cx_channelId`, `cx_authorization`, `cx_url` |

### Domain Events

| Event | Trigger | Data |
|---|---|---|
| `ConnectionRegistered` | System endpoint configured | system type, URL, credentials |
| `ConnectionTested` | `POST /evaluation/test_connection` | query text, response |
| `QueryExecuted` | During evaluation run | question, connection |
| `ResponseReceived` | Connection returns answer | answer text, latency |
| `ConnectionError` | Error response or timeout | error details |

### API Endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/evaluation/get_connections` | List available connections |
| `POST` | `/evaluation/test_connection` | Test query against connection |

---

## BC8: Trace & Observability Context

**Patent Mapping:** Extension of Evaluation Service (115) — trace-based data sourcing
**Responsibility:** Connecting to external observability platforms, importing production traces, normalizing them for evaluation, and converting to ground truth or simulation scenarios.
**ADR:** [ADR-023](../adr/ADR-023-tracing-observability-layer.md)

### Current State

Phase 1 implemented: Databricks/MLflow connector via `TraceImportService` in `services/trace_import_service.py`. On-demand import through TraceBrowser UI (not background polling). Future phases will add Langfuse, LangSmith, Phoenix, and Opik connectors.

### Aggregates

#### TraceImportBatch (Aggregate Root)
- **Identity:** `_id` (ObjectId, auto-generated)
- **Invariants:**
  - Import batch must reference a valid MLflow experiment
  - Traces are deduplicated by `(source_platform, experiment_id, trace_id)`
  - Sampling is stratified by duration quartiles when enabled
- **Behavior:**
  - `searchExperiments()` - List MLflow experiments via `client.search_experiments()`
  - `searchTraces(experiment_id, filters)` - Search traces with duration/time filters
  - `importTraces(trace_ids)` - Import selected traces to MongoDB
  - `applySampling(traces, sample_size)` - Stratified random sampling by duration quartiles
- **MongoDB Collection:** `imported_traces`
- **Code Reference:** `TraceImportService` in `services/trace_import_service.py`

#### ImportedTrace (Aggregate Root)
- **Identity:** `_id` (ObjectId)
- **Invariants:**
  - Trace must have at least `input` (user question) and `actual_output` (model response)
  - Trace is linked to source experiment and platform
- **Behavior:**
  - `getDetail(trace_id)` - Fetch full trace detail from MLflow via `client.get_trace()`
  - `convertToGroundTruth(question_set_id)` - Extract Q/A pairs into `generated_qna` collection
  - `convertToScenarios(agent_definition_id)` - Create simulation scenarios in `simulation_scenarios` collection
- **MongoDB Collection:** `imported_traces`

### Entities

#### Span
- **Identity:** `span_id` (string, from MLflow)
- **Attributes:**

| Attribute | Type | Description |
|---|---|---|
| `span_id` | string | MLflow span identifier |
| `name` | string | Span operation name |
| `span_type` | string | AGENT, CHAIN, CHAT_MODEL, LLM, RETRIEVER, TOOL, EMBEDDING, etc. |
| `inputs` | dict | Span input data |
| `outputs` | dict | Span output data |
| `start_time` | datetime | Span start timestamp |
| `end_time` | datetime | Span end timestamp |
| `parent_id` | string | Parent span ID (tree structure) |
| `attributes` | dict | Span metadata (model name, token counts, etc.) |

#### Experiment
- **Identity:** `experiment_id` (string, from MLflow)
- **Attributes:**

| Attribute | Type | Description |
|---|---|---|
| `experiment_id` | string | MLflow experiment identifier |
| `name` | string | Experiment name |
| `artifact_location` | string | Storage path |
| `lifecycle_stage` | string | active/deleted |

### Value Objects

| Value Object | Type | Description |
|---|---|---|
| `TracePlatform` | enum: `databricks` (future: `langfuse`, `langsmith`, `phoenix`, `opik`) | Source observability platform |
| `SpanType` | enum: `AGENT`, `CHAIN`, `CHAT_MODEL`, `LLM`, `RETRIEVER`, `TOOL`, `EMBEDDING`, `RERANKER`, `GUARDRAIL` | MLflow span classification |
| `DurationQuartile` | enum: `Q1`, `Q2`, `Q3`, `Q4` | Sampling stratification bucket |
| `DatabricksAuth` | `{host: string, token: string}` | WorkspaceClient credentials |

### Domain Events

| Event | Trigger | Data |
|---|---|---|
| `ExperimentsListed` | `GET /traces/experiments` | experiment list |
| `TracesSearched` | `POST /traces/search` | experiment_id, filters, trace count |
| `TracesImported` | `POST /traces/import` | trace_ids, import batch metadata |
| `TraceDetailFetched` | `GET /traces/detail/{trace_id}` | trace_id, full span tree |
| `TracesConvertedToGroundTruth` | `POST /traces/convert-to-ground-truth` | trace_ids, question_set_id, Q/A pairs created |
| `TracesConvertedToScenarios` | `POST /traces/convert-to-scenarios` | trace_ids, agent_definition_id, scenarios created |

### Cross-Context Flows

- **BC8 → BC2:** `convertToGroundTruth()` writes Q/A pairs into the `generated_qna` collection owned by Ground Truth context
- **BC8 → BC9:** `convertToScenarios()` writes scenarios into the `simulation_scenarios` collection owned by Simulation context
- **BC8 → BC4:** Imported traces can be used directly as evaluation test cases

### API Endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/traces/experiments` | List MLflow experiments |
| `POST` | `/traces/search` | Search traces with filters |
| `GET` | `/traces/detail/{trace_id}` | Get trace detail from MLflow |
| `POST` | `/traces/import` | Import traces to MongoDB |
| `GET` | `/traces/imports` | List import batches |
| `GET` | `/traces/list` | List imported traces |
| `POST` | `/traces/convert-to-ground-truth` | Convert traces to Q/A pairs |
| `POST` | `/traces/convert-to-scenarios` | Convert traces to simulation scenarios |
| `GET` | `/traces/{trace_id}` | Get single imported trace |

### Frontend

- **TraceBrowser** at `/monitoring` tab (`frontend/src/Components/Monitoring/TraceBrowser.jsx`)
- **TraceViewerPanel** for trace detail with span tree visualization (`frontend/src/Components/Monitoring/TraceViewerPanel.jsx`)
- **MLflow trace adapter:** `frontend/src/Components/Monitoring/mlflowTraceAdapter.js`
- **Redux slice:** `frontend/src/Redux/Slice/TraceSlice.js`

---

## BC9: Simulation & Agent Testing Context

**Patent Mapping:** Extension of Evaluation Service (115) — behavioral/multi-turn testing
**Responsibility:** Defining agent specifications, running dialog simulations via IntellAgent, building DSPy replicas, managing regression baselines, and tracking simulation scenarios.
**ADR:** [ADR-026](../adr/ADR-026-agent-replica-simulation-intellagent.md)

### Current State

Fully implemented with four services: `IntellAgentService` (dialog simulation), `AgentReplicaService` (DSPy replica construction), `RegressionService` (baseline capture and drift detection from both eval suites and dialog runs), and `PreferenceService` (DPO-style preference pair annotation). SimulationDashboard provides 4 tabs: Preferred Baselines, Drift Checks, Dialog Simulation, and Preference Pairs.

### Aggregates

#### AgentDefinition (Aggregate Root)
- **Identity:** `_id` (ObjectId)
- **Invariants:**
  - Must have a `system_prompt` and `name`
  - May optionally reference an existing connection via `connection_ref`
  - Tool definitions must be valid JSON Schema
- **Behavior:**
  - `create(name, system_prompt, tools, sample_data)` - Save agent specification
  - `update(fields)` - Update specification
  - `delete()` - Remove definition
  - `buildReplica()` - Construct DSPy module from definition (AgentReplicaService)
- **MongoDB Collection:** `agent_definitions`
- **Code Reference:** `POST /agent-definitions/save` in `app.py`

#### DialogRun (Aggregate Root)
- **Identity:** `_id` (ObjectId, or `run_id` from IntellAgent)
- **Invariants:**
  - Must reference a valid agent definition
  - Challenge level must be 1-10
  - Cost limit constrains LLM spend per run
- **Behavior:**
  - `startSimulation(agent_definition_id, challenge_level, num_scenarios, cost_limit)` - Trigger IntellAgent
  - `getResults()` - Retrieve per-scenario pass/fail + violated policies
  - `listRuns()` - List all dialog runs
- **MongoDB Collection:** `simulation_dialog_runs`
- **Code Reference:** `IntellAgentService.run_simulation()` in `services/simulation/intellagent_service.py`

#### RegressionBaseline (Aggregate Root)
- **Identity:** `_id` (ObjectId)
- **Invariants:**
  - Must capture a snapshot of a completed evaluation suite run OR dialog simulation run
  - Baseline metrics are immutable once captured
  - `source_type` distinguishes suite-based vs dialog-run-based baselines
- **Behavior:**
  - `captureBaseline(suite_id, run_index, label)` - Snapshot suite run metrics (DeepEval scores)
  - `captureBaselineFromDialogRun(run_id, label)` - Snapshot dialog run pass/fail metrics
  - `deleteBaseline()` - Remove baseline
  - `listBaselines()` - List all baselines
- **MongoDB Collection:** `regression_baselines`
- **Code Reference:** `RegressionService.capture_baseline()` and `capture_baseline_from_dialog_run()` in `services/simulation/regression_service.py`

#### SimulationScenario (Aggregate Root)
- **Identity:** `_id` (ObjectId)
- **Invariants:**
  - Must be linked to an `agent_definition_id`
  - Scenarios contain structured test cases (scenario text, expected behaviour, challenge level)
- **Behavior:**
  - `importFromTraces(trace_ids, agent_definition_id)` - Convert traces to scenarios (via BC8)
  - `listScenarios(agent_definition_id)` - Filter by agent definition
  - `deleteScenarioSet()` - Remove scenario set
- **MongoDB Collection:** `simulation_scenarios`
- **Code Reference:** `TraceImportService.convert_to_scenarios()` in `services/trace_import_service.py`

#### PreferencePairsSession (Aggregate Root)
- **Identity:** `_id` (ObjectId)
- **Invariants:**
  - `source_type` must be one of: `dialog_runs`, `evaluation`, `manual`
  - Pairs are annotated in place (preference overwrites, not appends)
  - DPO export excludes ties
- **Behavior:**
  - `createSession(name, source_type, config)` - Initialize annotation session
  - `importFromDialogRuns(run_id_a, run_id_b)` - Match scenarios by index, extract last agent response
  - `importFromEvaluations(eval_id_a, eval_id_b)` - Match questions by text, extract `rag_response`
  - `addManualPair(question, response_a, response_b)` - Ad-hoc pair entry
  - `annotate(pair_index, preference, notes)` - Mark A/B/tie preference, recompute analytics
  - `exportDpo()` - Export annotated pairs as DPO-format JSONL (prompt/chosen/rejected)
- **MongoDB Collection:** `preference_pairs`
- **Code Reference:** `PreferenceService` in `services/simulation/preference_service.py`

### Entities

#### PolicyGraph
- Decomposed from agent's system prompt by IntellAgent
- **Attributes:**

| Attribute | Type | Description |
|---|---|---|
| `nodes` | list | Policy nodes extracted from system prompt |
| `edges` | list | Dependencies between policies |
| `challenge_mapping` | dict | Policy → challenge level mapping |

#### SimulationResult
- Per-scenario result within a dialog run
- **Attributes:**

| Attribute | Type | Description |
|---|---|---|
| `scenario_id` | string | Scenario identifier |
| `pass_fail` | boolean | Whether the agent passed the scenario |
| `violated_policies` | list[string] | Policies violated during the dialog |
| `dialog_turns` | list[dict] | Full conversation transcript |
| `critique` | string | LLM critique explanation |

#### DriftCheckResult
- **Attributes:**

| Attribute | Type | Description |
|---|---|---|
| `baseline_id` | ObjectId | Reference baseline |
| `current_metrics` | dict | Current suite run metrics |
| `deltas` | dict | Per-metric differences |
| `drift_detected` | boolean | Whether significant drift was found |

### Value Objects

| Value Object | Type | Description |
|---|---|---|
| `ChallengeLevel` | int [1-10] | IntellAgent scenario difficulty |
| `SimulationMode` | enum: `black_box`, `white_box` | Testing paradigm |
| `CostLimit` | float | Maximum LLM spend per simulation run |
| `TrafficSplit` | dict | A/B split for model comparison |

### Domain Events

| Event | Trigger | Data |
|---|---|---|
| `AgentDefinitionCreated` | `POST /agent-definitions/save` | name, system_prompt, tools |
| `AgentDefinitionUpdated` | `PUT /agent-definitions/{id}` | updated fields |
| `AgentDefinitionDeleted` | `DELETE /agent-definitions/{id}` | definition_id |
| `DialogSimulationStarted` | `POST /simulation/dialog/run` | agent_definition_id, challenge_level |
| `DialogSimulationCompleted` | IntellAgent finishes | run_id, pass/fail counts |
| `BaselineCaptured` | `POST /simulation/regression/capture_baseline` | suite_id, baseline metrics |
| `DriftCheckRun` | `POST /simulation/regression/run` | baseline_id, drift results |
| `ScenariosImported` | `POST /traces/convert-to-scenarios` | agent_definition_id, scenario count |

### Cross-Context Flows

- **BC4 → BC9:** Suite run results feed into regression baselines
- **BC4 → BC9:** Evaluation run responses feed into preference pair sessions
- **BC8 → BC9:** Traces converted to simulation scenarios
- **BC7 → BC9:** Connection definitions linked to agent definitions for black-box mode
- **BC9 → BC6:** Model version tracked for A/B simulation comparisons
- **BC9 (self):** Dialog run metrics feed directly into regression baselines (dialog-run source)

### API Endpoints

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/agent-definitions/save` | Save agent definition |
| `GET` | `/agent-definitions/list` | List agent definitions |
| `GET` | `/agent-definitions/{id}` | Get agent definition |
| `PUT` | `/agent-definitions/{id}` | Update agent definition |
| `DELETE` | `/agent-definitions/{id}` | Delete agent definition |
| `POST` | `/simulation/dialog/run` | Start dialog simulation |
| `GET` | `/simulation/dialog/run/{run_id}` | Get dialog run details |
| `GET` | `/simulation/dialog/runs` | List dialog runs |
| `POST` | `/simulation/regression/capture_baseline` | Capture regression baseline |
| `GET` | `/simulation/regression/baselines` | List baselines |
| `GET` | `/simulation/regression/baseline/{id}` | Get baseline |
| `DELETE` | `/simulation/regression/baseline/{id}` | Delete baseline |
| `POST` | `/simulation/regression/run` | Run drift check |
| `GET` | `/simulation/regression/compare/{id}` | Compare metrics |
| `GET` | `/simulation/regression/runs` | List regression runs |
| `POST` | `/simulation/regression/capture_baseline_from_run` | Capture dialog run as baseline |
| `GET` | `/simulation/scenarios` | List imported scenarios |
| `DELETE` | `/simulation/scenarios/{scenario_id}` | Delete scenario set |
| `POST` | `/simulation/preference/session` | Create preference session |
| `GET` | `/simulation/preference/sessions` | List preference sessions |
| `GET` | `/simulation/preference/session/{id}` | Get session with pairs |
| `DELETE` | `/simulation/preference/session/{id}` | Delete session |
| `POST` | `/simulation/preference/import_dialog_runs` | Import pairs from dialog runs |
| `POST` | `/simulation/preference/import_evaluations` | Import pairs from evaluations |
| `POST` | `/simulation/preference/add_pair` | Add manual pair |
| `POST` | `/simulation/preference/annotate` | Annotate a pair (a/b/tie) |
| `GET` | `/simulation/preference/analytics/{id}` | Get session analytics |
| `GET` | `/simulation/preference/export/{id}` | Export DPO JSONL |

### Frontend

- **SimulationDashboard** (`frontend/src/Components/Simulation/SimulationDashboard.jsx`)
  - Tab 0: Preferred Baselines (from eval suites or dialog runs)
  - Tab 1: Drift Checks
  - Tab 2: Dialog Simulation
  - Tab 3: Preference Pairs (DPO annotation)
- **AgentDefinitionForm** (`frontend/src/Components/Simulation/AgentDefinitionForm.jsx`)
- **Redux slice:** `frontend/src/Redux/Slice/SimulationSlice.js`

---

## BC10: Administration Context

**Patent Mapping:** Client System (140) + Admin System (130) - FIG 1
**Responsibility:** Managing users, roles, teams, resource quotas, and audit logging for the platform.
**ADR:** [ADR-013](../adr/ADR-013-tenant-based-access-control-multitenancy.md)

### Current State

Fully implemented via `RBACService` in `services/rbac_service.py`. Provides role-based access control with 4 roles (admin, manager, evaluator, viewer), team management, resource quotas, and audit logging. AdminPanel frontend provides full management UI.

### Aggregates

#### User (Aggregate Root)
- **Identity:** `user_name` (string, from proxy header)
- **Invariants:**
  - User must have exactly one role
  - Deactivated users cannot perform any operations
  - User identity is extracted from `x-forwarded-preferred-username` header
- **Behavior:**
  - `create(user_name, email, role)` - Register user
  - `updateRole(new_role)` - Change user role
  - `deactivate()` - Disable user account
  - `getPermissions()` - Resolve role → permission matrix
- **MongoDB Collection:** `users`
- **Code Reference:** `RBACService` in `services/rbac_service.py`

#### Team (Aggregate Root)
- **Identity:** `name` (string, unique)
- **Invariants:**
  - Team name must be unique
  - Members must reference existing users
  - Shared resources must reference valid resource IDs
- **Behavior:**
  - `create(name)` - Create team
  - `addMember(user_id)` - Add user to team
  - `removeMember(user_id)` - Remove user from team
  - `shareResources(resource_ids)` - Share resources with all team members
- **MongoDB Collection:** `teams`

#### ResourceQuota (Aggregate Root)
- **Identity:** `entity_id` (string, user or team ID)
- **Invariants:**
  - Quotas must have non-negative limits
  - Usage cannot exceed quota limits (enforced at operation time)
- **Behavior:**
  - `setQuota(entity_id, limits)` - Configure resource limits
  - `getQuota(entity_id)` - Check current quota and usage
- **MongoDB Collection:** `resource_quotas`

### Entities

#### Role
- **Values:** `ADMIN`, `MANAGER`, `EVALUATOR`, `VIEWER`
- **Permission Matrix:** Maps each role to a set of `resource:action` permissions

| Role | Permissions |
|---|---|
| `ADMIN` | All permissions (user management, team management, full CRUD on all resources) |
| `MANAGER` | Create/run evaluations, manage collections, manage team resources |
| `EVALUATOR` | Run evaluations, view collections, create question sets |
| `VIEWER` | Read-only access to evaluations, reports, collections |

#### Permission
- **Format:** `resource:action` (e.g., `evaluation:run`, `collection:create`, `admin:manage_users`)
- **Checked at:** Endpoint level via `RBACService.check_permission()`

#### AuditEntry
- **Attributes:**

| Attribute | Type | Description |
|---|---|---|
| `timestamp` | datetime | When the action occurred |
| `actor` | string | User who performed the action |
| `action` | string | What was done |
| `target` | string | Resource affected |
| `details` | dict | Additional context |

- **MongoDB Collection:** `audit_log`

### Value Objects

| Value Object | Type | Description |
|---|---|---|
| `RoleName` | enum: `admin`, `manager`, `evaluator`, `viewer` | User role |
| `PermissionString` | string: `resource:action` | Granular permission |
| `UserStatus` | enum: `active`, `deactivated` | Account state |
| `AccessScope` | enum: `user`, `team`, `organization`, `admin` | Data visibility scope |

### Domain Events

| Event | Trigger | Data |
|---|---|---|
| `UserCreated` | `POST /admin/users` | user_name, email, role |
| `UserRoleUpdated` | `PUT /admin/users/{id}/role` | user_id, old_role, new_role |
| `UserDeactivated` | `PUT /admin/users/{id}/deactivate` | user_id |
| `TeamCreated` | `POST /admin/teams` | team_name |
| `TeamMemberAdded` | `POST /admin/teams/{name}/members` | team_name, user_id |
| `TeamMemberRemoved` | `DELETE /admin/teams/{name}/members/{user_id}` | team_name, user_id |
| `ResourcesShared` | `POST /admin/teams/{name}/share` | team_name, resource_ids |
| `QuotaConfigured` | `POST /admin/quotas` | entity_id, limits |
| `AuditEntryRecorded` | Any admin action | actor, action, target, details |

### API Endpoints

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/admin/users` | Create user |
| `GET` | `/admin/users` | List users |
| `GET` | `/admin/users/{user_id}` | Get user details |
| `PUT` | `/admin/users/{user_id}/role` | Update user role |
| `PUT` | `/admin/users/{user_id}/deactivate` | Deactivate user |
| `GET` | `/admin/users/{user_id}/permissions` | Get user permissions |
| `POST` | `/admin/teams` | Create team |
| `GET` | `/admin/teams` | List teams |
| `GET` | `/admin/teams/{team_name}` | Get team details |
| `POST` | `/admin/teams/{team_name}/members` | Add team member |
| `DELETE` | `/admin/teams/{team_name}/members/{user_id}` | Remove team member |
| `POST` | `/admin/teams/{team_name}/share` | Share resources with team |
| `POST` | `/admin/quotas` | Set resource quotas |
| `GET` | `/admin/quotas/{entity_id}` | Get quota info |
| `GET` | `/admin/audit` | Query audit log |

### Frontend

- **AdminPanel** at `/admin` (`frontend/src/Components/Admin/AdminPanel.jsx`)
- User management, team management, quota configuration, audit log viewer
- **Redux slice:** `frontend/src/Redux/Slice/AdminSlice.js`

---

## Cross-Cutting Concerns

### Authentication & Multi-Tenancy (BC10)
- All data is scoped by `user_name` (extracted from `x-forwarded-preferred-username` header)
- Default user ID (`1`) used when header is absent
- Each query filters by `user_name` for data isolation
- RBAC enforces role-based permissions at endpoint level
- Team-based resource sharing extends visibility beyond individual user scope

### Databricks Integration
- Job execution via REST API (`/api/2.1/jobs/run-now`)
- Job status polling via REST API (`/api/2.2/jobs/runs/get`)
- File storage via Unity Catalog Volumes
- Model serving via serving endpoints
- MLflow trace access via `MlflowClient` + `WorkspaceClient` (BC8)
- OAuth token management with automatic refresh

### Scheduling
- APScheduler with BackgroundScheduler for cron-based evaluation execution
- Schedules stored on Evaluation and TestSuite documents
- Refresh loop runs in daemon thread on startup

### MongoDB Collections Summary

| Collection | Bounded Context | Purpose |
|---|---|---|
| `input_documents` | BC1 | Uploaded document metadata |
| `generated_qna` | BC2 | Generated Q/A pairs with quality scores |
| `quality_config` | BC3 | Quality threshold configuration |
| `evaluation` | BC4 | Evaluation configurations and results |
| `evaluation_suites` | BC4 | Test suite configurations and results |
| `model_registry` | BC6 | Registered model versions |
| `ab_tests` | BC6 | A/B test configurations |
| `imported_traces` | BC8 | Traces imported from MLflow |
| `agent_definitions` | BC9 | Agent behavior specifications |
| `simulation_dialog_runs` | BC9 | Dialog simulation results |
| `simulation_scenarios` | BC9 | Test scenarios from traces |
| `regression_baselines` | BC9 | Suite run snapshots for drift comparison |
| `simulation_runs` | BC9 | Regression run results |
| `users` | BC10 | User accounts with roles |
| `teams` | BC10 | Team definitions and membership |
| `resource_quotas` | BC10 | Per-user/team resource limits |
| `audit_log` | BC10 | Chronological admin action records |
