# ADR: SEAL Eval Platform Implementation Audit

**Date:** 2026-03-26
**Status:** Informational (updated for v2 architecture)
**Branch:** seal-dev (v2 — local Python stack with MongoDB GridFS)

---

## 1. Document Upload & Management

### 1.1 Collection Upload (Single Files)

| Field | Value |
|---|---|
| **Component** | Collection Upload |
| **Files** | `frontend/app.py` (endpoint `/upload_collection`), `frontend/src/Components/DataStudio.jsx`, `frontend/src/Redux/Slice/DatastoreSlice.js`, `frontend/src/Components/Modal/AddCollection.jsx` |
| **Status** | Fully Implemented |
| **What it does** | Uploads one or more files to MongoDB GridFS via `MongoFileStore.store()`. Records metadata (collection_id, file_id, file_name, folder_name, file_timestamp, user_name) in the `input_documents` MongoDB collection. The `folder_name` field stores the GridFS file ID (ObjectId string), not a filesystem path. |
| **Key endpoints** | `POST /upload_collection` |
| **Dependencies** | MongoDB (GridFS via `MongoFileStore`), PyMongo |

### 1.2 Bulk Upload (CSV-based QnA Import)

| Field | Value |
|---|---|
| **Component** | Bulk Upload |
| **Files** | `frontend/app.py` (endpoints `/bulk_upload`, `/groundtruth_generation/read_bulk_upload`), `services/bulk_upload_service.py`, `frontend/src/Components/Modal/BulkUpload.jsx`, `frontend/src/Redux/Slice/DatastoreSlice.js` |
| **Status** | Fully Implemented |
| **What it does** | Uploads CSV files to MongoDB GridFS via `MongoFileStore.store()`. Processing is handled by `BulkUploadService.process()` which reads CSV from GridFS via temp file, validates required columns (`question`, `groundtruth`), assigns a `question_set_id`, and inserts rows into the `generated_qna` MongoDB collection. Runs synchronously — no job polling needed. |
| **Key endpoints** | `POST /bulk_upload`, `POST /groundtruth_generation/read_bulk_upload` |
| **Dependencies** | MongoDB (GridFS), Pandas, `BulkUploadService` |

### 1.3 Collection Management (Edit/Delete)

| Field | Value |
|---|---|
| **Component** | Collection CRUD |
| **Files** | `frontend/app.py` (endpoints `/groundtruth_generation/update_collection`, `/get_collection`), `frontend/src/Components/Modal/EditCollection.jsx`, `frontend/src/Redux/Slice/DatastoreSlice.js` |
| **Status** | Fully Implemented |
| **What it does** | Lists collections per user. Editing a collection removes selected files from MongoDB (`delete_many` on `input_documents`). Collections are listed with search/filter on the DataStudio page. |
| **Key endpoints** | `GET /get_collection`, `POST /groundtruth_generation/update_collection` |
| **Dependencies** | MongoDB |

---

## 2. Question/Answer Generation

### 2.1 QnA Generation Pipeline (Databricks Job)

| Field | Value |
|---|---|
| **Component** | QnA Generation Orchestrator |
| **Files** | `frontend/app.py` (endpoint `/qna_generation`), `services/qna_generation_service.py` |
| **Status** | Fully Implemented |
| **What it does** | Calls `QnAGenerationService.generate()` via `submit_task()` (background `ThreadPoolExecutor`). Accepts `collection_id`, `question_type` (Q&A / Bias / Toxic), and `question_generation_type` (LLM / Rule / Graph / combinations). Before triggering, checks if QnA data already exists for the collection (compares file upload timestamp vs. generation timestamp). If data is current, returns early. The service performs: (1) document reading from GridFS via `_extract_text()` (PDF via PyPDF2, CSV via Pandas, other via markitdown), (2) topic modeling via BERTopic with OpenAIBackend (Databricks bge-large-en embeddings) + UMAP + HDBSCAN + CountVectorizer, (3) question generation (rule-based spaCy NER, LLM-based via DSPy + Databricks LLM, and/or graph-based via KnowledgeGraphService + NetworkX), (4) BERT/LLM answer extraction, (5) LLM question validation, and (6) MongoDB storage. Graph-based generation builds a knowledge graph from text chunks using LLM entity/relationship extraction, runs graph analytics (centrality, community detection, anomaly detection), and generates 6 types of graph-informed questions (multi-hop, relationship, central concept, comparative, anomaly, community). Task status tracked via in-memory `task_store` dict. |
| **Key endpoints** | `POST /qna_generation`, `GET /get_job_run_staus` |
| **Dependencies** | BERTopic, DSPy, spaCy, NetworkX, HuggingFace Transformers, MarkItDown, PyPDF2, MongoDB (GridFS), Databricks LLM serving (API only) |

