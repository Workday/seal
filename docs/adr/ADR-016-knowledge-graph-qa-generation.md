# ADR-016: Knowledge Graph-based QA Generation

## Status
Implemented — graph-based coverage gap analysis added 2026-04-30 (iter 57)

## Context
The patent describes graph-based Q/A generation (Claim 6) as one of the multi-method ground truth generation strategies. The v1 notebooks stored a `networkx_json` field from BERTopic hierarchical topic trees, but the v2 migration dropped this capability. The existing LLM and rule-based methods generate questions from flat text chunks, missing deeper semantic connections between entities across chunks.

Graph-based QA generation addresses this by:
1. Building a knowledge graph from corpus text using LLM-based entity/relationship extraction
2. Applying graph algorithms to identify important concepts, structural patterns, and anomalies
3. Generating questions that test multi-hop reasoning, relationship understanding, and coverage of graph-identified knowledge gaps

## Decision
Implement a comprehensive knowledge graph QA pipeline:

1. **LLM-based Entity & Relationship Extraction**: Use Databricks-hosted LLM (Llama 3.3 70B) to extract typed entities and weighted relationships from each text chunk. Batch processing with ThreadPoolExecutor for parallelism.

2. **Entity Resolution**: Deduplicate entities across chunks using rule-based matching (small sets) or LLM-based fuzzy resolution (50+ unique entities).

3. **NetworkX DiGraph Construction**: Build directed graph with:
   - Nodes: entities with type, description, mention count, source chunk references
   - Edges: relationships with type, description, confidence weight, source evidence

4. **Graph Analytics via NetworkX Algorithms**:
   - **Centrality**: PageRank (importance), betweenness (bridge concepts), eigenvector (influence), degree (connectivity)
   - **Community Detection**: Greedy modularity communities for topic clusters
   - **Anomaly Detection**: Articulation points (bridge nodes), bridge edges, structural holes (high betweenness + low clustering), outlier nodes (low degree in dense neighborhoods), hub nodes (degree > mean + 2σ)

5. **Graph-based QA Generation** (6 question strategies):
   - **Multi-hop** (25%): Questions requiring reasoning across 2-4 entity hops via shortest paths between high-PageRank nodes
   - **Relationship** (25%): Questions about specific entity relationships, prioritized by edge weight × node centrality
   - **Central Concept** (15%): Broad questions about top-PageRank entities and their graph neighborhoods
   - **Comparative** (10%): Comparison questions between same-type entities sharing common neighbors (Jaccard similarity)
   - **Anomaly** (15%): Questions targeting bridge nodes, structural holes, and hub entities — tests edge-case understanding
   - **Community** (10%): Questions about unifying themes within detected graph communities

6. **Graph Serialization**: Store NetworkX graph as `networkx_json` (node_link_data format) per QA document in MongoDB. Store analytics summary alongside.

7. **Integration**: "Graph" added as a `question_generation_type` option alongside existing "LLM" and "Rule" types.

## Patent Reference
- Claims: 6 (graph-based QA generation), 14 (hierarchical topic structure)
- Figures: FIG 5 (multi-method pipeline), FIG 8 (Topic/Aspect Model)

## Implementation Status
- [x] `KnowledgeGraphBuilder` — LLM-based entity/relationship extraction with batch processing
- [x] Entity resolution (rule-based + LLM fuzzy matching)
- [x] NetworkX DiGraph construction with typed nodes and weighted edges
- [x] `GraphAnalytics` — centrality, community detection, anomaly detection
- [x] `GraphQAGenerator` — 6 question strategies (multi-hop, relationship, central concept, comparative, anomaly, community)
- [x] Combined importance scoring (PageRank + betweenness + degree blend)
- [x] Graph serialization via `node_link_data` for MongoDB storage
- [x] `KnowledgeGraphService` high-level orchestrator
- [x] Integration into `QnAGenerationService.generate()` as "Graph" type
- [x] `graph_metadata` field per QA doc (strategy, hop_count, path, entities, scores)
- [ ] Graph visualization in frontend (force-directed layout)
- [ ] Cross-document graph merging
- [ ] Incremental graph updates (add chunks without full rebuild)
- [x] Graph-based coverage gap analysis in reports
- [ ] Entity embedding similarity for fuzzy node matching
- [ ] Temporal graph analysis (entity changes over time)

