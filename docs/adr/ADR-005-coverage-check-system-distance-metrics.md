# ADR-005: Coverage Check System with Distance Metrics

## Status
Implemented — Phase 2 (2026-04-28): persistent per-user threshold + metric config, multi-metric heatmap/gap reports, and regeneration trigger exposed via REST + UI.

## Context
The patent describes a Coverage Check System that evaluates how well generated Q/A pairs cover the source corpus content. It uses distance metrics (cosine similarity, Euclidean distance) with configurable thresholds to identify missed context regions. The system supports iterative refinement: if coverage is insufficient, additional Q/A pairs are generated targeting uncovered areas until a threshold is met.

The current platform computes a coverage score per Q/A pair and stores it in MongoDB. The coverage metric is visualized in the TreeMap alongside quality and grammatical accuracy. However, the detailed distance-based coverage algorithm and iterative refinement loop are primarily implemented in the Databricks notebooks.

## Decision
Implement a coverage check system based on:

1. **Distance Metrics**: Use embedding-based similarity (BGE-Large-EN model) to measure how well each corpus chunk is covered by at least one generated question.
2. **Coverage Score**: Per-question coverage score stored in MongoDB, aggregated per topic.
3. **Threshold-based Evaluation**: Define minimum coverage thresholds; flag topics below threshold for additional generation.
4. **Missed Context Detection**: Identify corpus chunks that have no sufficiently similar generated questions (below distance threshold).
5. **Iterative Refinement**: Re-run Q/A generation targeting uncovered chunks until coverage meets the configured threshold.

Coverage is currently computed as part of the Databricks QnA generation job and stored per Q/A record, then aggregated per topic in the TreeMap visualization.

## Patent Reference
- Claims: 11 (coverage evaluation using distance metrics), 13 (threshold-based coverage), 14 (iterative refinement until sufficient coverage), 16 (missed context identification)
- Figures: FIG 8 (Coverage Check System), FIG 9 (distance metric computation)

## Implementation Status
- [x] Coverage score computation per Q/A pair (in Databricks notebooks)
- [x] Coverage score storage in MongoDB (`coverage` field)
- [x] Topic-level coverage aggregation (`coverage_average` in TreeMap)
- [x] Coverage visualization in TreeMap with percentage display
- [x] Embedding model configured (`databricks-bge-large-en`)
- [x] Distance metric computation (scipy `cdist` in `CoverageService.compute_distance_matrix`)
- [x] Configurable coverage thresholds via UI (slider + per-user persistence via `/coverage/configure_threshold` + `/coverage/threshold_config`)
- [x] Missed context detection and visualization (`detect_missed_context` + Coverage Gaps table)
- [x] Iterative refinement loop (auto-regenerate for low coverage) (`POST /coverage/regenerate/{id}` + "Regenerate Low-Coverage Q/A" button)
- [x] Coverage gap reports (`/coverage/gaps/{id}` returns pass/fail, failing_chunks, metric)
- [x] Per-chunk coverage heatmap (`/coverage/heatmap/{id}` + QualityCoveragePanel heatmap render)
- [x] Multiple distance metric support (cosine, Euclidean, Manhattan) — UI dropdown persisted per user; `manhattan` normalised to scipy `cityblock` at service boundary

## Domain Model (DDD)
- **Bounded Context**: Coverage Analysis
- **Aggregates**:
  - `CoverageReport` (corpus_id, question_set_id, overall_coverage, chunk_coverage_map)
  - `CoverageThreshold` (threshold_value, metric_type, scope)
- **Entities**:
  - `ChunkCoverage` (chunk_id, best_match_score, matched_question_id, is_covered)
  - `CoverageGap` (chunk_id, chunk_text, gap_severity, suggested_questions[])
- **Value Objects**:
  - `DistanceMetric` (type: cosine|euclidean|manhattan, value)
  - `CoverageScore` (value: 0-1, threshold: 0-1)
  - `EmbeddingVector` (dimensions, values)
- **Domain Events**:
  - `CoverageComputed`, `CoverageBelowThreshold`
  - `MissedContextDetected`, `CoverageGapIdentified`
  - `RefinementTriggered`, `CoverageTargetMet`

