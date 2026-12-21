# Uncontracted API Inventory

**Companion to:** `docs/automation-contract.md` · **Purpose:** snapshot of every backend endpoint NOT tagged `@contract("v1")`.

This document exists because the user's production-readiness review asked to *"map all the exposed UI screens and unexposed APIs"*. The v1 automation contract covers the stable subset (229 endpoints). This inventory covers the remaining surface so PR reviewers and future ADR authors can see at a glance which endpoints might deserve v1 promotion, which are intentionally internal, and which pre-contract root-path endpoints are awaiting a successor-ADR namespace decision.

**Regenerate with:** `python3 scripts/uncontracted_api_inventory.py > docs/research/uncontracted-api-inventory.md`

## Headline numbers

- Total `@app.<method>` decorators: **314**
- v1-tracked (stable contract): **229**
- Uncontracted: **85** (27%)

Breakdown of the uncontracted surface:

- Bucket A (adjacent to v1 groups, promotion candidates): **27**
- Bucket B (internal / UI-coupled subsystems): **50**
- Bucket C (other subsystems, stage-taggable): **0**
- Bucket D (pre-contract root-path endpoints — SPA catch-all + ground-truth shims awaiting namespace): **8**

## Bucket A — Adjacent to existing v1 groups

These endpoints live under a path prefix that already has v1 coverage. Each one is a legitimate v1-promotion candidate IF a UI consumer ships that depends on its shape staying stable. Per ADR-028 Phase 3 iters 88–91 precedent, the promotion pattern is: ship the UI, then add the `@contract("v1", stages="…")` marker + automation-contract row in the same PR.

### `/agent-definitions` — 2 uncontracted

| Method | Path |
|---|---|
| `POST` | `/agent-definitions/{definition_id}/bootstrap-few-shot` |
| `PUT` | `/agent-definitions/{definition_id}` |

### `/coverage` — 1 uncontracted

| Method | Path |
|---|---|
| `POST` | `/coverage/calculate` |

### `/evaluation` — 24 uncontracted

| Method | Path |
|---|---|
| `POST` | `/evaluation/eval_metics` |
| `POST` | `/evaluation/migrate_lifecycle_phase` |
| `POST` | `/evaluation/schedules/detect-conflicts` |
| `POST` | `/evaluation/schedules/history/list` |
| `POST` | `/evaluation/schedules/history/record` |
| `POST` | `/evaluation/schedules/history/summary` |
| `POST` | `/evaluation/schedules/notifications/evaluate` |
| `POST` | `/evaluation/schedules/notifications/list` |
| `POST` | `/evaluation/schedules/notifications/policies` |
| `POST` | `/evaluation/schedules/notifications/policies/delete` |
| `POST` | `/evaluation/schedules/notifications/policies/list` |
| `POST` | `/evaluation/schedules/pause` |
| `POST` | `/evaluation/schedules/pause-list` |
| `POST` | `/evaluation/schedules/pause-state` |
| `POST` | `/evaluation/schedules/pause-summary` |
| `POST` | `/evaluation/schedules/pause-sweep` |
| `POST` | `/evaluation/schedules/rate-limits/bulk-check` |
| `POST` | `/evaluation/schedules/rate-limits/check` |
| `POST` | `/evaluation/schedules/rate-limits/log` |
| `POST` | `/evaluation/schedules/rate-limits/policies` |
| `POST` | `/evaluation/schedules/rate-limits/policies/delete` |
| `POST` | `/evaluation/schedules/rate-limits/policies/list` |
| `POST` | `/evaluation/schedules/rate-limits/summary` |
| `POST` | `/evaluation/schedules/resume` |

## Bucket B — Internal / UI-coupled subsystems

Tenancy, admin, review workflow, session annotation, knowledge-graph editing. These are bound to the UI's interactive lifecycle — they have no use case as a frozen automation target. Governed by ADR-013 (tenant/auth) rather than the automation contract.

### `/admin` — 15 endpoints

| Method | Path |
|---|---|
| `DELETE` | `/admin/teams/{team_name}/members/{user_id}` |
| `GET` | `/admin/audit` |
| `GET` | `/admin/quotas/{entity_id}` |
| `GET` | `/admin/teams` |
| `GET` | `/admin/teams/{team_name}` |
| `GET` | `/admin/users` |
| `GET` | `/admin/users/{user_id}` |
| `GET` | `/admin/users/{user_id}/permissions` |
| `POST` | `/admin/quotas` |
| `POST` | `/admin/teams` |
| `POST` | `/admin/teams/{team_name}/members` |
| `POST` | `/admin/teams/{team_name}/share` |
| `POST` | `/admin/users` |
| `PUT` | `/admin/users/{user_id}/deactivate` |
| `PUT` | `/admin/users/{user_id}/role` |

