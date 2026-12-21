# SEAL Developer Setup Guide

## Prerequisites

| Tool | Version | Notes |
|------|---------|-------|
| Python | 3.10+ | `python3 --version` |
| Node.js | 16+ | `node --version` |
| npm | 9+ | Comes with Node.js |
| Docker | Latest | Or [Colima](https://github.com/abiosoft/colima) on macOS |
| Git | 2.x | `git --version` |

## Quick Start

```bash
git clone <this-repository-url>
cd bt-eds-seal-eval-platform
cp .env.example .env
# Edit .env — set DATABRICKS_HOST and DATABRICKS_API_KEY
./scripts/dev.sh
```

Open http://localhost:8004 in your browser.

`dev.sh` handles everything: starts MongoDB via Docker, creates a Python virtualenv, installs dependencies, builds the React frontend, and starts FastAPI.

### Restart Shortcuts

```bash
# Skip npm install + pip install (use cached):
./scripts/dev.sh --skip-install

# Skip frontend rebuild too (use existing dist/):
./scripts/dev.sh --skip-install --skip-build
```

## Manual Setup

If you prefer step-by-step or `dev.sh` doesn't suit your environment:

### 1. MongoDB

**Option A — Docker directly:**
```bash
docker run -d --name seal-mongo -p 27017:27017 mongo:7
```

**Option B — Docker Compose:**
```bash
docker compose -f docker/docker-compose.yml up -d
```

**Option C — Colima (macOS, no Docker Desktop):**
```bash
colima start
docker run -d --name seal-mongo -p 27017:27017 mongo:7
```

Verify: `docker ps` should show `seal-mongo` running on port 27017.

### 2. Environment Variables

```bash
cp .env.example .env
```

Edit `.env` with your credentials. See [Environment Variables](#environment-variables) below for details.

### 3. Python Environment

```bash
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

For a Databricks App, configure the app start command as
`./scripts/start-databricks.sh`. This provisions the isolated IntellAgent
environment before Uvicorn starts. The app installs the root
`requirements.txt` in its normal deployment environment; Intel EAT remains an
external service reached through the registered connection below.

### Connect Intel Enterprise Agent Toolkit

Run Intel Enterprise Agent Toolkit separately using its Docker or Kubernetes
deployment, then register its OpenAI-compatible gateway as a SEAL connection.
The Intel gateway must expose `/v1/chat/completions` and `/v1/models`.

```bash
curl -X POST "$SEAL/connections/register" \
  -H "Content-Type: application/json" \
  -H "x-forwarded-preferred-username: developer" \
  -d '{
    "name": "intel-eat",
    "connection_type": "openai_compatible",
    "base_url": "https://intel-gateway.example.com",
    "auth_type": "bearer",
    "auth_value": "'"$INTEL_EAT_API_KEY"'",
    "params": {
      "model": "intel-model"
    }
  }'
```

Use the returned connection ID with `POST /connections/{id}/health` and
`POST /connections/{id}/invoke`. SEAL sends standard OpenAI chat-completion
requests and persists successful responses into `imported_traces`.

**spaCy model** (required for NLP features):
```bash
python -m spacy download en_core_web_trf
```

### 4. Frontend Build

```bash
cd frontend
npm install --legacy-peer-deps
VITE_API_URL="" npm run build
cd ..
```

The `VITE_API_URL=""` flag makes API calls go to the same origin (FastAPI), so no separate frontend server is needed at runtime.

### 5. Start the Server

```bash
uvicorn app:app --host 0.0.0.0 --port 8004 --reload
```

Access at http://localhost:8004.

## Environment Variables

Copy `.env.example` to `.env` and fill in the required values:

| Variable | Required | Description |
|----------|----------|-------------|
| `DATABRICKS_HOST` | Yes, for LLM features | Databricks workspace URL |
| `DATABRICKS_API_KEY` | Yes, for LLM features | Personal access token |
| `DATABRICKS_CLIENT_ID` | No | OAuth client ID (alternative to an API key) |
| `DATABRICKS_CLIENT_SECRET` | No | OAuth client secret |
| `DATABRICKS_SQL_HTTP_PATH` | No | SQL warehouse HTTP path for Unity Catalog reads |
| `DATABRICKS_SQL_PROFILE` | No | Databricks CLI profile name (default: `DEFAULT`) |
| `MONGO_URI` | No | MongoDB connection string (default: `mongodb://localhost:27017`) |
| `SEAL_MONGODB_DATABASE_NAME` | No | Database name (default: `seal_dev`) |
| `SEAL_DB_BACKEND` | No | `mongo` (default), `postgres`, or `lakebase` |
| `LLM_MODEL` | No | Databricks LLM endpoint name |
| `FAITHFUL_MODEL` | No | Model for faithfulness evaluation |
| `EMBEDDING_MODEL` | No | Databricks embedding endpoint |
| `ANTHROPIC_LLM` | No | Anthropic model name served by Databricks |
| `DEEPEVAL_METRICS_ENDPOINT` | No | Custom DeepEval metrics serving URL |
| `GTM_COMPANION_APP_URL` | No | Optional companion app to evaluate |
| `SUCCESS_COMPANION_APP_URL` | No | Optional companion app to evaluate |
| `DEAL_COMPANION_APP_URL` | No | Optional companion app to evaluate |

**Minimum to get started:** a local MongoDB (started by `dev.sh`) is enough to boot the UI. Set `DATABRICKS_HOST` and `DATABRICKS_API_KEY` before running evaluations.

## Architecture Overview

```
Browser  -->  FastAPI (:8004)  -->  MongoDB (:27017)
               |                         |
               |-- serves frontend/dist/ (React SPA)
               |-- /api endpoints
               |-- background scheduler (APScheduler)
               |
               +--> Databricks (LLM, embeddings, trace import)
               +--> Target systems (Aisera, CX — optional)
```

- **Frontend**: React 19 + MUI + Redux Toolkit, built as a static bundle (`frontend/dist/`) and served by FastAPI. No Node.js server at runtime.
- **Backend**: FastAPI with service-layer architecture. Each domain (evaluation, corpus, monitoring, etc.) has its own service in `services/`.
- **Database**: MongoDB via PyMongo. Collections for documents, Q&A, evaluations, suites, traces, etc.
- **LLM/Embeddings**: Databricks serving endpoints via `databricks-langchain` and `openai` SDKs.
- **Task execution**: Long-running evaluations use a `ThreadPoolExecutor` (4 workers). Recurring evaluations use APScheduler.

## Project Structure

```
bt-eds-seal-eval-platform/
  app.py                  # FastAPI application — routes, startup, static serving
  core/
    config.py             # Environment config loading
    mongo_db.py           # MongoDB client wrapper
    utils.py              # Shared utilities
  services/
    evaluation_service.py # Evaluation pipeline (DeepEval integration)
    suite_service.py      # Suite management and scheduling
    qna_generation_service.py  # Q&A generation (DSPy, LLM)
    corpus_service.py     # Document corpus management
    coverage_service.py   # Coverage analysis
    quality_service.py    # Quality metrics
    monitoring_service.py # Production monitoring and drift detection
    trace_import_service.py  # MLflow trace import from Databricks
    simulation/           # Simulation and regression testing
    ...
  frontend/
    src/
      Components/         # React components (EvalStudio, GroundTruth, etc.)
      Redux/Slice/        # Redux Toolkit slices
    dist/                 # Built output (git-ignored, generated by npm run build)
  scripts/
    dev.sh                # One-command dev environment setup
    setup_local.sh        # Alternative manual setup script
  docker/
    docker-compose.yml    # MongoDB service definition
  docs/
    adr/                  # Architecture Decision Records
  tests/                  # pytest + e2e tests
  requirements.txt        # Python dependencies
```

## Running Tests

### Backend (pytest)

```bash
source venv/bin/activate
pytest tests/ -v
```

### Frontend (vitest)

```bash
cd frontend
npm run test:run           # Single run
npm run test               # Watch mode
npm run test:coverage      # With coverage
```

### E2E Tests (Puppeteer)

```bash
cd tests/e2e
npm install
npm test
```
Requires the server running at http://localhost:8004.

## Frontend Development

For rapid frontend iteration without rebuilding each time:

```bash
cd frontend
npm run dev
```

This starts Vite dev server (usually on :5173) with HMR. API calls will fail unless you set `VITE_API_URL=http://localhost:8004` in frontend's environment — or just use `dev.sh` which builds once and serves from FastAPI.

## Troubleshooting

**Docker not running (macOS)**
```bash
colima start
# or: open -a Docker  (if using Docker Desktop)
```

**Port 8004 already in use**
```bash
lsof -ti :8004 | xargs kill -9
```

**npm install fails with peer dependency errors**
Always use `--legacy-peer-deps`:
```bash
npm install --legacy-peer-deps
```

**spaCy model not found**
```bash
python -m spacy download en_core_web_trf
```

**MongoDB connection refused**
Check the container is running:
```bash
docker ps | grep seal-mongo
# If not running:
docker start seal-mongo
```

**Databricks API errors**
Verify your `.env` has a valid `DATABRICKS_API_KEY`. Test with:
```bash
curl -H "Authorization: Bearer $DATABRICKS_API_KEY" \
  $DATABRICKS_HOST/api/2.0/serving-endpoints
```

**Frontend changes not showing**
If using `dev.sh`, the frontend is a static build. Rebuild after changes:
```bash
cd frontend && VITE_API_URL="" npm run build
```
Or use `npm run dev` for live reload during development.
