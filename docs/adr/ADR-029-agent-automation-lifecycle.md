# ADR-029 — Agent Automation Lifecycle (Databricks-scoped)

**Status:** Accepted · **Date:** 2026-05-03 · **Related:** ADR-028, ADR-024, ADR-023 · **Owner:** platform team

## Context

ADR-028 Phase 2 froze the v1 automation contract: 36 endpoints across 7 functional
groups (trace ingest, evaluation orchestration, judge scoring, regression gates,
alerts, red-team probes, agent definitions). The contract document lists them by
*backend group* — it tells operators what is stable, not what to chain when they
want to hook up their own agent.

A developer coming to SEAL today holds a concrete question: *"I have an agent
running in Databricks — how do I actually connect it, validate it, deploy it,
and keep it honest in production?"* The existing docs answer that in three
places that do not reconcile:

- `docs/automation-contract.md` — endpoint-organized, covers stability but not
  narrative.
- `docs/ddd/user-lifecycle.md` — six user journeys (human-centered, not
  automation-centered).
- `docs/research/developer-lifecycle-gap-analysis.md` — 8-stage industry
  comparison (positioning, not runbook).

The Phase 3 UX work (iters 80–94) collapsed the scattered Monitoring menu into
a four-tab Observability shell with self-describing labels and Navbar
sub-entries — the UI side of "specify why each thing exists" is done. This ADR
closes the symmetric gap on the API/automation side: **four lifecycle stages, a
named endpoint bundle per stage, and a canonical automation recipe per stage**.

Scope is explicitly limited to Databricks MLflow as the trace source, matching
ADR-028's production-push scope boundary. Non-Databricks connectors (Langfuse,
LangSmith, Phoenix) are ADR-023 Phase 2/3 and will extend this ADR additively
when they land.

## Decision

Define four agent-automation lifecycle stages and bind each to a named subset
of the v1 contract. Every new v1 endpoint must declare which stage it belongs
to; endpoints that do not fit are either internal-UI or belong in a later ADR.

```
        BUILD ──────> VALIDATE ──────> DEPLOY ──────> MONITOR
         │              │                 │              │
         v              v                 v              v
    Agent def       Judge + gate       Promote to    Drift + alerts +
    + baseline      + regression       production    red team + report
    traces          comparison         lifecycle     governance
```

The stages are **development-vs-production boundary aware**: VALIDATE can run
against a dev-phase evaluation, DEPLOY is the literal transition, MONITOR
operates on prod-phase evaluations. `lifecycle_phase` (ADR-028 iter 81) is the
axis that keeps these disjoint.

### Stage 1 — BUILD: capture what your agent is

*Who:* developer with a Databricks-deployed agent + MLflow traces.
*Goal:* get a SEAL-side representation (agent definition + baseline traces)
the rest of the pipeline can reference.

| Endpoint (v1) | Role in BUILD |
|---|---|
| `POST /traces/search` | Discover candidate experiments / filter production traces |
| `POST /traces/import` | Materialize a baseline batch in SEAL (`import_id`) |
| `GET /traces/imports` | List prior imports when resuming |
| `GET /agent-definitions/{definition_id}` | Fetch existing definition if one exists |
| `POST /evaluation/save_evaluation` | Create a dev-phase evaluation that references the import |

Canonical automation pattern (CI or scheduled job):

```
1. POST /traces/search   { experiment_ids, time_window, filter_string }
2. POST /traces/import   { trace_ids }              → import_id
3. POST /evaluation/save_evaluation { name, suite_id, lifecycle_phase: "development" }
```

### Stage 2 — VALIDATE: prove the agent passes its gates

*Who:* CI on PR, or a nightly developer job.
*Goal:* produce a pass/fail signal against a rubric + regression baseline
before the change is eligible for production.

| Endpoint (v1) | Role in VALIDATE |
|---|---|
| `POST /llm-judge/score-traces` | Score the import against a rubric |
| `POST /trace-imports/{import_id}/evaluate-faithfulness` | Faithfulness rollup over the import |
| `POST /evaluation/run_evaluation` | Run the configured evaluation |
| `POST /evaluation/get_evaluation_scores` | Fetch run scores |
| `POST /simulation/regression-baselines/compare` | Baseline delta pass/fail |
| `POST /simulation/regression-comparisons/run` | Run a configured watch |
| `POST /simulation/regression-comparisons/summary` | Aggregate pass/fail/regression totals |

