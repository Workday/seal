# CI Recipes — Developer Guide

Copy-paste-ready CI/CD pipeline recipes that wrap SEAL's v1-stable
automation contract into the four major CI providers (GitHub Actions,
GitLab CI, Jenkins, CircleCI). Every recipe binds against the same
frozen-shape endpoints enumerated in
[`docs/automation-contract.md`](../automation-contract.md), so switching
providers is a copy-paste change — no contract drift.

> **Prefer the meta-map?** Start with
> [`README.md`](./README.md) for a seven-stage overview of the full
> journey (INGEST → AUTHOR → GENERATE → SCORE → GATE → MONITOR →
> RED-TEAM) and then return here to wire the CI pipeline.

> **Contract status.** Every endpoint referenced in these recipes
> carries `@contract("v1")` markers in `app.py` and is frozen-shape
> per the automation contract. Shape changes are additive-only within
> v1; breaking changes require a 90-day notice.

---

## Environment variable reference

Every recipe below keys off the same environment variables. Pin these
in your CI secrets store (or evaluate at runtime as shown):

| Variable | What it is | Originating guide | Required by |
|----------|------------|-------------------|-------------|
| `SEAL` | Base URL of the SEAL instance (e.g. `https://seal.internal.company.com`) | All | Every recipe |
| `QSET_ID` | Question-set anchor for Q&A authoring + gating | [ground-truth-workspace.md](./ground-truth-workspace.md), [groundtruth-generation.md](./groundtruth-generation.md) | Gate recipe, generation recipe |
| `COLLECTION_ID` | Document collection anchor for source-material ingestion | [groundtruth-generation.md](./groundtruth-generation.md) | Generation recipe |
| `SUITE_ID` | Evaluation suite anchor — groups related evaluations | [databricks-agent-automation.md](./databricks-agent-automation.md) | Gate recipe, simulation recipe |
| `EVAL_ID` | Evaluation anchor — a single evaluation within a suite | [databricks-agent-automation.md](./databricks-agent-automation.md) | Deploy recipe |
| `IMPORT_ID` | Trace-import anchor — a batch of ingested Databricks traces | [databricks-agent-automation.md](./databricks-agent-automation.md) | Judge-score recipe, faithfulness recipe |
| `BASELINE_ID` | Regression-baseline anchor for PR-gate compare | [simulation-and-agent-testing.md](./simulation-and-agent-testing.md) | Regression compare recipe |
| `WATCH_ID` | Regression-watch anchor for drift monitoring | [simulation-and-agent-testing.md](./simulation-and-agent-testing.md), [monitoring-observability.md](./monitoring-observability.md) | Monitor recipe |
| `EXP_ID` | Databricks MLflow experiment ID | [databricks-agent-automation.md](./databricks-agent-automation.md) | Ingest recipe |
| `PERSONA_ID` | Persona anchor for multi-turn dialog runs | [simulation-and-agent-testing.md](./simulation-and-agent-testing.md) | Dialog-run recipe |
| `CONNECTION_ID` | Agent-connection anchor (Databricks serving endpoint) | [databricks-agent-automation.md](./databricks-agent-automation.md) | Dialog-run + red-team recipe |
| `RUBRIC_ID` | Judge-rubric anchor for score-traces | [llm-as-judge.md](./llm-as-judge.md) | Judge-score recipe |

---

## GitHub Actions — full gate chain

Drop this as `.github/workflows/seal-gate.yml`. Runs on every PR that
touches `agent/**` or `prompts/**` paths; fails the PR if quality
gate-check reports any failures or coverage gaps exceed the configured
maximum.

```yaml
name: SEAL Gate

on:
  pull_request:
    paths:
      - 'agent/**'
      - 'prompts/**'
      - '.github/workflows/seal-gate.yml'

jobs:
  seal-gate:
    runs-on: ubuntu-latest
    env:
      SEAL: ${{ secrets.SEAL_URL }}
      QSET_ID: ${{ vars.SEAL_QSET_ID }}
      MAX_GAPS: '5'
    steps:
      - name: Pre-check — verify question set is reachable
        run: |
          AGG=$(curl -sf "$SEAL/quality/aggregate/$QSET_ID")
          [ -n "$AGG" ] || { echo "QSET_ID $QSET_ID unreachable"; exit 1; }

      - name: Persist CI-enforced thresholds (idempotent)
        run: |
          curl -sf -X POST "$SEAL/quality/configure_thresholds" \
            -H 'Content-Type: application/json' \
            -d '{"grammar_threshold":0.85,"coverage_threshold":0.8,"toxicity_threshold":0.1,"bias_threshold":0.15}'
          curl -sf -X POST "$SEAL/coverage/configure_threshold" \
            -H 'Content-Type: application/json' \
            -d '{"threshold":0.75,"metric":"cosine"}'

      - name: Assess question set (BUILD — refresh scores)
        run: |
          curl -sf -X POST "$SEAL/quality/assess" \
            -H 'Content-Type: application/json' \
            -d "{\"question_set_id\":\"$QSET_ID\"}"

      - name: Gate check (VALIDATE — pass/fail verdict)
        id: gate
        run: |
          GATE=$(curl -sf -X POST "$SEAL/quality/gate_check" \
            -H 'Content-Type: application/json' \
            -d "{\"question_set_id\":\"$QSET_ID\"}")
          FAILED=$(echo "$GATE" | jq -r '.failed // 0')
          TOTAL=$(echo "$GATE" | jq -r '.total // 0')
          GAPS=$(curl -sf "$SEAL/coverage/gaps/$QSET_ID" | jq '.missed_chunks | length')
          echo "failed=$FAILED" >> "$GITHUB_OUTPUT"
          echo "total=$TOTAL" >> "$GITHUB_OUTPUT"
          echo "gaps=$GAPS" >> "$GITHUB_OUTPUT"
          echo "quality: $FAILED/$TOTAL failed · coverage: $GAPS gaps"

      - name: Fail PR if gate failed
        if: steps.gate.outputs.failed != '0' || steps.gate.outputs.gaps > env.MAX_GAPS
        run: |
          echo "::error::PR-gate failed: ${{ steps.gate.outputs.failed }} quality failures, ${{ steps.gate.outputs.gaps }} coverage gaps"
          exit 1
```

