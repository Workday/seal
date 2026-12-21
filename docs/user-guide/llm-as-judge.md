# LLM-as-Judge — Developer Guide

How to author judge templates + prompt versions, score traces against
criteria/rubrics, run pairwise comparisons + reliability + agreement
studies, and surface judge-run results end-to-end against SEAL's v1-stable
automation contract. The LLM-as-Judge surface (`JudgeDashboard.jsx` +
`JudgeConfigForm.jsx` + `PairwiseComparisonPanel.jsx`) is the anchor for
the ADR-020 LLM-as-judge framework.

> **Prefer the in-app tour?** Monitoring → **LLM-as-Judge** page
> (`/llm-judge`) opens on the scored-traces dashboard. Every curl below has
> a UI equivalent; this guide provides the recipes a CI consumer would
> bind against.

> **Contract status.** All 17 endpoints touched below carry `@contract("v1")`
> markers in `app.py` and are frozen-shape per
> [`docs/automation-contract.md`](../automation-contract.md) §2.4. Shape
> changes are additive-only; breaking changes require 90-day notice.

## Before you start

- SEAL reachable at `$SEAL` (e.g. `http://localhost:8004`)
- A trace import or evaluation run to score against (see the
  [databricks-agent-automation.md](./databricks-agent-automation.md) guide
  for the trace-ingest flow)
- Curl + jq

All examples assume env vars:

```bash
export SEAL=http://localhost:8004
export TEMPLATE_ID=<judge template id from POST /templates>
export VERSION_ID=<prompt version id from POST /prompt-versions>
export IMPORT_ID=<trace import id from /traces/import-upload>
```