Canonical automation pattern (PR gate, extends ADR-024):

```
1. POST /llm-judge/score-traces                         { import_id, rubric_id }
2. POST /trace-imports/{import_id}/evaluate-faithfulness
3. POST /simulation/regression-baselines/compare        { suite_id, baseline_id, run_label }
   → if overall_pass = false, fail the PR check
```

### Stage 3 — DEPLOY: promote the evaluation, not the agent

*Who:* release engineer or automated promotion on green CI.
*Goal:* atomically flip an evaluation from `development` to `production` so
MONITOR-stage consumers (dashboards, watches, alerts) start binding to it.

| Endpoint (v1) | Role in DEPLOY |
|---|---|
| `GET /evaluation/get_evaluation_list?phase=development` | List dev-phase candidates |
| `POST /evaluation/set_lifecycle_phase` | Promote `development` → `production` |
| `POST /simulation/regression-comparisons/watches/configure` | Arm the watch that MONITOR will use |

SEAL deploys *evaluation lifecycle state*, not agent binaries — the agent
itself lives in Databricks. The one-shot automation is:

```
1. GET  /evaluation/get_evaluation_list?phase=development
2. POST /evaluation/set_lifecycle_phase { evaluation_id, phase: "production" }
3. POST /simulation/regression-comparisons/watches/configure { name, baseline_id, default_tolerance }
```

### Stage 4 — MONITOR: keep the deployed agent honest

*Who:* long-running schedulers, pagerduty-style consumers, operators.
*Goal:* continuous drift / regression / red-team / alert coverage on
production-phase evaluations.

| Endpoint (v1) | Role in MONITOR |
|---|---|
| `POST /simulation/regression-comparisons/run` | Refresh a watch's comparisons |
| `POST /simulation/regression-comparisons/summary` | Rollup for dashboards |
| `POST /simulation/regression-comparisons/watches/list` | Enumerate watches (suite/status/tag filters) |
| `GET /monitoring/alerts/history` | Pull alert events |
| `POST /monitoring/alerts/{alert_id}/acknowledge` | Operator ack |
| `POST /monitoring/alerts/{alert_id}/resolve` | Operator resolve |
| `POST /redteam/scan` | One-shot adversarial scan |
| `GET /redteam/scans/{scan_id}` | Fetch scan results |
| `PUT /redteam/schedules` | Create / update recurring red-team scan |
| `GET /redteam/schedules`, `GET /redteam/schedules/{id}`, `DELETE /redteam/schedules/{id}` | Schedule management |
| `GET /redteam/compliance-report` | Governance rollup across persisted scans |
| `GET /redteam/guardrail-effectiveness` | Guardrail block-rate rollup |

Canonical automation patterns:

```
# Drift-watch refresh (nightly cron)
POST /simulation/regression-comparisons/run       { watch_id }
POST /simulation/regression-comparisons/summary   { watch_id }

# Safety gate (post-deploy)
POST /redteam/scan                                { target_id, strategy_ids }
GET  /redteam/scans/{scan_id}                     → poll until complete
  → fail if critical > threshold

# Alert drain (ops consumer)
GET  /monitoring/alerts/history?status=open
POST /monitoring/alerts/{alert_id}/acknowledge
POST /monitoring/alerts/{alert_id}/resolve
```

### Stage-free: optimization reporting

Agent-definition optimization rollups (`GET /agent-definitions/{id}/optimization-runs`,
`/best-versions`, `/versions/compare`) are **read-only reports** that any stage
can consume. They are listed in the v1 contract but do not pin to a single
lifecycle stage — they are the feedback loop that informs the *next* BUILD.

## Mapping to the 8-stage industry lifecycle

Per `docs/research/developer-lifecycle-gap-analysis.md`, SEAL's four automation
stages cover industry stages 2–7. Stages 1 (authoring) and 8 (continuous
improvement beyond what optimization rollups give) are intentionally out of
scope: SEAL is an evaluation platform, not a prompt playground or training
loop orchestrator. Prompt authoring happens in PromptNexus / IDEs
(ADR-027); continuous retraining happens in Databricks itself.