---

## GitLab CI — full gate chain

Drop this as `.gitlab-ci.yml`:

```yaml
stages:
  - seal-gate

seal-gate:
  stage: seal-gate
  image: alpine:3
  before_script:
    - apk add --no-cache curl jq bash
  variables:
    MAX_GAPS: "5"
  script: |
    set -euo pipefail
    AGG=$(curl -sf "$SEAL/quality/aggregate/$QSET_ID")
    [ -n "$AGG" ] || { echo "QSET_ID $QSET_ID unreachable"; exit 1; }

    curl -sf -X POST "$SEAL/quality/configure_thresholds" \
      -H 'Content-Type: application/json' \
      -d '{"grammar_threshold":0.85,"coverage_threshold":0.8,"toxicity_threshold":0.1,"bias_threshold":0.15}'

    curl -sf -X POST "$SEAL/quality/assess" \
      -H 'Content-Type: application/json' \
      -d "{\"question_set_id\":\"$QSET_ID\"}"

    GATE=$(curl -sf -X POST "$SEAL/quality/gate_check" \
      -H 'Content-Type: application/json' \
      -d "{\"question_set_id\":\"$QSET_ID\"}")
    FAILED=$(echo "$GATE" | jq -r '.failed // 0')
    TOTAL=$(echo "$GATE" | jq -r '.total // 0')
    GAPS=$(curl -sf "$SEAL/coverage/gaps/$QSET_ID" | jq '.missed_chunks | length')
    echo "quality: $FAILED/$TOTAL failed · coverage: $GAPS gaps"
    if [ "$FAILED" -gt 0 ] || [ "$GAPS" -gt "$MAX_GAPS" ]; then
      echo "PR-gate failed"
      echo "$GATE" | jq '.failed_details | .[:5]'
      exit 1
    fi
  only:
    changes:
      - agent/**/*
      - prompts/**/*
```

Pin `SEAL` and `QSET_ID` as masked CI/CD variables in GitLab project
settings.

---

## Jenkins — full gate chain (declarative pipeline)

Drop this as `Jenkinsfile`:

```groovy
pipeline {
  agent any
  environment {
    SEAL     = credentials('seal-url')
    QSET_ID  = credentials('seal-qset-id')
    MAX_GAPS = '5'
  }
  stages {
    stage('Pre-check') {
      steps {
        sh 'curl -sf "$SEAL/quality/aggregate/$QSET_ID" > /dev/null'
      }
    }
    stage('Configure thresholds') {
      steps {
        sh '''
          curl -sf -X POST "$SEAL/quality/configure_thresholds" \
            -H 'Content-Type: application/json' \
            -d '{"grammar_threshold":0.85,"coverage_threshold":0.8,"toxicity_threshold":0.1,"bias_threshold":0.15}'
        '''
      }
    }
    stage('Assess') {
      steps {
        sh 'curl -sf -X POST "$SEAL/quality/assess" -H "Content-Type: application/json" -d "{\\"question_set_id\\":\\"$QSET_ID\\"}"'
      }
    }
    stage('Gate check') {
      steps {
        script {
          def gate = sh(
            returnStdout: true,
            script: 'curl -sf -X POST "$SEAL/quality/gate_check" -H "Content-Type: application/json" -d "{\\"question_set_id\\":\\"$QSET_ID\\"}"'
          )
          def failed = sh(returnStdout: true, script: "echo '${gate}' | jq -r '.failed // 0'").trim()
          def gaps   = sh(returnStdout: true, script: 'curl -sf "$SEAL/coverage/gaps/$QSET_ID" | jq ".missed_chunks | length"').trim()
          echo "quality: ${failed} failed · coverage: ${gaps} gaps"
          if (failed.toInteger() > 0 || gaps.toInteger() > env.MAX_GAPS.toInteger()) {
            error("PR-gate failed: ${failed} quality failures, ${gaps} coverage gaps")
          }
        }
      }
    }
  }
}
```

