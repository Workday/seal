# Quality & Coverage Gates — Developer Guide

How to configure quality thresholds + coverage thresholds, run quality
assessments, gate-check ground-truth sets, read per-dimension + heatmap
rollups, and close gaps with targeted regeneration — end-to-end against
SEAL's v1-stable automation contract. The Quality & Coverage surface
(`QualityCoveragePanel.jsx` embedded in `Review.jsx`) is the anchor for
the paired ADR-004 quality-subsystem and ADR-005 coverage-subsystem
lifecycles.

> **Prefer the in-app tour?** Ground Truth → **Review** tab → Quality &
> Coverage panel opens on the aggregate quality + coverage rollup.
> Every curl below has a UI equivalent; this guide provides the recipes
> a PR-gate CI consumer would bind against.

> **Contract status.** All 13 endpoints touched below carry
> `@contract("v1")` markers in `app.py` and are frozen-shape per
> [`docs/automation-contract.md`](../automation-contract.md) §2.12 (7
> quality endpoints) + §2.13 (6 coverage endpoints). Shape changes are
> additive-only; breaking changes require 90-day notice. Both subsystems
> are contract-exhausted — every live dispatcher in
> `QualityCoveragePanel.jsx` is v1-tagged.

## Before you start

- SEAL reachable at `$SEAL` (e.g. `http://localhost:8004`)
- A question set that has already been authored (see
  [`ground-truth-workspace.md`](./ground-truth-workspace.md) for the
  authoring flow)
- Curl + jq

All examples assume env vars:

```bash
export SEAL=http://localhost:8004
export QSET_ID=<question_set_id — the stable key both subsystems key on>
```

