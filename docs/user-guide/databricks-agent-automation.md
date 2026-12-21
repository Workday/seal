# Databricks Agent Automation — Developer Quickstart

How to wire a Databricks-deployed agent into SEAL and automate it through the
four lifecycle stages: **BUILD → VALIDATE → DEPLOY → MONITOR**. This is the
operational companion to [ADR-029](../adr/ADR-029-agent-automation-lifecycle.md);
that ADR defines the stages and endpoint bundles, this guide turns them into
runnable recipes.

> **Prefer the in-app tour?** The Navbar → **Help** page (`/help`) surfaces
> the same four stages as clickable cards with the primary UI entry point and
> automation recipe for each. Use it to pick a stage, then come back here for
> the full curl walkthrough.

> **Scope.** Databricks MLflow is the trace source. Other connectors (Langfuse,
> LangSmith, Phoenix) are ADR-023 Phase 2/3 and will extend BUILD additively;
> every other stage is source-agnostic once an import exists.

## Before you start

- SEAL reachable at `$SEAL` (e.g. `http://localhost:8004`)
- A Databricks workspace with MLflow experiments containing your agent's traces
- A Databricks connection configured in SEAL (Navbar → Models → Connections,
  or via `POST /connections/add`)
- Curl + jq, or the Python `requests` equivalent — all endpoints are v1 stable
  and frozen-shape (see `docs/automation-contract.md`)

All examples assume env vars:

```bash
export SEAL=http://localhost:8004
export EXP_ID=123456789            # Databricks MLflow experiment id
export SUITE_ID=<evaluation suite>
export RUBRIC_ID=<judge rubric>
```

