"""Knowledge Graph Service for graph-based QA generation (ADR-016).

Builds a knowledge graph from document corpus using LLM-based entity/relationship
extraction, then uses NetworkX graph algorithms and anomaly detection to generate
high-quality, multi-hop, relationship-aware Q&A pairs.

Pipeline:
1. LLM extracts entities + relationships from text chunks
2. Entity resolution deduplicates across chunks
3. NetworkX DiGraph constructed with weighted edges
4. Graph analytics (centrality, communities, anomalies) computed
5. Graph-based QA generated: multi-hop, relationship, property, comparative, anomaly

Patent Reference: Claim 6 (graph-based QA generation)
"""

import json
import hashlib
import logging
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Dict, Any, Optional, Tuple

import networkx as nx
from networkx.readwrite import json_graph

from core import config

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# LLM Prompt Templates
# ---------------------------------------------------------------------------

ENTITY_EXTRACTION_PROMPT = """You are an expert knowledge graph builder. Extract entities and relationships from the given text chunk.

**Text Chunk:**
{chunk_text}

**Topic Context:** {topic_name}

**Instructions:**
1. Identify all significant entities (people, organizations, concepts, processes, metrics, regulations, products, technical terms).
2. Identify relationships between entities found IN THIS CHUNK.
3. Assign a confidence score (0.0-1.0) to each relationship.
4. Use consistent entity naming (e.g., always "Federal Reserve" not "the Fed").

**Output Format (strict JSON):**
{{
  "entities": [
    {{
      "name": "Entity Name",
      "type": "CONCEPT|PERSON|ORG|PROCESS|METRIC|REGULATION|PRODUCT|TECHNICAL_TERM",
      "description": "Brief one-sentence description from the text"
    }}
  ],
  "relationships": [
    {{
      "source": "Entity Name A",
      "target": "Entity Name B",
      "relation": "RELATION_TYPE",
      "description": "Natural language description of the relationship",
      "confidence": 0.85
    }}
  ]
}}

**Valid relation types:** PART_OF, CAUSES, DEPENDS_ON, DEFINED_BY, USED_FOR, CONTAINS, PRECEDED_BY, COMPARED_TO, EXAMPLE_OF, REGULATES, MEASURES, IMPLEMENTS, CONTRADICTS, SUPPORTS

Return ONLY the JSON object, no other text."""

ENTITY_RESOLUTION_PROMPT = """You are an entity resolution expert. Given these entity mentions from different text chunks, identify which ones refer to the same real-world entity.

**Entity Mentions:**
{entity_list_json}

**Instructions:**
- Group entities that refer to the same concept (e.g., "ML" and "Machine Learning").
- Choose the most canonical/complete name as the primary name.
- Return ONLY groups where merging is needed.

**Output Format (strict JSON array):**
[
  {{
    "canonical_name": "Machine Learning",
    "aliases": ["ML", "machine learning"]
  }}
]

Return ONLY the JSON array."""

GRAPH_QA_PROMPT = """Generate a {question_type} question based on the following graph context.

{context}

The question should test deep understanding, not surface-level recall.

**Output Format (strict JSON):**
{{"question": "...", "answer": "..."}}

Return ONLY the JSON object."""


def _parse_llm_json(content: str) -> Any:
    """Parse JSON from LLM response, handling markdown code blocks."""
    content = content.strip()
    if content.startswith("```"):
        content = content.split("```")[1]
        if content.startswith("json"):
            content = content[4:]
        content = content.strip()
    return json.loads(content)


def _node_id(name: str) -> str:
    """Generate stable node ID from entity name."""
    return hashlib.md5(name.lower().strip().encode()).hexdigest()[:12]


# ---------------------------------------------------------------------------
# Knowledge Graph Builder
# ---------------------------------------------------------------------------


