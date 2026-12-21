# Contributing to SEAL

Thanks for helping improve SEAL (Scoring, Evaluation, Analysis of LLM Applications). SEAL covers the evaluation lifecycle: building a knowledge corpus and ground-truth sets, running multi-metric evaluations, simulating dialogs, and monitoring results over time.

Please read the [Code of Conduct](CODE_OF_CONDUCT.md) before participating.

## What we welcome

| Contribution type | Process |
|---|---|
| Bug fixes in the API, services, or UI | Open a pull request |
| Documentation improvements (setup, user guides, examples) | Open a pull request |
| Additional tests | Open a pull request |
| A new metric, connector, or evaluation workflow | Open a pull request, or an issue first if it changes stored documents or the public API |
| A new major feature (new studio, new database backend, new auth model) | Open an issue first with a short proposal |
| Changes to shared configuration in `core/config.py` or `.env.example` | Open an issue first if every deployment must adopt the change |

If you are not sure which row applies, open an issue and ask.

## Licensing of contributions

By submitting a pull request, you confirm that you have the right to contribute the code and that it is provided under the same terms as the rest of the project, as stated in the [LICENSE](LICENSE) file. Do not submit code you do not have the right to share, including code copied from other projects with incompatible terms or code from your employer that you are not authorized to release.

## How the repository is organized

| Path | What it holds |
|---|---|
| `app.py` | FastAPI application, routes, and startup |
| `core/` | Configuration, database access, and shared utilities |
| `services/` | Evaluation, corpus, monitoring, traces, simulation, and connectors |
| `frontend/` | React SPA. The production build is `frontend/dist/`, served by FastAPI |
| `scripts/` | Local development and database setup |
| `docker/` | Compose files for MongoDB and PostgreSQL |
| `docs/` | Setup guide, user guides, and architecture decision records |
| `tests/` | Backend and end-to-end tests |
| `cli/` | Command-line client for the SEAL API |

FastAPI on port 8004 serves both the API and the built frontend. There is no separate Node server at runtime. MongoDB is the default database. PostgreSQL and Databricks Lakebase are selected with `SEAL_DB_BACKEND`. Databricks is optional and is used for model serving, embeddings, and trace import.

## Development setup

Requirements: Python 3.10+, Node.js 18+, and Docker (or [Colima](https://github.com/abiosoft/colima) on macOS).

```bash
git clone <repository-url>
cd bt-eds-seal-eval-platform
cp .env.example .env
./scripts/dev.sh
```

Open http://localhost:8004.

`dev.sh` starts MongoDB, creates a virtualenv, installs dependencies, builds the React app, and starts FastAPI. The UI starts without Databricks credentials. Set `DATABRICKS_HOST` and `DATABRICKS_API_KEY` in `.env` before running evaluations that call a model.

Useful shortcuts:

```bash
./scripts/dev.sh --skip-install
./scripts/dev.sh --skip-install --skip-build

# Frontend hot reload (set VITE_API_URL=http://localhost:8004)
cd frontend && npm run dev
```

Full setup and troubleshooting: [docs/developer-setup.md](docs/developer-setup.md). Database options: [docs/postgres-storage.md](docs/postgres-storage.md).

Use your own Databricks workspace, warehouse, and tokens. Never commit `.env`, credentials, warehouse IDs, or private hostnames. Run against a non-production workspace and a disposable database.

## Making changes

Follow the patterns already in the area you are editing.

**API and services**

- Put behavior in `services/`. Keep route handlers in `app.py` thin.
- Long-running evaluations use the existing thread pool. Recurring runs use the existing scheduler.
- New endpoints should match the response shape of neighboring routes and have tests in `tests/`.
- Do not log tokens, passwords, or full connection strings.

**Configuration**

- Values that differ between deployments belong in the environment.
- Read them in `core/config.py` and document them in `.env.example` and `docs/developer-setup.md`.
- Do not hard-code workspace URLs, warehouse paths, catalog names, or personal identities.

**Frontend**

- UI code lives in `frontend/src`.
- FastAPI serves `frontend/dist`. Rebuild after UI changes that you want the API server to show: `cd frontend && npm run build`.
- API calls in the built app go to the same origin. During Vite dev, point `VITE_API_URL` at `http://localhost:8004`.

**Data**

- MongoDB is the default. If you change document shapes, say so in the pull request and update any PostgreSQL mapping in the same change.
- Prefer idempotent writes. Re-running an import or evaluation with the same inputs should not duplicate records without an explicit reason.

**Code**

- Use type hints and docstrings for new public Python functions.
- Match the style of the file you are editing. Do not reformat unrelated code in the same pull request.
- Keep dependencies minimal. Open an issue before adding a new third-party package.

## Tests

```bash
source venv/bin/activate
pytest tests/ -v

cd frontend
npm run test:run
```

Run the backend tests for behavior you change. Run the frontend tests when you touch `frontend/`. Describe any manual check (a screen, an API call, or a local evaluation) in the pull request.

## Pull request process

1. **Open an issue first** for non-trivial changes so we can align on approach.
2. **Keep pull requests focused.** One concern. Split unrelated changes.
3. **Run the tests** for the areas you touched.
4. **Update documentation** when setup, configuration, API behavior, or a user workflow changes. Update `.env.example` when you add or rename an environment variable.
5. **Check for sensitive content.** No secrets, tokens, hostnames, account identifiers, internal team names, or real customer or employee data in code, tests, fixtures, logs, or documentation. Use obviously fake values in examples.
6. **Write a clear description.** Explain what changed, why, how you tested it, and whether operators must migrate data or set a new environment variable.

A maintainer will review your pull request. We may ask for changes, and we may decline contributions that do not fit the project's direction. We will try to explain why.

## Breaking changes

SEAL stores evaluations, ground truth, traces, and configuration in the database selected by `SEAL_DB_BACKEND`. Changes that rename stored fields, remove API routes, or change the meaning of an environment variable can break existing deployments. Mark these clearly in the pull request and document the migration path.

## Reporting issues

- **Bugs:** Open an issue with what you expected, what happened, the SEAL commit, `SEAL_DB_BACKEND`, and whether Databricks was involved. Remove secrets from logs and request bodies.
- **Feature requests:** Open an issue describing the evaluation workflow you need, not only the change you want.
- **Security vulnerabilities:** Do not open a public issue. Follow [SECURITY.md](SECURITY.md).
- **Questions:** Check [docs/developer-setup.md](docs/developer-setup.md) and [docs/user-guide/README.md](docs/user-guide/README.md) first, then open an issue if the answer is not there.
