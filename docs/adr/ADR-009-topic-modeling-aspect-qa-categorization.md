# ADR-009: Topic Modeling & Aspect-based QA Categorization

## Status
Implemented (v2 — inline BERTopic pipeline). Topic similarity / overlap detection (`POST /topics/similarity`) delivered 2026-04-30 — exact-name + token-overlap fuzzy matching with QA-weighted overlap, configurable threshold, and a question-set-to-question-set helper (30 new service unit tests). Topic coverage gap analysis (`POST /topics/coverage-gaps`) delivered 2026-04-30 — sparse/dominant/missing-expected breakdowns with Gini + Shannon entropy + coverage-ratio distribution metrics and an optional expected-topics diff (37 new service unit tests).

## Context
The patent describes a Topic/Aspect Model that categorizes generated Q/A pairs into meaningful topics and aspects. This categorization enables targeted evaluation, quality assessment per topic area, and identification of underrepresented topics in the ground truth. The topic model creates a hierarchical structure that supports drill-down analysis from broad categories to specific sub-topics.

**v1 (seal-dev):** Topic modeling executed via Databricks notebooks (`Jobs/topic_modelling_rule_llm_QnA_dspy.ipynb`) using Spark UDFs.

**v2 (current):** Topic modeling runs inline in `QnAGenerationService._run_topic_modeling()` using BERTopic with Databricks embeddings (via OpenAI-compatible API), UMAP, HDBSCAN, and CountVectorizer. All computation is local CPU except the embedding API call.

## Decision
Implement topic modeling and aspect-based categorization:

1. **Automatic Topic Assignment**: During Q/A generation, assign each question-answer pair to a discovered topic using topic modeling algorithms (BERTopic or LDA via DSPy pipeline).
2. **Hierarchical Topic Structure**: Build parent-child topic hierarchies where broader topics contain more specific sub-topics.
3. **Topic-based Quality Metrics**: Aggregate quality, grammatical accuracy, and coverage scores per topic.
4. **Topic Filtering**: Enable filtering of Q/A pairs, evaluations, and reports by topic name.
5. **Topic Listing**: Provide API endpoint to list unique topics across evaluations for report filtering.

## Patent Reference
- Claims: 12 (topic model for QA categorization), 13 (aspect-based categorization), 14 (hierarchical topic structure)
- Figures: FIG 8 (Topic/Aspect Model), FIG 9 (hierarchical topic tree)

## Implementation Status
- [x] Topic name assignment per Q/A pair (`topic_name` field in MongoDB)
- [x] Hierarchical topic structure (`hierarchical_topics` field with Parent/Child relationships)
- [x] Topic-based quality aggregation in TreeMap
- [x] Topic filtering in ground truth review (Review component)
- [x] Topic-based report generation (`report_intent: 'topic'`)
- [x] Topic listing API (`/evaluation/list_topics`)
- [x] Topic list in Redux state (`fetchTopicList` thunk)
- [x] Topic-based evaluation result filtering
- [x] BERTopic pipeline in `QnAGenerationService._run_topic_modeling()` — OpenAIBackend (Databricks bge-large-en) + UMAP + HDBSCAN + CountVectorizer + ClassTfidfTransformer
- [x] Unique topic extraction from API data for filter dropdowns
- [ ] Topic model retraining when new documents are added
- [ ] Cross-collection topic alignment
- [x] Topic similarity/overlap detection — delivered 2026-04-30 via `POST /topics/similarity`
- [ ] Manual topic assignment/correction by SMEs
- [x] Topic coverage gap analysis — delivered 2026-04-30 via `POST /topics/coverage-gaps`

## Domain Model (DDD)
- **Bounded Context**: Topic Classification
- **Aggregates**:
  - `TopicModel` (model_id, topics[], hierarchy{}, version)
  - `TopicAssignment` (qa_pair_id, topic_name, confidence)
- **Entities**:
  - `Topic` (topic_id, topic_name, parent_topic_id, children[])
  - `TopicHierarchy` (root_topic, levels, total_topics)
- **Value Objects**:
  - `HierarchicalTopicNode` (parent_id, parent_name, child_left_id, child_left_name, child_right_id, child_right_name)
  - `TopicMetrics` (quality_average, grammatical_accuracy_average, coverage_average)
  - `TopicFilter` (selected_topics[], filter_mode)
