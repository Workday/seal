# ADR-012: Continuous Monitoring & Policy Violation Alerts

## Status
Implemented — Alert lifecycle (ack/resolve), cooldown-based deduplication, per-policy escalation, SLA tracking, monitoring health, and corpus-change → ground-truth staleness detection all delivered 2026-04-28.

## Context
The patent describes a continuous monitoring system that tracks deployed model performance over time, detects policy violations (bias, toxicity, accuracy degradation), and generates alerts when thresholds are breached. The monitoring system must support scheduled evaluation runs to continuously assess RAG system performance, detect corpus changes that may invalidate existing ground truth, and provide timely notifications to stakeholders.

The current platform implements scheduled evaluation runs via APScheduler with cron-based triggers, document change detection via timestamp comparison, and metric tracking per evaluation run. However, automated alerting and policy violation detection are not yet implemented.

## Decision
Implement continuous monitoring with:

1. **Scheduled Evaluations**: Use APScheduler with CronTrigger to run evaluations and suites on configurable schedules with timezone support.
2. **Schedule Management**: Support enabling/disabling schedules per evaluation and per suite, with persistence in MongoDB.
3. **Schedule Refresh Loop**: Background thread refreshes active schedules every 60 seconds, adding new schedules and removing deactivated ones.
4. **Document Change Detection**: Compare file timestamps against Q/A generation timestamps to detect when source documents have been updated.
5. **Metric Accumulation**: Append evaluation results per run to enable drift detection through historical comparison.
6. **Policy Violation Detection**: Define thresholds for bias, toxicity, and accuracy metrics; flag violations in results.

## Patent Reference
- Claims: 33 (continuous monitoring), 34 (policy violation detection), 35 (alert generation), 36 (corpus change detection), 37 (ground truth update triggering)
- Figures: FIG 17 (monitoring system), FIG 18 (alert pipeline)

## Implementation Status
- [x] APScheduler integration with BackgroundScheduler
- [x] Cron-based scheduling with 6-field cron expressions (second, minute, hour, day, month, day_of_week)
- [x] Timezone support via pytz
- [x] Evaluation schedule management (`/evaluation/add_schedule`)
- [x] Suite schedule management (`/suite/add_schedule`)
- [x] Schedule activation/deactivation toggle
- [x] Schedule persistence in MongoDB (schedule, timezone, is_schedule_active fields)
- [x] Background refresh loop (60-second interval)
- [x] Inactive job cleanup (remove jobs no longer marked active)
- [x] Document change detection (file_timestamp vs creation_date comparison)
- [x] Metric result accumulation per evaluation run
- [x] Frontend ScheduleOn modal for configuring recurrence (weekly, monthly, yearly)
- [~] Job triggering via Databricks API - implemented but uses global token variable
- [x] Automated alerting via webhook + log channels (AlertService.send_webhook, MonitoringService.send_alert)
- [x] Policy violation threshold configuration (MonitoringPolicy: metric_name, operator, threshold, severity)
- [x] Alert dashboard (MonitoringDashboard.jsx: recent alerts table with status/severity/actions)
- [x] Metric anomaly detection (detect_anomalies: rolling mean ± 2σ bounds)
- [x] Alert acknowledgment + resolution (ack/resolve endpoints, status chips, lifecycle tracking)
- [x] Cooldown-based deduplication (policy.cooldown_minutes suppresses repeat alerts)
- [x] Alert escalation rules (policy.escalate_after_minutes bumps severity and re-notifies on escalation_channels)
- [x] Monitoring health dashboard (scheduler status, open alerts, escalation counts, last-alert age)
- [x] SLA tracking (time-to-acknowledge, time-to-resolve, p95, compliance % vs 60m/240m targets)
- [x] Corpus change notification to trigger ground truth regeneration (scan_corpus_changes + `ground_truth_stale` alerts)

