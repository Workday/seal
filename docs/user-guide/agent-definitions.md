# Agent Definitions — Developer Guide

How to author, save, optimize, and analyze agent definitions (system prompt +
model + few-shot examples) end-to-end against SEAL's v1-stable automation
contract. The Agent Definitions surface (`AgentDefinitionForm.jsx` +
`AgentOptimizerPanel.jsx` + embedded usage in `SimulationDashboard.jsx`) is
the anchor for the ADR-027 prompt-optimization / DSPy-integration arc.

> **Prefer the in-app tour?** Agent Definitions are authored inline inside
> the Simulation Dashboard (`/simulation-lab`) and the Evaluation Studio
> (`/evaluations`). Every curl command below has a UI equivalent; this guide
> provides the recipes a CI consumer would bind against.

> **Contract status.** All 11 endpoints touched below carry `@contract("v1")`
> markers in `app.py` and are frozen-shape per
> [`docs/automation-contract.md`](../automation-contract.md) §2.7. Shape
> changes are additive-only; breaking changes require 90-day notice. Two
> additional endpoints (`PUT /agent-definitions/{id}`,
> `POST /agent-definitions/{id}/bootstrap-few-shot`) are intentionally held
> outside the contract as zero-consumer audit closeouts per ADR-028 iters
> 121/126 — see §2.7's "Internal-UI formalizations" closing paragraph.

## Before you start

- SEAL reachable at `$SEAL` (e.g. `http://localhost:8004`)
- A user / tenant context (agent definitions are per-user)
- Curl + jq
- Read the sister guides
  [`simulation-and-agent-testing.md`](./simulation-and-agent-testing.md) and
  [`databricks-agent-automation.md`](./databricks-agent-automation.md) first
  if you haven't — this guide assumes familiarity with the BUILD → VALIDATE
  → DEPLOY → MONITOR lifecycle and the dialog-run / regression arc that
  agent definitions feed into

All examples assume env vars:

```bash
export SEAL=http://localhost:8004
export DEF_ID=<agent definition id produced by save>
export VERSION_A=<version tag from versions list>
export VERSION_B=<version tag from versions list>
```