## Consequences
**Benefits:**
- Embedding-based coverage provides semantic similarity rather than keyword matching
- Per-topic aggregation enables targeted improvement of weak areas
- Integration with TreeMap provides visual coverage assessment alongside quality metrics
- BGE-Large-EN model provides strong multilingual embedding capabilities

**Tradeoffs:**
- Coverage computation is hidden in Databricks notebooks, limiting transparency
- No UI control for coverage thresholds or iterative refinement triggers
- Single embedding model (BGE-Large-EN) may not capture domain-specific nuances
- No chunk-level coverage visibility in the UI (only topic-level averages)
- Iterative refinement loop is not automated end-to-end

## Technical Details
- **Embedding Model**: `databricks-bge-large-en` hosted on Databricks serving endpoint
- **Chunk Configuration**: chunk_size=512, chunk_overlap=0 (from config.py)
- **Coverage Storage**: `coverage` field per Q/A document in MongoDB, scaled 0-1
- **Aggregation**: Topic-level mean coverage computed via Pandas, displayed as percentage (0-100)
- **Visualization**: Part of TreeMap component with `coverage_average` metric option
- **Potential Enhancement**: Implement HNSW index for fast approximate nearest neighbor search on coverage computations

## Delivery — 2026-04-28

### What shipped
- `CoverageService.generate_coverage_report(question_set_id, metric=None)` now filters by metric, excludes `regeneration_request` records, prefers the most recent report by `calculated_at`, and returns an `available_metrics` list so the UI can offer switcher options without a second round-trip.
- `CoverageService.get_threshold_config(user_id)` / `save_threshold_config(user_id, threshold, metric)` persist per-user coverage configuration under `{type: "threshold_config"}` docs in the existing `coverage_results` collection.
- `CoverageService.get_coverage_heatmap` now honours a `metric` query parameter and surfaces the metric back in the response payload.
- REST endpoints added/extended in `app.py`:
  - `GET /coverage/threshold_config` — per-user config (header `x-forwarded-preferred-username`).
  - `POST /coverage/configure_threshold` — accepts `{threshold, metric}`; validates metric.
  - `GET /coverage/heatmap/{id}?metric=…` and `GET /coverage/gaps/{id}?metric=…` — metric-aware reports.
  - `POST /coverage/regenerate/{id}` — body `{threshold?, metric?}`; computes missed chunks from the persisted report and calls `trigger_regeneration`, returning the threshold, metric, and overall_coverage alongside the regeneration confirmation.
- Redux slice `QualityCoverageSlice.js` adds `configureCoverageThreshold`, `fetchCoverageThresholdConfig`, `triggerCoverageRegeneration` thunks plus backward-compatible overloads on `fetchCoverageHeatmap` / `fetchCoverageGaps`.
- `QualityCoveragePanel.jsx` coverage tab adds a distance-metric dropdown (Cosine / Euclidean / Manhattan), "Save as Default" button, saved-config display line, a "Regenerate Low-Coverage Q/A" action in the gaps panel, and inline feedback after the regeneration request is queued.

### Design rationale
- **Why store metric alongside threshold**: the choice of distance metric materially changes what "70% coverage" means (cosine is scale-invariant; euclidean is magnitude-sensitive). Persisting them together avoids a situation where a user sets a threshold under one metric and the next session silently evaluates against another.
- **Why `POST /coverage/regenerate/{id}` instead of folding it into `/gaps`**: regeneration mutates state (writes a `regeneration_request` doc that downstream pipelines poll). GETs should stay idempotent; the mutation lives on its own endpoint so dashboards can read gaps freely without queuing work.
- **Why "most recent by `calculated_at`" fallback**: different metrics may have been computed at different times, and a user who asks for "the latest report" without specifying a metric should not get an arbitrary one — they should get whichever metric was last run, so the on-screen numbers match the last explicit action.
- **Why `manhattan` in the UI but `cityblock` in scipy**: users understand "manhattan distance"; scipy's canonical name is `cityblock`. Normalisation happens at the service boundary (both on write and read) so the backend remains consistent with scipy while the UI remains idiomatic.
- **Why "Regenerate" is disabled when `passed === true`**: surfacing the button when there's nothing to regenerate implies the system will do useful work on click. Disabling it (rather than showing a toast) keeps the primary action visually dominant only when it's actionable.
