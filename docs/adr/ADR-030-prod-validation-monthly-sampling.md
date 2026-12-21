# ADR-030: Prod Validation via Monthly Reservoir Sampling from Databricks Unity Catalog

## Status

Proposed (2026-05-11) — end-to-end prod-validation push, first ADR of the post-ADR-028 workstream.

## Context

The SEAL platform has been stood up, wired through ADR-001 → ADR-029, and hardened by the ADR-028 Phase 3 remediation arc that closed at iter 183 (commit `60b8485` — CI-env FastAPI binary-marker drift fixed at the `strip_noise` layer). Every enforcement layer is green in proxy. What the platform has **not** been is proven against statistically-meaningful prod data.

The 2026-04-24 GTM Companion assessment (stored in project memory `project_gtm_agent_health.md`) anchored its ship/no-ship recommendation on two imports of 50 and 35 real traces (`imp-20260416133341`, `imp-20260427184228`). At N=50, the 95% confidence interval on a proportion like pass-rate is ±14 percentage points. The assessment reported a +17.7pp pass-rate swing between the two samples — statistically indistinguishable from noise at that sample size. Any ship decision based on those numbers is pre-statistical.

The source of truth for prod traces is the Unity Catalog view `<catalog>.<schema>.mlflow_experiment_trace_unified` (schema fetched 2026-05-11 via `databricks tables get` — 11 columns: `trace_id`, `client_request_id`, `request_time`, `state`, `execution_duration_ms`, `request`, `response`, `trace_metadata` map, `tags` map, `spans` array, `assessments` array). The legacy MLflow-Serving experiments in `<legacy_trace_catalog>` (~197,862 traces) flow into the same unified view. No other prod trace source exists.

The trace-ingest path in `services/trace_import_service.py` today only reads via `mlflow.tracking.MlflowClient.search_traces()` against individual experiment IDs. It has no SQL-warehouse reader and no monthly-chunking capability. The Judge page at `/monitoring/judge` lists individual runs but has no cross-run trajectory view.

## Decision

### 1. Connect SEAL to prod via Databricks SQL warehouse, not the MLflow Python client

A new service `services/databricks_query_service.py` connects to a Databricks SQL warehouse using the `databricks-sql-connector` Python library with OAuth authentication sourced from the configured Databricks CLI profile (`DATABRICKS_SQL_PROFILE`, passed to `databricks.sdk.core.Config(profile=...)`). The warehouse HTTP path is configurable (`DATABRICKS_SQL_HTTP_PATH` env var, overridable per-request) so the platform does not hard-code a warehouse.

### 2. Sample 1,500 traces per month × 12 months = 18,000 traces

The sampling strategy is random-per-month-bucket (`TABLESAMPLE (N ROWS) REPEATABLE (seed)`), not stratified-by-query-type and not proportional-to-volume. The goal is a clean month-over-month trajectory, so equal-N-per-month keeps the confidence intervals comparable across cells. At N=1,500 the 95% CI on a proportion is ±2.5 percentage points — tight enough to detect month-over-month drift that N=50 obscured.

**Alternatives considered:**
- **N=500/month**: ±4% MoE. Rejected — doesn't reliably catch the small month-over-month drifts that characterize agent-behavior evolution.
- **N=3,000/month**: ±1.8% MoE. Rejected as default — ~$360 judge cost and ~24h judge wall time is disproportionate to the decision signal; can be chosen per-run for a tighter audit.
- **Full-population (~16k/month)**: No sampling error. Rejected — ~$1,978 judge cost, multi-day judge run, warehouse compute cost, and the sampling error at N=1,500 is already below the effect sizes that would change a ship decision.
- **MLflow API against the 6 legacy experiments only**: rejected — misses newer traces that only exist in the unified view; also would require per-experiment-id enumeration.

### 3. Render the cross-month result as a Monthly Trajectory tab inside `/monitoring/judge`

The user lands on `/monitoring/judge` today to see agent-health data; adding a sibling tab there is the lowest-friction surface and reuses the existing probe-filter + pass-rate primitives (`JudgeDashboard.jsx:406-451`). A new top-level `/prod-readiness` workspace was considered and rejected because the data anchor IS the judge-run set; duplicating selector state would be strictly worse.

