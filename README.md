# SEAL — Scoring, Evaluation, Analysis of LLM Applications

SEAL is an open-source platform for evaluating LLM applications. It covers the path from building a knowledge corpus and ground-truth sets, through multi-metric evaluation and simulation, to monitoring results over time.

You can run the UI and API locally with MongoDB. Databricks is optional and is used for model serving, embeddings, and trace import.

## Features

- **Data Studio** — Upload documents, extract content, and build a knowledge corpus.
- **Ground Truth** — Generate question-and-answer pairs with LLM and rule-based pipelines, then review and score them.
- **Eval Studio** — Define evaluation suites, connect a target system, and score runs with [DeepEval](https://github.com/confident-ai/deepeval) and LLM-as-judge metrics.
- **Simulation** — Compare suite runs and simulate dialogs with IntellAgent.
- **Monitoring** — Track metrics, detect drift, and configure alert policies.
- **Trace Browser** — Import MLflow traces, inspect span trees, and turn traces into ground truth or test scenarios.
- **Reporting** — Compare suites, target systems, and metrics, and export reports.
- **Model Registry** — Track model versions, A/B tests, and deployments.
- **Admin** — Role-based access, teams, and resource quotas.

## Tech stack

| Layer | Technology |
|-------|-----------|
| Frontend | React 19, MUI 6, Redux Toolkit, Recharts, Vite |
| Backend | FastAPI, Python 3.10+ |
| Database | MongoDB 7 by default, or PostgreSQL 16 (`SEAL_DB_BACKEND`) |
| Models | Any Databricks Model Serving endpoint, including foundation models |
| Evaluation | DeepEval, LLM-as-judge |
| NLP | spaCy, BERTopic, LlamaIndex, DSPy |
| Tracing | MLflow |

## Quick start

Requirements: Python 3.10+, Node.js 18+, and Docker (or [Colima](https://github.com/abiosoft/colima) on macOS).

```bash
git clone <repository-url>
cd bt-eds-seal-eval-platform
cp .env.example .env
./scripts/dev.sh
```

Open http://localhost:8004.

`dev.sh` starts MongoDB, creates a virtualenv, installs dependencies, builds the React app, and starts FastAPI. The API serves the built frontend, so there is no separate Node server at runtime.

Set `DATABRICKS_HOST` and `DATABRICKS_API_KEY` in `.env` before you run evaluations that call a model. The UI still starts without them.

Full setup, tests, and troubleshooting: [docs/developer-setup.md](docs/developer-setup.md).

## Configuration

All workspace-specific values come from the environment. `.env.example` lists them. Do not put tokens, passwords, warehouse IDs, or private hostnames in committed files.

| Variable | Purpose |
|----------|---------|
| `DATABRICKS_HOST` | Your Databricks workspace URL |
| `DATABRICKS_API_KEY` | Personal access token for serving and trace APIs |
| `DATABRICKS_SQL_HTTP_PATH` | SQL warehouse path for Unity Catalog reads |
| `SEAL_DB_BACKEND` | `mongo` (default), `postgres`, or `lakebase` |
| `LLM_MODEL`, `FAITHFUL_MODEL`, `EMBEDDING_MODEL` | Serving endpoint names |

Database switch and migration: [docs/postgres-storage.md](docs/postgres-storage.md).

```bash
# Local PostgreSQL without Docker:
./scripts/setup_postgres.sh install    # also: start | stop | status | reset

# Copy an existing Mongo database:
python scripts/migrate_mongo_to_postgres.py --dry-run
```

## Project layout

```
app.py              FastAPI application and route handlers
core/               Config, database access, shared utilities
services/           Evaluation, corpus, monitoring, traces, simulation
frontend/           React SPA, built to frontend/dist and served by FastAPI
scripts/            Local development and database setup
docker/             Compose files for MongoDB and PostgreSQL
docs/               Setup guide, user guides, and architecture decisions
tests/              Backend and end-to-end tests
```

## Architecture

```
Browser → FastAPI (:8004) → MongoDB (:27017) or PostgreSQL (:5432)
                |
                +→ Databricks Model Serving, embeddings, and MLflow (optional)
                +→ The system you are evaluating (optional HTTP, A2A, or MCP connection)
```

Long-running evaluations use a thread pool. Recurring runs use APScheduler.

## Development

```bash
./scripts/dev.sh --skip-install          # reuse the existing virtualenv and node_modules
./scripts/dev.sh --skip-install --skip-build

source venv/bin/activate
pytest tests/ -v

cd frontend && npm run test:run
```

For frontend hot reload, run `npm run dev` in `frontend/` and set `VITE_API_URL=http://localhost:8004`.

## Documentation

- [Developer setup](docs/developer-setup.md)
- [User guide](docs/user-guide/README.md)
- [Architecture decision records](docs/adr/)
- [Domain model](docs/ddd/domain-model.md)
- [PostgreSQL storage](docs/postgres-storage.md)

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). This project is released under the [Apache License 2.0](LICENSE). Please report security issues using [SECURITY.md](SECURITY.md) rather than a public issue.

By participating you agree to the [Code of Conduct](CODE_OF_CONDUCT.md).
