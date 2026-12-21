# ADR-011: User Labeling & SME Review Workflow

## Status
Implemented — inter-annotator agreement metrics added 2026-04-30 (iter 58); approval/rejection workflow + audit trail + review progress tracking added 2026-04-30 (iter 60); SME-specific review assignment added 2026-04-30 (iter 66); conflict resolution for concurrent edits added 2026-04-30 (iter 67); review completion notifications added 2026-04-30 (iter 69)

## Context
The patent describes a user labeling and SME (Subject Matter Expert) review workflow where generated ground truth Q/A pairs are presented to human reviewers for validation, correction, and approval. SMEs can modify questions and answers, provide feedback on topic quality, and approve or reject generated content. This human-in-the-loop process is critical for ensuring ground truth quality, especially for domain-specific content where automated quality checks may be insufficient.

The current platform implements a ground truth review workflow through the Review component (ExcelSheet view for inline editing, TreeMap for topic-level feedback) and bulk update APIs for saving modifications.

## Decision
Implement a multi-level SME review workflow:

1. **Spreadsheet Review**: Present generated Q/A pairs in an editable spreadsheet (Handsontable) where SMEs can directly modify questions, answers, and metadata.
2. **Bulk Update**: Support batch saving of SME modifications via a single API call that updates multiple documents.
3. **Topic-level Feedback**: Enable SMEs to provide feedback and comments per topic via the TreeMap interface, with categorical feedback options.
4. **Question Set Navigation**: Allow SMEs to switch between question sets and filter by topic for focused review.
5. **Collection-based Organization**: Group Q/A pairs by document collection for organized review workflows.
6. **Export Capability**: Support Excel export of Q/A data for offline review.

## Patent Reference
- Claims: 29 (user labeling interface), 30 (SME review workflow), 31 (ground truth configuration via evaluation), 32 (providing ground truth)
- Figures: FIG 15 (labeling interface), FIG 16 (review workflow)

## Implementation Status
- [x] ExcelSheet component for inline Q/A editing (Handsontable integration)
- [x] Bulk update API (`/groundtruth_generation/update_question`) for saving SME modifications
- [x] TreeMap topic-level feedback (`/groundtruth_generation/treemap_feedback`)
- [x] Question set listing and selection
- [x] Topic-based filtering in review view
- [x] Collection-based document organization
- [x] Excel export (XLSX via `xlsx` library)
- [x] Review component with tabs (ExcelSheet view, TreeMap view)
- [x] Metric-based TreeMap visualization (quality, grammatical accuracy, coverage)
- [x] Bulk upload for pre-existing Q/A data
- [x] Per-user data isolation via `user_name` filtering
- [x] Approval/rejection workflow with status tracking
- [x] Review assignment to specific SMEs
- [x] Review progress tracking
- [x] Conflict resolution for concurrent edits
- [x] Audit trail for modifications
- [x] Review completion notifications (event-driven — 2026-04-30 iter 69: assignment state diffs + overdue sweep with cooldown → notification log with dispatcher-tracked delivery flag)
- [x] Inter-annotator agreement metrics

## Domain Model (DDD)
- **Bounded Context**: Human Review
- **Aggregates**:
  - `ReviewSession` (session_id, reviewer_id, question_set_id, status, modifications[])
  - `TopicReview` (topic_name, feedback, comments, reviewer_id)
- **Entities**:
  - `ReviewableQAPair` (qa_id, question, answer, topic_name, quality_scores, review_status)
  - `Modification` (field_name, old_value, new_value, modified_by, timestamp)
- **Value Objects**:
  - `ReviewStatus` (enum: pending, in_review, approved, rejected, needs_revision)
  - `Feedback` (type: positive|negative|neutral, comments: string)
  - `BulkUpdate` (items: [{id, updates}])
- **Domain Events**:
  - `ReviewStarted`, `ReviewCompleted`
  - `QAPairModified`, `QAPairApproved`, `QAPairRejected`
  - `TopicFeedbackSubmitted`
  - `BulkUpdateApplied`

## Consequences
**Benefits:**
- Spreadsheet interface is intuitive for SMEs familiar with Excel-based workflows
- Bulk update reduces API calls and ensures atomic modification of related Q/A pairs
- Topic-level feedback provides high-level quality signals without per-question granularity
- Per-user isolation ensures reviewers only see their own data
- Excel export enables offline review and stakeholder sharing

**Tradeoffs:**
- No formal approval/rejection workflow (modifications are immediately persisted)
- No audit trail for who changed what and when
- Concurrent editing by multiple users on the same data could cause conflicts
- Topic feedback overwrites previous feedback without history
- No role-based access control (any user can modify any of their Q/A pairs)
- Handsontable library adds significant frontend bundle size

