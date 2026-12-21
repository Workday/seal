# Troubleshooting — Developer Guide

A single failure-mode reference indexed by HTTP status code, symptom,
and affected subsystem. Every entry links back to the specific v1
endpoint and originating guide so a developer on-call at 2 AM can map a
stack-trace fragment to a remediation step in under a minute.

> **First time here?** Start with [`README.md`](./README.md) for the
> seven-stage User Journey Map. The per-subsystem guides each have a
> small "fail-loudly" section at the bottom; this page is the
> consolidation of those sections into a single navigable reference.

> **CI-pipeline failure?** Jump to
> [`ci-recipes.md`](./ci-recipes.md#troubleshooting--common-ci-failures)
> — CI-provider-specific failures (timeouts, masked-variable issues,
> `jq` parse errors) live there.

---

## Section 1 — By HTTP status code

When a curl / CI step reports a non-2xx response, start here. Every
entry maps the status code to the most common SEAL-specific causes.

### 400 Bad Request

The request body did not pass Pydantic validation. The response body
contains a `detail` array listing each failed field.

- **Shape drift in your CI code.** Upstream of v1, some endpoints
  accepted different field names (e.g. `qset_id` vs `question_set_id`).
  Check the current shape against
  [`docs/automation-contract.md`](../automation-contract.md) — v1 is
  frozen-shape so a 400 after a previously-working request means your
  code drifted, not the endpoint.
- **Missing required anchor handle.** Recipes that require
  `$QSET_ID` / `$IMPORT_ID` / `$BASELINE_ID` fail with 400 when the
  value is the literal `$VAR` token (not interpolated). Confirm your
  env-var substitution is actually running —
  [`ci-recipes.md`](./ci-recipes.md#environment-variable-reference)
  has the canonical anchor-handle table.
- **Enum violation.** `lifecycle_phase` accepts only `development` |
  `production`; `metric` accepts only `cosine` | `l2` | `dot`;
  etc. A typo or silent cast produces a 400 with the allowed-values
  list in `detail`.

### 401 Unauthorized / 403 Forbidden

SEAL uses header-forwarded tenant claims (ADR-013). When running
against a multi-tenant deployment:

- Verify your `X-Tenant-Id` header is present and matches the tenant
  that owns the resource you're accessing.
- If you're hitting `/coverage/*` or `/quality/*` and the 403 cites
  "cross-tenant access denied", the `$QSET_ID` belongs to a different
  tenant — confirm via
  [`groundtruth-generation.md`](./groundtruth-generation.md) Stage 2a
  catalog readback.

### 404 Not Found

The most common v1-endpoint 404 is a mistyped URL path. Less common
but harder to debug is a 404 on a *valid* path where the resource does
not exist:

- `/quality/aggregate/$QSET_ID` 404 → the question set was deleted or
  the ID is stale. Re-resolve via `GET /groundtruth_generation/get_question_set`.
- `/evaluation/get_evaluation_list?phase=production` returning `[]` is
  NOT a 404 — it's a successful response with an empty list. Your code
  should handle this branch as "no prod agent yet" (see the
  `AgentStatusDashlet` behavior in Help.jsx).
- `/simulation/regression-baselines/compare` 404 → the `$BASELINE_ID`
  was never recorded, or the suite has no baselines. Confirm via
  `GET /simulation/regression-baselines?suite_id=$SUITE_ID` first.

### 409 Conflict

- Trace-import idempotency collision — the same `(experiment_id,
  trace_ids)` tuple has already been materialized into an import. Use
  `GET /trace-imports/search` to find the existing import rather than
  re-creating it.
- Evaluation lifecycle-phase transition rejected — you tried to
  promote an evaluation to `production` while another evaluation for
  the same agent is already in `production`. Demote the current
  production evaluation first, or reconsider whether the transition
  is intentional.

### 429 Too Many Requests

- Judge-scoring batches hit the rate limit on the upstream LLM
  provider. The response body includes a `retry_after` seconds hint —
  honor it. For bulk scoring, prefer
  `POST /llm-judge/score-traces` with `batch_size` ≤ 50 over
  parallel single-trace scoring.
- Coverage embedding calls hit the same provider rate limit. The
  `/coverage/regenerate/$QSET_ID` endpoint internally batches and
  back-pressures but downstream 429s can still leak through during
  bursts — retry with exponential backoff.

### 500 Internal Server Error

A 500 is always a SEAL-side bug and should be reported. The response
body includes a correlation ID (`X-Request-Id` header) that maps to
the FastAPI trace in `trace-browser.jsonl`:

- Include the correlation ID when filing a bug.
- Common 500 class: `/simulation/dialog-runs/run` timing out against a
  Databricks serving endpoint that takes > 60s. This is a FastAPI
  worker timeout rather than a logic bug — consider raising the
  per-step timeout in CI, or upgrading the SEAL worker count.
- Another common 500 class: `jq` failures when the judge returns
  malformed JSON. Remediate by raising a bug against the judge
  template rather than SEAL; the affected endpoint is
  `POST /llm-judge/score-traces`.

### 503 Service Unavailable

The FastAPI process is healthy but a dependency is not:

- MongoDB unreachable — the `/health/db` probe is failing. Operators
  should check the `seal-mongo` Docker container.
- Upstream LLM provider is down. The judge-scoring and
  prompt-optimization (ADR-027 DSPy/TextGrad) endpoints fall back with
  503 when all providers are 5xx.

---

## Section 2 — By symptom

### "My gate-check returns 500 every time I run it"

- Confirm `POST /quality/assess` has been run against `$QSET_ID` at
  least once — gate-check needs toxicity/bias scores to exist on the
  Q/A rows. See
  [`quality-coverage-gates.md`](./quality-coverage-gates.md) Stage 2a.
- Confirm the configured thresholds are valid floats in `[0, 1]`. Out
  of range values can cause a ValueError surfaced as 500.
- If the `/quality/assess` call itself returns 500, the upstream LLM
  judge may be the culprit — see the 500 entry above.

### "My trace import hangs forever"

- `POST /traces/import-run` is synchronous and can take minutes for
  large batches. If the CI step times out, raise the timeout rather
  than retry — a retry kicks off a new ingest + risks the 409
  conflict above.
- If the import truly hangs (> 10 minutes with no progress), check
  the Databricks MLflow-side rate limit. SEAL's `/traces/search`
  endpoint propagates upstream back-pressure; a slow upstream manifests
  as a slow ingest.

### "My judge scores are NaN"

- The rubric template referenced by `$RUBRIC_ID` may have been edited
  after the scoring run started. Check
  [`llm-as-judge.md`](./llm-as-judge.md) for the
  `POST /llm-judge/rubrics/versions` versioning flow — pin a specific
  `version_id` in the `score-traces` call to make scoring deterministic
  under template edits.
- The LLM judge may have returned a score outside the rubric's
  declared range (e.g. 1.5 on a 1-5 rubric). SEAL tolerates this by
  writing NaN; the rubric's JSON-schema on `score` is the place to
  tighten.

### "My drift alert is firing but nothing changed"

- Walk through
  [`monitoring-observability.md`](./monitoring-observability.md) for
  the alert-ack workflow. The `/monitoring/alerts/history` endpoint
  returns each alert's `trigger_comparison_id` — follow that to the
  specific regression-comparison that tripped the threshold.
- If the tripped dimension is `grammar` or `toxicity`, the judge
  template likely changed version (see the judge-scores-NaN entry
  above). For `coverage`, the corpus may have been re-embedded with a
  different distance metric — check
  `GET /coverage/threshold_config` against what your CI pipeline
  pins.

### "My Q&A treemap shows zero topics"

- The question set may not yet have been through topic-annotation.
  `POST /groundtruth_generation/treemap_feedback` writes the topic
  labels that the treemap reads. See
  [`groundtruth-generation.md`](./groundtruth-generation.md) Stage 2d.
- If topics exist but `qa_count === 0` for all of them, the Q/A pairs
  may belong to a different question-set — recheck the `$QSET_ID`.

### "My red-team scan returns compliance-passing but dashboard says we failed"

- The compliance-rollup endpoint
  (`GET /redteam/compliance-report`) aggregates across *all* recent
  scans, not just the latest. A single legacy failing scan keeps the
  rollup red until it ages out of the window. Use
  `GET /redteam/scans?status=failed` to enumerate which specific scan
  is holding the rollup down, then re-run or mark it explicitly.
- See [`red-team.md`](./red-team.md) for the full rollup-vs-scan
  lifecycle semantics.

### "The Help page dashlet says STATUS UNAVAILABLE"

- The dashlet binds against `/evaluation/get_evaluation_list?phase=production`
  and `/simulation/regression-comparisons/summary`. One (or both) is
  unreachable. Open the browser devtools Network tab and re-load the
  Help page — the failing request surfaces its response body there.
- If you're behind a corporate proxy, confirm the `VITE_API_URL` at
  build time matches what the browser can reach.

---

## Section 3 — By subsystem

Use this index when you know which subsystem is failing but not which
symptom. Each row links to the subsystem's own failure-mode section.

| Subsystem | Primary guide | Contract section |
|-----------|---------------|------------------|
| Trace ingestion + upload | [databricks-agent-automation.md](./databricks-agent-automation.md) | §2.1 |
| Agent definitions / prompt optimization | [agent-definitions.md](./agent-definitions.md) | §2.7 |
| Question set authoring + versioning | [ground-truth-workspace.md](./ground-truth-workspace.md) | §2.14 |
| Q&A generation + curation + reports | [groundtruth-generation.md](./groundtruth-generation.md) | §2.15 |
| LLM-as-judge scoring | [llm-as-judge.md](./llm-as-judge.md) | §2.4 |
| Quality + coverage PR gates | [quality-coverage-gates.md](./quality-coverage-gates.md) | §2.12 + §2.13 |
| Multi-turn simulation + regression baselines | [simulation-and-agent-testing.md](./simulation-and-agent-testing.md) | §2.2 |
| Monitoring + alerts + drift watches | [monitoring-observability.md](./monitoring-observability.md) | §2.5 |
| Red team + adversarial scans | [red-team.md](./red-team.md) | §2.6 |

---

## Filing a bug

When a remediation in this guide doesn't resolve the issue, file a bug
with:

1. The `X-Request-Id` from the failing response (correlation ID).
2. The full curl command that reproduces the failure (with secrets
   redacted).
3. The expected response shape per the v1 contract section
   (§2.x from the table above).
4. The SEAL instance version from `GET /health` — if v1 shape drift is
   observed on a single instance, that instance may be pinned to an
   older deploy.

Open an issue on this repository and attach the stack-trace fragment
and the failing response body. Do not paste tokens, passwords, or
connection strings.

---

## Related

- [`README.md`](./README.md) — User Journey Map and meta-index
- [`ci-recipes.md`](./ci-recipes.md) — CI-pipeline drop-in blocks
  and CI-specific failure catalog
- [`docs/automation-contract.md`](../automation-contract.md) — full
  229-endpoint v1-stable surface
- [`docs/adr/`](../adr/) — architecture decisions behind each
  subsystem, including the error-handling envelopes defined by
  ADR-013 (tenancy), ADR-020 (judge), and ADR-023 (observability)
