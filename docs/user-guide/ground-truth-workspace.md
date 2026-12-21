# Ground Truth Workspace — Developer Guide

How to author, score, gate, and publish ground-truth question sets end-to-end
against SEAL's v1-stable automation contract. The Ground Truth workspace
(`Review.jsx` + `ExcelSheet.jsx` + `QualityCoveragePanel.jsx`) is the anchor
surface for ADR-002 (ground-truth lifecycle), ADR-004 (quality gates), and
ADR-005 (coverage gates).

> **Prefer the in-app tour?** The Navbar → **Ground Truth** page (`/ground-truth`)
> opens directly on the Collections tab. Every action documented below has a
> UI equivalent; this guide provides the curl recipes a CI consumer would
> bind against.

> **Contract status.** All 27 endpoints touched below carry `@contract("v1")`
> markers in `app.py` and are frozen-shape per
> [`docs/automation-contract.md`](../automation-contract.md) §§2.12–2.15.
> Shape changes are additive-only; breaking changes require 90-day notice.

## Before you start

- SEAL reachable at `$SEAL` (e.g. `http://localhost:8004`)
- A document collection or bulk-uploaded CSV in mind
- Curl + jq
- Read the sister guide
  [`databricks-agent-automation.md`](./databricks-agent-automation.md) first if
  you haven't — this guide assumes familiarity with the BUILD → VALIDATE →
  DEPLOY → MONITOR lifecycle

All examples assume env vars:

```bash
export SEAL=http://localhost:8004
export COLLECTION_ID=<document collection>
export QSET_ID=<question set produced from a collection>
```