class KnowledgeGraphBuilder:
    """Builds a NetworkX knowledge graph from text chunks using LLM extraction."""

    def __init__(self, llm_client, batch_size: int = 5, max_workers: int = 3):
        self.llm = llm_client
        self.batch_size = batch_size
        self.max_workers = max_workers

    def _extract_all_chunks(self, chunks: List[str], topic_name: str) -> List[Dict]:
        all_extractions: List[Dict] = []
        for batch_start in range(0, len(chunks), self.batch_size):
            batch = chunks[batch_start: batch_start + self.batch_size]
            with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
                futures = {
                    executor.submit(
                        self._extract_from_chunk, chunk, batch_start + i, topic_name,
                    ): batch_start + i
                    for i, chunk in enumerate(batch)
                }
                for future in as_completed(futures):
                    chunk_idx = futures[future]
                    try:
                        result = future.result()
                        if result:
                            result["chunk_idx"] = chunk_idx
                            all_extractions.append(result)
                    except Exception as e:
                        logger.warning("Extraction failed for chunk %d: %s", chunk_idx, e)
        return all_extractions

    def _add_entity_to_graph(
        self,
        graph: nx.DiGraph,
        ent: Dict,
        chunk_idx: int,
        canonical_map: Dict[str, str],
    ) -> None:
        canonical = canonical_map.get(ent["name"].lower(), ent["name"])
        nid = _node_id(canonical)
        if graph.has_node(nid):
            graph.nodes[nid]["mention_count"] += 1
            graph.nodes[nid]["source_chunks"].append(chunk_idx)
            return
        graph.add_node(
            nid,
            label=canonical,
            entity_type=ent.get("type", "CONCEPT"),
            description=ent.get("description", ""),
            source_chunks=[chunk_idx],
            mention_count=1,
        )

    def _add_relationship_to_graph(
        self,
        graph: nx.DiGraph,
        rel: Dict,
        chunk_idx: int,
        canonical_map: Dict[str, str],
    ) -> None:
        src = canonical_map.get(rel["source"].lower(), rel["source"])
        tgt = canonical_map.get(rel["target"].lower(), rel["target"])
        src_id, tgt_id = _node_id(src), _node_id(tgt)
        for nid, label in [(src_id, src), (tgt_id, tgt)]:
            if not graph.has_node(nid):
                graph.add_node(
                    nid, label=label, entity_type="UNKNOWN",
                    source_chunks=[chunk_idx], mention_count=1,
                )
        if graph.has_edge(src_id, tgt_id):
            graph[src_id][tgt_id]["weight"] = max(
                graph[src_id][tgt_id]["weight"], rel.get("confidence", 0.5),
            )
            graph[src_id][tgt_id]["source_chunks"].append(chunk_idx)
            return
        graph.add_edge(
            src_id, tgt_id,
            relation_type=rel.get("relation", "RELATED_TO"),
            description=rel.get("description", ""),
            weight=rel.get("confidence", 0.5),
            source_chunks=[chunk_idx],
        )

    def _populate_graph_from_extractions(
        self,
        graph: nx.DiGraph,
        all_extractions: List[Dict],
        canonical_map: Dict[str, str],
    ) -> None:
        for ext in all_extractions:
            chunk_idx = ext["chunk_idx"]
            for ent in ext.get("entities", []):
                self._add_entity_to_graph(graph, ent, chunk_idx, canonical_map)
            for rel in ext.get("relationships", []):
                self._add_relationship_to_graph(graph, rel, chunk_idx, canonical_map)

    def build(
        self,
        chunks: List[str],
        topic_name: str = "general",
    ) -> nx.DiGraph:
        """Extract entities/relationships from chunks and build graph.

        Returns NetworkX DiGraph with entities as nodes, relationships as edges.
        """
        G = nx.DiGraph()
        all_extractions = self._extract_all_chunks(chunks, topic_name)
        if not all_extractions:
            return G

        all_entities = []
        for ext in all_extractions:
            for ent in ext.get("entities", []):
                ent["source_chunk"] = ext["chunk_idx"]
                all_entities.append(ent)

        canonical_map = self._resolve_entities(all_entities)
        self._populate_graph_from_extractions(G, all_extractions, canonical_map)
        return G

    def _extract_from_chunk(self, chunk: str, chunk_idx: int, topic_name: str) -> Optional[Dict]:
        """Call LLM to extract entities and relationships from a single chunk."""
        prompt = ENTITY_EXTRACTION_PROMPT.format(
            chunk_text=chunk[:3000], topic_name=topic_name,
        )
        try:
            response = self.llm.invoke(prompt)
            return _parse_llm_json(response.content)
        except Exception as e:
            logger.warning("LLM extraction failed for chunk %d: %s", chunk_idx, e)
            return None

    def _resolve_entities(self, entities: List[Dict]) -> Dict[str, str]:
        """Resolve entity aliases. Returns {lowercase_alias: canonical_name}."""
        name_groups = defaultdict(list)
        for ent in entities:
            name_groups[ent["name"].lower()].append(ent)

        canonical_map = {}

        # Simple resolution for small entity sets
        if len(name_groups) < 50:
            for lower_name, group in name_groups.items():
                names = [e["name"] for e in group]
                canonical_map[lower_name] = max(set(names), key=names.count)
            return canonical_map

        # LLM resolution for larger sets
        entity_list = [
            {"name": ents[0]["name"], "type": ents[0].get("type", ""), "count": len(ents)}
            for lower, ents in name_groups.items()
        ]

        for i in range(0, len(entity_list), 100):
            batch = entity_list[i: i + 100]
            prompt = ENTITY_RESOLUTION_PROMPT.format(
                entity_list_json=json.dumps(batch, indent=2)
            )
            try:
                response = self.llm.invoke(prompt)
                groups = _parse_llm_json(response.content)
                for group in groups:
                    canonical = group["canonical_name"]
                    for alias in group.get("aliases", []):
                        canonical_map[alias.lower()] = canonical
                    canonical_map[canonical.lower()] = canonical
            except Exception as e:
                logger.warning("Entity resolution failed: %s", e)

        # Fill gaps
        for lower_name, group in name_groups.items():
            if lower_name not in canonical_map:
                canonical_map[lower_name] = group[0]["name"]

        return canonical_map