### 2.2 Rule-Based Question Generation (CFG Templates)

| Field | Value |
|---|---|
| **Component** | CFG-Based Question Generator |
| **Files** | `CFGTemplate_bck.py`, `logical_question_filtering.py`, `Jobs/topic_modelling_rule_llm_QnA_dspy.ipynb` |
| **Status** | Fully Implemented |
| **What it does** | Generates questions using Context-Free Grammar (CFG) templates. Defines templates for generic NER, date, location, number, person, organization, and definition questions. Uses spaCy NER to extract entities from text chunks, then applies CFG templates to generate syntactically structured questions. Questions are filtered via `QuestionFilter` (spaCy-based logical validation checking subject/verb/object structure). |
| **Key functions** | `CFGTemplate` class, `filter_sensible_questions()`, `QuestionFilter.is_logical_question()` |
| **Dependencies** | spaCy (`en_core_web_trf`), NLTK CFG parser |

### 2.3 LLM-Based Question Generation (DSPy)

| Field | Value |
|---|---|
| **Component** | LLM Question Generator |
| **Files** | `services/qna_generation_service.py` (`_generate_llm_qna()`) |
| **Status** | Fully Implemented |
| **What it does** | Uses DSPy `Predict(GenerateQnA)` to generate questions from document chunks via Databricks-hosted LLMs (Meta Llama 3.3 70B Instruct, accessed via `openai/` prefix). Generates questions per topic chunk and validates them using the LLM validator. |
| **Key functions** | `QnAGenerationService._generate_llm_qna()`, DSPy `GenerateQnA` signature |
| **Dependencies** | DSPy, ChatDatabricks (via OpenAI-compatible API), config.generic_model_name |

### 2.4 Answer Extraction (BERT-based)

| Field | Value |
|---|---|
| **Component** | BERT Answer Extractor |
| **Files** | `bert_based_answer_extraction.py` |
| **Status** | Fully Implemented |
| **What it does** | Uses HuggingFace `deepset/bert-base-cased-squad2` QA pipeline to extract answers from context. Only keeps answers with confidence score > 0.5. Falls back to "Not enough information in the context." for low-confidence answers. |
| **Key functions** | `BERTAnswerGenerator.generate_answers()` |
| **Dependencies** | HuggingFace Transformers |

### 2.5 Answer Extraction (LLM-based)

| Field | Value |
|---|---|
| **Component** | LLM Answer Generator |
| **Files** | `llm_based_answer_extraction.py` |
| **Status** | Fully Implemented |
| **What it does** | Generates answers in batches using Databricks LLM (via `ChatDatabricks`). Sends context + question prompts and receives concise answers. Batch size of 5 questions per LLM call. |
| **Key functions** | `LLMAnswerGenerator.generate_answers_batch()`, `_generate_batch()` |
| **Dependencies** | `databricks_langchain.ChatDatabricks`, config.generic_model_name |

---

## 3. Quality Subsystem

### 3.1 LLM Question Validator