### `/agent-sessions` — 6 endpoints

| Method | Path |
|---|---|
| `DELETE` | `/agent-sessions/{session_id}` |
| `GET` | `/agent-sessions` |
| `GET` | `/agent-sessions/{session_id}` |
| `POST` | `/agent-sessions/mark` |
| `POST` | `/agent-sessions/{session_id}/annotate` |
| `POST` | `/agent-sessions/{session_id}/status` |

### `/knowledge-graph` — 6 endpoints

| Method | Path |
|---|---|
| `POST` | `/knowledge-graph/apply-delta` |
| `POST` | `/knowledge-graph/coverage-gaps` |
| `POST` | `/knowledge-graph/diff` |
| `POST` | `/knowledge-graph/export` |
| `POST` | `/knowledge-graph/import` |
| `POST` | `/knowledge-graph/merge` |

### `/reviews` — 17 endpoints

| Method | Path |
|---|---|
| `POST` | `/reviews/agreement` |
| `POST` | `/reviews/assignments/create` |
| `POST` | `/reviews/assignments/get` |
| `POST` | `/reviews/assignments/list` |
| `POST` | `/reviews/assignments/reassign` |
| `POST` | `/reviews/assignments/summary` |
| `POST` | `/reviews/assignments/update-status` |
| `POST` | `/reviews/conflicts/apply` |
| `POST` | `/reviews/conflicts/list` |
| `POST` | `/reviews/conflicts/summary` |
| `POST` | `/reviews/notifications/custom` |
| `POST` | `/reviews/notifications/list` |
| `POST` | `/reviews/notifications/mark-delivered` |
| `POST` | `/reviews/notifications/on-change` |
| `POST` | `/reviews/notifications/overdue-check` |
| `POST` | `/reviews/notifications/summary` |
| `POST` | `/reviews/workflow` |

### `/tenant` — 6 endpoints

| Method | Path |
|---|---|
| `POST` | `/tenant/api-keys/create` |
| `POST` | `/tenant/api-keys/get` |
| `POST` | `/tenant/api-keys/list` |
| `POST` | `/tenant/api-keys/revoke` |
| `POST` | `/tenant/api-keys/rotate` |
| `POST` | `/tenant/api-keys/summary` |

## Bucket C — Other subsystems not yet in v1

These subsystems are not adjacent to any v1 group yet are not purely UI-coupled. Each represents a future-contract opportunity: when a developer use case materializes (CI gate, scheduled consumer, operator runbook), the relevant endpoints here should be stage-tagged and promoted via a successor ADR to 028.

## Bucket D — Pre-contract root-path endpoints

Two of these entries are the FastAPI SPA catch-all (`GET /` and `GET /{full_path:path}`) — they serve the React bundle and **must stay**. The remaining entries are pre-contract API endpoints from the ground-truth data-prep flow (collection upload, bulk upload, Q&A generation, job-status polling) that still carry live UI traffic — grep confirms `DatastoreSlice`, `TraceSlice`, and `ExcelsheetSlice` still bind to them. They are **not removable shims**; they are candidates for a future ground-truth v1 namespace (e.g. `/ground-truth/collections/…`) when a successor ADR scopes that subsystem. Until then, they stay uncontracted.

| Method | Path |
|---|---|
| `GET` | `/` |
| `GET` | `/get_collection` |
| `GET` | `/get_job_run_staus` |
| `GET` | `/{full_path:path}` |
| `POST` | `/bulk_upload` |
| `POST` | `/get_question_groundtruth` |
| `POST` | `/qna_generation` |
| `POST` | `/upload_collection` |

## How this maps to ADR-029 stages

For a Bucket A or Bucket C candidate to join the v1 contract, it must declare one of the ADR-029 stages at promotion time:

- **BUILD** — capture what an agent is (import/baseline creation)
- **VALIDATE** — prove the agent passes gates (scoring, regression)
- **DEPLOY** — promote evaluation lifecycle state
- **MONITOR** — drift / red-team / alert coverage in production
- **stage-free** — read-only rollup any stage can consume

The CI guard (`scripts/check_automation_contract.py`) rejects any new v1 marker that omits this tag.

## Related

- `docs/automation-contract.md` — the 36 v1-stable endpoints
- `docs/adr/ADR-028-developer-workspace-consolidation.md` — phase-by-phase promotion record
- `docs/adr/ADR-029-agent-automation-lifecycle.md` — stage taxonomy
- `scripts/check_automation_contract.py` — CI guard
- `scripts/uncontracted_api_inventory.py` — generator for this doc