## Domain Model (DDD)
- **Bounded Context**: Monitoring & Alerting
- **Aggregates**:
  - `MonitoringSchedule` (schedule_id, entity_type, entity_id, cron_expression, timezone, is_active)
  - `AlertPolicy` (policy_id, metric_name, threshold, comparison_operator, notification_channels[])
- **Entities**:
  - `ScheduledJob` (apscheduler_job_id, trigger, next_run_time, args)
  - `Alert` (alert_id, policy_id, metric_value, threshold_value, severity, status)
  - `CorpusChangeEvent` (collection_id, file_name, old_timestamp, new_timestamp)
- **Value Objects**:
  - `CronExpression` (second, minute, hour, day, month, day_of_week)
  - `Timezone` (name: string, e.g., "Asia/Kolkata")
  - `AlertSeverity` (enum: info, warning, critical)
  - `PolicyViolation` (metric, value, threshold, direction)
- **Domain Events**:
  - `ScheduleActivated`, `ScheduleDeactivated`
  - `ScheduledRunTriggered`, `ScheduledRunCompleted`
  - `PolicyViolationDetected`, `AlertSent`
  - `CorpusChangeDetected`, `GroundTruthStale`

## Consequences
**Benefits:**
- Cron-based scheduling provides flexible, familiar recurrence patterns
- Timezone support ensures evaluations run at appropriate local times
- Background refresh loop ensures new/modified schedules are picked up within 60 seconds
- Inactive job cleanup prevents resource waste
- Document change detection enables just-in-time ground truth regeneration

**Tradeoffs:**
- APScheduler runs in-process, so server restart loses active job state (mitigated by refresh loop)
- 60-second refresh interval means schedule changes are not instant
- No distributed scheduling (single server limitation)
- Global `DATABRICKS_TOKEN` variable in `trigger_evaluation_job` may cause token expiry issues
- No retry mechanism for failed scheduled jobs
- No notification system for schedule failures
- Misfire grace time of 60 seconds may be insufficient for long-running jobs

## Technical Details
- **Scheduler**: APScheduler `BackgroundScheduler` with `CronTrigger`
- **Cron Format**: 6-field (second minute hour day month day_of_week)
- **Refresh Mechanism**: `refresh_schedules_loop()` runs as daemon thread, polls MongoDB every 60 seconds
- **Schedule Storage**: MongoDB fields on evaluation/suite documents: `schedule` (cron string), `timezone`, `is_schedule_active` (boolean)
- **Job Functions**: `trigger_evaluation_job(user_id, params)` and `trigger_suite_job(user_id, params)` submit to Databricks Jobs API
- **Job Identification**: APScheduler job_id = MongoDB document _id (string)
- **Replace Existing**: `replace_existing=True` ensures schedule updates overwrite previous jobs
- **Frontend**: `ScheduleOn.jsx` modal with day picker (ToggleButtonGroup), repeat interval (week/month/year), and start/end date configuration
- **Shutdown**: Graceful scheduler shutdown on app shutdown event

## Alert Lifecycle, Cooldown & Escalation (Delivered 2026-04-28)

### Backend
- `services/alert_service.py` extended with:
  - `acknowledge_alert(alert_id, user_id, notes)` → sets `status=acknowledged`, `acknowledged_by`, `acknowledged_at`.
  - `resolve_alert(alert_id, user_id, notes)` → sets `status=resolved`, `resolved_by`, `resolved_at`.
  - `check_cooldown(alert_type, policy_name, metric_name, cooldown_minutes)` → counts recent non-resolved alerts for the same policy/metric and returns True if within the window (suppress new alert).
  - `escalate_stale_alerts(escalate_after_minutes)` → scans open alerts older than the window, bumps severity one step (info→warning→critical), sets `status=escalated`, increments `escalation_count`, and re-notifies on `escalation_channels` + `escalation_webhook_url`.
  - Added status filter to `get_alert_history`; now returns `_id` as string so UI can drive lifecycle actions.