# ---------------------------------------------------------------------------
# Graph Analytics
# ---------------------------------------------------------------------------


class GraphAnalytics:
    """Compute graph metrics for QA quality scoring and anomaly detection."""

    def __init__(self, graph: nx.DiGraph):
        self.G = graph

    def compute_analytics(self) -> Dict[str, Any]:
        """Compute comprehensive graph analytics. Returns dict of metrics."""
        if self.G.number_of_nodes() == 0:
            return {"centrality": {}, "communities": [], "anomalies": {}, "stats": {}}

        undirected = self.G.to_undirected()

        analytics = {
            "stats": {
                "num_nodes": self.G.number_of_nodes(),
                "num_edges": self.G.number_of_edges(),
                "density": nx.density(self.G),
                "is_connected": nx.is_weakly_connected(self.G),
                "num_components": nx.number_weakly_connected_components(self.G),
            },
            "centrality": self._compute_centralities(),
            "communities": self._detect_communities(undirected),
            "anomalies": self._detect_anomalies(undirected),
        }
        return analytics

    def _compute_centralities(self) -> Dict[str, Dict[str, float]]:
        """Compute multiple centrality metrics."""
        results = {}

        # PageRank — overall importance in directed graph
        try:
            results["pagerank"] = nx.pagerank(self.G, weight="weight")
        except Exception:
            results["pagerank"] = {}

        # Betweenness — bridge nodes connecting different parts
        try:
            results["betweenness"] = nx.betweenness_centrality(self.G, weight="weight")
        except Exception:
            results["betweenness"] = {}

        # Degree centrality — most connected nodes
        results["in_degree"] = nx.in_degree_centrality(self.G)
        results["out_degree"] = nx.out_degree_centrality(self.G)

        # Eigenvector centrality on undirected version — influence
        try:
            undirected = self.G.to_undirected()
            results["eigenvector"] = nx.eigenvector_centrality_numpy(undirected, weight="weight")
        except Exception:
            results["eigenvector"] = {}

        return results

    def _detect_communities(self, undirected: nx.Graph) -> List[List[str]]:
        """Detect communities using greedy modularity (Louvain-like)."""
        if undirected.number_of_nodes() < 2:
            return []
        try:
            from networkx.algorithms.community import greedy_modularity_communities
            communities = greedy_modularity_communities(undirected, weight="weight")
            return [list(c) for c in communities]
        except Exception as e:
            logger.warning("Community detection failed: %s", e)
            return []

    def _detect_anomalies(self, undirected: nx.Graph) -> Dict[str, Any]:
        """Detect graph anomalies useful for generating challenging QA.

        Anomaly types:
        - Isolated high-degree nodes (hubs without community membership)
        - Bridge edges (articulation points / cut edges)
        - Structural holes (nodes connecting otherwise disconnected communities)
        - Outlier nodes (low degree in dense neighborhoods)
        """
        anomalies = {}

        # 1. Bridge nodes (articulation points) — removal disconnects graph
        try:
            bridges = list(nx.articulation_points(undirected))
            anomalies["bridge_nodes"] = bridges
        except Exception:
            anomalies["bridge_nodes"] = []

        # 2. Bridge edges — removal disconnects graph
        try:
            bridge_edges = list(nx.bridges(undirected))
            anomalies["bridge_edges"] = bridge_edges
        except Exception:
            anomalies["bridge_edges"] = []

        # 3. Structural holes — high betweenness + low clustering
        try:
            betweenness = nx.betweenness_centrality(undirected, weight="weight")
            clustering = nx.clustering(undirected, weight="weight")
            structural_holes = [
                node for node in undirected.nodes()
                if betweenness.get(node, 0) > 0.1 and clustering.get(node, 1) < 0.3
            ]
            anomalies["structural_holes"] = structural_holes
        except Exception:
            anomalies["structural_holes"] = []

        # 4. Outlier nodes — degree much lower than neighborhood average
        try:
            outliers = []
            for node in undirected.nodes():
                node_degree = undirected.degree(node)
                neighbors = list(undirected.neighbors(node))
                if not neighbors:
                    outliers.append(node)
                    continue
                avg_neighbor_degree = sum(undirected.degree(n) for n in neighbors) / len(neighbors)
                if node_degree < avg_neighbor_degree * 0.3 and len(neighbors) >= 2:
                    outliers.append(node)
            anomalies["outlier_nodes"] = outliers
        except Exception:
            anomalies["outlier_nodes"] = []

        # 5. Hub nodes — unusually high degree (> mean + 2*std)
        try:
            degrees = [d for _, d in undirected.degree()]
            if degrees:
                import numpy as np
                mean_deg = np.mean(degrees)
                std_deg = np.std(degrees)
                threshold = mean_deg + 2 * std_deg
                hub_nodes = [n for n, d in undirected.degree() if d > threshold]
                anomalies["hub_nodes"] = hub_nodes
            else:
                anomalies["hub_nodes"] = []
        except Exception:
            anomalies["hub_nodes"] = []

        return anomalies

    def get_node_importance_scores(self) -> Dict[str, float]:
        """Combined importance score per node (for QA question prioritization).

        Blends PageRank, betweenness, and degree into a single [0,1] score.
        """
        centralities = self._compute_centralities()
        pr = centralities.get("pagerank", {})
        bt = centralities.get("betweenness", {})
        deg = centralities.get("in_degree", {})

        all_nodes = set(pr) | set(bt) | set(deg)
        scores = {}
        for node in all_nodes:
            # Weighted blend: 50% PageRank, 30% betweenness, 20% degree
            scores[node] = (
                0.5 * pr.get(node, 0)
                + 0.3 * bt.get(node, 0)
                + 0.2 * deg.get(node, 0)
            )

        # Normalize to [0, 1]
        if scores:
            max_score = max(scores.values()) or 1
            scores = {k: v / max_score for k, v in scores.items()}

        return scores