- **Domain Events**:
  - `TopicModelTrained`, `TopicAssigned`
  - `TopicHierarchyBuilt`, `TopicMerged`
  - `UnderrepresentedTopicDetected`

## Consequences
**Benefits:**
- Automatic topic categorization eliminates manual labeling effort
- Hierarchical structure enables both overview and detailed quality analysis
- Topic-based filtering provides focused views for SME review
- Cross-cutting topic analysis in reports enables identifying weak areas across evaluations
- DSPy integration provides a programmatic, reproducible topic modeling pipeline

**Tradeoffs:**
- Topic quality depends on the underlying topic model (BERTopic/LDA), which may produce noisy topics
- Hierarchical topic structure is stored redundantly per Q/A document rather than normalized
- Topic names from automated models may be unintuitive and require manual curation
- No mechanism to retrain topic model when corpus evolves
- Topic uniqueness is determined by string matching on `topic_name`, which is fragile

## Technical Details
- **Topic Storage**: `topic_name` field per Q/A document in MongoDB `generated_qna` collection
- **Hierarchy Storage**: `hierarchical_topics` field containing dict of parent-child relationships
- **Topic Listing**: Distinct query on `topic_name` across evaluation results, filtered by user_name
- **Aggregation**: Pandas groupby on `topic_name` computing mean quality, grammatical_accuracy, coverage
- **Frontend Filtering**: Unique topics extracted from API data via `Set` for dropdown population
- **Report Integration**: `/evaluation/list_topics` endpoint extracts unique topics from nested evaluation result arrays
- **BERTopic Pipeline**: `QnAGenerationService._run_topic_modeling()` in `services/qna_generation_service.py`. Uses OpenAIBackend with Databricks `bge-large-en` embeddings (batch_size=28), UMAP (random_state=42), HDBSCAN (min_cluster_size=2, euclidean, eom), CountVectorizer (ngram 1-3, english stop words), ClassTfidfTransformer (reduce_frequent_words=True). Pads short document lists (<5) for BERTopic minimum requirement. Falls back to single "general" topic if BERTopic dependencies unavailable.

## Delivery — 2026-04-30 (Topic similarity/overlap detection)

**What shipped**
- Pure function `default_topic_similarity(topics_a, topics_b, *, token_overlap_threshold=0.5, sample_size=20)` in `services/topic_similarity_service.py`. Accepts flexible input shapes: list of `{topic_name, qa_count}` dicts, list of plain strings, list of `(name, count)` tuples, or a bare `{name: count}` dict. Returns `{exact_matches, exact_match_count, similar_pairs, similar_pair_count, only_in_a, only_in_a_count, only_in_b, only_in_b_count, similarity: {name_jaccard, qa_weighted_overlap_a, qa_weighted_overlap_b, combined}, summary, sample_size, token_overlap_threshold, skipped_reason}`. Exact matches use case-sensitive name equality; fuzzy pairs use lowercased regex-based token extraction (`[A-Za-z0-9]+`) and set Jaccard, threshold default 0.5 clamped to `[0, 1]`.
- `TopicSimilarityService.similarity_between_payloads()` wrapper + `similarity_between_sets(question_set_id_a, question_set_id_b, *, user_name=None, ...)` which aggregates `generated_qna` by `topic_name` via in-memory `Counter` (no `$group` pipeline, so `FakeCollection` works). Blank `question_set_id` rejected with `ValueError`. Result echoes both question_set_ids.
- `POST /topics/similarity` endpoint dispatching to inline or lookup mode by presence of `topics_a`/`topics_b` in the request body.
- 30 unit tests (24 pure-function + 6 service-level) covering: both-None input, empty lists, non-list inputs coerced, identical / fully-disjoint distributions, list-of-strings shape, tuple-list shape, dict shape, blank-entry filtering, duplicate aggregation, fuzzy token overlap with default threshold, high-threshold exclusion, threshold clamping above/below bounds, invalid-threshold fallback, case-insensitive tokens vs case-sensitive exact match, QA-weighted overlap math, sample_size cap, sample_size=0, similar-pair sort-by-overlap-desc, best-match-per-a selection, similar-pair consumes only-in lists, summary totals, JSON roundtrip, empty-b handling, plus service-level tests for delegation, blank-arg rejection (2 paths), empty-db echo, end-to-end aggregation over `generated_qna`, user_name filter, and blank-topic-name doc filtering.

