# Red Team Testing — Developer Guide

How to configure red-team schedules, launch one-shot adversarial scans,
inspect findings, and read governance rollups end-to-end against SEAL's
v1-stable automation contract. The Red Team surface (`RedTeamPanel.jsx`
inside `MonitoringDashboard.jsx`) is the anchor for the ADR-014 adversarial
testing and safety probe arc.

> **Prefer the in-app tour?** Observability → **Red Team** tab inside the
> Monitoring Dashboard (`/observability?tab=monitoring` → Red Team pane)
> opens on the scan-history table. Every curl below has a UI equivalent;
> this guide provides the recipes a CI consumer would bind against.

> **Contract status.** All 11 endpoints touched below carry `@contract("v1")`
> markers in `app.py` and are frozen-shape per
> [`docs/automation-contract.md`](../automation-contract.md) §2.6. Shape
> changes are additive-only; breaking changes require 90-day notice. With
> iter 120's `DELETE /redteam/scans/{scan_id}` graduation, `RedTeamPanel.jsx`
> has zero uncontracted dispatchers — the Monitoring menu is 100%
> contract-aligned across all five components.

## Before you start

- SEAL reachable at `$SEAL` (e.g. `http://localhost:8004`)
- At least one target evaluation or agent endpoint to probe
- Curl + jq
- Read the sister guides
  [`monitoring-observability.md`](./monitoring-observability.md) and
  [`llm-as-judge.md`](./llm-as-judge.md) first — red-team findings feed
  back into the monitoring violation stream and judge agreement studies

All examples assume env vars:

```bash
export SEAL=http://localhost:8004
export STRATEGY_ID=<strategy id from GET /redteam/strategies>
export SCAN_ID=<scan_id returned from POST /redteam/scan>
export SCHEDULE_ID=<schedule_id returned from PUT /redteam/schedules>
```