| Field | Value |
|---|---|
| **Component** | Question Validation |
| **Files** | `llm_question_validator.py` |
| **Status** | Fully Implemented |
| **What it does** | Validates generated questions in batches of 20 using Databricks LLM. Checks questions against acceptance criteria (clear, specific, context-relevant, answerable) and rejection criteria (too broad, vague, nonsensical). Returns YES/NO per question. Includes fail-safe for mismatched response counts. |
| **Key functions** | `LLMQuestionValidator.validate_questions_batch()`, `_validate_batch()` |
| **Dependencies** | `databricks_langchain.ChatDatabricks`, config.generic_model_name |

### 3.2 Logical Question Filtering (spaCy NLP)

| Field | Value |
|---|---|
| **Component** | NLP-based Question Filter |
| **Files** | `logical_question_filtering.py` |
| **Status** | Fully Implemented |
| **What it does** | Filters nonsensical questions by validating subject/verb/object structure against the source text. Extracts valid nouns/proper nouns from input text as reference set. Rejects questions whose subjects or objects do not appear in the source. |
| **Key functions** | `QuestionFilter.is_logical_question()`, `filter_sensible_questions()` |
| **Dependencies** | spaCy (`en_core_web_trf`) |

### 3.3 Topic-Level Quality Metrics (Coverage, Grammatical Accuracy, Quality)

| Field | Value |
|---|---|
| **Component** | Topic Quality Metrics |
| **Files** | `utils.py` (`generate_treemap_graph`), `Jobs/topic_modelling_rule_llm_QnA_dspy.ipynb` |
| **Status** | Fully Implemented |
| **What it does** | Computes per-topic aggregate metrics: `quality`, `gramatical_accuracy`, `coverage`. These are computed during the QnA generation pipeline in `QnAGenerationService` and stored alongside each question in MongoDB. The `generate_treemap_graph` function aggregates these per topic and builds a hierarchical tree structure for visualization. |
| **Key functions** | `generate_treemap_graph()`, `fill_hierarchy()` |
| **Dependencies** | Pandas, BERTopic hierarchical topics |

---

## 4. Evaluation Studio

### 4.1 Evaluation CRUD

| Field | Value |
|---|---|
| **Component** | Evaluation Management |
| **Files** | `frontend/app.py` (endpoints under `/evaluation/`), `frontend/src/Components/EvalStudio/EvalStudio.jsx`, `frontend/src/Redux/Slice/EvalStudioSlice.js` |
| **Status** | Fully Implemented |
| **What it does** | Create, list, and delete evaluations. Each evaluation links a `connection` (wex/aisera/pnp/cx), `evaluation_name`, `question_set_id`, and `user_name`. Stored in `eval_collection` MongoDB collection. UI provides tabbed interface for Evaluations list and Suites list. |
| **Key endpoints** | `POST /evaluation/save_evaluation`, `GET /evaluation/get_evaluation_list`, `POST /evaluation/delete_eval`, `GET /evaluation/get_connection`, `GET /groundtruth_generation/get_question_set` |
| **Dependencies** | MongoDB, Redux (EvalStudioSlice) |

### 4.2 Evaluation Execution (Run Evaluation)

| Field | Value |
|---|---|
| **Component** | Evaluation Runner |
| **Files** | `frontend/app.py` (endpoint `/evaluation/run_evaluation`), `services/evaluation_service.py` |
| **Status** | Fully Implemented |
| **What it does** | Calls `EvaluationService.run_evaluation()` via `submit_task()` (background `ThreadPoolExecutor`). The service: (1) fetches questions from MongoDB by `question_set_id`, (2) sends each question to the connection (Aisera/CX chatbot APIs), (3) collects RAG responses, (4) calls Databricks serving endpoint `deepeval_metrics` for scoring across 6 metrics (accuracy_correctness_deepeval, answer_relevancy, bias, toxicity, answer_semantic_similarity, answer_correctness), (5) stores results back in MongoDB under the evaluation document's `result` array. Task status tracked via in-memory `task_store` dict. |
| **Key endpoints** | `POST /evaluation/run_evaluation`, `GET /evaluation/get_evaluation_job_run_staus` |
| **Dependencies** | `EvaluationService`, Aisera/CX chatbot APIs, Databricks DeepEval serving endpoint (API only), MongoDB |