- `services/monitoring_service.py`:
  - `MonitoringPolicy` schema extended with `cooldown_minutes`, `escalate_after_minutes`, `escalation_channels`, `escalation_webhook_url`.
  - `send_alert` consults `check_cooldown` before writing; returns `{"status": "suppressed", "reason": "cooldown"}` when within window.
  - `check_policy_violations` now propagates the new config into each violation dict so downstream `send_alert` sees it.
  - `escalate_stale_alerts()` scans open alerts and honors each alert's own `escalate_after_minutes`, falling back to its source policy's value.
- Alert documents carry `status` (default `open`), `escalation_count` (default 0), and optional `escalation_channels` / `escalation_webhook_url` for later escalation.

### REST Endpoints
- `POST /monitoring/alerts/{alert_id}/acknowledge` → body `{user_id?, notes?}`; 404 if alert id not found.
- `POST /monitoring/alerts/{alert_id}/resolve` → body `{user_id?, notes?}`; 404 if not found.
- `POST /monitoring/alerts/escalate` → scans the whole alerts collection, returns `{escalated_count, alerts[]}`.
- `GET /monitoring/alerts/history` gained a `status` query parameter (`open | acknowledged | resolved | escalated`).

### Redux State
- `MonitoringSlice.js` thunks: `acknowledgeAlert`, `resolveAlert`, `escalateAlerts` (plus `status` filter on `fetchAlertHistory`).
- `extraReducers` for the three new thunks patch updated alerts in `state.alertHistory` by `_id` so the table reflects lifecycle transitions without a round-trip (the UI still re-fetches to catch newly escalated siblings).

### UI Behavior (MonitoringDashboard)
- Recent-alerts table gained `Status` and `Actions` columns plus an `Escalate stale` button in the section header.
- Status chip uses colors: `open=error (outlined)`, `acknowledged=warning`, `resolved=success (filled)`, `escalated=error`. Escalated alerts show a secondary `esc×N` chip with the count.
- `Ack` disabled once status is anything but `open`; `Resolve` disabled once already resolved. Rows without `_id` (legacy `recent_violations` entries without a persisted id) show `—` in the actions column.
- Policy dialog gained `Cooldown (minutes)` and `Escalate after (minutes)` inputs. 0 disables each feature.

### Design Rationale
- **Why cooldown via non-resolved filter, not "since last alert of this type":** A resolved alert shouldn't silence a genuinely new breach, only an unactioned one. Using `status != resolved` in the cooldown check means operators can force a new alert through by resolving the stale one.
- **Why severity bumps on escalation rather than routing to a different channel only:** The severity field is what dashboards, filters and webhooks key off of. Bumping it in-place gives existing downstream consumers the right signal without needing an "escalated" view.
- **Why per-alert `escalate_after_minutes` stored on the alert doc:** Policies are mutable — an alert fired under the old policy should still escalate on the terms that were in force when it was raised, not on the currently-configured value.
- **Why a manual `POST /escalate` endpoint instead of a background worker:** Keeping escalation as an explicit, idempotent scan lets operators trigger it from the UI and keeps the scheduler's surface area small. A future APScheduler job can call the same endpoint when a cadence is agreed.
- **Why `esc×N` counter instead of a boolean `escalated` flag:** An alert that has been escalated multiple times (e.g. repeated escalation scans against a persistently unacknowledged critical) is meaningfully different from one that has escalated once; the counter surfaces that without a separate audit log query.

### Not Yet Delivered
- **Corpus change notification**: no producer wired to `CorpusChangeDetected` → `GroundTruthStale` yet.

## SLA Tracking & Monitoring Health (Delivered 2026-04-28)