# ---------------------------------------------------------------------------
# Graph-based QA Generator
# ---------------------------------------------------------------------------


class GraphQAGenerator:
    """Generates QA pairs using knowledge graph structure and analytics."""

    def __init__(self, graph: nx.DiGraph, llm_client, source_chunks: List[str]):
        self.G = graph
        self.llm = llm_client
        self.chunks = source_chunks
        self.analytics = GraphAnalytics(graph)

    def generate(self, max_questions: int = 50) -> List[Dict[str, Any]]:
        """Generate a balanced mix of graph-informed question types."""
        if self.G.number_of_nodes() < 2:
            return []

        budget = max_questions
        allocations = {
            "multi_hop": int(budget * 0.25),
            "relationship": int(budget * 0.25),
            "central_concept": int(budget * 0.15),
            "comparative": int(budget * 0.10),
            "anomaly": int(budget * 0.15),
            "community": int(budget * 0.10),
        }

        questions = []
        questions.extend(self._multi_hop_questions(allocations["multi_hop"]))
        questions.extend(self._relationship_questions(allocations["relationship"]))
        questions.extend(self._central_concept_questions(allocations["central_concept"]))
        questions.extend(self._comparative_questions(allocations["comparative"]))
        questions.extend(self._anomaly_questions(allocations["anomaly"]))
        questions.extend(self._community_questions(allocations["community"]))

        return questions[:max_questions]

    # ----- Multi-hop reasoning -----

    def _multi_hop_questions(self, n: int) -> List[Dict]:
        """Questions requiring reasoning across multiple entity connections."""
        try:
            pagerank = nx.pagerank(self.G, weight="weight")
        except Exception:
            return []

        top_nodes = sorted(pagerank, key=pagerank.get, reverse=True)[:15]

        paths = []
        for i, src in enumerate(top_nodes):
            for tgt in top_nodes[i + 1:]:
                try:
                    path = nx.shortest_path(self.G, src, tgt)
                    if 2 <= len(path) <= 4:
                        paths.append(path)
                except nx.NetworkXNoPath:
                    continue

        paths.sort(key=lambda p: sum(pagerank.get(nd, 0) for nd in p), reverse=True)

        questions = []
        for path in paths[:n]:
            chain = self._describe_path(path)
            context = f"Chain of relationships:\n{chain}"
            qa = self._ask_llm("multi-hop reasoning", context)
            if qa:
                qa["question_strategy"] = "multi_hop"
                qa["graph_path"] = [self.G.nodes[nd].get("label", nd) for nd in path]
                qa["hop_count"] = len(path) - 1
                questions.append(qa)

        return questions

    # ----- Relationship questions -----

    def _relationship_questions(self, n: int) -> List[Dict]:
        """Questions about specific entity relationships."""
        try:
            pagerank = nx.pagerank(self.G, weight="weight")
        except Exception:
            return []

        scored_edges = []
        for u, v, data in self.G.edges(data=True):
            score = data.get("weight", 0.5) * (
                (pagerank.get(u, 0) + pagerank.get(v, 0)) / 2
            )
            scored_edges.append((u, v, data, score))
        scored_edges.sort(key=lambda x: x[3], reverse=True)

        questions = []
        for u, v, data, _ in scored_edges[:n]:
            src_label = self.G.nodes[u].get("label", u)
            tgt_label = self.G.nodes[v].get("label", v)
            rel_type = data.get("relation_type", "RELATED_TO")
            desc = data.get("description", "")

            chunk_context = self._get_chunk_context(data.get("source_chunks", []))
            context = (
                f'Relationship: "{src_label}" --[{rel_type}]--> "{tgt_label}"\n'
                f"Description: {desc}\n"
                f"Source context: {chunk_context[:1500]}"
            )
            qa = self._ask_llm("relationship", context)
            if qa:
                qa["question_strategy"] = "relationship"
                qa["source_entity"] = src_label
                qa["target_entity"] = tgt_label
                qa["relation_type"] = rel_type
                questions.append(qa)

        return questions

    # ----- Central concept questions -----

    def _central_concept_questions(self, n: int) -> List[Dict]:
        """Broad questions about the most important graph concepts (by PageRank)."""
        try:
            pagerank = nx.pagerank(self.G, weight="weight")
        except Exception:
            return []

        top = sorted(pagerank.items(), key=lambda x: x[1], reverse=True)[:n]
        questions = []

        for nid, pr_score in top:
            data = self.G.nodes[nid]
            label = data.get("label", nid)
            neighbors = list(self.G.successors(nid)) + list(self.G.predecessors(nid))
            neighbor_labels = [self.G.nodes[nb].get("label", nb) for nb in neighbors[:10]]

            context = (
                f'Central concept: "{label}" (PageRank: {pr_score:.4f})\n'
                f"Related concepts: {', '.join(neighbor_labels)}\n"
                f"Description: {data.get('description', '')}"
            )
            qa = self._ask_llm("central concept", context)
            if qa:
                qa["question_strategy"] = "central_concept"
                qa["entity"] = label
                qa["pagerank_score"] = round(pr_score, 6)
                questions.append(qa)

        return questions

    # ----- Comparative questions -----

    def _comparative_questions(self, n: int) -> List[Dict]:
        """Compare entities of the same type that share common neighbors."""
        type_groups = defaultdict(list)
        for node, data in self.G.nodes(data=True):
            type_groups[data.get("entity_type", "UNKNOWN")].append(node)

        comparisons = self._find_entity_comparisons(type_groups)
        comparisons.sort(key=lambda x: x[2], reverse=True)

        questions = []
        for n1, n2, jaccard, shared in comparisons[:n]:
            qa = self._comparison_question(n1, n2, jaccard, shared)
            if qa:
                questions.append(qa)
        return questions

    def _find_entity_comparisons(
        self, type_groups: Dict[str, List[str]],
    ) -> List[tuple]:
        comparisons: List[tuple] = []
        for nodes in type_groups.values():
            if len(nodes) < 2:
                continue
            for i, n1 in enumerate(nodes):
                nb1 = set(self.G.successors(n1)) | set(self.G.predecessors(n1))
                for n2 in nodes[i + 1:]:
                    nb2 = set(self.G.successors(n2)) | set(self.G.predecessors(n2))
                    shared = nb1 & nb2
                    if not shared:
                        continue
                    jaccard = len(shared) / len(nb1 | nb2)
                    comparisons.append((n1, n2, jaccard, list(shared)))
        return comparisons

    def _comparison_question(
        self, n1: str, n2: str, jaccard: float, shared: List[str],
    ) -> Dict:
        l1 = self.G.nodes[n1].get("label", n1)
        l2 = self.G.nodes[n2].get("label", n2)
        shared_labels = [self.G.nodes[s].get("label", s) for s in shared[:5]]
        context = (
            f'Compare: "{l1}" vs "{l2}"\n'
            f"Both related to: {', '.join(shared_labels)}\n"
            f"Similarity (Jaccard): {jaccard:.3f}"
        )
        qa = self._ask_llm("comparison", context)
        if not qa:
            return {}
        qa["question_strategy"] = "comparative"
        qa["entity_a"] = l1
        qa["entity_b"] = l2
        qa["jaccard_similarity"] = round(jaccard, 4)
        return qa

    # ----- Anomaly-based questions -----

    def _anomaly_questions(self, n: int) -> List[Dict]:
        """Questions targeting graph anomalies: bridges, structural holes, outliers."""
        anomalies = self.analytics._detect_anomalies(self.G.to_undirected())
        questions: List[Dict] = []
        slice_size = n // 3 or 1
        questions.extend(
            self._anomaly_questions_for_nodes(
                anomalies.get("bridge_nodes", [])[:slice_size],
                "bridge/anomaly",
                "anomaly_bridge",
                lambda label, nid, neighbors: (
                    f'Bridge entity: "{label}" connects otherwise separate groups.\n'
                    f"Connected to: {', '.join(neighbors)}\n"
                    f"Why is this entity critical for understanding the domain?"
                ),
            )
        )
        questions.extend(
            self._anomaly_questions_for_nodes(
                anomalies.get("structural_holes", [])[:slice_size],
                "structural gap",
                "anomaly_structural_hole",
                lambda label, nid, _neighbors: (
                    f'Structural hole: "{label}" bridges loosely connected communities.\n'
                    f"This concept may reveal gaps in understanding."
                ),
            )
        )
        questions.extend(
            self._anomaly_hub_questions(anomalies.get("hub_nodes", [])[:slice_size])
        )
        return questions[:n]

    def _anomaly_questions_for_nodes(
        self,
        node_ids: List[str],
        prompt_kind: str,
        strategy: str,
        context_builder,
    ) -> List[Dict]:
        questions: List[Dict] = []
        for nid in node_ids:
            if not self.G.has_node(nid):
                continue
            label = self.G.nodes[nid].get("label", nid)
            neighbors = list(self.G.successors(nid)) + list(self.G.predecessors(nid))
            nb_labels = [self.G.nodes[nb].get("label", nb) for nb in neighbors[:6]]
            context = context_builder(label, nid, nb_labels)
            qa = self._ask_llm(prompt_kind, context)
            if qa:
                qa["question_strategy"] = strategy
                qa["entity"] = label
                questions.append(qa)
        return questions

    def _anomaly_hub_questions(self, node_ids: List[str]) -> List[Dict]:
        questions: List[Dict] = []
        for nid in node_ids:
            if not self.G.has_node(nid):
                continue
            label = self.G.nodes[nid].get("label", nid)
            degree = self.G.degree(nid)
            context = (
                f'Hub entity: "{label}" has {degree} connections, far above average.\n'
                f"Why does this entity have so many relationships?"
            )
            qa = self._ask_llm("hub analysis", context)
            if qa:
                qa["question_strategy"] = "anomaly_hub"
                qa["entity"] = label
                qa["degree"] = degree
                questions.append(qa)
        return questions

    # ----- Community-based questions -----

    def _community_questions(self, n: int) -> List[Dict]:
        """Questions about communities/clusters in the knowledge graph."""
        communities = self.analytics._detect_communities(self.G.to_undirected())
        if not communities:
            return []

        questions = []
        for community in communities[:n]:
            labels = [self.G.nodes[nid].get("label", nid)
                      for nid in community if self.G.has_node(nid)][:8]
            if len(labels) < 2:
                continue

            context = (
                f"Knowledge cluster containing: {', '.join(labels)}\n"
                f"These concepts are tightly connected in the knowledge graph.\n"
                f"What unifying theme or principle connects these concepts?"
            )
            qa = self._ask_llm("community/cluster", context)
            if qa:
                qa["question_strategy"] = "community"
                qa["community_members"] = labels
                questions.append(qa)

        return questions[:n]

    # ----- Helpers -----

    def _ask_llm(self, question_type: str, context: str) -> Optional[Dict]:
        """Generate a single QA pair via LLM."""
        prompt = GRAPH_QA_PROMPT.format(question_type=question_type, context=context)
        try:
            response = self.llm.invoke(prompt)
            qa = _parse_llm_json(response.content)
            if isinstance(qa, dict) and "question" in qa:
                return qa
        except Exception as e:
            logger.warning("Graph QA generation failed (%s): %s", question_type, e)
        return None

    def _describe_path(self, path: List[str]) -> str:
        """Describe a graph path in natural language."""
        lines = []
        for i in range(len(path) - 1):
            src_label = self.G.nodes[path[i]].get("label", path[i])
            tgt_label = self.G.nodes[path[i + 1]].get("label", path[i + 1])
            edge = self.G.get_edge_data(path[i], path[i + 1], {})
            rel = edge.get("relation_type", "RELATED_TO")
            desc = edge.get("description", "")
            lines.append(f"- {src_label} --[{rel}]--> {tgt_label}: {desc}")
        return "\n".join(lines)

    def _get_chunk_context(self, chunk_ids: List[int]) -> str:
        """Get source text for given chunk indices."""
        parts = []
        for cid in chunk_ids[:2]:
            if isinstance(cid, int) and cid < len(self.chunks):
                parts.append(self.chunks[cid])
        return "\n---\n".join(parts)