### 4.3 Evaluation Scores Retrieval

| Field | Value |
|---|---|
| **Component** | Score Viewer |
| **Files** | `frontend/app.py` (endpoint `/evaluation/get_evaluation_scores`), `frontend/src/Redux/Slice/EvalStudioSlice.js` |
| **Status** | Fully Implemented |
| **What it does** | Retrieves the latest evaluation result (last element of the `result` array) for a given evaluation ID. Used by the UI to display per-question metric scores. |
| **Key endpoints** | `POST /evaluation/get_evaluation_scores` |
| **Dependencies** | MongoDB aggregation (`$slice`) |

### 4.4 Test Suite Management

| Field | Value |
|---|---|
| **Component** | Suite CRUD |
| **Files** | `frontend/app.py` (endpoints under `/evaluation/` for suites), `frontend/src/Components/EvalStudio/EvalStudio.jsx`, `frontend/src/Components/Modal/EditSuite.jsx`, `frontend/src/Redux/Slice/EvalStudioSlice.js` |
| **Status** | Fully Implemented |
| **What it does** | Create suites, add/remove evaluations to/from suites, update suites, delete suites. Suites are stored in `suite_collection` MongoDB collection. Each suite contains a `data` array of evaluation references. |
| **Key endpoints** | `POST /evaluation/create_evaluation_suite`, `POST /evaluation/add_evaluation_to_suite`, `POST /evaluation/update_suite`, `PUT /evaluation/update_suite/{id}`, `POST /evaluation/delete_suite`, `GET /evaluation/list_suite` |
| **Dependencies** | MongoDB |

### 4.5 Suite Execution (Run Suite)

| Field | Value |
|---|---|
| **Component** | Suite Runner |
| **Files** | `frontend/app.py` (endpoint `/evaluation/run_suite`), `services/suite_service.py` |
| **Status** | Fully Implemented |
| **What it does** | Calls `SuiteService.run_suite()` via `submit_task()` (background `ThreadPoolExecutor`). The service: (1) fetches suite definition from MongoDB, (2) runs evaluations concurrently via `ThreadPoolExecutor(max_workers=4)` calling `EvaluationService.run_evaluation()` for each, (3) collects results and appends a snapshot (`suite_result` array) to the suite document. Increments `count` on each run. |
| **Key endpoints** | `POST /evaluation/run_suite` |
| **Dependencies** | `SuiteService`, `EvaluationService`, MongoDB |

### 4.6 Connection Integration

| Field | Value |
|---|---|
| **Component** | Connection Testing |
| **Files** | `frontend/app.py` (endpoint `/evaluation/test_connection`), `frontend/src/Components/EvalStudio/ConnectionTest.jsx`, `frontend/src/Redux/Slice/EvalStudioSlice.js` |
| **Status** | Fully Implemented |
| **What it does** | Tests connectivity to a connection (Aisera/CX chatbot). Sends a sample question and returns the chatbot response. Configurable via channel_id, authorization_token, URL, and user details. Supported systems: wex, aisera, pnp, cx. |
| **Key endpoints** | `POST /evaluation/test_connection`, `GET /evaluation/get_connection` (hardcoded list) |
| **Dependencies** | Aisera/CX chatbot HTTP APIs |

---

## 5. Reporting & Monitoring

### 5.1 Report Generation