> **Anchor-handle definitions:** see
> [`ci-recipes.md`](./ci-recipes.md#environment-variable-reference) for the
> canonical 12-row table defining every shared `$VAR` (`$SEAL`, `$QSET_ID`,
> `$SUITE_ID`, `$EVAL_ID`, `$IMPORT_ID`, `$COLLECTION_ID`, `$BASELINE_ID`,
> `$WATCH_ID`, `$EXP_ID`, `$PERSONA_ID`, `$CONNECTION_ID`, `$RUBRIC_ID`) used
> across every SEAL developer guide. Guide-specific handles above this line
> (`$DEF_ID`, `$VERSION_A`, `$VERSION_B`) are unique to this guide's flow.

---

## Stage 1 — BUILD: author the agent definition

*Goal:* produce a persisted `definition_id` carrying the authored
{system_prompt, model, temperature, few_shot_examples} tuple that downstream
simulation / evaluation flows will bind to.

**UI path:** Simulation Lab → **Agent Definitions** form · **Nav:**
`/simulation-lab` → "Agent Definition" tab

```bash
# List all agent definitions for the current user (BUILD discovery — the
# mount-time catalog read every authoring surface runs first)
curl -s "$SEAL/agent-definitions/list" | jq .

# Create or update an agent definition. Dispatched from AgentDefinitionForm.jsx
# Save button — same body shape CI consumers should bind against.
DEF_ID=$(curl -s -X POST "$SEAL/agent-definitions/save" \
  -H 'Content-Type: application/json' \
  -d '{
    "agent_name": "billing-support-agent",
    "system_prompt": "You are a helpful billing support assistant. Answer concisely.",
    "model": "databricks-claude-3-7-sonnet",
    "temperature": 0.2,
    "few_shot_examples": [
      {"question": "How do I get a refund?", "answer": "Refunds are processed within 5 business days."}
    ]
  }' | jq -r '.definition_id')

# Fetch a single definition (BUILD — round-trip the saved shape)
curl -s "$SEAL/agent-definitions/$DEF_ID" | jq .
```

### Revert to a prior version (rollback)

```bash
# After an optimization run turned out worse than the prior version, roll
# back. Dispatched from AgentOptimizerPanel.jsx Optimization History dialog.
curl -s -X POST "$SEAL/agent-definitions/$DEF_ID/revert" \
  -H 'Content-Type: application/json' \
  -d '{"target_version":"v3"}'
```

### Teardown (for CI fixture cleanup)

```bash
# Delete an agent definition — BUILD authoring teardown. Graduated to v1 so
# CI consumers can create + teardown fixture definitions inside lifecycle
# tests without tripping stale-row drift.
curl -s -X DELETE "$SEAL/agent-definitions/$DEF_ID"
```

> **Contract reference:** §2.7 Agent-definition authoring (ADR-027, ADR-028)
> — 4 BUILD writes + 1 BUILD discovery + 1 BUILD fetch.

---

## Stage 2 — OPTIMIZE: run prompt-optimization and inspect suggestions

*Goal:* iterate on the authored prompt via DSPy / TextGrad-style optimizers
and surface the suggested target metrics. These endpoints are **stage-free**
— they are authoring primitives, not a BUILD/VALIDATE/DEPLOY/MONITOR
lifecycle step, because optimization can be launched at any point in the
agent's lifetime (including after a production deploy).

### 2a. Suggest optimization targets

```bash
# Ask the server what metrics this definition could be optimized against
# (e.g., faithfulness, answer-relevance, groundedness). Surfaced inside the
# AgentOptimizerPanel.jsx "Suggest" dialog.
curl -s -X POST "$SEAL/agent-definitions/$DEF_ID/suggest-optimization" \
  -H 'Content-Type: application/json' \
  -d '{"question_set_id":"<optional>","context":"billing-support"}' | jq .
```

### 2b. Launch an optimization run

```bash
# Kick off an asynchronous optimization run. The run posts results to
# /optimization-runs once complete (see Stage 3 readback).
curl -s -X POST "$SEAL/agent-definitions/$DEF_ID/optimize" \
  -H 'Content-Type: application/json' \
  -d '{
    "optimizer": "dspy-bootstrap",
    "metric": "faithfulness",
    "question_set_id": "<qset>",
    "num_candidates": 8,
    "num_iterations": 3
  }' | jq .
```

> **Contract reference:** §2.7 stage-free optimization launch — the body
> shape above is frozen; additive fields are allowed without a contract bump.

---

## Stage 3 — ANALYZE: version history, runs timeline, best versions, compare

*Goal:* surface which optimization run produced the best prompt per metric,
inspect the full version history, and diff two versions side-by-side. These
are **stage-free** readback endpoints — CI consumers may bind against them
to enforce "don't regress below the current best" gates.

### 3a. Version history

```bash
# All authored versions for a definition. The Optimization History dialog
# reads this on open.
curl -s "$SEAL/agent-definitions/$DEF_ID/versions" | jq .
```

### 3b. Optimization runs timeline (MLflow-style)

```bash
# Per-metric series + run metadata. Surfaced as line-charts inside
# AgentOptimizerPanel.jsx.
curl -s "$SEAL/agent-definitions/$DEF_ID/optimization-runs" | jq .
```

### 3c. Best versions (per-metric peak rollup)

```bash
# For each tracked metric, which version peaks it? Used by the "Best so far"
# chips inside the Optimization History dialog.
curl -s "$SEAL/agent-definitions/$DEF_ID/best-versions" | jq .
```

### 3d. Version-to-version compare

```bash
# Side-by-side diff: prompt diff + metric deltas + few-shot diff.
curl -s "$SEAL/agent-definitions/$DEF_ID/versions/compare?a=$VERSION_A&b=$VERSION_B" | jq .
```

> **Contract reference:** §2.7 stage-free readback — 4 catalog endpoints,
> all frozen-shape. These are the endpoints a CI "don't-regress" gate should
> bind against because they're the only lossless way to answer "is version
> X still the best-performing version on metric M?".

---

## End-to-end CI pipeline

One-shot script that authors a definition, launches an optimization run,
waits for it to complete, and asserts the new version outperforms the prior:

```bash
#!/usr/bin/env bash
set -euo pipefail
: "${SEAL:?}"
: "${QSET_ID:?}"

# 1. Author the definition
DEF_ID=$(curl -s -X POST "$SEAL/agent-definitions/save" \
  -H 'Content-Type: application/json' \
  -d '{
    "agent_name": "ci-fixture-agent",
    "system_prompt": "You are a concise assistant.",
    "model": "databricks-claude-3-7-sonnet",
    "temperature": 0.0
  }' | jq -r '.definition_id')

# 2. Capture pre-optimization best-versions snapshot
BEFORE=$(curl -s "$SEAL/agent-definitions/$DEF_ID/best-versions")

# 3. Launch optimization run
curl -s -X POST "$SEAL/agent-definitions/$DEF_ID/optimize" \
  -H 'Content-Type: application/json' \
  -d "{
    \"optimizer\": \"dspy-bootstrap\",
    \"metric\": \"faithfulness\",
    \"question_set_id\": \"$QSET_ID\",
    \"num_candidates\": 4,
    \"num_iterations\": 2
  }" > /dev/null

# 4. Poll runs timeline until the newest run transitions to a terminal state.
#    (Production CI should use a timeout + exponential backoff; simplified here.)
for _ in $(seq 1 30); do
  STATE=$(curl -s "$SEAL/agent-definitions/$DEF_ID/optimization-runs" \
    | jq -r '.runs[-1].state // "pending"')
  [ "$STATE" = "completed" ] && break
  sleep 10
done

# 5. Compare best-versions after vs. before — faithfulness must not regress
AFTER=$(curl -s "$SEAL/agent-definitions/$DEF_ID/best-versions")
BEFORE_SCORE=$(echo "$BEFORE" | jq -r '.faithfulness.best_score // 0')
AFTER_SCORE=$(echo "$AFTER" | jq -r '.faithfulness.best_score // 0')

if awk "BEGIN {exit !($AFTER_SCORE < $BEFORE_SCORE)}"; then
  echo "REGRESSION: faithfulness dropped from $BEFORE_SCORE to $AFTER_SCORE"
  exit 1
fi

echo "agent definition $DEF_ID optimization completed — faithfulness $BEFORE_SCORE → $AFTER_SCORE"

# 6. (Optional) teardown the fixture definition
curl -s -X DELETE "$SEAL/agent-definitions/$DEF_ID" > /dev/null
```

---

## Related

- [ADR-027 — Prompt optimization (DSPy / PromptNexus)](../adr/ADR-027-prompt-optimization-dspy-promptnexus.md)
- [ADR-028 — Developer workspace consolidation](../adr/ADR-028-developer-workspace-consolidation.md) — §2.7 Agent definitions scope & zero-consumer audit
- [`docs/automation-contract.md`](../automation-contract.md) — §2.7
- [`simulation-and-agent-testing.md`](./simulation-and-agent-testing.md) —
  how authored agent definitions are exercised via dialog runs, mutations,
  personas, and regression baselines
- [`ground-truth-workspace.md`](./ground-truth-workspace.md) — how to
  produce the question sets that agent-definition optimization runs score
  against