## Technical Details
- **Bulk Update API**: PUT `/groundtruth_generation/update_question` accepts `BulkUpdateModel` with list of `{_id, updates}` pairs, applies MongoDB `$set` per document
- **TreeMap Feedback API**: POST `/groundtruth_generation/treemap_feedback` applies `update_many` on `topic_name` match, setting `feedback` and `comments`
- **Data Retrieval**: POST `/get_question_groundtruth` fetches Q/A data for selected collections, excluding heavy fields (chunk, file_text, hierarchical_topics, networkx_json, response)
- **Frontend Components**:
  - `Review.jsx`: Container with tabs (ExcelSheet, TreeMap), topic/question set filters
  - `ExcelSheet.jsx`: Handsontable-based editable grid
  - `TreeMap.jsx`: Nivo ResponsiveTreeMap with click-to-feedback modal
- **Redux State**: `ExcelsheetSlice` manages table data, `Treemap` slice manages tree visualization data
- **Export**: XLSX library for Excel file generation from table data

## Delivery — 2026-04-30 (Inter-annotator agreement metrics)

### What shipped
- **Pure function** `default_annotator_agreement_analysis(reviews, *, sample_size=20)` in `services/annotator_agreement_service.py` — consumes a list of `{item_id, annotator, label}` dicts and returns `{annotator_count, item_count, labelled_item_count, rating_count, label_distribution, annotators, items_by_annotator_count, pairwise_percent_agreement, cohens_kappa_pairs, mean_cohens_kappa, fleiss_kappa, fleiss_observed_agreement, fleiss_expected_agreement, interpretation, disagreement_items, skipped_reason}`.
- **Service** `AnnotatorAgreementService.analyze_reviews_payload(...)` + `analyze_reviews_for_set(*, question_set_id, topic_name=None, ...)` — loads records from the `reviews` collection via `find(query, projection)` and delegates to the pure fn. Blank `question_set_id` raises `ValueError`; `topic_name` is optional but rejected as blank if supplied.
- **REST endpoint** `POST /reviews/agreement` — inline-vs-lookup dispatch mirroring the pattern from `/topics/coverage-gaps` and `/knowledge-graph/coverage-gaps`. `ValueError` → HTTP 400.
- **Unit tests** `tests/test_annotator_agreement.py` — 24 pure-function cases + 7 service-level cases against `fake_db` (31 total, all green).

### Design rationale
- **stdlib only** — Cohen's κ and Fleiss's κ are arithmetic over Counters; pulling NumPy in just for 2 formulas isn't worth the import cost. Keeps the module import-safe in the `databricks_langchain`-free test env (same contract as iter 54-57 services).
- **Three agreement metrics, not one** — percent agreement is the most intuitive but ignores base-rate skew. Cohen's κ corrects for chance but only handles 2 raters. Fleiss's κ handles ≥2 raters with variable rater counts per item. All three are cheap to compute and answer different questions; we report all three and let the UI pick what to surface.
- **Fleiss's κ with variable raters** — the textbook formula assumes a fixed number of raters per item; the standard workaround is per-item observed agreement averaged across items (each item uses its own rater count). This handles the common case where some items have 2 reviewers and others have 3+.
- **"Latest rating wins" for duplicates** — when the same `(item_id, annotator)` pair appears multiple times, the later entry overwrites. This matches the existing bulk-update API's behaviour, where the most recent SME modification replaces earlier ones.
- **Malformed records silently dropped, not flagged** — consistent with graph_diff_service (ADR-008) and graph_coverage_service (ADR-016): missing/blank `item_id`/`annotator`/`label` → skip the record. The rating count implicitly reports the usable subset; an upstream validation layer is the right place to flag bad writes, not this analytics service.
- **Undefined κ returned as `None`, not 0 or 1** — when expected agreement == 1.0 (every rater picked the same label across the board) the κ formula divides by zero. Reporting `None` with a clear `interpretation: "undefined"` is more honest than fabricating a value; the caller can fall back to `observed_agreement` (which is still 1.0 and meaningful).
- **Pair excluded when fewer than 2 shared items** — Cohen's κ over a single overlapping item is meaningless (observed is always 0 or 1, marginals match observed). Excluding these pairs prevents UI noise; the `shared_items` count on each returned pair makes the threshold auditable.
- **Landis & Koch (1977) interpretation bands** — {poor, slight, fair, moderate, substantial, almost_perfect} at thresholds {0, 0.2, 0.4, 0.6, 0.8}. Primary interpretation follows Fleiss's κ when defined (handles ≥2 raters uniformly), falls back to mean Cohen's κ when Fleiss is undefined. Documented in code so the UI can match colour bands without re-implementing.
- **Disagreement-items sample** — operators reviewing IAA want a drill-down list of the specific items raters disagreed on. Bounded by `sample_size` (default 20) to keep responses small; `disagreement_item_count` always reflects the total so the UI can show "showing 20 of 147".
- **No `topic_name` echo unless supplied** — follows iter 56's convention: echoed fields make client-side assembly deterministic, but unconditional echoes force clients to handle null differently from missing. Only echo when the filter was applied.