| Field | Value |
|---|---|
| **Component** | Report Dashboard |
| **Files** | `frontend/app.py` (endpoint `/groundtruth_generation/report_generation`), `frontend/src/Components/Report.jsx`, `frontend/src/Redux/Slice/ReportSlice.js`, `utils.py` |
| **Status** | Fully Implemented |
| **What it does** | Generates report data for 4 report intents: `suite`, `evaluation`, `connection`, and `topic`. For each intent, computes average scores across 6 metrics (accuracy_correctness, bias, toxicity, answer_relevancy, answer_correctness, answer_semantic_similarity) plus run count. Also produces bar graph data (scores over time) using `process_suite_bar_graph()` or `process_evaluation_bar_graph()`. The React UI renders line/bar charts via Recharts and supports PDF export via html2canvas + jsPDF. |
| **Key endpoints** | `POST /groundtruth_generation/report_generation` |
| **Key functions** | `calculate_average()`, `process_suite_bar_graph()`, `process_evaluation_bar_graph()` |
| **Dependencies** | MongoDB aggregation, Recharts, html2canvas, jsPDF |

### 5.2 Scheduling (APScheduler)

| Field | Value |
|---|---|
| **Component** | Cron-based Job Scheduling |
| **Files** | `frontend/app.py` (endpoints `/evaluation/add_schedule`, `/suite/add_schedule`, functions `schedule_user_job`, `refresh_schedules_loop`, `trigger_evaluation_job`, `trigger_suite_job`), `frontend/src/Components/Modal/ScheduleOn.jsx` |
| **Status** | Fully Implemented |
| **What it does** | Allows users to set cron-based schedules for evaluations and suites. Uses APScheduler `BackgroundScheduler` with `CronTrigger`. A background thread (`refresh_schedules_loop`) polls MongoDB every 60 seconds for active schedules, adds/removes APScheduler jobs accordingly. Supports timezone-aware scheduling. Scheduled jobs execute locally: `trigger_evaluation_job()` calls `EvaluationService.run_evaluation()` directly; `trigger_suite_job()` calls `SuiteService.run_suite()` directly. |
| **Key endpoints** | `PUT /evaluation/add_schedule`, `PUT /suite/add_schedule` |
| **Dependencies** | APScheduler, pytz, MongoDB |

---

## 6. Coverage Check (Ground Truth Review)

### 6.1 Ground Truth Spreadsheet View

| Field | Value |
|---|---|
| **Component** | Excel-like QnA Editor |
| **Files** | `frontend/src/Components/GroundTruth/ExcelSheet.jsx`, `frontend/src/Components/GroundTruth/Review.jsx`, `frontend/src/Redux/Slice/ExcelsheetSlice.js` |
| **Status** | Fully Implemented |
| **What it does** | Displays generated QnA data in a Handsontable-powered spreadsheet. Supports inline editing of questions/groundtruths, thumbs-up/thumbs-down feedback, commenting on rejected items, adding new rows, filtering by topic and question set, and bulk updates via `PUT /groundtruth_generation/update_question`. Users can export to XLSX. |
| **Key endpoints** | `POST /get_question_groundtruth`, `PUT /groundtruth_generation/update_question` |
| **Dependencies** | Handsontable, XLSX.js, MongoDB |

### 6.2 TreeMap Visualization

| Field | Value |
|---|---|
| **Component** | Topic Coverage TreeMap |
| **Files** | `frontend/src/Components/GroundTruth/TreeMap.jsx`, `frontend/src/Redux/Slice/Treemap.js`, `frontend/app.py` (endpoints `/groundtruth_generation/treemap`, `/groundtruth_generation/treemap_feedback`), `utils.py` |
| **Status** | Fully Implemented |
| **What it does** | Renders an interactive treemap (via `@nivo/treemap`) showing hierarchical topic coverage with metrics (quality, grammatical accuracy, coverage). Supports drill-down navigation, breadcrumb path, like/dislike feedback per topic node with comments. Feedback is persisted to MongoDB (`update_many` on `topic_name`). Supports switching between quality, grammatical accuracy, and coverage metrics. |
| **Key endpoints** | `POST /groundtruth_generation/treemap`, `POST /groundtruth_generation/treemap_feedback` |
| **Key functions** | `generate_treemap_graph()`, `fill_hierarchy()`, `transformNode()` (React) |
| **Dependencies** | @nivo/treemap, MongoDB, BERTopic hierarchical topics |

