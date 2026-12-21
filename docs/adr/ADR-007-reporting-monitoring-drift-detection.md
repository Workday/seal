# ADR-007: Reporting & Monitoring with Drift Detection

## Status
Implemented — Phase 2 (2026-04-28): configurable drift z-score threshold persisted per user, CSV + JSON export for reports, existing comparison + anomaly detection surfaced through the monitoring dashboard.

## Context
The patent describes a Reporting & Monitoring module that tracks evaluation performance over time, detects performance drift in deployed models, and provides visualization of metric trends. The system should enable users to compare results across different dimensions: by evaluation, by suite, by connection, and by topic. Drift detection is critical for identifying when a RAG system's performance degrades over time due to model updates, corpus changes, or shifting user patterns.

The current platform has a Report component with metric tile summaries, bar chart trend visualization, and multi-intent reporting (suite, evaluation, connection, topic). PDF export is supported via html2canvas and jsPDF.

## Decision
Implement a reporting and monitoring system with:

1. **Multi-intent Reports**: Support four reporting views:
   - **Suite Report**: Aggregate metrics across all evaluations in a suite, with run-over-run trends.
   - **Evaluation Report**: Individual evaluation metrics with per-run bar charts.
   - **Connection Report**: Cross-evaluation metrics filtered by connection.
   - **Topic Report**: Cross-evaluation metrics filtered by topic name.

2. **Metric Tiles**: Display summary statistics for each metric:
   - `accuracy_correctness`, `bias`, `toxicity`, `answer_relevancy`, `answer_correctness`, `answer_semantic_similarity`
   - Show run count for each report context.

3. **Trend Visualization**: Bar charts showing metric scores over time using Recharts (LineChart, BarChart).

4. **PDF Export**: Generate downloadable PDF reports from the current view.

5. **Drift Detection**: Identify significant changes in metric scores between consecutive evaluation runs.

## Patent Reference
- Claims: 23 (metric visualization), 24 (trend tracking), 25 (drift detection), 26 (performance monitoring over time)
- Figures: FIG 12 (Reporting dashboard), FIG 13 (trend charts), FIG 14 (drift alerts)

## Implementation Status
- [x] Report generation endpoint (`/groundtruth_generation/report_generation`)
- [x] Suite-level reporting with aggregated metrics and bar graph
- [x] Evaluation-level reporting with per-run bar graph
- [x] Connection-level reporting with cross-evaluation aggregation
- [x] Topic-level reporting with cross-evaluation aggregation
- [x] Metric tiles: accuracy_correctness, bias, toxicity, answer_relevancy, answer_correctness, answer_semantic_similarity
- [x] Run count display per report context
- [x] Bar chart trend visualization (Recharts BarChart + LineChart)
- [x] PDF export (html2canvas + jsPDF)
- [x] Frontend Report component with metric selection and filter controls
- [x] Redux ReportSlice for report state management
- [x] Drift detection with z-score against historical window (`MonitoringService.detect_drift`)
- [x] Automated drift alerts and notifications (policy violations via `AlertService`, ADR-012)
- [x] Configurable drift thresholds (persisted z-score + window per user via `/monitoring/drift_threshold`; UI exposed in MonitoringDashboard)
- [x] Dashboard with real-time monitoring (`MonitoringDashboard` + `/monitoring/dashboard/{evaluation_name}`)
- [x] Comparison views (side-by-side evaluations) (`/monitoring/compare` + dashboard comparison mode)
- [x] Metric anomaly detection (`MonitoringService.detect_anomalies` with rolling mean ± k·std)
- [x] Export to formats beyond PDF (CSV, JSON) — client-side export from the Report view, leveraging the in-memory report payload

## Domain Model (DDD)
- **Bounded Context**: Reporting & Analytics
- **Aggregates**:
  - `Report` (report_id, report_intent, data_sources[], tiles{}, bar_graph[])
  - `DriftAlert` (alert_id, metric, previous_score, current_score, drift_magnitude)
- **Entities**:
  - `MetricTile` (metric_name, average_score, run_count)
  - `TrendDataPoint` (timestamp, metric_scores{})
- **Value Objects**:
  - `ReportIntent` (enum: suite, evaluation, connection, topic)
  - `MetricAverage` (metric_name, value, sample_count)
  - `BarGraphResult` (response_timestamp, metric_scores{})