**Design rationale**
- **Why a separate service rather than extending `QnAGenerationService`:** the generation service lazy-imports `databricks_langchain`, BERTopic, UMAP, and HDBSCAN the moment it's touched. Topic similarity is pure data — a set operation over `topic_name` strings already in MongoDB — so it doesn't need any of that heavy dependency tree. Keeping the service module-level import-safe means the conflict-check endpoint stays fast to initialise and works in CI environments where the ML stack isn't installed.
- **Why in-memory aggregation instead of a Mongo `$group` pipeline:** the project's `FakeCollection` test fixture returns `[]` from `aggregate()` by default (not worth mocking a full pipeline engine), so every service that needs to work under `fake_db` must avoid `$group`. The tradeoff is one extra pass over the topic docs — bounded by `<10K` docs per question_set in practice, with a narrow projection (`{topic_name: 1}`) that keeps the payload small. Same pattern ADR-014's conflict detection service follows.
- **Why case-sensitive exact match but case-insensitive fuzzy:** operators expect `Geography` and `Geography` to be the same topic (exact), but `Geography` vs `geography` to surface as a *similar pair* — probably the same concept but stored inconsistently, which is the exact thing this endpoint is built to flag. Collapsing to lowercase for exact matching would silently hide the inconsistency the operator needs to see.
- **Why token overlap instead of edit distance or embedding cosine:** topic names are short (1–5 words) and noisy (`machine_learning`, `ML models`, `machine learning basics`). Token-set Jaccard handles underscore-vs-space and word-reorder cases cleanly, is deterministic across runs, and is zero-dependency. Edit distance would call `machine learning` vs `machine_learning` a big distance because of the underscore, even though tokens match 1:1. Embedding cosine would work but reintroduces the embedding endpoint dependency this service is explicitly avoiding.
- **Why best-match-per-a-name (not all-pairs):** if "machine learning" is in A and both "machine learning models" and "machine learning basics" are in B, the operator wants one suggested merge (the highest-overlap pair), not two. Returning all pairs creates a fan-out where dedup decisions cascade unpredictably; returning best-per-a-name keeps the merge UX "one suggestion → one decision."
- **Why `similar_pairs` consumes entries from `only_in_a`/`only_in_b`:** if "machine learning" (A-only at the name level) pairs with "ML models" (B-only at the name level) as a similar pair, the operator doesn't also want to see them in the "only here" lists — that would double-count. Filtering the "only" lists to just the genuinely-unique-no-similar-pair names makes the three buckets (exact, similar, only) mutually exclusive and the counts add up to the union cleanly.
- **Why QA-weighted overlap is reported separately for A and B:** the typical operator question is "is my new question set covering the same ground as the old one?" — a 20/100 QA overlap on the A side means 80% of the old set is NEW territory in B. A single combined score would hide that asymmetry. Keeping both sides exposes the story "A has 80% of its QAs in topics B also has, but B only has 40% of its QAs in topics A has" — which is the asymmetric shape most corpus-evolution questions actually care about.
- **Why `combined = (name_jaccard + avg(qa_weighted_overlap)) / 2`:** name overlap and QA-volume overlap both matter but measure different things. A question set with one giant topic and many small ones could have very different name_jaccard and qa_weighted_overlap. The dashboard badge needs one number; averaging the name score with the mean of the two QA-weighted scores gives "set-similarity at-a-glance" without overweighting either dimension. Callers who care about either individually can read them directly from `similarity`.
- **Why flexible input shapes (dict / tuples / strings / dicts):** the frontend has topic data in different shapes at different points: the report view has `[{topic_name, qa_count}]`, the Redux `fetchTopicList` slice has a bare list of strings, and ad-hoc explorations from the MongoDB shell produce `Counter`-style dicts. Supporting all of them means the endpoint can take whatever the caller has without a client-side shim layer. Unknown shapes degrade to `[]` rather than raise.
- **Why threshold default of 0.5:** 0.5 means "half the tokens match" — enough to flag `machine learning` vs `machine learning models` (2/3 = 0.667) but not `learning` vs `machine learning` (1/2 = 0.5 — right at the edge, conservatively included). Below 0.5 produces too many false positives on stop-word-heavy topic names; above 0.5 misses the typical "slightly reworded" case this endpoint targets. Operators who want stricter can bump to 0.7 or 0.8.
- **Why malformed topic entries are dropped silently:** one bad dict entry in a 500-topic list shouldn't refuse the whole comparison. The `skipped_reason` field is reserved for whole-input failure modes (both inputs missing) rather than per-entry issues — following the same "best-effort report" contract ADR-008's graph diff uses.
- **Why blank `user_name` filter is opt-in, not default:** topic distributions are often tenant-scoped in production (Alice's question sets don't concern Bob), but a tenant-admin "show me topic overlap across all sets on this box" view needs the unfiltered path. Making `user_name` an optional filter on the same endpoint covers both cases without a second endpoint.

