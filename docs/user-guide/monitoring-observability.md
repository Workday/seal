# Monitoring & Observability — Developer Guide

How to configure drift thresholds + alert policies, read monitoring
rollups (dashboard, drift, violations, compare, SLA, health, corpus
changes), and respond to alerts (acknowledge, resolve, escalate) end-to-end
against SEAL's v1-stable automation contract. The Monitoring surface
(`MonitoringDashboard.jsx` + `TraceBrowser.jsx` + `RegressionWatches.jsx` +
`JudgeDashboard.jsx` + `RedTeamPanel.jsx`) is the anchor for the ADR-023
tracing / observability arc and the ADR-012 alert-policy arc.

> **Prefer the in-app tour?** Observability → **Monitoring Dashboard**
> (`/observability?tab=monitoring`) opens on the per-evaluation rollup.
> Every curl below has a UI equivalent; this guide provides the recipes a
> CI consumer would bind against.

> **Contract status.** All 17 endpoints touched below carry `@contract("v1")`
> markers in `app.py` and are frozen-shape per
> [`docs/automation-contract.md`](../automation-contract.md) §2.5. Shape
> changes are additive-only; breaking changes require 90-day notice. Iter
> 140's four-endpoint cluster closed out §2.5 — every `/monitoring/*`
> endpoint in the backend is either v1-contracted or absent.

## Before you start

- SEAL reachable at `$SEAL` (e.g. `http://localhost:8004`)
- An evaluation that has already run at least once (monitoring needs history)
- Curl + jq
- Read the sister guides
  [`databricks-agent-automation.md`](./databricks-agent-automation.md) and
  [`simulation-and-agent-testing.md`](./simulation-and-agent-testing.md)
  first if you haven't — monitoring is the downstream consumer of every
  evaluation / regression flow documented in those guides

All examples assume env vars:

```bash
export SEAL=http://localhost:8004
export EVAL_NAME=<evaluation_name — the stable key monitoring rollups key on>
export ALERT_ID=<alert_id from /monitoring/alerts/history>
```

