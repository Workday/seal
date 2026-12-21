# ADR-004: Quality Subsystem & Metrics Framework

## Status
Implemented

## Context
The patent describes a Quality Subsystem that validates generated Q/A pairs across multiple dimensions: grammatical accuracy, factual accuracy, coverage completeness, and toxicity. Quality checks serve as gates before ground truth is finalized and used for evaluation. The system must provide quantifiable quality scores that can be aggregated and visualized per topic.

The current platform computes quality, grammatical accuracy, and coverage scores per generated Q/A pair, stores them in MongoDB, and visualizes them through a TreeMap component that displays hierarchical topic-based quality metrics.

## Decision
Implement a multi-dimensional quality framework with the following metrics:

1. **Quality Score**: Overall quality assessment of generated Q/A pairs (0-1 scale, displayed as percentage).
2. **Grammatical Accuracy**: Validates linguistic correctness of questions and answers.
3. **Coverage Score**: Measures how well the generated questions cover the source document content.
4. **Topic-based Aggregation**: Group quality metrics by topic name, compute averages, and display in hierarchical TreeMap.
5. **User Feedback Loop**: Allow SMEs to provide feedback and comments per topic via the TreeMap interface.

Quality scores are computed during the Databricks job execution and stored alongside Q/A pairs. The TreeMap visualization provides a hierarchical view using Nivo TreeMap library, with drill-down from parent topics to child topics showing quality, grammatical accuracy, and coverage averages.

## Patent Reference
- Claims: 9 (grammar checking), 10 (accuracy verification), 11 (coverage evaluation), 12 (toxicity detection)
- Figures: FIG 6 (Quality Subsystem), FIG 7 (quality metrics dashboard)

## Implementation Status
- [x] Quality score computation and storage per Q/A pair
- [x] Grammatical accuracy score computation and storage
- [x] Coverage score computation and storage
- [x] Topic-based metric aggregation (`generate_treemap_graph` in utils.py)
- [x] Hierarchical TreeMap visualization (Nivo ResponsiveTreeMap)
- [x] Topic feedback mechanism (`/groundtruth_generation/treemap_feedback`)
- [x] Per-topic drill-down with quality/grammatical_accuracy/coverage averages
- [x] Hierarchical topic tree construction from parent-child relationships
- [~] LLM-based question validation (`llm_question_validator.py`) - validates relevance
- [~] Logical question filtering (`logical_question_filtering.py`) - validates structure
- [x] Toxicity scoring via LLM (`QualityService.assess_toxicity()` in `services/quality_service.py`)
- [x] Bias detection via LLM (`QualityService.assess_bias()` in `services/quality_service.py`)
- [x] Quality threshold gates with configurable thresholds (`apply_quality_gates()`, `configure_thresholds()`, persisted in `quality_config` collection)
- [x] Quality trend tracking over time (`get_quality_trends()` with date-grouped MongoDB aggregation)
- [x] Automated re-generation for low-quality Q/A pairs (`trigger_regeneration()` marks with `needs_regeneration=True`)
- [x] LLM-based scoring of existing Q/A pairs (`score_existing_qa()` in `services/ground_truth_service.py`)
- [x] Aggregate quality composite score (`compute_aggregate_quality()` — weighted: grammar 0.20, accuracy 0.25, coverage 0.20, toxicity 0.20 inverted, bias 0.15 inverted)
- [x] Quality report with pass/fail gate counts (`get_quality_report()`)
- [x] Synthetic TreeMap hierarchy for flat/trace-imported data (auto-detects missing `hierarchical_topics`)

## Domain Model (DDD)
- **Bounded Context**: Quality Assurance
- **Aggregates**:
  - `QualityAssessment` (question_set_id, topic_scores[], overall_score)
  - `TopicQuality` (topic_name, quality_average, grammatical_accuracy_average, coverage_average)
- **Entities**:
  - `QualityMetric` (metric_type, score, threshold)
  - `TopicFeedback` (topic_name, feedback, comments)
