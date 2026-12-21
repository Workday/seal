"""Graph-based coverage gap analysis (ADR-016 deferred phase).

Analyses a knowledge-graph ``node_link_data`` payload (as produced by
``KnowledgeGraphService.serialize_graph``) to surface coverage gaps:

- **Isolated nodes** — degree=0 (concepts extracted but never linked
  to anything; candidates for QA generation or extraction review).
- **Low-connectivity nodes** — degree < threshold but > 0 (weakly
  integrated concepts; ranked by deficit so operators fix the worst
  first).
- **Leaf nodes** — out-degree=0 (terminal concepts with no successors
  in the relation graph).
- **Root nodes** — in-degree=0 (source concepts with no predecessors).
- **Orphan edges** — edges whose source or target is not in the node
  list (graph integrity issue that ``graph_diff_service`` would also
  flag).
- **Degree distribution** — mean, median, max, min, Gini, density.

Pure data operation — no LLM, no NetworkX import (we walk the
node_link_data dict directly so the service stays module-level
import-safe and works against the ``databricks_langchain``-free
``FakeCollection`` fixture).
"""
from __future__ import annotations

import math
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Tuple


def _coerce_graph(payload: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(payload, dict):
        return None
    if not isinstance(payload.get("nodes"), list):
        return None
    # Accept both NetworkX ≤3.5 "links" and ≥3.6 "edges" keys — same
    # contract as graph_diff_service (iter 54).
    edges_key = None
    if isinstance(payload.get("edges"), list):
        edges_key = "edges"
    elif isinstance(payload.get("links"), list):
        edges_key = "links"
    if edges_key is None:
        return None
    return {"nodes": payload["nodes"], "_edges": payload[edges_key]}


def _extract_node_ids(nodes: List[Any]) -> List[str]:
    out: List[str] = []
    for entry in nodes:
        if not isinstance(entry, dict):
            continue
        node_id = entry.get("id")
        if node_id is None:
            continue
        out.append(str(node_id))
    return out


def _extract_edge_pairs(edges: List[Any]) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    for entry in edges:
        if not isinstance(entry, dict):
            continue
        src = entry.get("source")
        tgt = entry.get("target")
        if src is None or tgt is None:
            continue
        out.append((str(src), str(tgt)))
    return out


def _sanitise_int(value: Any, default: int, floor: int = 0) -> int:
    try:
        v = int(value)
    except (TypeError, ValueError):
        return default
    return max(v, floor)


def _bounded(values: List[Any], sample_size: int) -> List[Any]:
    if sample_size <= 0:
        return []
    return values[:sample_size]


def _median(values: List[int]) -> float:
    if not values:
        return 0.0
    sv = sorted(values)
    n = len(sv)
    mid = n // 2
    if n % 2 == 1:
        return float(sv[mid])
    return round((sv[mid - 1] + sv[mid]) / 2, 4)


def _gini(counts: List[int]) -> float:
    n = len(counts)
    if n == 0:
        return 0.0
    total = sum(counts)
    if total == 0 or n == 1:
        return 0.0
    sv = sorted(counts)
    cumulative = 0.0
    for i, v in enumerate(sv, start=1):
        cumulative += i * v
    gini = (2 * cumulative) / (n * total) - (n + 1) / n
    if gini < 0.0:
        return 0.0
    if gini > 1.0:
        return 1.0
    return round(gini, 4)


def _compute_degree_maps(
    edge_pairs: List[Tuple[str, str]],
    node_id_set: set,
) -> tuple[Counter, Counter, List[Dict[str, str]], int]:
    in_degree: Counter = Counter()
    out_degree: Counter = Counter()
    orphan_edges: List[Dict[str, str]] = []
    valid_edge_count = 0
    for src, tgt in edge_pairs:
        if src not in node_id_set or tgt not in node_id_set:
            orphan_edges.append({"source": src, "target": tgt})
            continue
        out_degree[src] += 1
        in_degree[tgt] += 1
        valid_edge_count += 1
    return in_degree, out_degree, orphan_edges, valid_edge_count


def _total_degrees_for_nodes(
    node_id_set: set,
    in_degree: Counter,
    out_degree: Counter,
) -> Dict[str, int]:
    return {
        node_id: in_degree.get(node_id, 0) + out_degree.get(node_id, 0)
        for node_id in node_id_set
    }


def _isolated_node_entries(node_id_set: set, total_degrees: Dict[str, int]) -> List[Dict[str, Any]]:
    return sorted(
        [
            {"node_id": nid, "in_degree": 0, "out_degree": 0}
            for nid in node_id_set
            if total_degrees[nid] == 0
        ],
        key=lambda d: d["node_id"],
    )


def _low_connectivity_entries(
    node_id_set: set,
    total_degrees: Dict[str, int],
    in_degree: Counter,
    out_degree: Counter,
    threshold: int,
) -> List[Dict[str, Any]]:
    if threshold <= 1:
        return []
    return sorted(
        [
            {
                "node_id": nid,
                "in_degree": in_degree.get(nid, 0),
                "out_degree": out_degree.get(nid, 0),
                "degree": total_degrees[nid],
                "deficit": threshold - total_degrees[nid],
            }
            for nid in node_id_set
            if 0 < total_degrees[nid] < threshold
        ],
        key=lambda d: (-d["deficit"], d["node_id"]),
    )


def _leaf_node_entries(
    node_id_set: set,
    in_degree: Counter,
    out_degree: Counter,
) -> List[Dict[str, Any]]:
    return sorted(
        [
            {
                "node_id": nid,
                "in_degree": in_degree.get(nid, 0),
                "out_degree": 0,
            }
            for nid in node_id_set
            if out_degree.get(nid, 0) == 0 and in_degree.get(nid, 0) > 0
        ],
        key=lambda d: d["node_id"],
    )


def _root_node_entries(
    node_id_set: set,
    in_degree: Counter,
    out_degree: Counter,
) -> List[Dict[str, Any]]:
    return sorted(
        [
            {
                "node_id": nid,
                "in_degree": 0,
                "out_degree": out_degree.get(nid, 0),
            }
            for nid in node_id_set
            if in_degree.get(nid, 0) == 0 and out_degree.get(nid, 0) > 0
        ],
        key=lambda d: d["node_id"],
    )


def _degree_distribution_metrics(
    degree_values: List[int],
    total_nodes: int,
    valid_edge_count: int,
    threshold: int,
) -> Dict[str, Any]:
    mean_degree = round(sum(degree_values) / total_nodes, 4) if total_nodes else 0.0
    median_degree = _median(degree_values)
    max_degree = max(degree_values) if degree_values else 0
    min_degree = min(degree_values) if degree_values else 0
    gini = _gini(degree_values)
    if total_nodes > 1:
        max_possible = total_nodes * (total_nodes - 1)
        density = round(valid_edge_count / max_possible, 4) if max_possible else 0.0
    else:
        density = 0.0
    if threshold == 0:
        coverage_ratio = 1.0
    else:
        coverage_ratio = round(
            sum(1 for d in degree_values if d >= threshold) / total_nodes, 4,
        ) if total_nodes else 0.0
    return {
        "mean": mean_degree,
        "median": median_degree,
        "max": max_degree,
        "min": min_degree,
        "gini": gini,
        "density": density,
        "coverage_ratio": coverage_ratio,
    }


def _empty_result(
    min_degree_threshold: int,
    sample_size: int,
    reason: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "isolated_nodes": [],
        "isolated_node_count": 0,
        "low_connectivity_nodes": [],
        "low_connectivity_node_count": 0,
        "leaf_nodes": [],
        "leaf_node_count": 0,
        "root_nodes": [],
        "root_node_count": 0,
        "orphan_edges": [],
        "orphan_edge_count": 0,
        "degree_distribution": {
            "mean": 0.0,
            "median": 0.0,
            "max": 0,
            "min": 0,
            "gini": 0.0,
            "density": 0.0,
            "coverage_ratio": 0.0,
        },
        "summary": {
            "total_nodes": 0,
            "total_edges": 0,
            "min_degree_threshold": min_degree_threshold,
        },
        "sample_size": sample_size,
        "skipped_reason": reason,
    }


def default_graph_coverage_gap_analysis(
    graph: Any,
    *,
    min_degree_threshold: int = 1,
    sample_size: int = 20,
) -> Dict[str, Any]:
    """Analyse a knowledge-graph payload for coverage gaps.

    Args:
        graph: a NetworkX ``node_link_data`` dict with a ``nodes`` list
            and either an ``edges`` (≥3.6) or ``links`` (≤3.5) list.
            ``None``, non-dict, or missing-keys payloads yield an empty
            result with ``skipped_reason`` set.
        min_degree_threshold: a node with ``0 < degree < threshold`` is
            flagged as **low_connectivity** with
            ``deficit = threshold - degree``. 0 or 1 disables the
            low-connectivity bucket (but ``isolated_nodes`` at
            degree=0 still surfaces). Negative values coerced to 0.
        sample_size: cap on entries kept in each bounded list
            (isolated, low-connectivity, leaf, root, orphan_edges).
            0 keeps counts accurate but returns no samples.

    Returns:
        JSON-serialisable dict with coverage-gap buckets + degree
        distribution metrics + summary totals + ``skipped_reason``
        for degenerate input.
    """
    sample_cap = _sanitise_int(sample_size, default=20, floor=0)
    threshold = _sanitise_int(min_degree_threshold, default=1, floor=0)

    if graph is None:
        return _empty_result(threshold, sample_cap, reason="input_missing")

    coerced = _coerce_graph(graph)
    if coerced is None:
        return _empty_result(threshold, sample_cap, reason="invalid_graph_payload")

    node_ids_list = _extract_node_ids(coerced["nodes"])
    node_id_set = set(node_ids_list)
    edge_pairs = _extract_edge_pairs(coerced["_edges"])
    in_degree, out_degree, orphan_edges, valid_edge_count = _compute_degree_maps(
        edge_pairs, node_id_set,
    )
    total_nodes = len(node_id_set)

    if total_nodes == 0:
        result = _empty_result(threshold, sample_cap, reason=None)
        result["orphan_edges"] = _bounded(orphan_edges, sample_cap)
        result["orphan_edge_count"] = len(orphan_edges)
        result["summary"]["total_edges"] = len(edge_pairs)
        return result

    total_degrees = _total_degrees_for_nodes(node_id_set, in_degree, out_degree)
    isolated_all = _isolated_node_entries(node_id_set, total_degrees)
    low_conn_all = _low_connectivity_entries(
        node_id_set, total_degrees, in_degree, out_degree, threshold,
    )
    leaf_all = _leaf_node_entries(node_id_set, in_degree, out_degree)
    root_all = _root_node_entries(node_id_set, in_degree, out_degree)
    degree_values = [total_degrees[nid] for nid in node_id_set]
    degree_distribution = _degree_distribution_metrics(
        degree_values, total_nodes, valid_edge_count, threshold,
    )

    return {
        "isolated_nodes": _bounded(isolated_all, sample_cap),
        "isolated_node_count": len(isolated_all),
        "low_connectivity_nodes": _bounded(low_conn_all, sample_cap),
        "low_connectivity_node_count": len(low_conn_all),
        "leaf_nodes": _bounded(leaf_all, sample_cap),
        "leaf_node_count": len(leaf_all),
        "root_nodes": _bounded(root_all, sample_cap),
        "root_node_count": len(root_all),
        "orphan_edges": _bounded(orphan_edges, sample_cap),
        "orphan_edge_count": len(orphan_edges),
        "degree_distribution": degree_distribution,
        "summary": {
            "total_nodes": total_nodes,
            "total_edges": valid_edge_count,
            "min_degree_threshold": threshold,
        },
        "sample_size": sample_cap,
        "skipped_reason": None,
    }


class GraphCoverageService:
    """Load knowledge-graph payloads from MongoDB and analyse coverage."""

    def __init__(self, db=None, collection_name: Optional[str] = None):
        if db is None:
            from core.mongo_db import MongoDB
            self.db = MongoDB()
        else:
            self.db = db
        if collection_name:
            self.collection_name = collection_name
        else:
            try:
                from core import config as _cfg  # type: ignore
                self.collection_name = getattr(_cfg, "collection_name", "generated_qna")
            except Exception:
                self.collection_name = "generated_qna"

    def analyze_coverage_payload(
        self,
        graph: Any,
        *,
        min_degree_threshold: int = 1,
        sample_size: int = 20,
    ) -> Dict[str, Any]:
        return default_graph_coverage_gap_analysis(
            graph,
            min_degree_threshold=min_degree_threshold,
            sample_size=sample_size,
        )

    def _load_topic_graph(
        self,
        question_set_id: str,
        topic_name: str,
        user_name: Optional[str],
    ) -> Optional[Dict[str, Any]]:
        col = self.db.get_collection(self.collection_name)
        query: Dict[str, Any] = {
            "question_set_id": question_set_id,
            "topic_name": topic_name,
        }
        if user_name:
            query["user_name"] = user_name
        # Narrow projection keeps the payload small on the wire and
        # matches the ADR-008 graph_diff_service convention.
        doc = col.find_one(
            query,
            {"networkx_json": 1, "question_set_id": 1, "topic_name": 1},
        )
        if not doc:
            return None
        return doc.get("networkx_json")

    def analyze_coverage_for_topic(
        self,
        *,
        question_set_id: str,
        topic_name: str,
        user_name: Optional[str] = None,
        min_degree_threshold: int = 1,
        sample_size: int = 20,
    ) -> Dict[str, Any]:
        if not isinstance(question_set_id, str) or not question_set_id.strip():
            raise ValueError("question_set_id must be a non-blank string")
        if not isinstance(topic_name, str) or not topic_name.strip():
            raise ValueError("topic_name must be a non-blank string")
        graph = self._load_topic_graph(question_set_id, topic_name, user_name)
        if graph is None:
            result = _empty_result(
                _sanitise_int(min_degree_threshold, default=1, floor=0),
                _sanitise_int(sample_size, default=20, floor=0),
                reason="topic_graph_missing",
            )
        else:
            result = default_graph_coverage_gap_analysis(
                graph,
                min_degree_threshold=min_degree_threshold,
                sample_size=sample_size,
            )
        result["question_set_id"] = question_set_id
        result["topic_name"] = topic_name
        return result