### 6.3 Topic Listing

| Field | Value |
|---|---|
| **Component** | Topic List for Reporting |
| **Files** | `frontend/app.py` (endpoint `/evaluation/list_topics`), `frontend/src/Redux/Slice/EvalStudioSlice.js` |
| **Status** | Fully Implemented |
| **What it does** | Extracts unique topic names from evaluation results for the current user. Used by the Report component to filter by topic. |
| **Key endpoints** | `GET /evaluation/list_topics` |
| **Dependencies** | MongoDB |

---

## 7. Evaluation Metrics Engine (Databricks Serving)

### 7.1 DeepEval Metrics Model

| Field | Value |
|---|---|
| **Component** | Evaluation Metrics Serving Endpoint |
| **Files** | `misc/deepeval_metrics.ipynb` |
| **Status** | Fully Implemented (deployed as Databricks Model Serving) |
| **What it does** | MLflow PythonModel (`EvaluationMetrics`) deployed to Databricks serving endpoint `deepeval_metrics`. Supports 7 metric types: toxicity, bias, accuracy_correctness_deepeval (GEval), hallucination, answer_relevancy, answer_semantic_similarity, answer_correctness. DeepEval metrics use Claude 3.5 Haiku as judge LLM. RAGAS metrics use Databricks BGE-large embeddings. |
| **Key functions** | `EvaluationMetrics.predict()` dispatches to `toxicity()`, `bias()`, `accuracy_correctness_deepeval()`, `hallucination()`, `ragas_metrics()` |
| **Dependencies** | DeepEval, RAGAS, MLflow, Databricks LangChain, Claude 3.5 Haiku (via Databricks) |

---

## 8. Infrastructure

### 8.1 MongoDB Layer

| Field | Value |
|---|---|
| **Component** | Database Access & File Storage |
| **Files** | `mongo_db.py` |
| **Status** | Fully Implemented |
| **What it does** | Provides `MongoDB` class (connection wrapper) and `MongoFileStore` class (GridFS-based file storage). `MongoFileStore` wraps `gridfs.GridFS` with convenience methods: `store()`, `get()`, `get_to_tempfile()`, `delete()`, `exists()`. Files stored in `fs.files` + `fs.chunks` GridFS collections. Document collections used: `generated_qna`, `input_documents`, `eval_collection`, `suite_collection`. Database: `seal_dev`. |
| **Key functions** | `MongoDB.get_collection()`, `MongoFileStore.store()`, `MongoFileStore.get_to_tempfile()` |
| **Dependencies** | PyMongo, gridfs, bson |

### 8.2 Configuration

| Field | Value |
|---|---|
| **Component** | Environment Configuration |
| **Files** | `config.py` |
| **Status** | Fully Implemented (env-var driven) |
| **What it does** | Centralizes all configuration via environment variables: Databricks hostname (for API-only calls), LLM model names, embedding models, chunk settings, MongoDB URI, collection names, Aisera/CX chatbot credentials. No local upload directory — files stored in MongoDB GridFS. |
| **Key settings** | `generic_model_name`: databricks-meta-llama-3-3-70b-instruct, `llm_model`: databricks-mixtral-8x7b-instruct, `embedding_model`: databricks-bge-large-en, `antropic_llm`: us-anthropic-claude-3-5-sonnet, `chunk_size`: 512, `mongo_uri`, `database_name` |
| **Dependencies** | Environment variables (`.env` file) |

### 8.3 Databricks Integration (API-only)