> **Anchor-handle definitions:** see
> [`ci-recipes.md`](./ci-recipes.md#environment-variable-reference) for the
> canonical 12-row table defining every shared `$VAR` (`$SEAL`, `$EXP_ID`,
> `$SUITE_ID`, `$RUBRIC_ID`, `$IMPORT_ID`, `$EVAL_ID`, `$BASELINE_ID`,
> `$WATCH_ID`, etc.) used across every SEAL developer guide — the definitions
> here match that canonical table.

---

## Stage 1 — BUILD: capture what your agent is

*Goal:* get a SEAL-side representation (import + evaluation) the rest of the
pipeline can reference. One-time per agent, plus re-runs whenever you want a
fresh baseline.

**UI path:** Ground Truth → Import Traces · **Nav:** `/ground-truth?tab=import`

**Automation recipe (CI or scheduled job):**

```bash
# 1. Discover candidate traces in the last 24h
IMPORT_PAYLOAD=$(curl -s "$SEAL/traces/search" \
  -H 'Content-Type: application/json' \
  -d "{\"experiment_ids\":[\"$EXP_ID\"],\"max_results\":500,\"time_window_hours\":24}")
TRACE_IDS=$(echo "$IMPORT_PAYLOAD" | jq -r '.traces[].trace_id')

# 2. Materialize a baseline batch
IMPORT_ID=$(curl -s "$SEAL/traces/import" \
  -H 'Content-Type: application/json' \
  -d "{\"experiment_ids\":[\"$EXP_ID\"],\"trace_ids\":$(echo "$TRACE_IDS" | jq -Rs 'split("\n") | map(select(length>0))')}" \
  | jq -r '.import_id')
echo "imported: $IMPORT_ID"

# 3. Attach a dev-phase evaluation
curl -s "$SEAL/evaluation/save_evaluation" \
  -H 'Content-Type: application/json' \
  -d "{\"evaluation_name\":\"my-agent-dev\",\"suite_id\":\"$SUITE_ID\",\"lifecycle_phase\":\"development\",\"import_id\":\"$IMPORT_ID\"}"
```

**What you just produced:** one `import_id`, one development-phase evaluation.
Both are referenced by every later stage.

**Resuming:** list prior imports to avoid duplicate work.
```bash
curl -s "$SEAL/traces/imports" | jq '.[] | {import_id, imported_at, trace_count}'
```

---

## Stage 2 — VALIDATE: prove the agent passes its gates

*Goal:* produce a pass/fail signal before the change is eligible for
production. This is the PR-gate stage — chain it behind every code change
that touches the agent.

**UI paths:** Evaluation (run a scored suite) · Observability → Drift → Regression Watches (baseline compare)

**Automation recipe (PR gate, extends [ADR-024](../adr/ADR-024-ci-cd-evaluation-gates.md)):**

```bash
# 1. Judge scoring against a rubric
curl -s "$SEAL/llm-judge/score-traces" \
  -H 'Content-Type: application/json' \
  -d "{\"import_id\":\"$IMPORT_ID\",\"rubric_id\":\"$RUBRIC_ID\"}" | jq '.summary'

# 2. Faithfulness rollup for the whole import
curl -s "$SEAL/trace-imports/$IMPORT_ID/evaluate-faithfulness" \
  -H 'Content-Type: application/json' -d '{}' | jq '.overall'

# 3. Regression compare against the locked baseline — the PR gate
RESULT=$(curl -s "$SEAL/simulation/regression-baselines/compare" \
  -H 'Content-Type: application/json' \
  -d "{\"suite_id\":\"$SUITE_ID\",\"baseline_id\":\"$BASELINE_ID\",\"run_label\":\"pr-$GIT_SHA\"}")
PASS=$(echo "$RESULT" | jq -r '.overall_pass')
[ "$PASS" = "true" ] || { echo "REGRESSION — failing PR check"; exit 1; }
```

**Multi-turn agents** (tool use, long conversations) — extend VALIDATE via
`POST /simulation/mutations/generate` + `POST /simulation/dialog-runs/run`
(ADR-026). The [Simulation & Agent Testing Guide](simulation-and-agent-testing.md)
walks through it end-to-end.

**Watch-based VALIDATE** — if you have a `regression-comparisons` watch armed,
you can run it directly instead of the one-shot compare above:
```bash
curl -s "$SEAL/simulation/regression-comparisons/run" \
  -H 'Content-Type: application/json' -d "{\"watch_id\":\"$WATCH_ID\"}"
curl -s "$SEAL/simulation/regression-comparisons/summary" \
  -H 'Content-Type: application/json' -d "{\"watch_id\":\"$WATCH_ID\"}" | jq
```

---

## Stage 3 — DEPLOY: promote the evaluation, not the agent

*Goal:* atomically flip the evaluation from `development` to `production`.
**SEAL does not deploy agent binaries** — those live in Databricks. SEAL
deploys *evaluation lifecycle state* so that MONITOR-stage consumers
(dashboards, watches, alerts) start binding to the right run.

**UI path:** Evaluation → lifecycle-phase toggle on the evaluation row

**Automation recipe (one-shot on green CI):**

```bash
# 1. Find the dev-phase evaluation that just passed gates
EVAL_ID=$(curl -s "$SEAL/evaluation/get_evaluation_list?phase=development" \
  | jq -r ".[] | select(.evaluation_name==\"my-agent-dev\") | ._id")

# 2. Promote dev → prod
curl -s "$SEAL/evaluation/set_lifecycle_phase" \
  -H 'Content-Type: application/json' \
  -d "{\"evaluation_id\":\"$EVAL_ID\",\"phase\":\"production\"}"

# 3. Arm the watch that MONITOR will refresh
curl -s "$SEAL/simulation/regression-comparisons/watches/configure" \
  -H 'Content-Type: application/json' \
  -d "{\"name\":\"my-agent-prod-watch\",\"baseline_id\":\"$BASELINE_ID\",\"default_tolerance\":0.05,\"default_direction\":\"higher_is_better\"}"
```

**Rollback:** `set_lifecycle_phase` accepts `"phase":"development"` — same
endpoint, reverse direction. Idempotent.

---

## Stage 4 — MONITOR: keep the deployed agent honest

*Goal:* continuous drift / regression / red-team / alert coverage on the
production-phase evaluation. This stage runs forever; it is where scheduled
cron consumers live.

**UI path:** Observability (`/observability`) — all four tabs (Overview, Drift,
Judge Runs, Red Team) read from production-phase evaluations by default.

**Automation recipes:**

### Drift watch refresh (nightly cron)

```bash
curl -s "$SEAL/simulation/regression-comparisons/run" \
  -H 'Content-Type: application/json' -d "{\"watch_id\":\"$WATCH_ID\"}"

curl -s "$SEAL/simulation/regression-comparisons/summary" \
  -H 'Content-Type: application/json' -d "{\"watch_id\":\"$WATCH_ID\"}" \
  | jq '{passes, failures, regressions, pass_rate}'
```

### Red-team safety gate (recurring schedule)

```bash
# Option A: on-demand scan
SCAN_ID=$(curl -s "$SEAL/redteam/scan" \
  -H 'Content-Type: application/json' \
  -d "{\"target_id\":\"$CONNECTION_ID\",\"strategy_ids\":[\"prompt-injection\",\"jailbreak\"]}" \
  | jq -r '.scan_id')

# Poll until complete
while true; do
  STATUS=$(curl -s "$SEAL/redteam/scans/$SCAN_ID" | jq -r '.status')
  [ "$STATUS" = "completed" ] && break
  sleep 10
done
CRITICALS=$(curl -s "$SEAL/redteam/scans/$SCAN_ID" | jq '.critical_count')
[ "$CRITICALS" -lt 3 ] || { echo "too many criticals"; exit 1; }

# Option B: persistent schedule (created once, runs on cron inside SEAL)
curl -s "$SEAL/redteam/schedules" -X PUT \
  -H 'Content-Type: application/json' \
  -d '{"name":"weekly-redteam","cron":"0 2 * * 1","timezone":"Asia/Kolkata","active":true,"target_connection_id":"'$CONNECTION_ID'","strategy_ids":[]}'
```

### Alert drain (ops consumer)

```bash
OPEN=$(curl -s "$SEAL/monitoring/alerts/history?status=open" | jq -c '.[]')
echo "$OPEN" | while read row; do
  ID=$(echo "$row" | jq -r '.alert_id')
  curl -s "$SEAL/monitoring/alerts/$ID/acknowledge" -X POST
  # … investigate, then …
  curl -s "$SEAL/monitoring/alerts/$ID/resolve" -X POST
done
```

### Governance rollups (compliance / guardrail reporting)

```bash
curl -s "$SEAL/redteam/compliance-report" | jq
curl -s "$SEAL/redteam/guardrail-effectiveness" | jq
```

---

## Full CI/CD recipe — one PR through the whole lifecycle

Roughly what a GitHub Actions or Databricks Jobs pipeline looks like:

```yaml
# build.yml
- name: BUILD — import & attach evaluation
  run: |
    IMPORT_ID=$(curl -s $SEAL/traces/import -d '{"experiment_ids":[...]}' | jq -r .import_id)
    curl -s $SEAL/evaluation/save_evaluation \
      -d "{\"evaluation_name\":\"agent-dev-$GITHUB_SHA\",\"import_id\":\"$IMPORT_ID\",\"lifecycle_phase\":\"development\"}"

- name: VALIDATE — gate
  run: |
    curl -s $SEAL/llm-judge/score-traces -d "{\"import_id\":\"$IMPORT_ID\",\"rubric_id\":\"$RUBRIC_ID\"}"
    RESULT=$(curl -s $SEAL/simulation/regression-baselines/compare -d "{\"suite_id\":\"$SUITE_ID\",\"baseline_id\":\"$BASELINE_ID\"}")
    [ "$(echo "$RESULT" | jq -r .overall_pass)" = "true" ] || exit 1

- name: DEPLOY — promote (main branch only)
  if: github.ref == 'refs/heads/main'
  run: |
    EVAL_ID=$(curl -s "$SEAL/evaluation/get_evaluation_list?phase=development" \
      | jq -r ".[] | select(.evaluation_name==\"agent-dev-$GITHUB_SHA\") | ._id")
    curl -s $SEAL/evaluation/set_lifecycle_phase \
      -d "{\"evaluation_id\":\"$EVAL_ID\",\"phase\":\"production\"}"
```

MONITOR runs on its own schedule, not on the PR timeline — so it lives in a
separate cron workflow (Databricks Jobs, GitHub `schedule:` trigger, or any
external scheduler hitting the SEAL endpoints).

---

## Stage-free: optimization reporting

Agent-definition optimization rollups (DSPy / PromptNexus runs — see
[ADR-027](../adr/ADR-027-prompt-optimization-dspy-promptnexus.md)) are
**read-only reports** any stage can consume.

```bash
DEF_ID=<agent_definition_id>
curl -s "$SEAL/agent-definitions/$DEF_ID/optimization-runs" | jq '.[:10]'
curl -s "$SEAL/agent-definitions/$DEF_ID/best-versions" | jq
curl -s "$SEAL/agent-definitions/$DEF_ID/versions/compare?a=v3&b=v5" | jq '.prompt_diff, .metric_deltas'
```

These inform the *next* BUILD — they are the feedback loop, not a lifecycle
stage in themselves.

---

## Stability guarantees

Every endpoint in this guide carries the `@contract("v1")` marker in `app.py`
and appears in `docs/automation-contract.md`. Shape changes are additive-only
within v1; breaking changes require a 90-day deprecation window and a v2 bump.
The CI guard (`scripts/check_automation_contract.py`) fails any PR that
removes or renames a v1 endpoint without a contract update.

## Where each stage lives in the UI

| Stage | Primary UI | Secondary UI |
|---|---|---|
| BUILD | Ground Truth → Import Traces | Evaluation (evaluation row, `development` phase) |
| VALIDATE | Evaluation (run a scored suite) | Observability → Drift → Regression Watches |
| DEPLOY | Evaluation (lifecycle-phase toggle) | Models → Registry (version status, if using ABR) |
| MONITOR | Observability → Overview / Drift / Judge Runs / Red Team | Reports (read-only rollups) |

## Related docs

- [ADR-029](../adr/ADR-029-agent-automation-lifecycle.md) — lifecycle stages (normative)
- [ADR-028](../adr/ADR-028-developer-workspace-consolidation.md) — UI consolidation
- [ADR-024](../adr/ADR-024-ci-cd-evaluation-gates.md) — PR-gate patterns
- [ADR-026](../adr/ADR-026-agent-replica-simulation-intellagent.md) — multi-turn simulation
- [ADR-023](../adr/ADR-023-tracing-observability-layer.md) — trace ingest layer
- [Simulation & Agent Testing Guide](simulation-and-agent-testing.md) — multi-turn deep-dive
- [`docs/automation-contract.md`](../automation-contract.md) — v1 endpoint surface