## Delivery — 2026-04-30 (Topic coverage gap analysis)

**What shipped**
- Pure function `default_topic_coverage_gap_analysis(topics, *, min_qa_threshold=5, dominant_top_n=5, expected_topics=None, sample_size=20)` in `services/topic_coverage_service.py`. Accepts the same four input shapes as `topic_similarity_service` (list of `{topic_name, qa_count}` dicts, list of strings, `(name, count)` tuples, or a bare `{name: count}` dict). Returns `{total_topics, total_qas, mean_qas_per_topic, median_qas_per_topic, sparse_topics, sparse_topic_count, dominant_topics, dominant_topic_count, missing_expected, missing_expected_count, unexpected_topics, unexpected_topic_count, distribution: {gini, entropy, normalized_entropy, coverage_ratio, max_share}, summary: {min_qa_threshold, dominant_top_n, has_expected_list}, sample_size, skipped_reason}`. Sparse topics include `deficit = threshold - qa_count` sorted deficit-desc then alphabetically. Dominant topics are the top-N by qa_count with `share = qa_count / total_qas`, sorted count-desc. Invalid threshold falls back to 5; negative values coerce to 0; `threshold = 0` suppresses the sparse bucket and sets `coverage_ratio = 1.0` by definition.
- `TopicCoverageService.analyze_coverage_payload(topics, ...)` wrapper + `analyze_coverage_for_set(*, question_set_id, user_name=None, min_qa_threshold=5, dominant_top_n=5, expected_topics=None, sample_size=20)` which aggregates `generated_qna` by `topic_name` via in-memory `Counter` over `find(query, {topic_name: 1})` — no `$group` pipeline, so `FakeCollection` works. Result echoes `question_set_id` for client-side correlation.
- `POST /topics/coverage-gaps` endpoint dispatching to the payload path when `topics` is supplied, otherwise to the question-set lookup path.
- 37 unit tests (30 pure-function + 7 service-level) covering: None / empty / non-list input, single-topic-above-threshold, all-topics-sparse with deficit ordering, dominant top-N sort + cap + `top_n=0` suppression, `threshold=0` suppression with `coverage_ratio=1.0`, Gini zero for uniform / high for concentrated, entropy zero for single topic / normalised=1.0 for uniform, coverage_ratio math, max_share math, expected-topics missing+unexpected detection, expected=None skip, empty expected means all-unexpected, expected with zero observed topics, duplicate aggregation, blank/malformed topic filtering, sample_size cap + zero, invalid-threshold fallback, negative-threshold coercion, all three input shapes, JSON roundtrip, mean/median computation, plus service-level tests for payload delegation, blank-arg rejection (2 paths), empty-db echo, `generated_qna` aggregation + id echo, user_name filter, blank-topic-name filtering, and threshold+expected pass-through.