## Delivery — 2026-04-30 (Approval/rejection workflow + audit trail + progress tracking)

### What shipped
- **Pure state machine** `default_review_workflow_decision(current_status, action, *, reviewer=None, note=None, now=None)` in `services/review_workflow_service.py` — returns `{allowed, status_before, status_after, action, reviewer, note, timestamp, audit_entry, skipped_reason}`. Transitions table covers 21 edges across the five `ReviewStatus` values, including same-to-same noops for idempotent bulk callers. Audit entry shape matches the `Modification` VO from the Domain Model (`field_name`, `old_value`, `new_value`, `modified_by`, `timestamp`) plus `action` and `note` for operator context.
- **Pure aggregator** `default_review_workflow_progress(items)` — counts per `ReviewStatus` bucket, reports `pending_count` / `resolved_count` / `percent_resolved` / `percent_approved`, with `skipped_reason` on empty or malformed input. Missing/unknown `review_status` defaults to `pending` so items that were never touched still count toward the total.
- **Service** `ReviewWorkflowService` with four methods: `apply_action(*, qa_id, action, reviewer=None, note=None)`, `bulk_apply(*, qa_ids, action, ...)`, `get_progress_for_set(*, question_set_id, user_name=None)`, `get_audit_trail(*, qa_id)`. Writes `review_status`, `last_reviewed_at`, `last_reviewed_by`, and append-only `review_audit_log` on the Q/A doc.
- **REST endpoint** `POST /reviews/workflow` — dispatches on `op` ∈ {`apply`, `bulk_apply`, `progress`, `audit`}. `ValueError` → HTTP 400; invalid state transitions → HTTP 200 with `applied: false` + `skipped_reason: invalid_transition` so bulk callers can inspect per-row results.
- **Unit tests** `tests/test_review_workflow.py` — 23 pure-function cases + 19 service-level cases against `fake_db` (42 total, all green).