| Field | Value |
|---|---|
| **Component** | Databricks API Access (LLM & Metrics) |
| **Files** | `services/evaluation_service.py` (`_score_model()`), `llm_based_answer_extraction.py`, `llm_question_validator.py`, `services/qna_generation_service.py` |
| **Status** | Fully Implemented |
| **What it does** | Databricks is used exclusively as an API service — no Jobs, Volumes, or Spark clusters. LLM serving endpoints (Llama 3.3 70B, Mixtral 8x7B) accessed via `ChatDatabricks` / OpenAI-compatible API. Embedding endpoint (`bge-large-en`) accessed via OpenAI-compatible API for BERTopic. DeepEval metrics scoring endpoint (`deepeval_metrics/invocations`) accessed via HTTP POST. All job orchestration is handled locally by Python services with `ThreadPoolExecutor`. |
| **Key functions** | `EvaluationService._score_model()`, `ChatDatabricks` (LangChain), DSPy `dspy.LM()` |
| **Dependencies** | Databricks serving endpoints (API only), `databricks_langchain.ChatDatabricks` |

### 8.4 Frontend Framework

| Field | Value |
|---|---|
| **Component** | React SPA |
| **Files** | `frontend/src/` directory |
| **Status** | Fully Implemented |
| **What it does** | React application with Redux Toolkit for state management. Uses React Router for navigation. Key pages: DataStudio (collection/QnA management), GroundTruth/Review (spreadsheet + treemap), EvalStudio (evaluations + suites), Report (charts + PDF export). UI built with Material UI. Built assets served by FastAPI from `dist/` directory. |
| **Redux Slices** | `DatastoreSlice.js` (6 thunks), `EvalStudioSlice.js` (17 thunks), `ExcelsheetSlice.js` (3 thunks), `ReportSlice.js` (1 thunk), `Treemap.js` (2 thunks), `Navslice.js` |
| **Dependencies** | React, Redux Toolkit, Material UI, Recharts, Handsontable, @nivo/treemap, SweetAlert2, Axios, html2canvas, jsPDF, Vite |

---

## 9. Misc / Experimental Notebooks

| Notebook | Purpose | Status |
|---|---|---|
| `misc/Question_answer_generation.ipynb` | Early QnA generation prototype | Experimental |
| `misc/aisera_test.ipynb` | Aisera chatbot integration testing | Experimental |
| `misc/deepeval_metrics.ipynb` | DeepEval metrics model development & deployment | Reference (model deployed) |
| `misc/dspy_test.ipynb` | DSPy integration prototyping | Experimental |
| `misc/preprocessing_input_files.ipynb` | Document preprocessing experiments | Experimental |
| `misc/quality_metrics.ipynb` | Quality metrics exploration (DeepEval + RAGAS) | Experimental |
| `misc/rule_base_question_answer_generation.ipynb` | Rule-based QnA generation prototype | Experimental |
| `misc/test_evaluation.ipynb` | Evaluation pipeline testing | Experimental |
| `misc/topic_modelling.ipynb` | BERTopic experimentation | Experimental |
| `misc/topic_modelling_QnA.ipynb` | Combined topic modeling + QnA | Experimental |
| `misc/topic_modelling_rule_llm_QnA.ipynb` | Combined pipeline (pre-DSPy) | Experimental |
| `misc/topic_modelling_rule_llm_QnA_mallika.ipynb` | Variant of combined pipeline | Experimental |
| `misc/topic_modelling_udf.ipynb` | Spark UDF for topic modeling | Experimental |

---

## 10. Summary of API Endpoints

### Data Studio / Ground Truth
| Method | Path | Purpose |
|---|---|---|
| GET | `/` | Serve React SPA |
| GET | `/get_collection` | List user collections |
| POST | `/upload_collection` | Upload files to collection |
| POST | `/bulk_upload` | Bulk upload CSV files |
| POST | `/qna_generation` | Trigger QnA generation (background task) |
| GET | `/get_job_run_staus` | Check background task status |
| POST | `/get_question_groundtruth` | Fetch QnA data for spreadsheet |
| GET | `/groundtruth_generation/get_question_set` | List distinct question set IDs |
| PUT | `/groundtruth_generation/update_question` | Bulk update questions |
| POST | `/groundtruth_generation/update_collection` | Remove files from collection |
| POST | `/groundtruth_generation/read_bulk_upload` | Process bulk-uploaded CSV |
| POST | `/groundtruth_generation/treemap` | Get treemap data |
| POST | `/groundtruth_generation/treemap_feedback` | Save treemap feedback |
| POST | `/groundtruth_generation/report_generation` | Generate report data |