- **Domain Events**:
  - `ReportGenerated`, `ReportExported`
  - `DriftDetected`, `AlertTriggered`
  - `ThresholdBreached`

## Consequences
**Benefits:**
- Multi-intent reporting provides flexible analysis across different dimensions
- Historical run data enables trend analysis and drift detection from stored results
- Bar chart visualization provides intuitive performance tracking
- PDF export enables offline sharing and compliance documentation

**Tradeoffs:**
- Report generation queries MongoDB per request (no pre-computed aggregations or materialized views)
- Average calculation (`calculate_average`) runs separate queries per metric, which scales poorly with data volume
- No automated drift detection or alerting - requires manual observation of trends
- Bar graph processing iterates through nested result arrays, which is computationally expensive for large datasets
- No caching layer for frequently accessed reports

## Technical Details
- **Report Endpoint**: `/groundtruth_generation/report_generation` accepts `report_intent` (suite|evaluation|connection|topic) and `data` array
- **Metric Aggregation**: `calculate_average()` utility function queries `eval_collection` per metric name per evaluation name per user
- **Suite Bar Graph**: `process_suite_bar_graph()` processes suite_result arrays extracting timestamps and metric scores
- **Evaluation Bar Graph**: `process_evaluation_bar_graph()` processes evaluation result arrays
- **Frontend**: Recharts `ResponsiveContainer` with `BarChart`, `LineChart`, `XAxis`, `YAxis`, `Tooltip`, `CartesianGrid`, `Legend`
- **PDF Generation**: html2canvas captures DOM -> jsPDF renders to PDF document
- **Score Formatting**: `formatScore()` utility for consistent numeric display
- **Topic Listing**: `/evaluation/list_topics` extracts unique topic names from nested result arrays

## Delivery — 2026-04-28

### What shipped
- **Backend**
  - `MonitoringService.detect_drift` now accepts an optional `z_threshold` and falls back to a per-user persisted value (default 2.0); the threshold is included in the response so callers know which sensitivity was applied.
  - `MonitoringService.get_drift_threshold_config` / `save_drift_threshold_config` persist per-user config in a new `drift_thresholds` collection, validating `z_threshold > 0` and `window_size >= 2`.
  - REST: `GET /monitoring/drift/{evaluation_name}` accepts `z_threshold` as an optional query param. Added `GET /monitoring/drift_threshold` and `POST /monitoring/drift_threshold` (body `{z_threshold, window_size}`), keyed off `x-forwarded-preferred-username`.
- **Frontend**
  - `MonitoringSlice` adds `fetchDriftThreshold`, `saveDriftThreshold`, extends `fetchDrift` with optional `zThreshold`, and stores `driftThreshold` in slice state.
  - `MonitoringDashboard.jsx` adds a Drift Sensitivity panel above the Drift Analysis table: z-threshold and window-size inputs, a "Save Sensitivity" button with inline feedback, and a saved-config caption.
  - `Report.jsx` adds "Export JSON" and "Export CSV" buttons alongside the existing PDF export, with client-side blob download and scope-aware filenames (`report_<scope>_<timestamp>.{json,csv}`).

### Design rationale
- **Why store drift z-threshold per user (not per policy)**: sensitivity is a UX preference — one user wants early warnings (z>1.5), another wants only unambiguous drift (z>3). Policies already govern alert-worthy thresholds; drift detection is an analytic overlay that should bend to the viewer.
- **Why client-side CSV/JSON export rather than a new endpoint**: the Report view already holds a normalised, rendered payload. A new endpoint would duplicate aggregation logic and risk drifting out of sync with the on-screen numbers. Client-side export guarantees parity with what the user sees.
- **Why a separate `drift_thresholds` collection and not `monitoring_policies`**: policies are alert rules (metric + operator + threshold + channels). A z-score sensitivity is a different shape and a different lifecycle — conflating them would break the existing policy CRUD contract.
- **Why validate `window_size >= 2`**: drift detection needs at least one "recent" and one "historical" point to compute any z-score; a window of 1 with fewer historical runs would always return `insufficient_data` and silently confuse users who tried to configure it.
- **Why echo `z_threshold` in the drift response**: the caller may have passed it explicitly, or the service may have resolved it from persisted config, or fallen back to the default. Making the actual value visible in the response payload avoids ambiguity in downstream UIs and logs.
