# ADR-001: Platform Architecture & Service Decomposition

## Status
Implemented (v2 branch — local stack)

## Context
The SEAL (Scoring and Evaluation Analysis for Large Language Systems) platform requires a robust architecture to support end-to-end RAG evaluation workflows. The patent describes a Model Implementation Service (110) with 7 sub-services, integrated with a Client System (140), Admin System (130), Data Store (120), and Network (150). The platform must orchestrate document extraction, corpus creation, Q/A generation, quality checking, evaluation, and monitoring as coordinated but decoupled services.

**v1 (seal-dev branch):** Monolithic FastAPI backend (`frontend/app.py`) with all endpoints in a single file, React frontend with Redux state management, MongoDB as the primary data store, and Databricks for compute-intensive jobs (QnA generation, evaluation runs, suite runs) plus Databricks Volumes for file storage.

**v2 (current):** All Databricks cluster/Spark dependencies removed. Compute jobs replaced with pure Python service modules (`services/`). File storage moved from Databricks Volumes to MongoDB GridFS. Databricks retained **only** for LLM/embedding API serving and deepeval metrics endpoint. Application runs locally with Docker MongoDB.

## Decision
Adopt a service-decomposed architecture aligned with the patent's Model Implementation Service (110) sub-services:

1. **Document Extraction Service** - Handles text extraction, table parsing, OCR, NER, RE, and summarization from uploaded documents.
2. **Corpus Creation Service** - Transforms extracted content into structured corpora with chunking and indexing.
3. **Q/A Generation Service** - Generates ground truth question-answer pairs using rule-based, Seq2Seq, graph-based, and LLM-based methods.
4. **Quality Subsystem Service** - Validates generated Q/A for grammar, accuracy, coverage, and toxicity.
5. **Evaluation Service** - Executes multi-dimensional LLM testing (accuracy, hallucination, faithfulness, bias, toxicity).
6. **Reporting & Monitoring Service** - Tracks performance metrics, detects drift, and manages alerts.
7. **Model Training & Deployment Service** - Manages model lifecycle from training to serving.

Communication between services uses:
- **Synchronous**: FastAPI REST endpoints for user-facing operations
- **Asynchronous**: In-process `ThreadPoolExecutor` with `task_store` dict for background job tracking (replaces Databricks Jobs API)
- **Scheduling**: APScheduler for recurring evaluation runs, calling local service methods directly
- **External API**: Databricks serving endpoints (LLM, embeddings, deepeval_metrics) via HTTP

## Patent Reference
- Claims: 1 (overall system), 2 (service interaction), 15 (ground truth pipeline)
- Figures: FIG 1 (system architecture with services 110, 120, 130, 140, 150)

## Implementation Status
- [x] FastAPI backend with REST API endpoints
- [x] React frontend with Redux state management (DataStudio, EvalStudio, Report, GroundTruth views)
- [x] MongoDB data store (collections: generated_qna, input_documents, eval_collection, suite_collection)
- [x] MongoDB GridFS for file storage (`MongoFileStore` in `mongo_db.py`, replaces Databricks Volumes)
- [x] Pure Python service modules replacing Databricks notebook jobs:
  - `services/qna_generation_service.py` — BERTopic + DSPy + spaCy pipeline (replaces `Jobs/topic_modelling_rule_llm_QnA_dspy.ipynb`)
  - `services/evaluation_service.py` — connection calls + deepeval scoring (replaces `Jobs/run_evaluation.ipynb`)
  - `services/suite_service.py` — concurrent evaluation orchestration (replaces `Jobs/run_suite.ipynb`)
  - `services/bulk_upload_service.py` — CSV ingestion (replaces `Jobs/read_input_files.ipynb`)
- [x] In-memory task tracker (`task_store` + `ThreadPoolExecutor`) replacing Databricks job polling
- [x] Docker Compose for local MongoDB (`docker/docker-compose.yml`)
- [x] Environment-based config (`config.py` with `python-dotenv`, `.env.example`)
- [x] Databricks retained for LLM/embedding/metrics API serving only (no cluster compute)
- [~] Service decomposition - services extracted to `services/` but still orchestrated from `frontend/app.py`
- [x] Admin System (130) — AdminPanel with Users, Teams, Quotas, Audit Log tabs (`frontend/src/Components/Admin/AdminPanel.jsx`), RBAC backend endpoints (`/admin/*`)
- [ ] Service mesh / inter-service communication
- [ ] API gateway for routing
- [ ] Health checks and circuit breakers

## Domain Model (DDD)
- **Bounded Context**: Platform Infrastructure
- **Aggregates**:
  - `PlatformConfiguration` (Databricks API endpoints, model configs, MongoDB URI)
  - `ServiceRegistry` (available services, health status)
- **Entities**:
  - `Service` (id, type, endpoint, status)
  - `BackgroundTask` (task_id, state, result, error) — replaces DatabricksJob
- **Value Objects**:
  - `ServiceEndpoint` (host, port, path)
  - `TaskState` (enum: RUNNING, SUCCESS, FAILED)
  - `AuthToken` (token, expiry)
- **Domain Events**:
  - `ServiceStarted`, `ServiceStopped`
  - `TaskSubmitted`, `TaskCompleted`, `TaskFailed`
  - `TokenRefreshed`

## Consequences
**Benefits:**
- Clear separation of concerns — service modules in `services/` map to patent's service model
- No Spark/cluster dependency — runs locally with Docker MongoDB + Python venv
- MongoDB GridFS eliminates external file storage dependency
- Databricks retained only for API serving (LLM, embeddings, metrics) — easily swappable
- ThreadPoolExecutor provides async task execution without external job orchestration
- All services testable locally without cloud infrastructure

**Tradeoffs:**
- In-process ThreadPoolExecutor limits parallelism and is lost on restart (no job persistence)
- APScheduler runs in-process, which limits reliability for critical scheduled jobs
- No service discovery or health monitoring between components
- GridFS adds latency for large file reads vs. local filesystem

## Technical Details
- **Backend**: FastAPI (Python) with CORS middleware, serving React static files
- **Frontend**: React 18 + Redux Toolkit + Material UI + Recharts
- **Data Store**: MongoDB (Docker local or Atlas), GridFS for file storage
- **Compute**: Local Python with ThreadPoolExecutor; Databricks for API serving only
- **Models**: Llama 3.3 70B, Mixtral 8x7B, Claude 3.5 Sonnet, BGE-Large-EN embeddings (via Databricks serving endpoints)
- **Authentication**: Databricks OAuth2 client credentials flow with auto-refresh (`get_token()`)
- **User Identity**: Extracted from `x-forwarded-preferred-username` header (proxy-based auth)
- **Scheduling**: APScheduler BackgroundScheduler with CronTrigger, calling local service methods directly
- **File Storage**: MongoDB GridFS via `MongoFileStore` class (`mongo_db.py`)
- **Task Tracking**: In-memory `task_store` dict with `submit_task()` helper (replaces Databricks job polling)
- **Infrastructure**: `docker/docker-compose.yml` (MongoDB 7), `requirements.txt`, `.env.example`, `scripts/setup_local.sh`