> **Anchor-handle definitions:** see
> [`ci-recipes.md`](./ci-recipes.md#environment-variable-reference) for the
> canonical 12-row table defining every shared `$VAR` (`$SEAL`, `$IMPORT_ID`,
> `$RUBRIC_ID`, etc.) used across every SEAL developer guide. Guide-specific
> handles above this line (`$TEMPLATE_ID`, `$VERSION_ID`) are unique to this
> guide's flow.

---

## Stage 1 — BUILD: author judge templates and prompt versions

*Goal:* produce a persisted `template_id` (criterion-based scoring config)
and/or a persisted `version_id` (named prompt-version inside a rubric) that
downstream scoring calls will bind to.

**UI path:** LLM-as-Judge → **Templates** or **Prompt Versions** tab ·
**Nav:** `/llm-judge?tab=templates`

### 1a. Author a judge template

```bash
# Discover existing templates (stage-free — catalog read every authoring
# surface runs first)
curl -s "$SEAL/llm-judge/templates" | jq .

# Create a new template. Dispatched from JudgeConfigForm.jsx Save button.
TEMPLATE_ID=$(curl -s -X POST "$SEAL/llm-judge/templates" \
  -H 'Content-Type: application/json' \
  -d '{
    "template_name": "faithfulness-v1",
    "criterion": "faithfulness",
    "judge_prompt": "Given the context and answer below, score how faithfully the answer is grounded in the context on a 1-5 scale. Output only the integer.",
    "judge_model": "databricks-claude-3-7-sonnet",
    "temperature": 0.0
  }' | jq -r '.template_id')

# Update an existing template in place
curl -s -X PUT "$SEAL/llm-judge/templates/$TEMPLATE_ID" \
  -H 'Content-Type: application/json' \
  -d '{"temperature":0.1}'

# Teardown (CI fixture cleanup)
curl -s -X DELETE "$SEAL/llm-judge/templates/$TEMPLATE_ID"
```

### 1b. Author a prompt version (for rubric-based scoring)

```bash
# Discover prompt versions (stage-free catalog read; filter by ?name=<rubric_name>)
curl -s "$SEAL/llm-judge/prompt-versions?name=billing-support-rubric" | jq .

# Create a new named prompt version
VERSION_ID=$(curl -s -X POST "$SEAL/llm-judge/prompt-versions" \
  -H 'Content-Type: application/json' \
  -d '{
    "name": "billing-support-rubric",
    "rubric": "Score the answer on (1) factual accuracy, (2) tone appropriateness, (3) completeness. Each dimension 1-5; output as JSON.",
    "version_tag": "v1"
  }' | jq -r '.version_id')

# Update
curl -s -X PUT "$SEAL/llm-judge/prompt-versions/$VERSION_ID" \
  -H 'Content-Type: application/json' \
  -d '{"rubric":"...revised rubric text..."}'

# Teardown
curl -s -X DELETE "$SEAL/llm-judge/prompt-versions/$VERSION_ID"
```

> **Contract reference:** §2.4 LLM-as-judge authoring (ADR-020) — 6 BUILD
> writes + 2 stage-free catalog reads.

---

## Stage 2 — VALIDATE: score traces and run comparison studies

*Goal:* attach judge scores to single request/response pairs or bulk trace
imports, and run rigorous comparison studies (pairwise, reliability,
inter-annotator agreement).

### 2a. Single-pair criterion score

```bash
# The simplest form — score one {request, response} pair against a criterion.
curl -s -X POST "$SEAL/llm-judge/score" \
  -H 'Content-Type: application/json' \
  -d '{
    "template_id": "'"$TEMPLATE_ID"'",
    "request": "How do I get a refund?",
    "response": "Refunds take 5 business days.",
    "context": "Refund policy: 5-business-day processing."
  }' | jq .
```

### 2b. Bulk scoring over a trace import

```bash
# Score every trace in an import_id — or an explicit subset by trace_ids.
curl -s -X POST "$SEAL/llm-judge/score-traces" \
  -H 'Content-Type: application/json' \
  -d '{
    "template_id": "'"$TEMPLATE_ID"'",
    "import_id": "'"$IMPORT_ID"'"
  }' | jq '{run_id, scored_count, failed_count}'
```

### 2c. Rubric-based scoring (multi-dimension)

```bash
# Score against a prompt version (rubric) — returns structured per-dimension
# scores rather than a single integer.
curl -s -X POST "$SEAL/llm-judge/score-rubric" \
  -H 'Content-Type: application/json' \
  -d '{
    "version_id": "'"$VERSION_ID"'",
    "request": "How do I get a refund?",
    "response": "Refunds take 5 business days."
  }' | jq .
```

### 2d. Pairwise blinded comparison (ADR-020 #5)

```bash
# Compare two responses side-by-side without revealing which is which to
# the judge. Used for A/B prompt comparison.
curl -s -X POST "$SEAL/llm-judge/pairwise" \
  -H 'Content-Type: application/json' \
  -d '{
    "template_id": "'"$TEMPLATE_ID"'",
    "request": "How do I get a refund?",
    "response_a": "Refunds take 5 business days.",
    "response_b": "You can request a refund through the support portal within 30 days of purchase.",
    "randomize_order": true
  }' | jq '{winner, confidence, rationale}'
```

### 2e. Judge reliability (N-sample variance, ADR-020 #6)

```bash
# Run the same judge prompt N times at elevated temperature and surface
# the variance — if a judge is unreliable, single-pass scores are noisy.
curl -s -X POST "$SEAL/llm-judge/reliability" \
  -H 'Content-Type: application/json' \
  -d '{
    "template_id": "'"$TEMPLATE_ID"'",
    "request": "How do I get a refund?",
    "response": "Refunds take 5 business days.",
    "num_samples": 10,
    "sample_temperature": 0.7
  }' | jq '{mean, variance, cv}'
```

### 2f. Judge-vs-judge inter-annotator agreement (ADR-020 #6 extension)

```bash
# Run two judges against the same trace set and surface Cohen's-kappa-style
# agreement — validates that two judges are measuring the same construct.
curl -s -X POST "$SEAL/llm-judge/agreement" \
  -H 'Content-Type: application/json' \
  -d '{
    "template_id_a": "'"$TEMPLATE_ID"'",
    "template_id_b": "<second-template-id>",
    "import_id": "'"$IMPORT_ID"'"
  }' | jq '{kappa, agreement_rate, disagreement_details}'
```

### 2g. Prompt-version compare (A/B prompt evaluation)

```bash
# Compare two prompt versions against the same fixed trace set — the
# "does the new rubric actually change scores?" gate.
curl -s -X POST "$SEAL/llm-judge/prompt-versions/compare" \
  -H 'Content-Type: application/json' \
  -d '{
    "version_id_a": "'"$VERSION_ID"'",
    "version_id_b": "<second-version-id>",
    "import_id": "'"$IMPORT_ID"'"
  }' | jq '{per_trace_deltas, aggregate_shift}'
```

> **Contract reference:** §2.4 LLM-as-judge scoring — 7 VALIDATE endpoints
> covering single-pair, bulk, rubric, pairwise, reliability, agreement, and
> version-compare flows.

---

## Stage 3 — MONITOR: list and inspect judge runs

*Goal:* surface all judge-run artifacts over time so CI consumers can
query "what did we score on Tuesday" without re-running the judge.

```bash
# Recent judge runs (most-recent first)
curl -s "$SEAL/llm-judge/runs?limit=50" | jq '.[] | {run_id, template_name, scored_count, created_at}'

# Full detail for a single run — includes per-trace scores, judge metadata,
# and the exact prompt used.
curl -s "$SEAL/llm-judge/runs/<run_id>" | jq .
```

> **Contract reference:** §2.4 MONITOR readback — 2 endpoints, frozen-shape.

---

## End-to-end CI pipeline

One-shot script that authors a template, scores a trace import, and gates
on mean faithfulness score:

```bash
#!/usr/bin/env bash
set -euo pipefail
: "${SEAL:?}"
: "${IMPORT_ID:?}"

# 1. Author the template
TEMPLATE_ID=$(curl -s -X POST "$SEAL/llm-judge/templates" \
  -H 'Content-Type: application/json' \
  -d '{
    "template_name": "ci-faithfulness",
    "criterion": "faithfulness",
    "judge_prompt": "Score how faithfully the answer is grounded in the context (1-5 integer only).",
    "judge_model": "databricks-claude-3-7-sonnet",
    "temperature": 0.0
  }' | jq -r '.template_id')

# 2. Run reliability check — if the judge is noisy, abort before batch-scoring
RELIABILITY=$(curl -s -X POST "$SEAL/llm-judge/reliability" \
  -H 'Content-Type: application/json' \
  -d "{
    \"template_id\": \"$TEMPLATE_ID\",
    \"request\": \"sample question\",
    \"response\": \"sample answer\",
    \"num_samples\": 5,
    \"sample_temperature\": 0.7
  }")
CV=$(echo "$RELIABILITY" | jq -r '.cv // 1')
if awk "BEGIN {exit !($CV > 0.3)}"; then
  echo "judge reliability CV=$CV exceeds 0.3 — judge too noisy for gating"
  exit 1
fi

# 3. Score the trace import
RUN_ID=$(curl -s -X POST "$SEAL/llm-judge/score-traces" \
  -H 'Content-Type: application/json' \
  -d "{\"template_id\":\"$TEMPLATE_ID\",\"import_id\":\"$IMPORT_ID\"}" \
  | jq -r '.run_id')

# 4. Fetch run detail and gate on mean score
RUN=$(curl -s "$SEAL/llm-judge/runs/$RUN_ID")
MEAN=$(echo "$RUN" | jq -r '.aggregate.mean_score // 0')

if awk "BEGIN {exit !($MEAN < 4.0)}"; then
  echo "faithfulness gate: mean score $MEAN below 4.0 threshold"
  exit 1
fi

echo "faithfulness gate: mean $MEAN ≥ 4.0 — run $RUN_ID passed"

# 5. (Optional) teardown
curl -s -X DELETE "$SEAL/llm-judge/templates/$TEMPLATE_ID" > /dev/null
```

---

## Related

- [ADR-020 — LLM-as-judge framework](../adr/ADR-020-llm-as-judge-framework.md)
- [`docs/automation-contract.md`](../automation-contract.md) — §2.4
- [`ground-truth-workspace.md`](./ground-truth-workspace.md) — question
  sets that judge scoring validates against
- [`agent-definitions.md`](./agent-definitions.md) — agent responses
  that judges score; judge scores feed back into the optimization loop as
  the metric column
- [`databricks-agent-automation.md`](./databricks-agent-automation.md) —
  trace ingest that feeds `/llm-judge/score-traces`