# ---------------------------------------------------------------------------
# Main Service — Orchestrates build + analytics + QA
# ---------------------------------------------------------------------------


class KnowledgeGraphService:
    """High-level service: build knowledge graph, analyze, generate QA.

    Integrates with QnAGenerationService as a graph-based generation method.
    """

    def __init__(self, db=None):
        self.db = db
        self._llm = None

    def _get_llm(self):
        """Lazy-init ChatDatabricks LLM client."""
        if self._llm is None:
            try:
                from databricks_langchain import ChatDatabricks
                self._llm = ChatDatabricks(
                    endpoint=config.generic_model_name,
                    temperature=0.2,
                    max_tokens=4096,
                )
            except ImportError:
                logger.error("databricks_langchain not installed, graph QA unavailable")
                raise
        return self._llm

    def build_graph(
        self, text_chunks: List[str], topic_name: str = "general"
    ) -> nx.DiGraph:
        """Build knowledge graph from text chunks."""
        llm = self._get_llm()
        builder = KnowledgeGraphBuilder(llm, batch_size=5, max_workers=3)
        return builder.build(text_chunks, topic_name)

    def analyze_graph(self, graph: nx.DiGraph) -> Dict[str, Any]:
        """Compute graph analytics."""
        return GraphAnalytics(graph).compute_analytics()

    def generate_graph_qna(
        self,
        graph: nx.DiGraph,
        source_chunks: List[str],
        max_questions: int = 50,
    ) -> List[Dict[str, Any]]:
        """Generate QA pairs from knowledge graph."""
        llm = self._get_llm()
        generator = GraphQAGenerator(graph, llm, source_chunks)
        return generator.generate(max_questions)

    def build_and_generate(
        self,
        text_chunks: List[str],
        topic_name: str,
        collection_id: str,
        user_name: str,
        created_date: str,
        formatted_date: str,
        max_questions: int = 50,
    ) -> Tuple[List[Dict], Dict[str, Any]]:
        """Full pipeline: build graph → analyze → generate QA → return docs + graph_json.

        Returns:
            (qna_docs, graph_data) where graph_data contains the serialized graph
            and analytics for MongoDB storage.
        """
        graph = self.build_graph(text_chunks, topic_name)

        if graph.number_of_nodes() < 2:
            logger.warning("Graph too small (%d nodes), skipping graph QA", graph.number_of_nodes())
            return [], {}

        analytics = self.analyze_graph(graph)
        raw_qna = self.generate_graph_qna(graph, text_chunks, max_questions)
        importance = GraphAnalytics(graph).get_node_importance_scores()

        # Format as MongoDB documents (matching existing QnA schema)
        question_set_id = f"QS_{collection_id}_{formatted_date}"
        qna_docs = []
        for i, qa in enumerate(raw_qna):
            doc = {
                "question": qa.get("question", ""),
                "groundtruth": qa.get("answer", ""),
                "collection_id": collection_id,
                "topic_name": topic_name,
                "question_number": i + 1,
                "question_set_id": question_set_id,
                "question_type": "graph_based",
                "request_type": "Q&A",
                "creation_date": created_date,
                "user_name": user_name,
                "feedback": 0,
                "graph_metadata": {
                    "strategy": qa.get("question_strategy", ""),
                    "hop_count": qa.get("hop_count"),
                    "graph_path": qa.get("graph_path"),
                    "source_entity": qa.get("source_entity"),
                    "target_entity": qa.get("target_entity"),
                    "relation_type": qa.get("relation_type"),
                    "entity": qa.get("entity"),
                    "pagerank_score": qa.get("pagerank_score"),
                    "importance_score": importance.get(
                        _node_id(qa.get("entity", "")), None
                    ),
                },
            }
            qna_docs.append(doc)

        # Serialize graph for MongoDB storage
        graph_data = {
            "networkx_json": json_graph.node_link_data(graph),
            "analytics": {
                "stats": analytics.get("stats", {}),
                "community_count": len(analytics.get("communities", [])),
                "anomaly_counts": {
                    k: len(v) for k, v in analytics.get("anomalies", {}).items()
                    if isinstance(v, list)
                },
            },
        }

        return qna_docs, graph_data

    @staticmethod
    def serialize_graph(graph: nx.DiGraph) -> Dict:
        """Serialize NetworkX graph to dict for MongoDB storage."""
        return json_graph.node_link_data(graph)

    @staticmethod
    def deserialize_graph(data: Dict) -> nx.DiGraph:
        """Deserialize NetworkX graph from MongoDB-stored dict."""
        return json_graph.node_link_graph(data)