### Backend
- `services/monitoring_service.py`:
  - `get_sla_metrics(time_range=168h, severity=?)` — aggregates alerts in window and returns:
    - `time_to_acknowledge` and `time_to_resolve` stats (count, mean, median, p95 seconds)
    - `open_alert_age` stats for still-open alerts (age = now − timestamp)
    - `status_breakdown` and `severity_breakdown` counts
    - `escalated_count`
    - `sla_compliance`: % of acknowledged alerts hitting the 60-minute ack target, % of resolved alerts hitting the 240-minute resolve target, plus met/considered counts so the denominator is visible
    - `open_breaching_ack_target`: top-10 currently-open alerts already past the ack target, sorted by age
  - `get_monitoring_health()` — snapshot of policy count, open/acknowledged/resolved/escalated alert counts (7-day window), last-alert timestamp + `minutes_since_last_alert`, and best-effort APScheduler probe (`running`/`stopped`/`unknown` + active job count).
- Helpers: `_coerce_dt` (accepts `datetime` or ISO string so both driver shapes work) and `_percentile` (nearest-rank, no numpy dependency).

### REST Endpoints
- `GET /monitoring/sla?time_range=168&severity=` — SLA aggregation.
- `GET /monitoring/health` — health snapshot.

### Redux State
- `MonitoringSlice.js`: `fetchSlaMetrics`, `fetchMonitoringHealth` thunks; `sla` and `health` fields on state; fulfilled-only extraReducers (no local optimistic update — these are pure reads).

### UI (MonitoringDashboard)
- Two cards rendered above the evaluation selector so they're visible before picking an eval:
  - **Monitoring Health** (narrow): scheduler chip (color-coded running/stopped/unknown), policy count, open alert count (red if > 0), escalated last 7d, minutes-since-last-alert.
  - **SLA — last 168h** (wider): median · p95 for TTA, TTR, open-alert-age; compliance chip colored by band (≥90% success / ≥70% warning / below error); "N open alerts past ack target" callout when applicable.
- Fetched on mount and re-fetched after any ack/resolve/escalate action so the percentages reflect the user's own actions.

### Design Rationale
- **Why p95 instead of mean alone:** Alert distributions are usually bimodal — most acknowledged fast, a long tail left overnight. p95 is what operators care about ("will the worst-case violate our SLO?"); median is what's honest about the typical case. Mean is kept for completeness but not surfaced in the compact card.
- **Why hard-coded 60m/240m SLA targets instead of per-policy:** Everyone using the platform wants the same story of "did we ack fast enough," and per-policy targets would require a new schema + UI. Starting with fixed targets and exposing the full distribution (median/p95) means operators can see whether the targets are right before we invest in per-policy customization.
- **Why include compliance denominator (met/considered):** An "ack 100% met" chip is meaningless if the considered count is 2. Surfacing `ack_met`/`ack_considered` on the API makes it easy for future work to gray out the chip when sample size is too small; the UI currently just shows the percentage but the data is there.
- **Why `open_breaching_ack_target` in the SLA payload:** The compliance percentage is backward-looking (resolved alerts), but operators also care about *right now* — is there something past target that's still untouched? Returning the top-10 in the same payload lets the UI surface both signals without a second round-trip.
- **Why probe the scheduler via `importlib` and tolerate failure:** Coupling the monitoring service to the module-level scheduler in `app.py` would create a circular import. A best-effort `importlib.import_module("scheduler")` with a broad except lets the health endpoint degrade gracefully to `"unknown"` on platforms where the scheduler lives elsewhere.
- **Why eval-independent placement of health/SLA cards:** These metrics are system-wide. Nesting them inside the `selectedEval && dashboard` guard hides them when an operator opens the dashboard without a selected eval — which is exactly when they most need the health snapshot.

## Corpus Change Notification (Delivered 2026-04-28)