**Design rationale**
- **Why a separate service rather than extending `TopicSimilarityService`:** similarity compares two distributions; coverage analyses one. Bundling them would force every caller to load data they don't need (similarity has two question sets; coverage has one). Keeping the services focused also means each can evolve independently — e.g. adding a target-distribution chi-square test to coverage later without polluting the similarity API. Same reasoning as ADR-008's graph-diff service living separately from `KnowledgeGraphService`.
- **Why reuse the same flexible input shapes as `topic_similarity_service`:** operators already learned that contract for `/topics/similarity` 30 minutes ago (iter 55). Accepting an identical payload on `/topics/coverage-gaps` means the dashboard's topic-distribution widget can POST to either endpoint with the same body, and ad-hoc Mongo-shell explorations with `Counter` output "just work" on both. Divergence on a tiny detail like this is the exact thing that makes the API surface harder to remember a month from now.
- **Why Gini + Shannon entropy + max-share rather than a single metric:** each answers a different operator question. Gini is "is my QA budget evenly split across topics?" — an inequality score. Entropy is "how predictable is a random QA's topic?" — an information score. Max-share is "does any one topic dominate?" — the gut-check. Collapsing to one would hide cases like "uniform-across-10-topics" (Gini=0, entropy=log(10)) vs "2-large-8-tiny" (Gini≈0.5, entropy much lower) which look identical at "one-number-summary" resolution. Normalised entropy is reported alongside raw because log-base is unintuitive for a dashboard badge.
- **Why `coverage_ratio` is a separate metric from the sparse list:** operators want both "how bad is the problem?" (ratio — 40% of topics are under-covered) and "which specifically?" (list — `Physics` is at 1 QA, `Chemistry` at 2). A single number without the list forces drilling-in; a list without a number forces counting. Having both in the same response lets the frontend render a header stat plus a table without a second round-trip.
- **Why `deficit = threshold - qa_count` per sparse entry:** the "fix-first" order on the SME-review screen is largest-deficit-first ("this topic needs 8 more QAs, prioritise it"), not alphabetical and not smallest-count-first. Exposing deficit as a first-class field means the frontend doesn't have to recompute it on every render, and a future report can rank corpus-coverage gaps across question sets by summed deficit without any client-side math.
- **Why threshold default is 5 rather than a percentile:** the underlying generation pipeline (`QnAGenerationService._run_topic_modeling`) already uses `min_cluster_size=2` in HDBSCAN — anything that survives that cut has at least 2 QAs. Real coverage in production runs typically sees 5–20 QAs per topic, so "< 5" is a conservative floor that flags truly sparse topics without false positives on small-but-adequate clusters. Percentile-based thresholds (e.g. "bottom 20%") don't translate to "you need more corpus"; they translate to "somebody's always in the bottom 20% by definition," which isn't actionable.
- **Why sparse threshold=0 is supported and means "no sparse detection":** a caller focused on distribution shape (Gini, entropy) shouldn't be forced to also opine on what counts as sparse. `threshold=0` opts out of the sparse bucket cleanly while keeping the rest of the analysis meaningful. The `coverage_ratio=1.0` special-case under threshold=0 is consistent with "coverage ratio is the fraction of topics at-or-above threshold" — with no threshold, everyone is covered by definition.
- **Why `dominant_top_n` is capped dynamically (no error on N > total_topics):** operators set `top_n=5` by default and forget, then run against a set with 3 topics. Returning 3 dominant topics rather than erroring is the principle-of-least-surprise behaviour — the response's `dominant_topic_count` tells the frontend the actual count so badges render correctly.
- **Why `expected_topics` supports missing AND unexpected:** a new question set might drop topics that the old set had (missing) and also grow topics that weren't planned (unexpected). The diff view needs both sides to answer "is this set aligned with our schema?" — collapsing to one direction would hide whichever gap the operator happened to not anticipate.
- **Why missing-expected is returned even when observed is empty:** if the caller passes `expected_topics=["Geography", "Physics"]` and `topics=[]`, the response `missing_expected = ["Geography", "Physics"]` is the most useful answer — "you expected these two and the set is empty." Silently returning an empty analysis would force the caller to do the subtraction themselves, defeating the point.
- **Why empty `expected_topics=[]` is distinct from `expected_topics=None`:** `None` means "operator didn't express an expectation, skip the diff." `[]` means "operator explicitly expects zero topics, so every observed topic is unexpected." The `summary.has_expected_list` flag disambiguates the two for downstream consumers that need to render "no expectations set" vs "expectations not met."
- **Why the service echoes `question_set_id` but `topic_similarity` echoes both ids:** the similarity endpoint compares two sets and callers need to know which is A vs B in the response. The coverage endpoint works on one set, so a single echoed id is enough. Mirroring the similarity response shape exactly would add a `question_set_id_b=null` field that's just noise.
- **Why Gini / entropy are clamped and rounded to 4 decimals:** float-precision drift in the standard Gini formula occasionally pushes the result a hair past `[0, 1]` (e.g. 1.0000000000000002), which breaks dashboard rendering code that asserts bounds. 4 decimals is enough precision for "is this bad?" judgement and avoids the cliff at 15-digit float noise. Same rounding convention as `topic_similarity_service` (consistency across the adjacent endpoint).