### Evaluation Studio
| Method | Path | Purpose |
|---|---|---|
| POST | `/evaluation/save_evaluation` | Create evaluation |
| GET | `/evaluation/get_evaluation_list` | List evaluations |
| POST | `/evaluation/delete_eval` | Delete evaluations |
| GET | `/evaluation/get_connection` | List connections |
| POST | `/evaluation/test_connection` | Test connection connectivity |
| POST | `/evaluation/run_evaluation` | Trigger evaluation (background task) |
| GET | `/evaluation/get_evaluation_job_run_staus` | Check evaluation task status |
| POST | `/evaluation/get_evaluation_scores` | Get evaluation results |
| POST | `/evaluation/create_evaluation_suite` | Create suite |
| POST | `/evaluation/add_evaluation_to_suite` | Add evaluations to suite |
| POST | `/evaluation/update_suite` | Remove evaluations from suite |
| PUT | `/evaluation/update_suite/{id}` | Update suite metadata |
| POST | `/evaluation/delete_suite` | Delete suite |
| GET | `/evaluation/list_suite` | List suites |
| POST | `/evaluation/run_suite` | Trigger suite execution (background task) |
| POST | `/suite/get_evaluation_scores` | Get suite results |
| GET | `/evaluation/list_topics` | List unique topics |
| PUT | `/evaluation/add_schedule` | Set evaluation schedule |
| PUT | `/suite/add_schedule` | Set suite schedule |

---

## 11. Key Observations

1. **All major features are implemented end-to-end.** The platform covers document upload, QnA generation (rule-based + LLM), quality validation, evaluation against live chatbot systems, suite management, scheduling, reporting, and topic coverage visualization.

2. **v2: Pure Python local stack.** All processing (QnA generation, evaluation execution, suite orchestration, bulk upload) runs as local Python services with `ThreadPoolExecutor` for background task execution. Databricks is used only as an API service for LLM serving endpoints and the DeepEval metrics scoring endpoint — no Jobs, Volumes, or Spark clusters required.

3. **MongoDB GridFS for file storage.** Uploaded files are stored in MongoDB GridFS via `MongoFileStore`, eliminating local filesystem dependency. The `input_documents.folder_name` field stores GridFS ObjectId strings. Services read files from GridFS via temp files with backward-compatible fallback to local paths.

4. **In-memory task tracking.** Background tasks are tracked via an in-memory `task_store` dict with states RUNNING/SUCCESS/FAILED. Status endpoints return Databricks-compatible response shapes for frontend compatibility. Task state is lost on server restart.

5. **No authentication layer in the app itself.** User identity is passed via the `x-forwarded-preferred-username` header (assumes an upstream proxy/gateway handles auth). Falls back to `DEFAULT_USER_ID=1`.

6. **Config is environment-variable driven.** `config.py` reads all sensitive values from environment variables (`.env` file). No local upload directory — files stored in MongoDB GridFS.

7. **Six evaluation metrics are supported:** accuracy_correctness_deepeval (GEval), answer_relevancy (RAGAS), bias (DeepEval), toxicity (DeepEval), answer_semantic_similarity (RAGAS), answer_correctness (RAGAS).

8. **Four connections are supported:** wex, aisera, pnp, cx — all are chatbot-style systems accessed via HTTP APIs.

9. **The scheduler refresh loop runs as a daemon thread** polling MongoDB every 60 seconds, which means schedule changes take up to 60 seconds to take effect. Scheduled jobs execute locally via `EvaluationService.run_evaluation()` and `SuiteService.run_suite()`.

10. **Misc notebooks are experimental/prototyping artifacts** and are not part of the production pipeline. The `Jobs/` notebooks are the v1 reference implementations; v2 replaces them with local Python services.