### Backend
- `services/monitoring_service.py`:
  - `__init__` now holds references to `input_documents` and `generated_qna` collections so scan_corpus_changes doesn't re-resolve them per call.
  - `scan_corpus_changes(user_id=None, raise_alerts=False, cooldown_minutes=60)` — aggregates max `file_timestamp` per `collection_id` in `input_documents`, then max `creation_date` per collection in `generated_qna`. Classifies each collection as:
    - `stale` — QnA exists but file was updated after QnA was generated (returns `staleness_seconds`).
    - `no_qna` — documents exist but no QnA has been generated yet.
    - `fresh` — QnA is at least as new as the latest document.
  - When `raise_alerts=True`, emits `ground_truth_stale` alerts via the shared `send_alert` pipeline with `policy_name=f"corpus_change::{collection_id}"` so each collection has its own cooldown bucket.
  - Returns counts (`stale_count`, `no_qna_count`, `fresh_count`, `alerts_sent`, `alerts_suppressed`) plus a `collections` list sorted stale-first.

### REST Endpoints
- `GET /monitoring/corpus-changes?user_id=&include_fresh=` — read-only scan; `include_fresh=false` hides fresh collections.
- `POST /monitoring/corpus-changes/scan` — body `{user_id?, cooldown_minutes?}`; runs scan and raises alerts (respecting per-collection cooldown).

### Redux State
- `MonitoringSlice.js`: `fetchCorpusChanges` and `scanCorpusChanges` thunks; new `corpusChanges` field on state. Both thunks' `fulfilled` reducers replace the field so UI reflects the latest scan.

### UI (MonitoringDashboard)
- Monitoring Health card gained a **Stale ground truth** row with chips: `N stale` (warning), `N no-qna` (error outlined), or `fresh` (success) when everything is current.
- A **Run corpus scan** button under the row triggers the POST endpoint; on completion re-fetches health + alert history so new `ground_truth_stale` alerts appear in-place.
- Fetched on mount with `include_fresh=false` so the card only surfaces collections that need attention (no noise from healthy collections).

### Design Rationale
- **Why per-collection `policy_name` for cooldown:** The cooldown key includes `collection_id`, so one stale collection won't suppress alerts for a different stale collection. A single global `ground_truth_stale` policy would silence all but the first — exactly the opposite of what operators need when multiple corpora drift simultaneously.
- **Why classify `no_qna` as a separate status (not "stale"):** "Stale" implies regeneration, "no_qna" implies initial generation. Operators route them differently (generate vs regenerate) and the UI chip color differs (warning vs error-outlined) to make this obvious. The backend returns them in separate counts so the UI and future automations can dispatch them separately.
- **Why use aggregation (`$group` with `$max`) rather than per-document scans:** A workspace can easily have thousands of `input_documents`; iterating in Python would be O(n) per scan and repeatedly scanned by the UI button. `$max` on an indexed `collection_id`+`file_timestamp` lets Mongo answer in one pipeline pass.
- **Why both a read-only GET and an action-bearing POST:** The UI needs to *display* the card on every dashboard mount without producing alert noise. Splitting into `GET /corpus-changes` (read-only) and `POST /corpus-changes/scan` (raises alerts) means mount-fetch is cheap and only the explicit "Run corpus scan" button escalates to the alert pipeline.
- **Why store `staleness_seconds` in the response rather than re-deriving it client-side:** The two timestamps can live in different MongoDB shapes (ISO strings vs `datetime` objects depending on how the driver returned them), and `_coerce_dt` already handles that server-side. Returning the pre-computed delta removes one more client-side branch.
- **Why not auto-trigger QnA regeneration in the same scan:** Regenerating ground truth is expensive and sometimes undesirable (operators may want to keep the current QnA for audit). Keeping scan → alert decoupled from alert → regenerate lets a future skill/automation subscribe to `ground_truth_stale` alerts without changing this code path.

### Claim Coverage
- Claim 36 (corpus change detection): `scan_corpus_changes` returns per-collection classification with timestamps.
- Claim 37 (ground truth update triggering): `ground_truth_stale` alerts are raised through the standard alert pipeline so downstream webhook/channel integrations can drive regeneration.