> **Anchor-handle definitions:** see
> [`ci-recipes.md`](./ci-recipes.md#environment-variable-reference) for the
> canonical 12-row table defining every shared `$VAR` (`$SEAL`,
> `$COLLECTION_ID`, `$QSET_ID`, etc.) used across every SEAL developer guide
> — the definitions here match that canonical table.

---

## Stage 1 — BUILD: author the question set

*Goal:* produce a persisted `question_set_id` you can score, gate, and
publish downstream.

**UI path:** Ground Truth → Collections → **+ New Collection** · **Nav:**
`/ground-truth?tab=collections`

**Path A — from documents (PDF / DOCX / TXT):**

```bash
# 1. Create or extend a document collection
curl -s "$SEAL/groundtruth_generation/update_collection" \
  -H 'Content-Type: application/json' \
  -d "{\"collection_id\":\"$COLLECTION_ID\",\"file_list\":[...]}"

# 2. List available question sets (catalog read)
curl -s "$SEAL/groundtruth_generation/get_question_set" | jq .
```

**Path B — from a bulk-uploaded CSV:**

```bash
# One-shot ingest of a pre-staged bulk-upload collection
curl -s "$SEAL/groundtruth_generation/read_bulk_upload" \
  -H 'Content-Type: application/json' \
  -d "{\"collection_id\":\"$COLLECTION_ID\"}"
```

**Path C — edit existing Q&A pairs inline:**

```bash
# After review in ExcelSheet.jsx, bulk-save inline edits
curl -s -X PUT "$SEAL/groundtruth_generation/update_question" \
  -H 'Content-Type: application/json' \
  -d '{"items":[{"_id":"<row-id>","question":"...","answer":"..."}]}'
```

> **Contract reference:** §2.15 Ground-truth generation (ADR-002) — 4 BUILD
> writes, 1 stage-free catalog read, 1 MONITOR treemap readback.

---

## Stage 2 — VALIDATE: score and gate

*Goal:* attach quality + coverage assessments to every Q&A pair, then run a
pass/fail gate against your thresholds.

### 2a. Score the set

```bash
# Persist quality + coverage + accuracy scores onto the question set
curl -s -X POST "$SEAL/groundtruth/score/$QSET_ID" \
  -H 'Content-Type: application/json'

# Server-side-only authoring primitives (usually invoked by the pipeline
# above; a CI consumer rarely calls these directly):
# POST /quality/assess       — toxicity + bias scoring
# POST /coverage/calculate   — per-chunk coverage computation
```

### 2b. Read the assessments

```bash
# Quality rollup
curl -s "$SEAL/quality/report/$QSET_ID" | jq .
curl -s "$SEAL/quality/aggregate/$QSET_ID" | jq .
curl -s "$SEAL/quality/trends/$QSET_ID?time_range=7d" | jq .

# Coverage rollup
curl -s "$SEAL/coverage/report/$QSET_ID" | jq .
curl -s "$SEAL/coverage/heatmap/$QSET_ID?metric=cosine" | jq .
curl -s "$SEAL/coverage/gaps/$QSET_ID" | jq .
```

### 2c. Configure thresholds (optional, stage-free)

```bash
# Persist per-user quality thresholds
curl -s -X POST "$SEAL/quality/configure_thresholds" \
  -H 'Content-Type: application/json' \
  -d '{"thresholds":{"toxicity":0.1,"bias":0.2,"grammar":0.85}}'

# Persist per-user coverage thresholds
curl -s -X POST "$SEAL/coverage/configure_threshold" \
  -H 'Content-Type: application/json' \
  -d '{"threshold":0.7,"metric":"cosine"}'

# Read the currently-persisted config
curl -s "$SEAL/coverage/threshold_config" | jq .
```

### 2d. Run the gate

```bash
# The canonical VALIDATE step — pass/fail verdict with failed_details[]
GATE=$(curl -s -X POST "$SEAL/quality/gate_check" \
  -H 'Content-Type: application/json' \
  -d "{\"question_set_id\":\"$QSET_ID\"}")
echo "$GATE" | jq '{total, passed, failed}'

if [ "$(echo "$GATE" | jq -r '.failed')" -gt 0 ]; then
  # Remediate low-quality rows
  FAILED_IDS=$(echo "$GATE" | jq -c '.failed_details[].question_id')
  curl -s -X POST "$SEAL/quality/trigger_regeneration" \
    -H 'Content-Type: application/json' \
    -d "{\"question_set_id\":\"$QSET_ID\",\"low_quality_ids\":$FAILED_IDS}"
fi
```

### 2e. Remediate coverage gaps (BUILD, optional)

```bash
# Flag under-covered corpus chunks for Q&A regeneration
curl -s -X POST "$SEAL/coverage/regenerate/$QSET_ID" \
  -H 'Content-Type: application/json' \
  -d '{"threshold":0.7,"metric":"cosine"}'
```

> **Contract reference:** §2.12 Quality gates (ADR-004), §2.13 Coverage
> gates (ADR-005), §2.14 Ground-truth scoring (ADR-002).

---

## Stage 3 — DEPLOY: version and finalize

*Goal:* snapshot the current state and mark it ready for downstream
evaluation consumption.

```bash
# 1. Snapshot as a new named version (authoring write)
VERSION=$(curl -s -X POST "$SEAL/groundtruth/version/$QSET_ID" \
  -H 'Content-Type: application/json' \
  -d '{"version_name":"v1-baseline"}' | jq -r '.version_id')

# 2. List all versions
curl -s "$SEAL/groundtruth/versions/$QSET_ID" | jq .

# 3. Compare two versions (MONITOR readback)
curl -s "$SEAL/groundtruth/compare/<v1>/<v2>" | jq .

# 4. Restore a prior version (BUILD mutation)
curl -s -X POST "$SEAL/groundtruth/restore/$QSET_ID/$VERSION" \
  -H 'Content-Type: application/json'

# 5. Iterative refinement loop (score → identify gaps → refine → re-score)
curl -s -X POST "$SEAL/groundtruth/refine/$QSET_ID" \
  -H 'Content-Type: application/json' \
  -d '{"coverage_threshold":0.7,"quality_threshold":0.85,"max_iterations":3}'

# 6. Fetch refinement-loop history (pass/fail per iteration)
curl -s "$SEAL/groundtruth/refinement_history/$QSET_ID" | jq .

# 7. DEPLOY transition — mark finalized after gates pass
curl -s -X POST "$SEAL/groundtruth/finalize/$QSET_ID" \
  -H 'Content-Type: application/json'
```

> **Contract reference:** §2.14 Ground-truth scoring (ADR-002) — the full
> versioning + refinement + finalize lifecycle is in this section.

---

## Stage 4 — MONITOR: treemap, reports, and drift

*Goal:* surface topic-level gaps, publish reports, and watch quality trends
over the ground-truth set's lifetime.

```bash
# Hierarchical topic → subtopic treemap (coverage + Q&A-count rollup)
curl -s -X POST "$SEAL/groundtruth_generation/treemap" \
  -H 'Content-Type: application/json' \
  -d "[\"$QSET_ID\"]" | jq .

# Annotate a topic node with reviewer feedback
curl -s -X POST "$SEAL/groundtruth_generation/treemap_feedback" \
  -H 'Content-Type: application/json' \
  -d '{"topic_name":"billing","feedback":"add refund-edge cases","status":"needs_more"}'

# Publish a report artifact (suite-level / question-set-level / comparison)
curl -s -X POST "$SEAL/groundtruth_generation/report_generation" \
  -H 'Content-Type: application/json' \
  -d "{\"report_intent\":\"question_set\",\"question_set_id\":\"$QSET_ID\"}"

# Watch quality drift over time
curl -s "$SEAL/quality/trends/$QSET_ID?time_range=30d" | jq '.trends'
```

---

## End-to-end CI pipeline

One-shot script binding the full lifecycle:

```bash
#!/usr/bin/env bash
set -euo pipefail
: "${SEAL:?}"
: "${QSET_ID:?}"

# Score
curl -s -X POST "$SEAL/groundtruth/score/$QSET_ID" > /dev/null

# Gate
GATE=$(curl -s -X POST "$SEAL/quality/gate_check" \
  -H 'Content-Type: application/json' \
  -d "{\"question_set_id\":\"$QSET_ID\"}")
FAILED=$(echo "$GATE" | jq -r '.failed')

if [ "$FAILED" -gt 0 ]; then
  echo "quality gate: $FAILED failed rows — remediating"
  FAILED_IDS=$(echo "$GATE" | jq -c '.failed_details[].question_id')
  curl -s -X POST "$SEAL/quality/trigger_regeneration" \
    -H 'Content-Type: application/json' \
    -d "{\"question_set_id\":\"$QSET_ID\",\"low_quality_ids\":$FAILED_IDS}"
  echo "remediation queued — re-run this script after operator regenerates"
  exit 1
fi

# Snapshot + finalize
curl -s -X POST "$SEAL/groundtruth/version/$QSET_ID" \
  -H 'Content-Type: application/json' \
  -d '{"version_name":"ci-'"$(date +%Y%m%d-%H%M%S)"'"}'

curl -s -X POST "$SEAL/groundtruth/finalize/$QSET_ID" \
  -H 'Content-Type: application/json'

echo "ground-truth $QSET_ID finalized"
```

---

## Related

- [ADR-002 — Ground truth lifecycle](../adr/ADR-002-ground-truth-lifecycle.md)
- [ADR-004 — Quality subsystem](../adr/ADR-004-quality-subsystem-metrics-framework.md)
- [ADR-005 — Coverage gates](../adr/ADR-005-coverage-check-system-distance-metrics.md)
- [`docs/automation-contract.md`](../automation-contract.md) — §§2.12–2.15
- [`databricks-agent-automation.md`](./databricks-agent-automation.md) — the
  sister guide covering trace ingest, evaluation, and regression gating