> **Anchor-handle definitions:** see
> [`ci-recipes.md`](./ci-recipes.md#environment-variable-reference) for the
> canonical 12-row table defining every shared `$VAR` (`$SEAL`, `$EVAL_ID`,
> `$WATCH_ID`, `$BASELINE_ID`, etc.) used across every SEAL developer guide.
> Guide-specific handles above this line (`$EVAL_NAME`, `$ALERT_ID`) are
> unique to this guide's flow.

---

## Stage 1 — CONFIGURE: drift thresholds + alert policies

*Goal:* persist the caller's drift-detection config and the monitoring
policy set *before* batch observation begins, so every downstream drift /
violation read uses the authored configuration rather than defaults. These
are stage-free authoring primitives that attach to the `MONITOR` stage at
consumption time.

**UI path:** Observability → **Monitoring Dashboard** → ⚙️ Threshold /
Policies editor · **Nav:** `/observability?tab=monitoring`

### 1a. Drift threshold config (per-user)

```bash
# Read the caller's persisted drift threshold (defaults to z_threshold=2.0,
# window_size=5 if never saved).
curl -s "$SEAL/monitoring/drift_threshold" | jq .

# Persist a stricter threshold. Dispatched from MonitoringDashboard.jsx
# Threshold editor's Save button.
curl -s -X POST "$SEAL/monitoring/drift_threshold" \
  -H 'Content-Type: application/json' \
  -d '{"z_threshold": 1.5, "window_size": 10}' | jq .
```

### 1b. Monitoring policies (alert rules)

```bash
# Read all configured policies.
curl -s "$SEAL/monitoring/policies" | jq .

# Write / update the full policy set. The backend upserts the full array;
# omitting a policy removes it. Dispatched from the Policies editor Save.
curl -s -X POST "$SEAL/monitoring/policies" \
  -H 'Content-Type: application/json' \
  -d '{
    "policies": [
      {
        "metric_name": "faithfulness",
        "min_threshold": 0.8,
        "alert_channels": ["log", "webhook"],
        "severity": "high"
      },
      {
        "metric_name": "answer_relevance",
        "min_threshold": 0.75,
        "alert_channels": ["log"],
        "severity": "medium"
      }
    ]
  }' | jq .
```

> **Contract reference:** §2.5 — 2 GET + 2 POST pairs; both move as a unit
> so the authoring surface stays stable.

---

## Stage 2 — OBSERVE: rollups + drift + compare + health

*Goal:* read the monitoring state without side-effects — these are the
endpoints a dashboard (or CI job) polls to decide whether anything needs
attention. All are pure GETs.

### 2a. Per-evaluation dashboard rollup

```bash
# The aggregated rollup MonitoringDashboard.jsx binds on mount — combines
# scorecards + drift summary + violation counts into one payload.
curl -s "$SEAL/monitoring/dashboard/$EVAL_NAME" | jq .
```

### 2b. Drift detection (standalone)

```bash
# Per-evaluation drift detection against historical baseline. `z_threshold`
# falls back to the user's persisted config (Stage 1a) when omitted.
curl -s "$SEAL/monitoring/drift/$EVAL_NAME?window_size=5" | jq .

# One-shot override: override the saved threshold for an ad-hoc query.
curl -s "$SEAL/monitoring/drift/$EVAL_NAME?window_size=10&z_threshold=1.5" | jq .
```

### 2c. Side-by-side comparison of two evaluations

```bash
# Compare two evaluation runs — used for release-readiness A/B checks.
curl -s "$SEAL/monitoring/compare?eval_name_1=agent-v1&eval_name_2=agent-v2" | jq .
```

### 2d. Policy violations (time-windowed)

```bash
# Recent violations in the last N hours. Filter by severity to triage.
curl -s "$SEAL/monitoring/violations?time_range=24&severity=high" | jq '{count, violations: .violations | map({policy, evaluation, severity, timestamp})}'
```

### 2e. SLA compliance rollup

```bash
# TTA / TTR / status-breakdown across alerts in the last week (default).
curl -s "$SEAL/monitoring/sla?time_range=168" | jq .
```

### 2f. Monitoring subsystem health

```bash
# Snapshot of the monitoring worker (scheduler state, alert counts,
# last-alert marker). A CI job's "can we trust monitoring to page us?"
# pre-check binds here.
curl -s "$SEAL/monitoring/health" | jq '{scheduler, alert_counts, last_alert}'
```

### 2g. Corpus changes (stale-ground-truth detection — read-only)

```bash
# Scan collections for stale ground truth WITHOUT raising alerts.
# Used by dashboard preview; the POST counterpart (Stage 3f) raises alerts.
curl -s "$SEAL/monitoring/corpus-changes?include_fresh=false" | jq '.collections | map({collection_id, status, staleness_days})'
```

> **Contract reference:** §2.5 — 7 read-side GETs, all additive-only;
> new rollup fields may be added over time without a contract bump.

---

## Stage 3 — RESPOND: alerts lifecycle + escalation + corpus scan

*Goal:* act on what the observe stage surfaced — acknowledge, resolve,
escalate, or kick off a fresh corpus scan that raises alerts.

### 3a. Alert history (read)

```bash
# List recent alert events. Filter by alert_type, severity, status, or
# evaluation_name. Used by the Alerts table inside MonitoringDashboard.jsx.
curl -s "$SEAL/monitoring/alerts/history?time_range=24&severity=high&status=open&limit=50" | jq '.alerts | map({alert_id, alert_type, severity, status, triggered_at})'
```

### 3b. Test alert (verify channels)

```bash
# Dispatch a synthetic alert through the configured channels without
# needing a real violation. Use in CI to verify webhook wiring.
curl -s -X POST "$SEAL/monitoring/alerts/test" \
  -H 'Content-Type: application/json' \
  -d '{
    "alert_type": "ci-webhook-check",
    "message": "CI channel verification ping",
    "channels": ["log", "webhook"],
    "webhook_url": "https://hooks.example.com/test"
  }' | jq .
```

### 3c. Acknowledge an alert

```bash
# Mark an alert as acknowledged — stops further escalation, keeps status open.
curl -s -X POST "$SEAL/monitoring/alerts/$ALERT_ID/acknowledge" \
  -H 'Content-Type: application/json' \
  -d '{"notes": "On-call investigating — ticket PLAT-4721"}' | jq '{status, alert: {alert_id, status, acknowledged_at, notes}}'
```

### 3d. Resolve an alert

```bash
# Mark an alert as resolved — terminal state.
curl -s -X POST "$SEAL/monitoring/alerts/$ALERT_ID/resolve" \
  -H 'Content-Type: application/json' \
  -d '{"notes": "Fixed via hotfix deploy 8a2b7c"}' | jq '{status, alert: {alert_id, status, resolved_at, notes}}'
```

### 3e. Bulk-escalate stale alerts

```bash
# Escalate stale open alerts per their policy thresholds. No body —
# dispatched from the MonitoringDashboard.jsx "Escalate stale" button.
curl -s -X POST "$SEAL/monitoring/alerts/escalate" \
  -H 'Content-Type: application/json' | jq '{escalated_count, skipped_count, details}'
```

### 3f. Raise corpus-change alerts

```bash
# Run the corpus scan AND raise `ground_truth_stale` alerts (respecting
# per-collection cooldown to avoid alert spam). The paired read-only
# variant in Stage 2g is safe to call anytime; this one has side-effects.
curl -s -X POST "$SEAL/monitoring/corpus-changes/scan" \
  -H 'Content-Type: application/json' \
  -d '{"cooldown_minutes": 60}' | jq '{scanned_count, stale_count, alerts_raised}'
```

> **Contract reference:** §2.5 — 6 write actions; separate from the read
> surface by design so CI consumers cannot accidentally mutate alert state
> while polling dashboards. The GET/POST split on `/corpus-changes` is NOT
> interchangeable: the GET is a display preview, the POST is an
> observability action that raises alerts.

---

## End-to-end CI pipeline

One-shot script that a nightly CI job runs — reads health, polls for
unacknowledged high-severity alerts, and fails the job if any are open
longer than the SLA threshold:

```bash
#!/usr/bin/env bash
set -euo pipefail
: "${SEAL:?}"
SLA_MAX_AGE_MINUTES=${SLA_MAX_AGE_MINUTES:-30}

# 1. Gate on monitoring subsystem health — if the scheduler isn't healthy,
#    absence of alerts is uninformative.
HEALTH=$(curl -s "$SEAL/monitoring/health")
SCHED_STATE=$(echo "$HEALTH" | jq -r '.scheduler.state // "unknown"')
if [ "$SCHED_STATE" != "running" ]; then
  echo "monitoring subsystem unhealthy (scheduler=$SCHED_STATE) — cannot gate"
  exit 1
fi

# 2. Pull recent high-severity open alerts.
ALERTS=$(curl -s "$SEAL/monitoring/alerts/history?time_range=24&severity=high&status=open&limit=100")
OPEN_COUNT=$(echo "$ALERTS" | jq -r '.count // 0')

if [ "$OPEN_COUNT" = "0" ]; then
  echo "no open high-severity alerts — pass"
  exit 0
fi

# 3. Any alert older than SLA_MAX_AGE_MINUTES fails the gate.
NOW=$(date -u +%s)
STALE=$(echo "$ALERTS" | jq --argjson now "$NOW" --argjson max_age "$((SLA_MAX_AGE_MINUTES * 60))" \
  '[.alerts[] | select((($now - (.triggered_at | fromdateiso8601))) > $max_age) | {alert_id, alert_type, triggered_at}]')
STALE_COUNT=$(echo "$STALE" | jq 'length')

if [ "$STALE_COUNT" -gt 0 ]; then
  echo "$STALE_COUNT high-severity alerts older than ${SLA_MAX_AGE_MINUTES}m — failing gate:"
  echo "$STALE" | jq .
  exit 1
fi

echo "$OPEN_COUNT high-severity alerts open but none stale — pass"
```

One-shot script that runs a nightly corpus-freshness check and raises
`ground_truth_stale` alerts if collections have drifted:

```bash
#!/usr/bin/env bash
set -euo pipefail
: "${SEAL:?}"

# 1. Pre-check: what would the scan find without raising alerts?
PREVIEW=$(curl -s "$SEAL/monitoring/corpus-changes?include_fresh=false")
STALE=$(echo "$PREVIEW" | jq '.collections | map(select(.status != "fresh")) | length')
echo "preview found $STALE stale collections"

# 2. Now run the real scan that raises alerts.
RESULT=$(curl -s -X POST "$SEAL/monitoring/corpus-changes/scan" \
  -H 'Content-Type: application/json' \
  -d '{"cooldown_minutes": 60}')

RAISED=$(echo "$RESULT" | jq -r '.alerts_raised // 0')
echo "scan raised $RAISED new alerts (cooldown-suppressed the rest)"
```

---

## Related

- [ADR-023 — Tracing & Observability Layer](../adr/ADR-023-tracing-observability-layer.md)
- [ADR-012 — Continuous Monitoring & Policy-Violation Alerts](../adr/ADR-012-continuous-monitoring-policy-violation-alerts.md)
- [ADR-007 — Reporting, Monitoring & Drift Detection](../adr/ADR-007-reporting-monitoring-drift-detection.md)
- [`docs/automation-contract.md`](../automation-contract.md) — §2.5
- [`databricks-agent-automation.md`](./databricks-agent-automation.md) —
  trace ingest that feeds drift + violation rollups
- [`simulation-and-agent-testing.md`](./simulation-and-agent-testing.md) —
  regression-watch baselines that drive drift comparisons
- [`llm-as-judge.md`](./llm-as-judge.md) — judge scores that feed the
  faithfulness / groundedness policies in Stage 1b