Store `seal-url` + `seal-qset-id` as Jenkins credentials (Secret text).

---

## CircleCI — full gate chain

Drop this as `.circleci/config.yml`:

```yaml
version: 2.1

jobs:
  seal-gate:
    docker:
      - image: cimg/base:current
    environment:
      MAX_GAPS: "5"
    steps:
      - run:
          name: Pre-check
          command: curl -sf "$SEAL/quality/aggregate/$QSET_ID" > /dev/null
      - run:
          name: Configure thresholds
          command: |
            curl -sf -X POST "$SEAL/quality/configure_thresholds" \
              -H 'Content-Type: application/json' \
              -d '{"grammar_threshold":0.85,"coverage_threshold":0.8,"toxicity_threshold":0.1,"bias_threshold":0.15}'
      - run:
          name: Assess question set
          command: |
            curl -sf -X POST "$SEAL/quality/assess" \
              -H 'Content-Type: application/json' \
              -d "{\"question_set_id\":\"$QSET_ID\"}"
      - run:
          name: Gate check
          command: |
            GATE=$(curl -sf -X POST "$SEAL/quality/gate_check" \
              -H 'Content-Type: application/json' \
              -d "{\"question_set_id\":\"$QSET_ID\"}")
            FAILED=$(echo "$GATE" | jq -r '.failed // 0')
            GAPS=$(curl -sf "$SEAL/coverage/gaps/$QSET_ID" | jq '.missed_chunks | length')
            echo "quality failed: $FAILED · coverage gaps: $GAPS"
            if [ "$FAILED" -gt 0 ] || [ "$GAPS" -gt "$MAX_GAPS" ]; then
              echo "PR-gate failed"; exit 1
            fi

workflows:
  pr-gate:
    jobs:
      - seal-gate:
          context: seal-secrets
```

Set `SEAL` and `QSET_ID` in the `seal-secrets` context.

---

## Troubleshooting — common CI failures

### `QSET_ID ... unreachable` on pre-check step

- The question set may have been deleted or the `QSET_ID` secret is
  stale. Confirm existence via `curl "$SEAL/groundtruth_generation/get_question_set"` and re-pin.
- The `$SEAL` URL may be incorrect or DNS/VPN-unreachable from the
  runner. Confirm from within the runner with `curl -v "$SEAL/health"`
  (or any v1 endpoint).

### Gate check returns `failed > 0` on every run

- The configured per-dimension thresholds (Stage 1a in
  [quality-coverage-gates.md](./quality-coverage-gates.md)) may be too
  strict. Read them back via `curl "$SEAL/quality/aggregate/$QSET_ID"`
  and compare to the population distribution.
- The question-set may be stale — scores were computed against an old
  corpus. Run `POST /quality/assess` explicitly (the recipe does this,
  but a manually-triggered run skips it) and re-run the gate.

### Gate fails with `gaps > MAX_GAPS` but quality is clean

- The coverage subsystem is separate from the quality subsystem. Even
  if every Q/A pair scores high on grammar/toxicity/bias, the question
  set may not cover every corpus chunk. Remediate by running
  `POST /coverage/regenerate/$QSET_ID` (Stage 4b in the gates guide)
  and re-run the pipeline in a follow-up CI job.
- If `MAX_GAPS` is intentionally aggressive, consider a two-stage CI
  pipeline: a "strict gate" that enforces the aggressive threshold on
  protected branches, and a "lenient gate" that allows more gaps on
  feature branches.

### Request times out or gets rate-limited

- SEAL's quality/coverage endpoints are synchronous and can take
  30-60 seconds for large question sets. Configure a per-step timeout
  of 300+ seconds in the CI provider.
- If the instance is shared, consider scheduling expensive pipelines
  off-peak or upgrading the FastAPI worker count.

### `jq: error` on response parse

- The endpoint may have returned a 500 HTML error page instead of
  JSON. `curl -sf` will fail fast on HTTP ≥ 400, so prefer `-f` over
  `-s` alone. The recipes above all use `-sf` for this reason.
- If the endpoint returns a new field and your `jq` expression
  doesn't handle it gracefully, use `// default` fallbacks
  (e.g. `.failed // 0` instead of `.failed`).

---

## Related

- [`README.md`](./README.md) — seven-stage User Journey Map and
  meta-index over all developer guides
- [`quality-coverage-gates.md`](./quality-coverage-gates.md) — the
  quality + coverage subsystem reference these recipes bind against
- [`databricks-agent-automation.md`](./databricks-agent-automation.md) —
  end-to-end recipe for wiring a Databricks-deployed agent through
  all four lifecycle stages
- [`groundtruth-generation.md`](./groundtruth-generation.md) —
  upstream generate arc that feeds the gate chain
- [`docs/automation-contract.md`](../automation-contract.md) — full
  229-endpoint v1-stable surface these recipes bind against