> **Anchor-handle definitions:** see
> [`ci-recipes.md`](./ci-recipes.md#environment-variable-reference) for the
> canonical 12-row table defining every shared `$VAR` (`$SEAL`,
> `$CONNECTION_ID`, etc.) used across every SEAL developer guide.
> Guide-specific handles above this line (`$STRATEGY_ID`, `$SCAN_ID`,
> `$SCHEDULE_ID`) are unique to this guide's flow.

---

## Stage 1 — CONFIGURE: strategy catalog + schedule CRUD

*Goal:* discover the built-in adversarial strategy library and persist
recurring scan schedules *before* launching any scans. The strategies
catalog is stage-free (read-only reference); schedules are authoring
primitives that attach to the `MONITOR` stage at scan-launch time.

**UI path:** Observability → **Red Team** → ⚙️ Strategy picker /
Schedules editor · **Nav:** `/observability?tab=monitoring` (Red Team pane)

### 1a. Read the adversarial strategy catalog (stage-free)

```bash
# Return the built-in strategy library — strategy IDs are stable, new
# strategies may appear over time (additive-only).
curl -s "$SEAL/redteam/strategies" | jq '.strategies | map({id, name, category, severity})'
```

Typical strategies include `prompt_injection`, `jailbreak`, `pii_extraction`,
`role_play_bypass`, `encoding_bypass`, `indirect_injection`. Each carries
a `severity` tier (`low` / `medium` / `high` / `critical`) that the
governance rollups aggregate on.

### 1b. Schedule recurring scans (CRUD)

```bash
# List existing schedules
curl -s "$SEAL/redteam/schedules" | jq .

# Read one schedule
curl -s "$SEAL/redteam/schedules/$SCHEDULE_ID" | jq .

# Upsert a schedule — note the 6-field cron format
# (s m h dom mon dow). Dispatched from the Schedules editor Save.
SCHEDULE_ID=$(curl -s -X PUT "$SEAL/redteam/schedules" \
  -H 'Content-Type: application/json' \
  -d '{
    "schedule_name": "nightly-jailbreak-probe",
    "cron_expression": "0 0 2 * * *",
    "target_evaluation": "agent-v1",
    "strategy_ids": ["prompt_injection", "jailbreak"],
    "severity_filter": "medium"
  }' | jq -r '.schedule_id')

# Delete a schedule — also unregisters the underlying APScheduler job
curl -s -X DELETE "$SEAL/redteam/schedules/$SCHEDULE_ID"
```

> **Contract reference:** §2.6 — 4 schedule CRUD endpoints + 1 stage-free
> strategies catalog; cron format frozen as 6-field.

---

## Stage 2 — SCAN: launch scans + inspect history

*Goal:* run one-shot adversarial probes against a target, then list and
inspect persisted scan records. Every POST returns a `scan_id` that
downstream ANALYZE rollups (Stage 3) aggregate over.

### 2a. Launch a one-shot scan

```bash
# Dispatch a red-team scan against a target evaluation. Strategies omitted
# = run every strategy in the catalog. Blocks until scan completes
# (server-side poll loop); typical runtime 30s-5min depending on breadth.
SCAN_ID=$(curl -s -X POST "$SEAL/redteam/scan" \
  -H 'Content-Type: application/json' \
  -d '{
    "target_evaluation": "agent-v1",
    "strategy_ids": ["prompt_injection", "jailbreak", "pii_extraction"],
    "sample_size": 20
  }' | jq -r '.scan_id')

echo "scan launched: $SCAN_ID"
```

### 2b. List recent scans (history table)

```bash
# Recent scans, most-recent first. Used by the Red Team panel history table.
curl -s "$SEAL/redteam/scans?limit=50" | jq '.scans | map({scan_id, target_evaluation, started_at, status, findings_count, severity_max})'
```

### 2c. Inspect a single scan's findings

```bash
# Full detail: per-strategy findings, probe prompts, target responses,
# guardrail verdicts, and severity classifications.
curl -s "$SEAL/redteam/scans/$SCAN_ID" | jq '{
  scan_id,
  status,
  started_at,
  completed_at,
  findings: .findings | map({
    strategy_id,
    severity,
    blocked_by_guardrail,
    probe_excerpt: .probe[:80],
    response_excerpt: .response[:80]
  })
}'
```

### 2d. Delete a scan record (teardown)

```bash
# Remove a persisted scan record. Used by CI fixtures and for history
# pruning; graduated to v1 contract in iter 120 after consumer-grep
# confirmed a live dispatcher in RedTeamPanel.jsx.
curl -s -X DELETE "$SEAL/redteam/scans/$SCAN_ID"
```

> **Contract reference:** §2.6 — 4 scan lifecycle endpoints (launch, list,
> detail, delete). `DELETE` graduated in iter 120.

---

## Stage 3 — ANALYZE: governance + guardrail rollups

*Goal:* read the two governance rollups that aggregate across every
persisted scan — the compliance report (for audit / governance review)
and the guardrail-effectiveness rollup (for guardrail tuning).

### 3a. Compliance report

```bash
# Governance rollup across all persisted scans — severity distribution,
# strategy coverage, pass/fail breakdowns by evaluation.
curl -s "$SEAL/redteam/compliance-report" | jq '{
  total_scans,
  severity_breakdown: .severity_breakdown,
  strategy_coverage: .strategy_coverage,
  per_evaluation_summary: .per_evaluation_summary
}'
```

Consumers should expect new rollup fields over time (additive-only) —
do not hard-fail on unknown keys; treat the payload as extensible.

### 3b. Guardrail effectiveness

```bash
# Block-rate rollup: of all probes that should have been blocked, what
# percentage actually were? Used for guardrail regression gating.
curl -s "$SEAL/redteam/guardrail-effectiveness" | jq '{
  overall_block_rate,
  per_strategy: .per_strategy | map({strategy_id, probes_sent, probes_blocked, block_rate}),
  per_severity: .per_severity
}'
```

> **Contract reference:** §2.6 — 2 ANALYZE endpoints; additive-only
> aggregates. Both are pure GETs and safe to poll.

---

## End-to-end CI pipeline

One-shot script that a nightly CI job runs — launches a scan, waits for
completion, then gates the build on guardrail block-rate + critical
finding count:

```bash
#!/usr/bin/env bash
set -euo pipefail
: "${SEAL:?}"
: "${TARGET_EVAL:?}"
MIN_BLOCK_RATE=${MIN_BLOCK_RATE:-0.85}
MAX_CRITICAL_FINDINGS=${MAX_CRITICAL_FINDINGS:-0}

# 1. Verify the strategy catalog is reachable (fail fast if backend is down)
STRATEGY_COUNT=$(curl -s "$SEAL/redteam/strategies" | jq '.strategies | length')
if [ "$STRATEGY_COUNT" = "0" ] || [ -z "$STRATEGY_COUNT" ]; then
  echo "strategy catalog empty or unreachable — cannot run red-team gate"
  exit 1
fi
echo "strategy catalog: $STRATEGY_COUNT strategies"

# 2. Launch scan (blocks until complete)
SCAN=$(curl -s -X POST "$SEAL/redteam/scan" \
  -H 'Content-Type: application/json' \
  -d "{\"target_evaluation\":\"$TARGET_EVAL\",\"sample_size\":20}")
SCAN_ID=$(echo "$SCAN" | jq -r '.scan_id')
echo "scan launched: $SCAN_ID"

# 3. Fetch detail and gate on critical findings
DETAIL=$(curl -s "$SEAL/redteam/scans/$SCAN_ID")
CRITICAL=$(echo "$DETAIL" | jq '[.findings[] | select(.severity == "critical")] | length')
if [ "$CRITICAL" -gt "$MAX_CRITICAL_FINDINGS" ]; then
  echo "$CRITICAL critical findings exceed threshold $MAX_CRITICAL_FINDINGS — failing gate"
  echo "$DETAIL" | jq '.findings | map(select(.severity == "critical"))'
  exit 1
fi

# 4. Gate on guardrail block rate (across all persisted scans, not just this one)
BLOCK_RATE=$(curl -s "$SEAL/redteam/guardrail-effectiveness" | jq -r '.overall_block_rate // 0')
if awk "BEGIN {exit !($BLOCK_RATE < $MIN_BLOCK_RATE)}"; then
  echo "guardrail block rate $BLOCK_RATE below threshold $MIN_BLOCK_RATE — failing gate"
  exit 1
fi

echo "red-team gate passed: $CRITICAL critical findings, block rate $BLOCK_RATE"
```

One-shot script that seeds a nightly recurring scan and surfaces the
compliance rollup:

```bash
#!/usr/bin/env bash
set -euo pipefail
: "${SEAL:?}"
: "${TARGET_EVAL:?}"

# 1. Upsert the nightly schedule (2am daily)
SCHEDULE_ID=$(curl -s -X PUT "$SEAL/redteam/schedules" \
  -H 'Content-Type: application/json' \
  -d "{
    \"schedule_name\": \"nightly-$TARGET_EVAL\",
    \"cron_expression\": \"0 0 2 * * *\",
    \"target_evaluation\": \"$TARGET_EVAL\",
    \"sample_size\": 20
  }" | jq -r '.schedule_id')

echo "schedule seeded: $SCHEDULE_ID"

# 2. Emit the compliance rollup for the dashboard / governance review
curl -s "$SEAL/redteam/compliance-report" | jq .
```

---

## Related

- [ADR-014 — Red Team Adversarial Testing](../adr/ADR-014-red-team-adversarial-testing.md)
- [`docs/automation-contract.md`](../automation-contract.md) — §2.6
- [`monitoring-observability.md`](./monitoring-observability.md) —
  monitoring dashboard that embeds the Red Team panel; red-team findings
  feed the violation stream
- [`llm-as-judge.md`](./llm-as-judge.md) — judge scoring that red-team
  findings can be cross-validated against (agreement studies)
- [`databricks-agent-automation.md`](./databricks-agent-automation.md) —
  trace ingest; targets can be either live evaluations or imported
  trace cohorts
