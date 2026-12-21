# Ground Truth Generation — Developer Guide

How to seed a document collection, ingest bulk Q&A, catalog existing
question sets, curate Q&A pairs via inline edits + topic treemaps, and
publish analytical reports end-to-end against SEAL's v1-stable automation
contract. The Ground Truth Generation surface (`Review.jsx` Collections
tab + `ExcelSheet.jsx` editing grid + `TreeMap.jsx` topic visualizer +
`Report.jsx` publisher) is the anchor for the ADR-002 authoring arc that
feeds the paired ADR-004 quality + ADR-005 coverage PR-gate chain.

> **Prefer the in-app tour?** Ground Truth → **Collections** tab shows
> every collection + question-set; the **Review** tab embeds the
> ExcelSheet grid + TreeMap tab. Every curl below has a UI equivalent;
> this guide provides the recipes a CI consumer would bind against.

> **Contract status.** All 7 endpoints touched below carry
> `@contract("v1")` markers in `app.py` and are frozen-shape per
> [`docs/automation-contract.md`](../automation-contract.md) §2.15.
> Shape changes are additive-only; breaking changes require 90-day
> notice. The `/groundtruth_generation/*` namespace is fully
> contract-aligned as of iter 148 — zero uncontracted dispatchers.

## Before you start

- SEAL reachable at `$SEAL` (e.g. `http://localhost:8004`)
- One existing document collection OR a bulk-upload CSV ready to import
- Curl + jq
- Read the sister guides
  [`ground-truth-workspace.md`](./ground-truth-workspace.md) and
  [`quality-coverage-gates.md`](./quality-coverage-gates.md) first —
  this guide covers the *generation* arc; those guides cover the
  *authoring/review* arc that precedes it and the *gating* arc that
  follows it.

All examples assume env vars:

```bash
export SEAL=http://localhost:8004
export COLLECTION_ID=<collection_id — the document-collection anchor>
export QSET_ID=<question_set_id — the Q&A authoring anchor>
```