The tab renders a 12-row × 7-column decision matrix (Month | N | Pass ≥0.75 | Fail <0.25 | Mean | ERROR count | P95 latency) with color-coded cells (green/red vs. prior month) and a verdict banner at the top (SHIP / HOLD / DO NOT SHIP) derived from last-3-months vs first-3-months pass-rate delta. Persistent-failure queries (ERROR in ≥3 months) are surfaced as a list below the matrix — these are the deterministic regression test candidates, following the "how does the talent product work?" pattern already in project memory.

### 4. Four new v1-contracted endpoints

- `POST /traces/import-monthly` (BUILD) — kicks off the 12-month sampling job via `BackgroundTasks`, returns 202 + `job_id`. Body: `{samples_per_month, months_back, seed, source_tag, warehouse_http_path?}`.
- `GET /traces/import-monthly/{job_id}` (MONITOR) — polls progress from the `monthly_import_jobs` collection.
- `POST /llm-judge/sweep-monthly-imports` (BUILD) — iterates the 12 monthly imports, fires one `score_traces(chunk_size=100)` per month, produces 12 judge runs.
- `GET /llm-judge/monthly-trajectory?source_tag=...` (MONITOR) — server-side aggregation across the 12 judge runs, returns ready-to-render matrix rows + verdict + persistent-failure queries.

All four carry `# @contract("v1", stages="...")` markers and rows in `docs/automation-contract.md`. Waterline becomes 233/315. Response-model typing is deferred to a follow-up ADR-028-style remediation iter (feature delivery first, typing second — matches the iter-127/128 Bucket-C pattern where shipping UI anchors precedes typing).

### 5. Dev baselines retired after prod trajectory lands

`imp-20260416133341`, `imp-20260427184228`, judge runs `judge-2782e4d5a6` / `judge-abc3142c05`, and the 50 converted GTM scenarios are retired after the prod run produces a trajectory. The dev data is preserved until then as fallback, not deleted pre-emptively. A one-shot script `scripts/cleanup_dev_gtm_baseline.py` handles the cleanup behind a `--confirm` flag.

### 6. Judge service gains caller-chunked batch mode

`LLMJudgeService.score_traces()` accepts a `chunk_size: int = 100` parameter; internally chunks the trace list and persists partial results via `$push` on the `results[]` array after each chunk. This keeps individual judge calls under 5 minutes wall time (vs ~38 min at 1,500 sequential), enables crash-resume, and bounds any single BSON doc insertion under the 16MB limit. No behavior change when called without `chunk_size` (backward-compatible).

## Consequences

**Cost**: ~$180 one-time judge cost for the 12-month sweep (`seller-utility` criterion, Sonnet 4.6, ~$0.01/trace × 18k traces). Warehouse compute is 12 small `SELECT ... TABLESAMPLE ... WHERE month = ...` queries — trivial. Judge wall time is ~5 hours sequential, parallelizable in follow-up.

**Memory**: 18k trace docs at ~50KB each = ~900MB in `imported_traces`. Well under Mongo's per-doc/per-batch limits.

**Cleanup**: The 12 monthly batches live under `imp-YYYYMM-prod` naming with `tags.source_tag = "magneto-prod"` for filter-friendly sweeps; re-running with a different seed produces a fully fresh set of 12 batches without overwriting.

**Decision signal**: a 12-month trajectory with ±2.5% per-cell CI is the first statistically-defensible ship/no-ship input SEAL has produced. The subsequent project memory update `project_gtm_prod_trajectory.md` replaces the stale 2026-04-24 N=50 memo as the current agent-health anchor.

**Extensibility**: the `DatabricksQueryService` sits next to future Unity-Catalog readers for other domains (not just GTM). The monthly-sample pattern is reusable as a one-shot method — future agents get the same ship/no-ship treatment by calling `POST /traces/import-monthly` with a different `source_tag` and pointing the sweep at a different criterion.

## Related

- ADR-023 (tracing/observability) — the v1 contract for trace endpoints this ADR extends.
- ADR-020 (LLM-as-Judge) — the scoring framework this ADR wraps in monthly batches.
- ADR-028 iter 183 — the drift-insulated baseline the four new endpoints will register against.
- Project memory `project_gtm_agent_health.md` — the N=50 memo this ADR supersedes.