| Industry stage | SEAL automation stage |
|---|---|
| 1. Design & prototyping | *Out of scope* (PromptNexus) |
| 2. Ground truth / test data | BUILD |
| 3. Automated evaluation | VALIDATE |
| 4. Multi-turn / agentic testing | VALIDATE (via `/simulation/*`, ADR-026) |
| 5. Human-in-the-loop | BUILD (SME review) |
| 6. Regression / CI/CD | VALIDATE + DEPLOY |
| 7. Production monitoring | MONITOR |
| 8. Continuous improvement | *Out of scope* (optimization rollups only) |

## Governance

1. **New v1 endpoints must declare a lifecycle stage** in their PR description
   and in `docs/automation-contract.md` alongside the `@contract("v1")` marker.
   Endpoints that do not fit BUILD/VALIDATE/DEPLOY/MONITOR are either
   internal-UI or belong to a new stage defined in a follow-up ADR.
2. **Stage mappings are additive.** A new v1 endpoint may appear in more than
   one stage (e.g., regression-summary is legitimately used by both VALIDATE
   and MONITOR). Stage removal for an existing endpoint requires a v2 bump.
3. **Databricks-only scope.** This ADR assumes trace ingest is via
   Databricks MLflow. When ADR-023 Phase 2/3 connectors land (Langfuse,
   LangSmith, Phoenix), the BUILD-stage endpoint list will be extended
   additively — no stage restructuring required.
4. **`lifecycle_phase` is the dev/prod axis.** BUILD creates
   `lifecycle_phase="development"` evaluations by default; DEPLOY is the
   literal transition; MONITOR filters on `phase="production"`. The phase
   filter (`GET /evaluation/get_evaluation_list?phase=`) is the single
   machine-checkable source of truth.

## Consequences

### Positive

- **Single narrative from the developer's side.** The question "how do I
  connect my Databricks agent to SEAL" has a four-stage, endpoint-annotated
  answer instead of three discontinuous documents.
- **Automation-contract stability gets a *why*.** Stage tagging explains
  *why* 36 endpoints are v1 — each one serves a named stage of the
  automation narrative. Contract and lifecycle co-evolve.
- **Phase 4 / Phase 5 can be scoped by stage.** A future Simulation Lab menu
  (ADR-028 Phase 4) fits cleanly under VALIDATE. An Agent-as-primary-object
  refactor (ADR-028 Phase 5) fits cleanly under BUILD.

### Negative

- **Documentation drift risk.** The stage→endpoint mapping must stay in sync
  with `docs/automation-contract.md`. Mitigation: the existing
  `scripts/check_automation_contract.py` CI guard already fails on endpoint
  drift; extending it to also fail on missing stage tags is a small follow-up.
- **Stage boundaries are advisory, not enforced.** A developer can absolutely
  call `POST /traces/import` inside a MONITOR-stage job — the stages describe
  intent, not runtime constraints. We accept this: enforcement would be
  overreach for an evaluation platform.

### Neutral

- **No code changes.** This ADR documents an existing contract; no endpoint
  rename, no schema migration, no UI change.
- **Scope is Databricks.** Other trace sources remain future work.

## Related

- ADR-028 — Developer-centric workspace consolidation (parent; Phase 2 published the automation contract)
- ADR-024 — CI/CD evaluation gates (primary VALIDATE consumer)
- ADR-023 — Tracing / observability layer (Databricks trace source; Phase 2/3 extends BUILD)
- ADR-026 — Agent-replica simulation / IntellAgent (VALIDATE extension for multi-turn)
- ADR-027 — Prompt optimization via DSPy / PromptNexus (stage-free optimization rollups)
- `docs/automation-contract.md` — endpoint-organized v1 surface
- `docs/ddd/user-lifecycle.md` — human-centered user journeys
- `docs/research/developer-lifecycle-gap-analysis.md` — industry-comparison input
- `docs/user-guide/databricks-agent-automation.md` — runnable quickstart with per-stage `curl` recipes (operational companion to this ADR)