> **Anchor-handle definitions:** see
> [`ci-recipes.md`](./ci-recipes.md#environment-variable-reference) for the
> canonical 12-row table defining every shared `$VAR` (`$SEAL`, `$QSET_ID`,
> `$SUITE_ID`, etc.) used across every SEAL developer guide — the definitions
> here match that canonical table.

---

## Stage 1 — CONFIGURE: thresholds for both subsystems

*Goal:* persist the caller's per-dimension quality thresholds and
per-chunk coverage threshold *before* running gate checks, so the gate
verdict + gap list are computed against the caller's policy rather than
server defaults. Both are pure configuration-writes (stage-free) — they
do not produce authoring artifacts or gate decisions by themselves.

**UI path:** Ground Truth → **Review** → Quality & Coverage panel →
⚙️ Threshold editor · **Nav:** `/ground-truth?tab=review` → open a set

### 1a. Quality thresholds (per-dimension)

```bash
# Persist per-dimension quality thresholds — grammar, coverage,
# toxicity, bias. Dispatched from QualityCoveragePanel.jsx threshold form.
curl -s -X POST "$SEAL/quality/configure_thresholds" \
  -H 'Content-Type: application/json' \
  -d '{
    "grammar_threshold": 0.85,
    "coverage_threshold": 0.8,
    "toxicity_threshold": 0.1,
    "bias_threshold": 0.15
  }' | jq .
```

### 1b. Coverage threshold (per-chunk)

```bash
# Read the persisted coverage threshold + metric.
curl -s "$SEAL/coverage/threshold_config" | jq .

# Persist a new coverage threshold + distance-metric choice.
# metric: "cosine" | "l2" | "dot" per ADR-005.
curl -s -X POST "$SEAL/coverage/configure_threshold" \
  -H 'Content-Type: application/json' \
  -d '{"threshold": 0.75, "metric": "cosine"}' | jq .
```

> **Contract reference:** §2.12 + §2.13 — 3 stage-free config endpoints
> (1 quality write + 1 coverage read + 1 coverage write); per the
> iter-128 BUILD-vs-stage-free distinction, configuration writes are
> stage-free because they don't mutate the authoring artifact graph.

---

## Stage 2 — VALIDATE: assess + gate check

*Goal:* compute quality scores over the Q/A set and run the pass/fail
gate. This is the canonical PR-gate pair — a CI job wraps around these
two calls to emit a build-pass-or-fail signal.

### 2a. Assess the set (produce scores)

```bash
# Compute toxicity + bias scores for every Q/A pair and persist them
# into the question set. BUILD stage because it mutates authoring
# state by writing scores onto Q/A rows.
curl -s -X POST "$SEAL/quality/assess" \
  -H 'Content-Type: application/json' \
  -d '{
    "question_set_id": "'"$QSET_ID"'",
    "questions": ["How do I get a refund?"],
    "contexts": ["Refund policy: 5 business days."]
  }' | jq '{status, question_set_id, assessed_count, scores_stored}'
```

### 2b. Run the gate check (pass/fail decision)

```bash
# Gate-check the set against the configured (Stage 1a) thresholds. If
# `thresholds` is omitted, uses the persisted configuration. Returns
# the PR-gate pass/fail verdict + per-question failure details so the
# CI job can emit a targeted regeneration loop.
curl -s -X POST "$SEAL/quality/gate_check" \
  -H 'Content-Type: application/json' \
  -d '{"question_set_id": "'"$QSET_ID"'"}' | jq '{
    total,
    passed,
    failed,
    failed_details: .failed_details | map({question_id, reasons})
  }'
```

> **Contract reference:** §2.12 — one BUILD (authoring side-effect) +
> one VALIDATE (readback-of-decision); pairs directly with
> iter-124's `/suite/get_evaluation_scores` VALIDATE precedent.

---

## Stage 3 — MONITOR: dashboards + heatmaps + trends

*Goal:* read the persisted rollups that feed the dashboard — all five
endpoints are pure GETs and safe to poll. A dashboard binds every one
of these on mount.

### 3a. Quality rollups

```bash
# Per-question breakdown across all quality dimensions.
curl -s "$SEAL/quality/report/$QSET_ID" | jq '{
  question_set_id,
  total_questions,
  dimension_breakdown
}'

# Single aggregate score (hero stat for dashboard cards).
curl -s "$SEAL/quality/aggregate/$QSET_ID" | jq .

# Time-series — quality drift over the set's lifetime.
curl -s "$SEAL/quality/trends/$QSET_ID?time_range=30" | jq '{
  question_set_id,
  trends: .trends | map({timestamp, aggregate_score})
}'
```

### 3b. Coverage rollups

```bash
# Per-chunk coverage scores + aggregate against the user's corpus.
curl -s "$SEAL/coverage/report/$QSET_ID" | jq .

# Heatmap-ready grid (per-chunk × per-dimension).
curl -s "$SEAL/coverage/heatmap/$QSET_ID?metric=cosine" | jq .

# Gap list — corpus chunks below the configured threshold.
curl -s "$SEAL/coverage/gaps/$QSET_ID" | jq '{
  threshold,
  gap_count: .missed_chunks | length,
  missed_chunks: .missed_chunks | map({chunk_id, coverage_score}) | .[:10]
}'
```

> **Contract reference:** §2.12 + §2.13 — 6 MONITOR readback endpoints
> (3 quality + 3 coverage); additive-only aggregates, new rollup fields
> may be added over time.

---

## Stage 4 — REMEDIATE: close gaps via regeneration

*Goal:* take action on the VALIDATE verdict (Stage 2b) and on the
coverage gaps (Stage 3b) by triggering targeted regeneration flows.
Both endpoints are BUILD — they mutate authoring state.

### 4a. Quality — regenerate failed questions

```bash
# Mark low-quality Q/A pairs for regeneration. Feed the failed_details
# from gate_check (Stage 2b) to target only the pairs that failed
# rather than regenerating the whole set.
FAILED_IDS=$(curl -s -X POST "$SEAL/quality/gate_check" \
  -H 'Content-Type: application/json' \
  -d '{"question_set_id": "'"$QSET_ID"'"}' \
  | jq -r '.failed_details | map(.question_id) | @json')

curl -s -X POST "$SEAL/quality/trigger_regeneration" \
  -H 'Content-Type: application/json' \
  -d "{
    \"question_set_id\": \"$QSET_ID\",
    \"low_quality_ids\": $FAILED_IDS
  }" | jq .
```

### 4b. Coverage — regenerate low-coverage chunks

```bash
# Queue regeneration for chunks below the coverage threshold. Pair
# with the /coverage/gaps readback (Stage 3b) on refresh to confirm
# gap closure.
curl -s -X POST "$SEAL/coverage/regenerate/$QSET_ID" \
  -H 'Content-Type: application/json' \
  -d '{"threshold": 0.75, "metric": "cosine"}' | jq '{
    status,
    num_chunks_flagged,
    message
  }'

# Verify gap closure
curl -s "$SEAL/coverage/gaps/$QSET_ID" | jq '{
  gap_count: .missed_chunks | length
}'
```

> **Contract reference:** §2.12 + §2.13 — 2 BUILD remediation endpoints.
> Both complete the "assess → gate → remediate" loop that a CI
> consumer binds as a frozen lifecycle.

---

## End-to-end PR-gate pipeline

One-shot script that a CI job runs on every PR that touches the
ground-truth set — configures thresholds, assesses, gate-checks, and
fails the PR if the gate fails OR if coverage has too many gaps:

```bash
#!/usr/bin/env bash
set -euo pipefail
: "${SEAL:?}"
: "${QSET_ID:?}"
MAX_GAPS=${MAX_GAPS:-5}
AUTO_REMEDIATE=${AUTO_REMEDIATE:-false}

# 1. Pre-check: verify the question set exists via the aggregate readback
AGG=$(curl -s "$SEAL/quality/aggregate/$QSET_ID")
if [ -z "$AGG" ] || [ "$AGG" = "null" ]; then
  echo "question set $QSET_ID not reachable — cannot gate"
  exit 1
fi

# 2. Persist the CI-enforced thresholds (idempotent config writes)
curl -s -X POST "$SEAL/quality/configure_thresholds" \
  -H 'Content-Type: application/json' \
  -d '{"grammar_threshold":0.85,"coverage_threshold":0.8,"toxicity_threshold":0.1,"bias_threshold":0.15}' \
  > /dev/null
curl -s -X POST "$SEAL/coverage/configure_threshold" \
  -H 'Content-Type: application/json' \
  -d '{"threshold":0.75,"metric":"cosine"}' > /dev/null

# 3. Assess (BUILD) — ensure toxicity/bias scores are fresh
curl -s -X POST "$SEAL/quality/assess" \
  -H 'Content-Type: application/json' \
  -d "{\"question_set_id\":\"$QSET_ID\"}" > /dev/null

# 4. Gate check (VALIDATE) — the pass/fail signal
GATE=$(curl -s -X POST "$SEAL/quality/gate_check" \
  -H 'Content-Type: application/json' \
  -d "{\"question_set_id\":\"$QSET_ID\"}")
FAILED=$(echo "$GATE" | jq -r '.failed // 0')
TOTAL=$(echo "$GATE" | jq -r '.total // 0')

# 5. Coverage gap check (MONITOR)
GAPS=$(curl -s "$SEAL/coverage/gaps/$QSET_ID" | jq '.missed_chunks | length')

echo "quality: $FAILED/$TOTAL failed · coverage: $GAPS gaps"

if [ "$FAILED" -gt 0 ] || [ "$GAPS" -gt "$MAX_GAPS" ]; then
  if [ "$AUTO_REMEDIATE" = "true" ]; then
    echo "remediation mode — queueing regeneration instead of failing"
    FAILED_IDS=$(echo "$GATE" | jq -r '.failed_details | map(.question_id) | @json')
    curl -s -X POST "$SEAL/quality/trigger_regeneration" \
      -H 'Content-Type: application/json' \
      -d "{\"question_set_id\":\"$QSET_ID\",\"low_quality_ids\":$FAILED_IDS}" > /dev/null
    curl -s -X POST "$SEAL/coverage/regenerate/$QSET_ID" \
      -H 'Content-Type: application/json' \
      -d '{"threshold":0.75,"metric":"cosine"}' > /dev/null
    echo "remediation queued — re-run gate in a follow-up CI job"
    exit 0
  fi
  echo "PR-gate failed: $FAILED quality failures, $GAPS coverage gaps"
  echo "$GATE" | jq '.failed_details | .[:5]'
  exit 1
fi

echo "PR-gate passed: 0 failures, $GAPS gaps (≤ $MAX_GAPS)"
```

---

## Related

- [ADR-004 — Quality Subsystem Metrics Framework](../adr/ADR-004-quality-subsystem-metrics-framework.md)
- [ADR-005 — Coverage Check System + Distance Metrics](../adr/ADR-005-coverage-check-system-distance-metrics.md)
- [`docs/automation-contract.md`](../automation-contract.md) —
  §2.12 (quality) + §2.13 (coverage)
- [`ground-truth-workspace.md`](./ground-truth-workspace.md) — question
  set authoring that feeds this gate chain
- [`llm-as-judge.md`](./llm-as-judge.md) — judge scoring that can
  complement quality assessment
- [`monitoring-observability.md`](./monitoring-observability.md) —
  production-phase drift detection on the same dimensions