### Design rationale
- **stdlib only** — state-machine + Counter aggregation. Same contract as iter 54-59: no NumPy/SciPy, no `databricks_langchain`, so the module stays import-safe in the test sandbox. The entire file is under 430 lines.
- **Explicit transition table, not "any → any"** — 21 edges hand-enumerated in `_TRANSITIONS`. Reviewers asked repeatedly in iter 58 IAA work whether "approve then reject" was legal; making the table explicit makes the answer readable in one place instead of scattered through branches. Anything outside the table is `invalid_transition` with no write.
- **Same-to-same transitions are noops, not errors** — bulk "approve all selected" over a mix should not fail on already-approved items. The decision function sets `allowed: True, skipped_reason: noop, audit_entry: None` for same-to-same so the bulk counter lands in `skipped_by_reason.noop` without polluting the audit trail with non-events.
- **Audit entry shape mirrors the `Modification` VO** — the ADR's Domain Model already specified `{field_name, old_value, new_value, modified_by, timestamp}`. We add two extra keys (`action`, `note`) because status diffs alone don't explain *why* a reviewer sent something back for revision; the UI can surface the note in the trail view.
- **Audit log append-only via read-modify-write** — the fake `FakeCollection` does not implement `$push`, and MongoDB's `$push` semantics are atomic-append anyway. The service reads the current array, appends, writes back; this keeps the append contract single-writer-friendly without introducing a Mongo-specific operator the test DB can't emulate.
- **Skipped-reason enums, not free-text** — `unknown_action`, `invalid_transition`, `not_found`, `noop`, `input_missing`, `empty_items`. Callers can branch on these without regex-parsing a message; the contract matches the pattern set by `significance_test_service` (iter 59) and `annotator_agreement_service` (iter 58).
- **`lookup_by_id` tries three shapes** — `ObjectId`, raw string `_id`, then `qa_id` field. The existing platform persists Q/A both via `insert_one` (ObjectId) and via bulk uploads with a custom `qa_id`; the review workflow must work against both without the caller having to know which one to pass.
- **Idempotent same-to-same still returns `allowed: True`** — distinguishing "you couldn't do this" (`allowed: False`) from "you did this but it was already done" (`allowed: True, skipped_reason: noop, audit_entry: None`). A UI's "approve" button stays enabled on already-approved rows; the bulk summary reports `noop` separately from `invalid_transition` so operators can tell the difference.
- **Review progress is a derived read, not a stored counter** — counting by aggregating the `review_status` field across the filtered query is O(n) but n is bounded per question set and Mongo serves it from a narrow projection. A stored counter would need double-write semantics that contradict the per-user isolation requirement (counters span users, docs don't) and would drift on manual DB edits.
- **`user_name` echo only when supplied** — follows iter 56/58 convention: `topic_name` / `user_name` fields are echoed on the response only when the filter was actually applied. Unconditional null echoes force clients to distinguish `null` from "missing", which is a distinction without a difference here.
- **`/reviews/workflow` single endpoint with `op` dispatch** — the four operations share request-shape primitives (qa_id, action, reviewer) and diverge mostly by cardinality, so one endpoint with `op` is lighter than four copy-pasted handlers. Invalid `op` → HTTP 400 with a list of the accepted values so the message is self-documenting.

## Delivery — 2026-04-30 (Review assignment to specific SMEs)

### What shipped
- **Pure builder** `default_build_review_assignment(question_set_id, assignee, *, assigner=None, priority="normal", due_date=None, topic_name=None, qa_ids=None, notes=None, assignment_id=None, now=None)` in `services/review_assignment_service.py` — returns `{entry: dict | None, skipped_reason: None | "question_set_id_missing" | "assignee_missing" | "priority_invalid" | "due_date_invalid" | "qa_ids_invalid"}`. Auto-detects `scope` from the deepest-grain field supplied (`qa_ids` → "items", `topic_name` → "topic", else "question_set"). Accepts ISO strings / naive datetimes / tz-aware datetimes / epoch seconds for `due_date`; all normalised to UTC-Z ISO. Generates UUID4 `assignment_id` when not supplied, pre-stripping whitespace and deduplicating `qa_ids`.
- **Pure aggregator** `default_summarize_review_assignments(assignments, *, now=None)` — returns `{total, considered_count, skipped_count, by_status, by_priority, by_assignee, overdue_count, completion_ms: {count, mean, min, max} | None, oldest_pending_at}`. Overdue excludes terminal statuses; completion-time stats computed from `completed_at - created_at` deltas with negative-delta guard.
- **Transition validator** `_validate_transition(current, new)` enforces the state machine: `pending ↔ in_review → completed`, with `canceled` reachable from pending/in_review and un-cancel back to pending. `completed` is terminal. Same-state transitions are allowed (noop).
- **Service** `ReviewAssignmentService` (`services/review_assignment_service.py`, collection `review_assignments`) with six methods: `create_assignment(**)` rejects duplicate `assignment_id` with `assignment_id_exists`; `list_assignments(...)` filters by assignee/question_set_id/status/priority/assigner, sorts priority-desc (urgent first) with `created_at` asc tiebreaker, caps limit at 1000 and flips ≤0 to 100; `get_assignment(assignment_id)`; `update_status(*, assignment_id, new_status, actor, note)` appends `{from, to, actor, note, timestamp}` entries to `status_history`, sets `completed_at` on →completed and clears it on reopen; `reassign(*, assignment_id, new_assignee, actor, note)` rejects terminal statuses with `terminal_status`, same-assignee with `noop`, appends history entry with extra `reassigned_from`/`reassigned_to` keys; `summarize(*, assignee, question_set_id)` delegates to pure aggregator and echoes the filter.
- **REST endpoints** under `/reviews/assignments/*`: `POST /create`, `POST /list`, `POST /get`, `POST /update-status`, `POST /reassign`, `POST /summary`. `ValueError` → HTTP 400; invalid transitions return HTTP 200 with `updated: false` + `skipped_reason: invalid_transition` so bulk callers can inspect per-row results.
- **Unit tests** `tests/test_review_assignment.py` — 16 builder cases + 7 summariser cases + 16 transition-table pairs + 30 service-level cases against `fake_db` (69 total, all green in 0.07s).

### Design rationale
- **stdlib only** — datetime + uuid + typing. No NetworkX, NumPy, or `databricks_langchain` at import time, keeping the module import-safe in the test sandbox and consistent with iter 54-65 services. Total 612 lines.
- **Scope auto-detection, not a required argument** — a caller that passed a `topic_name` did not need to also pass `scope="topic"`. The deepest-grain rule (items > topic > question_set) is unambiguous and matches how the Review UI would construct assignments from the existing filters. Explicit `scope` would require an extra validation pathway and add a failure mode ("you said 'items' but didn't pass qa_ids") for no benefit.
- **Priority-desc list sort with created_at tiebreaker** — SMEs opening their dashboard want urgent items first, then FIFO within priority. Implemented via negative `_PRIORITY_ORDER` lookup in the sort key; the order tuple `("low", "normal", "high", "urgent")` is stable so urgent ends at index 3 and negation floats it to the top without an extra lookup table.
- **`terminal_status` reject on reassign, not silent success** — reassigning a completed or canceled assignment would silently change the assignee without any meaningful action (status doesn't change, completion stats stay), and future filter queries would show the new person as "owner" of work they never did. Returning `skipped_reason: terminal_status` surfaces a clear "reopen first" UX signal without mutating history.
- **Status history reuses Modification VO shape with two extras** — the ADR's Domain Model specified `{field_name, old_value, new_value, modified_by, timestamp}` for modifications, but status transitions map more naturally to `{from, to, actor, note, timestamp}`. On reassign we append `reassigned_from`/`reassigned_to` keys to the same history array rather than maintaining a separate reassignment log; a reassign is a kind of audit event and keeping them in one timeline simplifies UI rendering.
- **`completed_at` cleared on reopen, set on (re-)completion** — if a completed assignment is ever flipped back to in_review (not possible via current transitions but defensive), the stale `completed_at` would poison completion_ms statistics. Clearing it on leave-completed and resetting on re-enter keeps the per-assignment contract clean even if future transitions allow re-completion.
- **UUID4 auto-generation with caller override** — the service mints its own id by default so FE callers don't need to generate one, but accepts a caller-supplied `assignment_id` (with duplicate detection) so integration flows that need idempotency-keys (retries from an external queue) get exactly-once semantics on create.
- **Priority case-insensitive, blank → "normal"** — SMEs entering priority via dropdown won't hit this, but CLI / API callers commonly send `"URGENT"` or an empty string. Lowercasing + defaulting blank to normal makes the contract forgiving without sacrificing strictness on unknown values (those still hit `priority_invalid`).
- **`qa_ids_invalid` vs silent empty list** — if the caller passed a string `"qa1,qa2"` thinking it was a CSV, silently treating it as empty would mask the bug and produce a `scope: question_set` assignment instead of the intended items scope. Explicit reject (only after stripping whitespace from list entries) makes the contract debuggable.
- **Overdue excludes terminal statuses** — a completed assignment that finished past its due date is not "overdue" in any actionable sense; it's just completed. Including it would make the overdue counter monotonically grow and force operators to manually subtract historical completions.
- **Summary echoes filter, not just results** — consistent with iter 56/58/60 convention. Clients wiring summary into a dashboard tile need to know which filter was applied (especially when the UI lets users toggle assignee filters); echoing avoids state-mismatch bugs where the dashboard shows filtered data but the header reads "all assignments".
- **`original_assignee` frozen on create, never updated** — lets the UI show "assigned to Bob (originally Alice)" after reassignment. Tracking the history of reassignments via `status_history.reassigned_from` entries is redundant but cheap; having the original as a first-class field makes the common "who picked this up first" query a single projection instead of a history-array walk.
- **`/reviews/assignments/*` per-operation endpoints, not a single `op` dispatcher** — unlike iter 60's `/reviews/workflow` (four ops over the same qa_id), assignment operations have structurally different request bodies (`create` has 9 fields, `get` has 1, `list` has 6 filters) and returning shape varies by op. Six endpoints read more clearly in API docs than one dispatcher with six body variants.
- **`list` limit defaults/caps/flips** — default 100 is large enough for an SME's full queue; 1000 cap prevents unbounded scans; garbage-in → 100 avoids 500s from string-in-limit callers. Matches the pattern from iter 54 (topic coverage), iter 55 (baseline compare), and iter 65 (notification list).

## Delivery — 2026-04-30 (Conflict resolution for concurrent edits)

### What shipped
- **Pure detector** `default_detect_conflicts(base_snapshot, current_doc, proposed_updates, *, fields_to_check=None)` in `services/conflict_resolution_service.py` — three-way comparison between what the editor loaded (`base_snapshot`), what Mongo has right now (`current_doc`), and what the editor wants to write (`proposed_updates`). Classifies each field as `noop` (proposed == current), `safe` (base == current, proposed differs), or `conflict` (base != current). Returns `{has_conflict, conflicts: [{field, base_value, current_value, proposed_value}, ...], safe_updates, noop_fields, skipped_reason}`. Skipped reasons: `base_snapshot_missing`, `current_missing`, `proposed_missing`, `no_changes`.
- **Pure resolver** `default_resolve_conflicts(conflicts, strategy, *, preferred_by=None)` — applies one of four strategies and returns `{resolved, rejected, strategy}`. Strategies: `reject` (any conflict → no writes, all rejected), `override` (proposed wins), `keep_current` (conflicts drop proposed), `merge_preferred` (per-field policy via `preferred_by={field: "proposed"|"current"}` map, unknown preference falls back to current). Invalid strategy raises `ValueError`. Malformed conflict entries are silently filtered.
- **Service** `ConflictResolutionService` (collection `conflict_log` for the audit trail) with three methods: `apply_update(*, source_collection, doc_filter, base_snapshot, proposed_updates, strategy="reject", preferred_by=None, editor=None, fields_to_check=None, note=None)` — loads current doc, runs detect + resolve, writes safe + resolved updates with `updated_at` bump, persists a conflict-log entry when any conflict was detected; returns `{outcome, applied_updates, conflicts, rejected, skipped_reason, doc_snapshot_after, log_id}` with outcome ∈ {`applied`, `partial`, `rejected`, `noop`}. `list_conflicts(*, source_collection, editor, strategy, since, limit)` filters the log with strategy-enum validation, since-string lexicographic filter (works for UTC-Z ISO strings), limit cap 1000, sorts timestamp desc. `summarize_conflicts(*, source_collection)` aggregates totals + by_strategy + by_editor + by_field counts.
- **REST endpoints** `/reviews/conflicts/apply`, `/reviews/conflicts/list`, `/reviews/conflicts/summary`. `ValueError` → HTTP 400; conflicts are HTTP 200 with `outcome: rejected` + `skipped_reason: strategy_reject` so bulk callers can inspect per-row results without exception handling.
- **Unit tests** `tests/test_conflict_resolution.py` — 11 detector cases + 9 resolver cases + 18 service apply-update cases + 9 list/summary cases (47 total, all green in 0.06s).

### Design rationale
- **Three-way merge, not version counter** — the ADR's `Modification` VO already specifies `{field_name, old_value, new_value, modified_by, timestamp}`, so capturing the pre-edit snapshot is a natural extension. Requiring a base_snapshot lets clients mix explicit version tokens ("I loaded v5") with implicit content comparison without an ADR-wide migration to add a `version` field to every Q/A doc. The same mechanism works whether the client opened the form 3 seconds or 3 days ago.
- **`safe` vs `conflict` classification per-field, not per-doc** — a reviewer editing the question can still succeed even if someone else modified the answer. Per-field classification keeps merges productive for the common case (parallel edits on orthogonal fields) and only flags genuinely contested ones. This is the same intuition as git auto-merging non-overlapping hunks.
- **Four strategies cover the workflow matrix** — `reject` is the conservative default (no silent overwrites). `override` is the "I know what I'm doing, my edit is authoritative" path used by admin tools. `keep_current` is the "salvage what I can" path for bulk edits where partial success is fine. `merge_preferred` is the per-field fine-grained policy for resolution UIs where the user explicitly picks per conflict. Any strategy not in the tuple raises; adding a new one requires an explicit code change, not a client-side string.
- **`reject` aborts ALL, not just conflicts** — subtle but important: once rejected, the `safe_updates` are also not written. This preserves the "all-or-nothing" transactional intuition the name implies, so clients retrying with a fresh base_snapshot get a clean replay instead of partial prior state. `keep_current` is the partial-application strategy; `reject` is the all-or-nothing one.
- **Unknown preference falls back to current, not proposed** — in `merge_preferred` mode, if `preferred_by["field"]` is `"banana"` or missing, the field is kept as current and logged with `reason: merge_unknown_preference`. Falling back to proposed would silently inherit bugs in the preference UI; falling back to current is the safer default because the worst case is the reviewer re-does their edit after noticing.
- **Conflict log is append-only per-apply** — one log entry per `apply_update` call that detected conflicts, with full snapshot of `conflicts`, `rejected`, `applied_updates`, `editor`, `note`. The log is queried by `list_conflicts` / `summarize_conflicts` but never amended or deleted by the service. Mirrors iter 60's `review_audit_log` append-only pattern.
- **No conflict log entry on clean apply** — only writes when there was actually a conflict to report. `outcome: applied` with no conflicts leaves the log empty. Otherwise the log would fill with every successful edit and lose its signal-to-noise value as an incident investigation tool.
- **`fields_to_check` narrows the comparison scope** — when a client only wants to check a subset (e.g. "compare just the question text but let me override metadata freely"), they pass `fields_to_check=["question"]` and the other fields are written as-is. Omitted fields are neither safe nor conflict — they're not compared at all. Matches the granularity reviewers want when doing targeted corrections.
- **`updated_at` always bumped on apply, even for overrides** — downstream readers (CI/CD baselines, monitoring drift detection) polling for recent changes need a canonical last-modified timestamp. Bumping it unconditionally avoids a class of "my edit didn't register in the dashboard" bugs.
- **`since` filter is a lexicographic string compare, not a datetime parse** — our ISO-8601 UTC-Z strings are guaranteed monotonic as strings (same reason we serialise that way elsewhere: zero-padded, fixed-width). A string compare in the fake DB matches Mongo's default sort order and avoids a round-trip through `datetime.fromisoformat` per log entry. Matches iter 65's notification `since` pattern.
- **Stdlib only** — datetime, uuid, typing. No NetworkX/NumPy/`databricks_langchain` at import time, keeping the module import-safe in the test sandbox. 333 lines. Mirrors the contract of every post-iter-54 service.

## Delivery — 2026-04-30 (Review completion notifications)

### What shipped
- **Pure event builder** `default_build_change_events(before_doc, after_doc, *, now, channels)` in `services/review_notification_service.py` — diffs two assignment docs and emits one or more events per transition: `assigned` (creation, `before is None`, recipient = `after.assignee`), `reassigned` (assignee changes on an existing doc, recipient = new assignee, `metadata.previous_assignee` captured), `completed` (status → `completed`, recipient = `assigner` with fallback to `original_assignee`), `canceled` (status → `canceled`, recipient = `assigner` with fallback to `assignee`). Returns `{events: [...], skipped_reason}`. Skipped reasons: `after_missing`, `assignment_id_missing`, `no_recipient`, `no_change`. `in_review` transitions deliberately produce no event — that's a progress update, not a notifiable milestone.
- **Pure overdue builder** `default_build_overdue_event(doc, *, now, channels, cooldown_hours=24.0, last_overdue_event_at=None)` — returns `{event, skipped_reason}` with event containing `metadata.overdue_hours` rounded to 3dp. Skipped reasons: `doc_missing`, `not_non_terminal` (status ∈ {completed, canceled}), `no_due_date`, `not_overdue`, `cooldown_active`, `assignment_id_missing`, `no_recipient`. Zero-cooldown bypasses suppression for "fire every sweep" semantics.
- **Pure summariser** `default_summarize_notification_events(events)` — returns `{total, considered_count, by_event_type, by_recipient, by_priority, delivered_count, pending_count}` filtering malformed entries. `considered_count` ≠ `total` when malformed events are present, so callers can distinguish "filtered by schema" from "filtered by query".
- **Service** `ReviewNotificationService` (collections `review_notifications` for events + `review_assignments` for source-of-truth reads) with methods: `on_assignment_change(*, before, after, channels, now)` — runs the change-event builder and persists every emitted event with its own UUID; `record_custom_event(*, assignment_id, event_type, recipient, message, priority, channels, metadata, now)` — validates blank/invalid inputs against `VALID_EVENT_TYPES` tuple and persists; `check_overdue(*, now, cooldown_hours, channels, assignee, question_set_id)` — queries `{status: {$in: [pending, in_review]}}` from assignments, respects per-assignment cooldown via `_last_overdue_event_at(ev_col, assignment_id)` scan of the notification log (not the assignment doc), returns `{checked, recorded_count, skipped_by_reason, events}`; `mark_delivered(*, event_id, now)` — idempotent flip returning `{applied, skipped_reason, event}` (skipped: `event_not_found`, `already_delivered`); `list_events(*, assignment_id, recipient, event_type, delivered, since, limit)` — filter + sort desc by timestamp, limit clamped 1..1000, `since` accepts datetime or ISO string; `summarize(*, assignment_id, recipient)` — adds a `filter` block to the pure summary result.
- **REST endpoints** `/reviews/notifications/on-change`, `/reviews/notifications/custom`, `/reviews/notifications/overdue-check`, `/reviews/notifications/mark-delivered`, `/reviews/notifications/list`, `/reviews/notifications/summary`. `ValueError` → HTTP 400. Lazy service construction via `from services.review_notification_service import …` inside each handler keeps module import cost zero.
- **Unit tests** `tests/test_review_notification.py` — 14 change-builder cases + 10 overdue-builder cases + 4 summariser cases + 6 on-change + 4 custom-event + 6 overdue-check + 4 mark-delivered + 9 list-events + 3 summarize + 1 constants = 63 total, all green in 0.10s.

### Design rationale
- **Event-driven, not threshold-based** — unlike ADR-014 iter 65 (schedule failure notifications which tracks "N failures in last hour" via policies + thresholds), review completion is a discrete state-transition signal. Emitting events directly from state diffs matches the assignment lifecycle, which produces countable transitions, not rates. No "N completions in the last hour" crossing to compute — the transition *is* the event.
- **Recipient routing picks the accountable party per event type** — `assigned`/`reassigned` go to the new `assignee` (they're the one being asked to do the work); `completed`/`canceled` go to the `assigner` (they're the one waiting for it); `overdue` goes to the `assignee` (they're the one who can unblock it). Each recipient gets a signal about their *own* action item, not a broadcast of everything on their pile.
- **Terminal-transition events only, in-review is silent** — baking `test_transition_to_in_review_not_notified` into the suite guards against a common mistake: progress updates (pending → in_review) are visible in the reviewer's dashboard but don't deserve a push notification. Over-notifying trains recipients to mute the channel, which is strictly worse than under-notifying for terminal events.
- **Cooldown lives in the notification log, not on the assignment doc** — `_last_overdue_event_at` scans `review_notifications` for the most recent `overdue` event for a given `assignment_id` at emit time. Keeping the suppression state stateless from the assignment's perspective means (a) `review_assignments` stays read-only from this service's perspective (no cross-service writes), (b) `cooldown_hours` is tunable per-call without migrating existing docs, (c) deleting the notification log resets the cooldown cleanly for a re-sweep.
- **Per-assignment cooldown, not per-recipient** — two different reviewers each assigned to different pending docs that both go overdue should each get a notification. Cooldown suppresses repeats for the *same* assignment within the window, not repeats across assignments to the same recipient. Matches the mental model "one ping per stuck thing", not "one ping per stuck person".
- **Recipient fallback chain on complete/cancel (`assigner` → `original_assignee` → skipped)** — when an SME is reassigned partway through, the original assigner may have left. `original_assignee` captures the earliest stakeholder still reachable. If both are missing, `no_recipient` skipped_reason prevents silent drops; the caller sees it in `skipped_by_reason` counts.
- **`channels` is a lowercased deduped free-form list, not an enum** — matches iter 65's notification-channel convention. This service produces events; downstream dispatchers (Slack webhook, email queue, PagerDuty) own routing by inspecting `channels`. Keeping it open-ended means adding a new channel type needs no code change here.
- **`delivered` flag on the event, not a sibling delivery table** — dispatcher consumers call `mark_delivered(event_id=…)` after shipping. Idempotent via `already_delivered` skipped_reason so retries are safe. Single-source-of-truth per event; no reconstruction from a join table in the summary query. Matches the pattern a dispatcher would naturally implement with a claim-then-ack loop.
- **`reassigned` carries `metadata.previous_assignee`** — dashboards showing "who took this from whom" need the full edge, not just the current vertex. Metadata is flexible enough that future event types (e.g. `deadline_changed`) can carry their own payload without schema migration.
- **Multiple events per single transition** — if a caller reassigns and completes in one `apply_update` call, the builder emits both `reassigned` + `completed`. Two events because each is independently actionable (the new assignee learns they briefly owned it; the assigner learns it's done). Most UIs only ever do one transition at a time, but the builder is pure and correct for multi-field diffs.
- **`since` filter accepts datetime *or* ISO string** — UI filter panels pass ISO strings; server-side cron sweeps pass `datetime` objects. Handling both at the service boundary (via `_to_utc` normaliser) avoids forcing every caller to serialise first. ISO strings are compared lexicographically (UTC-Z fixed-width → monotonic string order), matching iter 65's pattern.
- **`VALID_EVENT_TYPES` is a closed tuple, not an open string** — adding a new event type (e.g. `reopened`) is a one-line change in the service, but it's an explicit change. Validation at the boundary means a downstream dispatcher filter of `event_type=typo` fails fast (HTTP 400) instead of silently returning empty results.
- **Stdlib only** — datetime, uuid, typing. No NetworkX/NumPy/`databricks_langchain` at import time. ~600 lines. Mirrors the contract of every post-iter-54 service and keeps the module import-safe in `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` environments.