## Domain Model (DDD)
- **Bounded Context**: Knowledge Graph Generation
- **Aggregates**:
  - `KnowledgeGraph` (graph_id, collection_id, networkx_json, analytics, created_date)
  - `GraphQAPair` (qa_pair_id, question, answer, graph_metadata, question_strategy)
- **Entities**:
  - `GraphEntity` (node_id, label, entity_type, description, mention_count, source_chunks)
  - `GraphRelationship` (source_id, target_id, relation_type, description, confidence, source_chunks)
  - `GraphCommunity` (community_id, member_nodes[], theme)
- **Value Objects**:
  - `CentralityScores` (pagerank, betweenness, eigenvector, in_degree, out_degree)
  - `GraphAnomaly` (anomaly_type, affected_nodes, severity)
  - `ImportanceScore` (score: 0-1, components: {pagerank, betweenness, degree})
  - `QuestionStrategy` (enum: multi_hop, relationship, central_concept, comparative, anomaly_bridge, anomaly_structural_hole, anomaly_hub, community)
- **Domain Events**:
  - `KnowledgeGraphBuilt`, `EntitiesExtracted`, `EntitiesResolved`
  - `GraphAnalyticsComputed`, `AnomaliesDetected`, `CommunitiesDetected`
  - `GraphQAGenerated`, `MultiHopQuestionCreated`

## Consequences
**Benefits:**
- Multi-hop questions test deeper understanding than flat-text questions
- Graph centrality ensures questions focus on the most important concepts
- Anomaly detection surfaces edge cases and knowledge gaps that text-based methods miss
- Community detection aligns with BERTopic topics, providing cross-validation
- Comparative questions test nuanced understanding between similar entities
- Graph serialization enables future visualization and incremental updates
- `graph_metadata` per QA doc enables analytics on question quality vs. graph properties

**Tradeoffs:**
- LLM extraction adds ~1 API call per chunk (increases cost and latency)
- Entity resolution for large corpora (50+ entities) requires an additional LLM call per 100-entity batch
- Graph quality depends on LLM extraction accuracy — noisy entity/relationship extraction degrades downstream QA
- NetworkX in-memory graph limits corpus size (practical limit ~10K nodes/edges)
- No incremental update — full graph rebuild on new documents
- Community detection may not align perfectly with BERTopic topics

## Technical Details
- **Service**: `services/knowledge_graph_service.py` — `KnowledgeGraphService`, `KnowledgeGraphBuilder`, `GraphAnalytics`, `GraphQAGenerator`
- **Integration**: `services/qna_generation_service.py` — `_generate_graph_qna()` method, "Graph" in `question_generation_type`
- **LLM Client**: `databricks_langchain.ChatDatabricks` with `config.generic_model_name` (Llama 3.3 70B), temperature=0.2
- **Graph Library**: NetworkX `DiGraph` with `json_graph.node_link_data()` serialization
- **Algorithms Used**:
  - `nx.pagerank()` — node importance (weight-aware)
  - `nx.betweenness_centrality()` — bridge concept detection
  - `nx.eigenvector_centrality_numpy()` — influence scoring
  - `nx.in_degree_centrality()`, `nx.out_degree_centrality()` — connectivity
  - `nx.algorithms.community.greedy_modularity_communities()` — Louvain-like community detection
  - `nx.shortest_path()` — multi-hop path finding
  - `nx.articulation_points()` — bridge nodes
  - `nx.bridges()` — bridge edges
  - `nx.clustering()` — structural hole detection (low clustering + high betweenness)
- **Question Budget**: Default 30 per topic, allocated: 25% multi-hop, 25% relationship, 15% central concept, 10% comparative, 15% anomaly, 10% community
- **Storage**: `networkx_json` field per QA document (node_link_data format), `graph_metadata` field with strategy/scores
- **Batch Processing**: 5 chunks per batch, 3 parallel workers for LLM extraction
- **Entity Resolution Threshold**: <50 unique entities → rule-based; ≥50 → LLM-based (batches of 100)

