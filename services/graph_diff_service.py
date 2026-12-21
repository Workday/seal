"""Knowledge-graph diff service (ADR-008 deferred phase).

Compares two NetworkX ``node_link_data`` payloads (as produced by
``KnowledgeGraphService.serialize_graph``) and returns a structured diff
describing added / removed / changed nodes and edges plus Jaccard-based
similarity scores.

The pure function accepts both ``"links"`` (NetworkX ≤3.5 default) and
``"edges"`` (NetworkX ≥3.6 default) payload shapes so the diff keeps
working across the upcoming NetworkX deprecation.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple


DEFAULT_NODE_ATTRS = ("label", "entity_type", "description", "mention_count")
DEFAULT_EDGE_ATTRS = ("relation_type", "confidence", "description", "weight")


def _coerce_graph(payload: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(payload, dict):
        return None
    return payload


def _extract_nodes(graph: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    nodes = graph.get("nodes")
    if not isinstance(nodes, list):
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for entry in nodes:
        if not isinstance(entry, dict):
            continue
        node_id = entry.get("id")
        if node_id is None:
            continue
        out[str(node_id)] = entry
    return out


def _extract_edges(graph: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    edges = graph.get("edges")
    if not isinstance(edges, list) or not edges:
        edges = graph.get("links") if isinstance(graph.get("links"), list) else []
    out: Dict[str, Dict[str, Any]] = {}
    for entry in edges:
        if not isinstance(entry, dict):
            continue
        src = entry.get("source")
        tgt = entry.get("target")
        if src is None or tgt is None:
            continue
        key = f"{src}→{tgt}"
        out[key] = entry
    return out


def _attr_changes(
    before: Dict[str, Any],
    after: Dict[str, Any],
    attrs: Iterable[str],
) -> Dict[str, List[Any]]:
    diffs: Dict[str, List[Any]] = {}
    for attr in attrs:
        b = before.get(attr)
        a = after.get(attr)
        if b != a:
            diffs[attr] = [b, a]
    return diffs


def _bounded(values: List[Any], sample_size: int) -> List[Any]:
    if sample_size <= 0:
        return []
    return values[:sample_size]


def _jaccard(a: Iterable[str], b: Iterable[str]) -> float:
    set_a = set(a)
    set_b = set(b)
    union = set_a | set_b
    if not union:
        return 1.0
    return round(len(set_a & set_b) / len(union), 4)


def _empty_result(sample_size: int, reason: Optional[str] = None) -> Dict[str, Any]:
    return {
        "nodes": {
            "added": [],
            "added_count": 0,
            "removed": [],
            "removed_count": 0,
            "changed": [],
            "changed_count": 0,
            "unchanged_count": 0,
        },
        "edges": {
            "added": [],
            "added_count": 0,
            "removed": [],
            "removed_count": 0,
            "changed": [],
            "changed_count": 0,
            "unchanged_count": 0,
        },
        "similarity": {
            "node_jaccard": 0.0,
            "edge_jaccard": 0.0,
            "combined": 0.0,
        },
        "summary": {
            "a_node_count": 0,
            "b_node_count": 0,
            "a_edge_count": 0,
            "b_edge_count": 0,
        },
        "sample_size": sample_size,
        "skipped_reason": reason,
    }


def _sanitise_sample_size(value: Any) -> int:
    try:
        size = int(value)
    except (TypeError, ValueError):
        return 20
    if size < 0:
        return 0
    return size


def _sanitise_attrs(attrs: Optional[Iterable[str]], default: Tuple[str, ...]) -> List[str]:
    if attrs is None:
        return list(default)
    try:
        out = [str(a) for a in attrs if isinstance(a, str) and a.strip()]
    except TypeError:
        return list(default)
    return out or list(default)


def default_graph_diff(
    graph_a: Any,
    graph_b: Any,
    *,
    node_attrs: Optional[Iterable[str]] = None,
    edge_attrs: Optional[Iterable[str]] = None,
    sample_size: int = 20,
) -> Dict[str, Any]:
    """Diff two NetworkX ``node_link_data`` payloads.

    Args:
        graph_a: Baseline graph payload (``{"nodes": [...], "links"|"edges": [...]}``).
        graph_b: Candidate graph payload with the same shape.
        node_attrs: attributes to compare on matching nodes. Defaults to
            ``(label, entity_type, description, mention_count)``.
        edge_attrs: attributes to compare on matching edges. Defaults to
            ``(relation_type, confidence, description, weight)``.
        sample_size: cap on the number of entries kept in each
            ``added``/``removed``/``changed`` sample list. ``0`` drops
            samples entirely (counts still returned).

    Returns:
        A JSON-serialisable dict describing node/edge changes, similarity
        scores (Jaccard over ids), and summary counts. Invalid input
        (non-dict payloads) returns an empty result with
        ``skipped_reason`` set.
    """
    sample_cap = _sanitise_sample_size(sample_size)
    node_attr_list = _sanitise_attrs(node_attrs, DEFAULT_NODE_ATTRS)
    edge_attr_list = _sanitise_attrs(edge_attrs, DEFAULT_EDGE_ATTRS)

    a = _coerce_graph(graph_a)
    b = _coerce_graph(graph_b)
    if a is None and b is None:
        return _empty_result(sample_cap, reason="both_graphs_invalid")
    if a is None:
        return _empty_result(sample_cap, reason="graph_a_invalid")
    if b is None:
        return _empty_result(sample_cap, reason="graph_b_invalid")

    a_nodes = _extract_nodes(a)
    b_nodes = _extract_nodes(b)
    a_edges = _extract_edges(a)
    b_edges = _extract_edges(b)

    a_node_ids = set(a_nodes)
    b_node_ids = set(b_nodes)
    added_node_ids = sorted(b_node_ids - a_node_ids)
    removed_node_ids = sorted(a_node_ids - b_node_ids)
    common_node_ids = sorted(a_node_ids & b_node_ids)

    changed_nodes: List[Dict[str, Any]] = []
    for node_id in common_node_ids:
        diffs = _attr_changes(a_nodes[node_id], b_nodes[node_id], node_attr_list)
        if diffs:
            changed_nodes.append({"id": node_id, "changes": diffs})
    unchanged_node_count = len(common_node_ids) - len(changed_nodes)

    a_edge_ids = set(a_edges)
    b_edge_ids = set(b_edges)
    added_edge_ids = sorted(b_edge_ids - a_edge_ids)
    removed_edge_ids = sorted(a_edge_ids - b_edge_ids)
    common_edge_ids = sorted(a_edge_ids & b_edge_ids)

    changed_edges: List[Dict[str, Any]] = []
    for edge_id in common_edge_ids:
        diffs = _attr_changes(a_edges[edge_id], b_edges[edge_id], edge_attr_list)
        if diffs:
            src, tgt = edge_id.split("→", 1)
            changed_edges.append({
                "id": edge_id,
                "source": src,
                "target": tgt,
                "changes": diffs,
            })
    unchanged_edge_count = len(common_edge_ids) - len(changed_edges)

    node_jaccard = _jaccard(a_node_ids, b_node_ids)
    edge_jaccard = _jaccard(a_edge_ids, b_edge_ids)
    combined = round((node_jaccard + edge_jaccard) / 2, 4)

    return {
        "nodes": {
            "added": _bounded(added_node_ids, sample_cap),
            "added_count": len(added_node_ids),
            "removed": _bounded(removed_node_ids, sample_cap),
            "removed_count": len(removed_node_ids),
            "changed": _bounded(changed_nodes, sample_cap),
            "changed_count": len(changed_nodes),
            "unchanged_count": unchanged_node_count,
        },
        "edges": {
            "added": _bounded(added_edge_ids, sample_cap),
            "added_count": len(added_edge_ids),
            "removed": _bounded(removed_edge_ids, sample_cap),
            "removed_count": len(removed_edge_ids),
            "changed": _bounded(changed_edges, sample_cap),
            "changed_count": len(changed_edges),
            "unchanged_count": unchanged_edge_count,
        },
        "similarity": {
            "node_jaccard": node_jaccard,
            "edge_jaccard": edge_jaccard,
            "combined": combined,
        },
        "summary": {
            "a_node_count": len(a_nodes),
            "b_node_count": len(b_nodes),
            "a_edge_count": len(a_edges),
            "b_edge_count": len(b_edges),
        },
        "sample_size": sample_cap,
        "skipped_reason": None,
    }


class GraphDiffService:
    """Thin service wrapper around :func:`default_graph_diff`.

    Also exposes a helper that loads two topic graphs from the
    ``generated_qna`` collection by ``question_set_id`` + ``topic_name``
    so the frontend can ask "what changed between this topic's old and
    new graph?" without re-serialising the networkx payload client-side.
    """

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

    def diff_payloads(
        self,
        graph_a: Any,
        graph_b: Any,
        *,
        node_attrs: Optional[Iterable[str]] = None,
        edge_attrs: Optional[Iterable[str]] = None,
        sample_size: int = 20,
    ) -> Dict[str, Any]:
        return default_graph_diff(
            graph_a,
            graph_b,
            node_attrs=node_attrs,
            edge_attrs=edge_attrs,
            sample_size=sample_size,
        )

    def diff_topic_between_sets(
        self,
        *,
        question_set_id_a: str,
        question_set_id_b: str,
        topic_name: str,
        node_attrs: Optional[Iterable[str]] = None,
        edge_attrs: Optional[Iterable[str]] = None,
        sample_size: int = 20,
    ) -> Dict[str, Any]:
        if not isinstance(question_set_id_a, str) or not question_set_id_a.strip():
            raise ValueError("question_set_id_a must be a non-blank string")
        if not isinstance(question_set_id_b, str) or not question_set_id_b.strip():
            raise ValueError("question_set_id_b must be a non-blank string")
        if not isinstance(topic_name, str) or not topic_name.strip():
            raise ValueError("topic_name must be a non-blank string")
        col = self.db.get_collection(self.collection_name)
        projection = {"networkx_json": 1, "question_set_id": 1, "topic_name": 1}
        doc_a = col.find_one(
            {"question_set_id": question_set_id_a, "topic_name": topic_name},
            projection,
        )
        doc_b = col.find_one(
            {"question_set_id": question_set_id_b, "topic_name": topic_name},
            projection,
        )
        if doc_a is None and doc_b is None:
            result = _empty_result(_sanitise_sample_size(sample_size), reason="both_sets_missing")
        elif doc_a is None:
            result = _empty_result(_sanitise_sample_size(sample_size), reason="set_a_missing")
        elif doc_b is None:
            result = _empty_result(_sanitise_sample_size(sample_size), reason="set_b_missing")
        else:
            result = default_graph_diff(
                doc_a.get("networkx_json"),
                doc_b.get("networkx_json"),
                node_attrs=node_attrs,
                edge_attrs=edge_attrs,
                sample_size=sample_size,
            )
        result["question_set_id_a"] = question_set_id_a
        result["question_set_id_b"] = question_set_id_b
        result["topic_name"] = topic_name
        return result