- **Value Objects**:
  - `QualityScore` (value: 0-1)
  - `GrammaticalAccuracy` (value: 0-1)
  - `CoverageScore` (value: 0-1)
  - `HierarchicalTopic` (parent_id, parent_name, child_left_id, child_left_name, child_right_id, child_right_name)
- **Domain Events**:
  - `QualityAssessed`, `QualityBelowThreshold`
  - `FeedbackSubmitted`, `TopicFlagged`
  - `ReGenerationTriggered`

## Implementation Details (v2, April 2026)

### QualityService (`services/quality_service.py`)
- Uses `ChatDatabricks` with explicit `WorkspaceClient(host, token)` auth pattern (not default auth chain)
- LLM-based batch scoring: sends 20 Q/A pairs per batch, LLM returns one numeric score (0.0-1.0) per line
- `QualityThresholds` Pydantic model: `grammar_min=0.6`, `accuracy_min=0.7`, `coverage_min=0.5`, `toxicity_max=0.1`, `bias_max=0.1`
- Thresholds persisted in `quality_config` MongoDB collection (type: `quality_thresholds`)
- Scores stored back to `generated_qna` documents via `store_scores()` (sets `toxicity_score`, `bias_score` fields)

### Score Existing Q/A (`services/ground_truth_service.py:score_existing_qa`)
- Retroactive LLM scoring for Q/A pairs that lack quality metrics (e.g., trace-imported data)
- Batch of 10 pairs, LLM returns strict JSON array with `quality`, `coverage`, `grammatical_accuracy` per pair
- Updates each document in `generated_qna` collection via `update_one`

### API Endpoints
| Method | Path | Description |
|--------|------|-------------|
| POST | `/quality/assess` | Run toxicity+bias assessment |
| GET | `/quality/report/{question_set_id}` | Full quality breakdown |
| POST | `/quality/configure_thresholds` | Persist thresholds |
| GET | `/quality/trends/{question_set_id}` | Quality trends over time |
| POST | `/quality/gate_check` | Run quality gate validation |
| POST | `/quality/trigger_regeneration` | Mark low-quality pairs for regeneration |
| GET | `/quality/aggregate/{question_set_id}` | Composite weighted score |
| POST | `/groundtruth/score/{question_set_id}` | Score existing Q/A pairs via LLM |

### Frontend
- "Score Quality" button in `Review.jsx` triggers `scoreGroundTruth` thunk
- Quality/Coverage panel in `QualityCoveragePanel.jsx` shows reports, trends, gate check results
- Redux slice: `QualityCoverageSlice.js` with thunks for all quality endpoints

## Consequences
**Benefits:**
- Multi-dimensional quality scoring provides comprehensive Q/A validation
- Topic-based aggregation enables targeted quality improvement
- Hierarchical TreeMap provides intuitive visualization of quality distribution
- User feedback loop enables SME-driven quality refinement

**Tradeoffs:**
- Quality metrics are computed in Databricks notebooks, making the scoring logic opaque
- ~~No configurable quality thresholds in the UI~~ — Now configurable via `configure_thresholds()` API and persisted in MongoDB
- Feedback is stored per topic_name without versioning, so re-running overwrites previous feedback
- ~~TreeMap only shows the latest question set's quality, no historical comparison~~ — Now has `get_quality_trends()` for date-grouped historical data
- Grammatical accuracy field is misspelled as `gramatical_accuracy` in the database schema

## Technical Details
- **Quality Aggregation**: Pandas groupby on `topic_name`, computing mean for quality, grammatical_accuracy, and coverage, then scaling to 0-100 range
- **TreeMap Data**: Hierarchical topic structure built from `hierarchical_topics` field containing Parent_ID/Name and Child_Left/Right_ID/Name pairs
- **Feedback Storage**: MongoDB update_many on `topic_name` field, setting `feedback` and `comments` fields
- **Visualization**: Nivo `ResponsiveTreeMap` with configurable metric selection (quality_average, grammatical_accuracy_average, coverage_average)
- **Metric Selection**: Frontend dropdown allows switching between quality, grammatical accuracy, and coverage views