## Delivery — 2026-04-30 (Graph-based coverage gap analysis)

### What shipped
- **Pure function** `default_graph_coverage_gap_analysis(graph, *, min_degree_threshold=1, sample_size=20)` in `services/graph_coverage_service.py` — walks a `node_link_data` dict directly (no NetworkX import) and returns `{isolated_nodes, low_connectivity_nodes, leaf_nodes, root_nodes, orphan_edges, degree_distribution, summary, sample_size, skipped_reason}`.
- **Service** `GraphCoverageService.analyze_coverage_payload(...)` + `analyze_coverage_for_topic(*, question_set_id, topic_name, user_name=None, ...)` — loads `networkx_json` from `generated_qna` via `find_one` with narrow projection; missing topic-graph → `skipped_reason="topic_graph_missing"`; blank inputs raise `ValueError`.
- **REST endpoint** `POST /knowledge-graph/coverage-gaps` — inline-vs-lookup dispatch (same shape as `/topics/coverage-gaps` and `/knowledge-graph/diff`), `ValueError` → HTTP 400.
- **Unit tests** `tests/test_graph_coverage.py` — 28 pure-function cases + 7 service-level cases against `fake_db` (35 total, all green).

### Design rationale
- **No NetworkX import at module level** — matches iter 54 `graph_diff_service` convention so the module stays import-safe when `databricks_langchain` is absent in the CI test env. We already have the edge pairs as tuples; a second in-memory pass over them is O(E) and avoids importing NetworkX at service-init time.
- **Accept both `"edges"` (≥3.6) and `"links"` (≤3.5)** — mirrors iter 54's graph_diff_service. When both exist and `edges` is non-empty, `edges` wins; the fallback only fires when `edges` is missing or empty.
- **Split in-/out-degree bookkeeping** — classification of leaf (out=0, in>0) vs root (in=0, out>0) vs isolated (total=0) depends on the asymmetry, not just total degree. Storing both counters lets us build all four buckets in a single pass through the edge list.
- **Orphan edges ≠ malformed edges** — endpoint-missing edges are flagged as graph-integrity issues (`orphan_edges` bucket, count reported). Source/target-missing entries are silently dropped (same best-effort contract as ADR-008 graph_diff). This preserves the signal: a populated `orphan_edge_count` means a real graph integrity issue, not parser noise.
- **`threshold ≤ 1` suppresses low-connectivity bucket** — at threshold=1 everything with degree ≥ 1 is already covered; everything with degree=0 is already surfaced via `isolated_nodes`. A separate low-connectivity bucket under threshold=1 would just duplicate isolated-node signal.
- **`threshold == 0` short-circuits `coverage_ratio` to 1.0** — "require at least 0 connections" is trivially satisfied by every node, including isolated ones. Treating it as `sum(d >= 0)/n == 1.0` matches the topic-coverage service (iter 56) convention.
- **Deficit-first sort on low-connectivity list** — operators fixing gaps want the worst-under-threshold nodes first (deficit = threshold − degree). Secondary sort is alphabetical for deterministic output under ties.
- **Directed-graph density `E / (n*(n−1))`** — consistent with NetworkX's `nx.density` on a DiGraph. Single-node graphs → 0.0 (no possible edges).
- **Gini + density + coverage_ratio are complementary** — density answers "how dense overall", Gini answers "how uneven", coverage_ratio answers "what fraction is healthy". An uneven but dense graph (one mega-hub, many spokes) shows high density + high Gini + low coverage_ratio, which no single metric captures on its own.
- **`skipped_reason` enum** — `"input_missing"` (None), `"invalid_graph_payload"` (non-dict / missing nodes+edges keys), `"topic_graph_missing"` (no matching doc in `generated_qna`). Downstream frontend can distinguish "no graph to analyse" from "analysed and found nothing interesting".
- **Empty-nodes-with-orphan-edges preserved** — when nodes is `[]` but edges reference phantoms, we still report the orphan count rather than returning early; this surfaces serialization bugs upstream instead of hiding them.