> **Anchor-handle definitions:** see
> [`ci-recipes.md`](./ci-recipes.md#environment-variable-reference) for the
> canonical 12-row table defining every shared `$VAR` (`$SEAL`,
> `$COLLECTION_ID`, `$QSET_ID`, etc.) used across every SEAL developer guide
> — the definitions here match that canonical table.

---

## Stage 1 — INGEST: seed a collection + bulk-upload Q&A

*Goal:* populate the source material that the Q&A generation pipeline
draws from — either by attaching more documents to an existing
collection (for document-driven generation) or by importing a pre-built
CSV of Q&A pairs (for bulk ingestion). Both endpoints are BUILD because
they mutate the authoring artifact graph.

**UI path:** Ground Truth → **Collections** tab → ⚙️ Upload files
dialog · **Nav:** `/ground-truth?tab=collections`

### 1a. Attach files to an existing collection (document-driven)

```bash
# Add files to an existing document collection. The backend will
# persist the file metadata onto the collection and make them available
# for downstream Q&A generation pipelines.
# Dispatched from EditCollection.jsx's "Upload files" save handler.
curl -s -X POST "$SEAL/groundtruth_generation/update_collection" \
  -H 'Content-Type: application/json' \
  -d '{
    "collection_id": "'"$COLLECTION_ID"'",
    "file_list": [
      {"file_name": "refund_policy.pdf", "file_path": "/uploads/refund_policy.pdf"},
      {"file_name": "shipping_faq.pdf", "file_path": "/uploads/shipping_faq.pdf"}
    ]
  }' | jq .
```

### 1b. Bulk-ingest Q&A pairs from a staging collection

```bash
# Pull bulk-uploaded Q/A rows from a staging collection into the
# ground-truth question_collection. Idempotent: short-circuits on
# existing collection, synchronously runs _bulk_upload_service.process
# on missing. Backend-only surface — the UI equivalent is the
# BulkUpload modal which dispatches a file upload + this endpoint.
curl -s -X POST "$SEAL/groundtruth_generation/read_bulk_upload" \
  -H 'Content-Type: application/json' \
  -d '{"collection_id": "'"$COLLECTION_ID"'"}' | jq '{status, result_state}'
```

> **Contract reference:** §2.15 — 2 BUILD authoring primitives. Both
> mutate the `question_collection` MongoDB state, seeding the downstream
> Curate + Publish stages.

---

## Stage 2 — CURATE: catalog, edit, visualize, annotate

*Goal:* after ingestion, find the right question set, bulk-edit its
Q&A pairs via inline edits, visualize topic-level coverage gaps via
the treemap, and annotate individual topic nodes with reviewer
feedback. This is the stage where a domain expert actually touches
the authoring artifacts.

### 2a. Catalog: list your question sets (stage-free)

```bash
# Returns distinct question_set_id list filtered by authenticated user.
# Dispatched on EvalStudio mount to populate the suite-creation dropdown.
curl -s "$SEAL/groundtruth_generation/get_question_set" | jq '.question_sets | map({question_set_id, collection_id, created_at}) | .[:10]'
```

### 2b. Bulk-update Q&A pairs after inline grid edits

```bash
# After the reviewer makes inline edits in the ExcelSheet grid,
# persist all edits in a single bulk update. Body is an array of
# SingleUpdateModel — one per edited row. Returns {modified_count, errors}.
# Dispatched from ExcelSheet.jsx's handleFinalize save-all button.
curl -s -X PUT "$SEAL/groundtruth_generation/update_question" \
  -H 'Content-Type: application/json' \
  -d '{
    "items": [
      {
        "question_id": "q-001",
        "question": "How do I get a refund?",
        "reference_answer": "Refunds are processed in 5 business days.",
        "user_intent": "refund_lookup"
      },
      {
        "question_id": "q-002",
        "question": "How long does shipping take?",
        "reference_answer": "Standard shipping is 3-7 business days.",
        "user_intent": "shipping_eta"
      }
    ]
  }' | jq '{modified_count, errors: (.errors // []) | length}'
```

### 2c. Topic treemap: per-topic Q&A count + coverage rollup

```bash
# Fetch the hierarchical topic→subtopic treemap aggregating Q&A count
# and coverage metrics for visualization. Feeds the Review tab's
# TreeMap tab and surfaces topic-level coverage gaps alongside §2.13
# coverage readbacks. MONITOR because it's a derived observability
# readback, not an authoring write.
curl -s -X POST "$SEAL/groundtruth_generation/treemap" \
  -H 'Content-Type: application/json' \
  -d '["'"$QSET_ID"'"]' | jq '{
    topic_count: .topics | length,
    topics: .topics | map({topic_name, qa_count, coverage_score}) | .[:10]
  }'
```

### 2d. Annotate a topic node with reviewer feedback

```bash
# Attach reviewer feedback + status classification to every Q/A row
# matching a given topic_name. BUILD because it writes feedback state
# onto the authoring layer. Dispatched from TreeMap.jsx's topic-node
# feedback panel.
curl -s -X POST "$SEAL/groundtruth_generation/treemap_feedback" \
  -H 'Content-Type: application/json' \
  -d '{
    "topic_name": "refund_policy",
    "feedback": "Coverage is sparse — need 3-5 more refund variants.",
    "status": "needs_attention",
    "question_set_id": "'"$QSET_ID"'"
  }' | jq .
```

> **Contract reference:** §2.15 — 1 stage-free catalog + 2 BUILD
> authoring updates + 1 MONITOR visualization readback. The 4-endpoint
> CURATE stage is the mixed-stage core of the generation workspace.

---

## Stage 3 — PUBLISH: generate analytical report artifacts

*Goal:* produce the derived report artifact that bundles evaluation
scores + coverage/quality rollups for distribution to stakeholders or
archival. BUILD because it writes a new report record into the
authoring layer.

```bash
# Generate a suite-level, question-set-level, or cross-set comparison
# report. report_intent determines the aggregation shape. Dispatched
# from Report.jsx's Generate Report button.
curl -s -X POST "$SEAL/groundtruth_generation/report_generation" \
  -H 'Content-Type: application/json' \
  -d '{
    "report_intent": "question_set_summary",
    "question_set_id": "'"$QSET_ID"'",
    "include_quality_rollup": true,
    "include_coverage_rollup": true
  }' | jq '{status, report_id, artifact_url}'
```

> **Contract reference:** §2.15 — 1 BUILD publish primitive. This is
> the workspace's terminal authoring write; the produced artifact can
> be downloaded or linked from a PR description.

---

## End-to-end generate-review-publish CI pipeline

One-shot script that a CI job runs to seed a collection, ingest
bulk Q&A, curate the output, and publish the final report artifact:

```bash
#!/usr/bin/env bash
set -euo pipefail
: "${SEAL:?}"
: "${COLLECTION_ID:?}"
: "${QSET_ID:?}"

# 1. Pre-check: verify the catalog is reachable (fail fast)
QSETS=$(curl -s "$SEAL/groundtruth_generation/get_question_set" | jq '.question_sets | length')
if [ -z "$QSETS" ] || [ "$QSETS" = "null" ]; then
  echo "question-set catalog unreachable — aborting"
  exit 1
fi
echo "catalog reachable: $QSETS existing sets"

# 2. Bulk-ingest any staged Q&A rows (idempotent)
curl -s -X POST "$SEAL/groundtruth_generation/read_bulk_upload" \
  -H 'Content-Type: application/json' \
  -d "{\"collection_id\":\"$COLLECTION_ID\"}" > /dev/null
echo "bulk ingest complete"

# 3. Fetch the topic treemap and fail if any topic has zero QA pairs
TREEMAP=$(curl -s -X POST "$SEAL/groundtruth_generation/treemap" \
  -H 'Content-Type: application/json' \
  -d "[\"$QSET_ID\"]")
EMPTY_TOPICS=$(echo "$TREEMAP" | jq '[.topics[]? | select((.qa_count // 0) == 0)] | length')
if [ "$EMPTY_TOPICS" -gt 0 ]; then
  echo "$EMPTY_TOPICS topics have zero Q&A pairs — review required"
  echo "$TREEMAP" | jq '.topics | map(select((.qa_count // 0) == 0) | .topic_name)'
  exit 1
fi
echo "treemap clean: no empty topics"

# 4. Publish the analytical report
REPORT=$(curl -s -X POST "$SEAL/groundtruth_generation/report_generation" \
  -H 'Content-Type: application/json' \
  -d "{
    \"report_intent\": \"question_set_summary\",
    \"question_set_id\": \"$QSET_ID\",
    \"include_quality_rollup\": true,
    \"include_coverage_rollup\": true
  }")
ARTIFACT=$(echo "$REPORT" | jq -r '.artifact_url // empty')
if [ -z "$ARTIFACT" ]; then
  echo "report generation failed:"
  echo "$REPORT" | jq .
  exit 1
fi
echo "report published: $ARTIFACT"
```

---

## Related

- [ADR-002 — Ground Truth Lifecycle](../adr/ADR-002-ground-truth-lifecycle-versioning-refinement.md)
- [`docs/automation-contract.md`](../automation-contract.md) — §2.15
- [`ground-truth-workspace.md`](./ground-truth-workspace.md) — question
  set authoring workflow that precedes this generation arc
- [`quality-coverage-gates.md`](./quality-coverage-gates.md) — the
  paired ADR-004 + ADR-005 PR-gate chain that downstream-consumes the
  question sets this guide produces
- [`llm-as-judge.md`](./llm-as-judge.md) — judge scoring applied after
  generation for faithfulness + groundedness
- [`monitoring-observability.md`](./monitoring-observability.md) —
  production-phase drift detection on the generated ground-truth set
