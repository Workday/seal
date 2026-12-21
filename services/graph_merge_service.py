"""Local-to-global knowledge-graph merge (ADR-008 deferred phase).

Merges N per-topic / per-document knowledge graphs (serialized as
NetworkX ``node_link_data`` dicts, as produced by
``KnowledgeGraphService.serialize_graph``) into a single global graph.

Merge semantics are deliberately cross-document-aware:

* **Nodes** are coalesced by a normalised id (lower-cased, trimmed, with
  underscores/dashes/whitespace folded). When two source graphs describe
  the same entity, the merged node keeps the first-seen ``label``,
  ``entity_type`` and ``description``; ``mention_count`` is summed;
  ``source_chunks`` is unioned; and the source graph indices that
  contributed are tracked in a ``source_graphs`` list.
* **Edges** are coalesced by the ``(merged_source, merged_target,
  relation_type)`` triple. ``weight`` and ``mention_count`` are summed;
  ``confidence`` is averaged across observations; ``source_chunks`` /
  ``source_graphs`` are unioned.

The module is stdlib-only and import-safe without ``databricks_langchain``
or NetworkX at write time. It accepts both ``links`` (NetworkX ≤3.5
default) and ``edges`` (NetworkX ≥3.6 default) payload keys to survive
the upcoming NetworkX deprecation — same contract as
``graph_diff_service`` (iter 54), ``graph_coverage_service`` (iter 57),
and ``graph_export_service`` (iter 61).
"""
from __future__ import annotations

import re
from collections import OrderedDict
from typing import Any, Dict, Iterable, List, Optional, Sequence


__all__ = [
    "default_merge_graphs",
    "GraphMergeService",
    "DEFAULT_NODE_SUM_ATTRS",
    "DEFAULT_NODE_UNION_ATTRS",
    "DEFAULT_EDGE_SUM_ATTRS",
    "DEFAULT_EDGE_AVG_ATTRS",
    "DEFAULT_EDGE_UNION_ATTRS",
]


DEFAULT_NODE_SUM_ATTRS = ("mention_count",)
DEFAULT_NODE_UNION_ATTRS = ("source_chunks",)
DEFAULT_EDGE_SUM_ATTRS = ("mention_count", "weight")
DEFAULT_EDGE_AVG_ATTRS = ("confidence",)
DEFAULT_EDGE_UNION_ATTRS = ("source_chunks",)

_NORMALISE_RE = re.compile(r"[\s_\-]+")


def _normalise_id(raw: Any) -> str:
    if raw is None:
        return ""
    text = str(raw).strip().lower()
    if not text:
        return ""
    return _NORMALISE_RE.sub("_", text)


def _extract_nodes(graph: Dict[str, Any]) -> List[Dict[str, Any]]:
    nodes = graph.get("nodes")
    if not isinstance(nodes, list):
        return []
    out: List[Dict[str, Any]] = []
    for entry in nodes:
        if not isinstance(entry, dict):
            continue
        if entry.get("id") is None:
            continue
        out.append(entry)
    return out


def _extract_edges(graph: Dict[str, Any]) -> List[Dict[str, Any]]:
    edges = graph.get("edges")
    if not isinstance(edges, list) or not edges:
        alt = graph.get("links")
        if isinstance(alt, list):
            edges = alt
        else:
            edges = []
    out: List[Dict[str, Any]] = []
    for entry in edges:
        if not isinstance(entry, dict):
            continue
        if entry.get("source") is None or entry.get("target") is None:
            continue
        out.append(entry)
    return out


def _coerce_attr_tuple(value: Any, default: Sequence[str]) -> tuple:
    if value is None:
        return tuple(default)
    if isinstance(value, (list, tuple)):
        return tuple(str(v) for v in value)
    if isinstance(value, str):
        return (value,)
    return tuple(default)


def _canonical_id(raw: Any, *, normalize_ids: bool) -> str:
    return _normalise_id(raw) if normalize_ids else str(raw)


def _normalize_union_attr(val: Any) -> List[Any]:
    if val is None:
        return []
    if isinstance(val, (list, tuple, set)):
        return list(dict.fromkeys(val))
    return [val]


def _prepare_union_attrs(clone: Dict[str, Any], union_attrs: Sequence[str]) -> None:
    for attr in union_attrs:
        clone[attr] = _normalize_union_attr(clone.get(attr))


def _init_edge_avg_state(
    clone: Dict[str, Any], edge_avg: Sequence[str],
) -> Dict[str, Dict[str, float]]:
    avg: Dict[str, Dict[str, float]] = {}
    for attr in edge_avg:
        raw = clone.get(attr)
        if raw is None:
            continue
        try:
            num = float(raw)
        except (TypeError, ValueError):
            continue
        avg[attr] = {"count": 1, "sum": num}
        clone[attr] = num
    return avg


def _normalize_sum_attr(clone: Dict[str, Any], node_sum: Sequence[str]) -> None:
    for attr in node_sum:
        if attr not in clone:
            continue
        try:
            clone[attr] = (
                int(clone[attr])
                if float(clone[attr]).is_integer() and isinstance(clone[attr], int)
                else float(clone[attr])
            )
        except (TypeError, ValueError):
            pass


def _seed_merged_node(
    node: Dict[str, Any],
    canonical: str,
    *,
    node_union: Sequence[str],
    node_sum: Sequence[str],
    graph_idx: int,
) -> Dict[str, Any]:
    clone = dict(node)
    clone["id"] = canonical
    _prepare_union_attrs(clone, node_union)
    clone["source_graphs"] = [graph_idx]
    _normalize_sum_attr(clone, node_sum)
    return clone


def _ensure_union_bucket(existing: Dict[str, Any], key: str) -> List[Any]:
    bucket = existing.get(key)
    if not isinstance(bucket, list):
        bucket = [] if bucket is None else [bucket]
        existing[key] = bucket
    return bucket


def _merge_node_attr(
    existing: Dict[str, Any],
    key: str,
    value: Any,
    *,
    node_sum: Sequence[str],
    node_union: Sequence[str],
) -> None:
    if key in node_sum:
        existing[key] = _merge_sum(existing.get(key), value)
        return
    if key in node_union:
        _merge_union(_ensure_union_bucket(existing, key), value)
        return
    if key not in existing or existing[key] in (None, ""):
        existing[key] = value


def _merge_edge_attr(
    existing: Dict[str, Any],
    key: str,
    value: Any,
    avg_state: Dict[str, Dict[str, float]],
    *,
    edge_sum: Sequence[str],
    edge_avg: Sequence[str],
    edge_union: Sequence[str],
) -> None:
    if key in edge_sum:
        existing[key] = _merge_sum(existing.get(key), value)
        return
    if key in edge_avg:
        try:
            num = float(value)
        except (TypeError, ValueError):
            return
        state = avg_state.setdefault(key, {"count": 0, "sum": 0.0})
        state["count"] += 1
        state["sum"] += num
        existing[key] = state["sum"] / state["count"]
        return
    if key in edge_union:
        _merge_union(_ensure_union_bucket(existing, key), value)
        return
    if key not in existing or existing[key] in (None, ""):
        existing[key] = value


def _append_source_graph(existing: Dict[str, Any], graph_idx: int) -> None:
    bucket = existing.setdefault("source_graphs", [])
    if graph_idx not in bucket:
        bucket.append(graph_idx)


def _merge_existing_node(
    existing: Dict[str, Any],
    node: Dict[str, Any],
    *,
    node_sum: Sequence[str],
    node_union: Sequence[str],
    graph_idx: int,
) -> None:
    for key, value in node.items():
        if key == "id":
            continue
        _merge_node_attr(
            existing, key, value, node_sum=node_sum, node_union=node_union,
        )
    _append_source_graph(existing, graph_idx)


def _merge_existing_edge(
    existing: Dict[str, Any],
    edge: Dict[str, Any],
    avg_state: Dict[str, Dict[str, float]],
    *,
    edge_sum: Sequence[str],
    edge_avg: Sequence[str],
    edge_union: Sequence[str],
    graph_idx: int,
) -> None:
    for key, value in edge.items():
        if key in ("source", "target", "relation_type"):
            continue
        _merge_edge_attr(
            existing, key, value, avg_state,
            edge_sum=edge_sum, edge_avg=edge_avg, edge_union=edge_union,
        )
    _append_source_graph(existing, graph_idx)


def _ensure_stub_nodes_for_edge(
    merged_nodes: "OrderedDict[str, Dict[str, Any]]",
    stub_ids: Iterable[str],
    *,
    node_union: Sequence[str],
    graph_idx: int,
) -> None:
    for stub_id in stub_ids:
        if stub_id in merged_nodes:
            continue
        merged_nodes[stub_id] = {
            "id": stub_id,
            "label": stub_id,
            "source_graphs": [graph_idx],
            **{a: [] for a in node_union},
        }


def _process_graph_nodes(
    graph: Dict[str, Any],
    graph_idx: int,
    merged_nodes: "OrderedDict[str, Dict[str, Any]]",
    id_map: Dict[str, str],
    *,
    normalize_ids: bool,
    node_sum: Sequence[str],
    node_union: Sequence[str],
) -> tuple:
    input_node_count = 0
    node_collisions = 0
    for node in _extract_nodes(graph):
        input_node_count += 1
        raw_id = str(node["id"])
        canonical = _canonical_id(raw_id, normalize_ids=normalize_ids)
        if not canonical:
            continue
        id_map[raw_id] = canonical

        if canonical not in merged_nodes:
            merged_nodes[canonical] = _seed_merged_node(
                node, canonical,
                node_union=node_union, node_sum=node_sum, graph_idx=graph_idx,
            )
            continue

        node_collisions += 1
        _merge_existing_node(
            merged_nodes[canonical], node,
            node_sum=node_sum, node_union=node_union, graph_idx=graph_idx,
        )
    return input_node_count, node_collisions


def _process_graph_edges(
    graph: Dict[str, Any],
    graph_idx: int,
    id_map: Dict[str, str],
    merged_nodes: "OrderedDict[str, Dict[str, Any]]",
    merged_edges: "OrderedDict[tuple, Dict[str, Any]]",
    edge_avg_state: Dict[tuple, Dict[str, Dict[str, float]]],
    *,
    normalize_ids: bool,
    node_union: Sequence[str],
    edge_sum: Sequence[str],
    edge_avg: Sequence[str],
    edge_union: Sequence[str],
) -> tuple:
    input_edge_count = 0
    edge_collisions = 0
    for edge in _extract_edges(graph):
        input_edge_count += 1
        raw_src = str(edge["source"])
        raw_tgt = str(edge["target"])
        canonical_src = id_map.get(
            raw_src, _canonical_id(raw_src, normalize_ids=normalize_ids),
        )
        canonical_tgt = id_map.get(
            raw_tgt, _canonical_id(raw_tgt, normalize_ids=normalize_ids),
        )
        if not canonical_src or not canonical_tgt:
            continue

        _ensure_stub_nodes_for_edge(
            merged_nodes, (canonical_src, canonical_tgt),
            node_union=node_union, graph_idx=graph_idx,
        )

        relation = edge.get("relation_type") or edge.get("relation") or ""
        key = (canonical_src, canonical_tgt, relation)

        if key not in merged_edges:
            clone = dict(edge)
            clone["source"] = canonical_src
            clone["target"] = canonical_tgt
            if relation:
                clone.setdefault("relation_type", relation)
            _prepare_union_attrs(clone, edge_union)
            avg_state = _init_edge_avg_state(clone, edge_avg)
            clone["source_graphs"] = [graph_idx]
            edge_avg_state[key] = avg_state
            merged_edges[key] = clone
            continue

        edge_collisions += 1
        existing = merged_edges[key]
        avg_state = edge_avg_state.setdefault(key, {})
        _merge_existing_edge(
            existing, edge, avg_state,
            edge_sum=edge_sum, edge_avg=edge_avg, edge_union=edge_union,
            graph_idx=graph_idx,
        )
    return input_edge_count, edge_collisions


def _resolve_directed_flag(
    directed: Optional[bool],
    directed_votes_true: int,
    directed_votes_false: int,
) -> bool:
    if directed is not None:
        return bool(directed)
    if directed_votes_false > 0 and directed_votes_true == 0:
        return False
    return True


def _merge_union(target: List[Any], source: Any) -> None:
    if source is None:
        return
    if isinstance(source, (list, tuple, set)):
        items = list(source)
    else:
        items = [source]
    for item in items:
        if item in target:
            continue
        target.append(item)


def _merge_sum(current: Any, incoming: Any) -> Any:
    """Sum two numerics, tolerating None and non-numeric inputs."""
    if incoming is None:
        return current
    try:
        inc = float(incoming)
    except (TypeError, ValueError):
        return current
    if current is None:
        base = 0.0
    else:
        try:
            base = float(current)
        except (TypeError, ValueError):
            base = 0.0
    total = base + inc
    if float(total).is_integer() and isinstance(incoming, int) and (
        current is None or isinstance(current, int)
    ):
        return int(total)
    return total


def _record_directed_vote(
    graph: Dict[str, Any],
    votes: Dict[str, int],
) -> None:
    directed = graph.get("directed")
    if isinstance(directed, bool):
        key = "true" if directed else "false"
        votes[key] += 1


def _merge_single_graph(
    idx: int,
    graph: Dict[str, Any],
    merged_nodes: "OrderedDict[str, Dict[str, Any]]",
    merged_edges: "OrderedDict[tuple, Dict[str, Any]]",
    edge_avg_state: Dict[tuple, Dict[str, Dict[str, float]]],
    *,
    normalize_ids: bool,
    node_sum: Sequence[str],
    node_union: Sequence[str],
    edge_sum: Sequence[str],
    edge_avg: Sequence[str],
    edge_union: Sequence[str],
) -> tuple[int, int, int, int]:
    id_map: Dict[str, str] = {}
    n_count, n_collisions = _process_graph_nodes(
        graph, idx, merged_nodes, id_map,
        normalize_ids=normalize_ids,
        node_sum=node_sum, node_union=node_union,
    )
    e_count, e_collisions = _process_graph_edges(
        graph, idx, id_map, merged_nodes, merged_edges, edge_avg_state,
        normalize_ids=normalize_ids,
        node_union=node_union,
        edge_sum=edge_sum, edge_avg=edge_avg, edge_union=edge_union,
    )
    return n_count, n_collisions, e_count, e_collisions


def default_merge_graphs(
    graphs: Any,
    *,
    normalize_ids: bool = True,
    directed: Optional[bool] = None,
    node_sum_attrs: Any = None,
    node_union_attrs: Any = None,
    edge_sum_attrs: Any = None,
    edge_avg_attrs: Any = None,
    edge_union_attrs: Any = None,
) -> Dict[str, Any]:
    """Merge a list of ``node_link_data`` graphs into a single payload.

    Returns a dict with shape::

        {
            "nodes": [...],
            "links": [...],
            "directed": bool,
            "multigraph": False,
            "graph": {},
            "summary": {
                "source_graph_count": int,
                "accepted_graph_count": int,
                "merged_node_count": int,
                "merged_edge_count": int,
                "input_node_count": int,
                "input_edge_count": int,
                "node_collisions": int,
                "edge_collisions": int,
                "skipped_graphs": int,
            },
            "skipped_reason": None | "input_missing" | "empty_graphs",
        }

    Unchanged attrs flow through from the first observation; ``mention_count``
    and ``weight`` are summed across occurrences by default; ``confidence``
    is averaged; list attrs such as ``source_chunks`` are unioned.
    """
    if graphs is None or not isinstance(graphs, (list, tuple)):
        return _empty_result(reason="input_missing")
    if len(graphs) == 0:
        return _empty_result(reason="empty_graphs", source_graph_count=0)

    node_sum = _coerce_attr_tuple(node_sum_attrs, DEFAULT_NODE_SUM_ATTRS)
    node_union = _coerce_attr_tuple(node_union_attrs, DEFAULT_NODE_UNION_ATTRS)
    edge_sum = _coerce_attr_tuple(edge_sum_attrs, DEFAULT_EDGE_SUM_ATTRS)
    edge_avg = _coerce_attr_tuple(edge_avg_attrs, DEFAULT_EDGE_AVG_ATTRS)
    edge_union = _coerce_attr_tuple(edge_union_attrs, DEFAULT_EDGE_UNION_ATTRS)

    merged_nodes: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
    merged_edges: "OrderedDict[tuple, Dict[str, Any]]" = OrderedDict()
    # Per-node running averages keyed by avg-attr name → {count, sum}
    edge_avg_state: Dict[tuple, Dict[str, Dict[str, float]]] = {}

    input_node_count = 0
    input_edge_count = 0
    node_collisions = 0
    edge_collisions = 0
    accepted = 0
    skipped = 0
    directed_votes: Dict[str, int] = {"true": 0, "false": 0}

    for idx, graph in enumerate(graphs):
        if not isinstance(graph, dict):
            skipped += 1
            continue
        accepted += 1
        _record_directed_vote(graph, directed_votes)
        n_count, n_collisions, e_count, e_collisions = _merge_single_graph(
            idx, graph, merged_nodes, merged_edges, edge_avg_state,
            normalize_ids=normalize_ids,
            node_sum=node_sum, node_union=node_union,
            edge_sum=edge_sum, edge_avg=edge_avg, edge_union=edge_union,
        )
        input_node_count += n_count
        node_collisions += n_collisions
        input_edge_count += e_count
        edge_collisions += e_collisions

    final_directed = _resolve_directed_flag(
        directed, directed_votes["true"], directed_votes["false"],
    )

    result = {
        "nodes": list(merged_nodes.values()),
        "links": list(merged_edges.values()),
        "directed": final_directed,
        "multigraph": False,
        "graph": {},
        "summary": {
            "source_graph_count": len(graphs),
            "accepted_graph_count": accepted,
            "skipped_graphs": skipped,
            "input_node_count": input_node_count,
            "input_edge_count": input_edge_count,
            "merged_node_count": len(merged_nodes),
            "merged_edge_count": len(merged_edges),
            "node_collisions": node_collisions,
            "edge_collisions": edge_collisions,
        },
        "skipped_reason": None,
    }
    if accepted == 0:
        result["skipped_reason"] = "empty_graphs"
    return result


def _empty_result(
    *, reason: Optional[str], source_graph_count: int = 0
) -> Dict[str, Any]:
    return {
        "nodes": [],
        "links": [],
        "directed": True,
        "multigraph": False,
        "graph": {},
        "summary": {
            "source_graph_count": source_graph_count,
            "accepted_graph_count": 0,
            "skipped_graphs": 0,
            "input_node_count": 0,
            "input_edge_count": 0,
            "merged_node_count": 0,
            "merged_edge_count": 0,
            "node_collisions": 0,
            "edge_collisions": 0,
        },
        "skipped_reason": reason,
    }


def _build_merge_for_set_query(
    question_set_id: str,
    user_name: Optional[str],
    topic_names: Optional[Iterable[str]],
) -> tuple[Dict[str, Any], Optional[List[str]]]:
    query: Dict[str, Any] = {"question_set_id": question_set_id}
    if user_name is not None:
        query["user_name"] = user_name
    topic_filter: Optional[List[str]] = None
    if topic_names is not None:
        topic_filter = [t for t in topic_names if isinstance(t, str) and t.strip()]
        if not topic_filter:
            raise ValueError("topic_names must contain at least one non-blank entry")
        query["topic_name"] = {"$in": topic_filter}
    return query, topic_filter


def _graphs_from_merge_docs(
    docs: Iterable[Dict[str, Any]],
) -> tuple[List[Dict[str, Any]], List[str]]:
    graphs: List[Dict[str, Any]] = []
    accepted_topics: List[str] = []
    for doc in docs:
        payload = doc.get("networkx_json")
        if not isinstance(payload, dict):
            continue
        graphs.append(payload)
        topic = doc.get("topic_name")
        if isinstance(topic, str):
            accepted_topics.append(topic)
    return graphs, accepted_topics


def _finalize_merge_for_set_result(
    result: Dict[str, Any],
    *,
    question_set_id: str,
    graph_count: int,
    accepted_topics: List[str],
    user_name: Optional[str],
    topic_filter: Optional[List[str]],
) -> Dict[str, Any]:
    result["question_set_id"] = question_set_id
    result["loaded_topic_count"] = graph_count
    result["loaded_topics"] = sorted(set(accepted_topics))
    if user_name is not None:
        result["user_name"] = user_name
    if topic_filter is not None:
        result["requested_topics"] = sorted(set(topic_filter))
    return result


class GraphMergeService:
    """Thin service wrapper around :func:`default_merge_graphs`.

    Loads per-topic knowledge graphs from the ``generated_qna`` collection
    and delegates the actual merge to the pure function so callers can
    exercise either path without a live Mongo connection.
    """

    DEFAULT_COLLECTION = "generated_qna"

    def __init__(self, db=None, collection_name: Optional[str] = None):
        self.collection_name = collection_name or self.DEFAULT_COLLECTION
        if db is None:
            from mongo_db import MongoDB  # type: ignore

            self._db = MongoDB()
        else:
            self._db = db

    # -------------------------- helpers --------------------------

    @property
    def db(self):
        return self._db

    def _collection(self):
        return self._db.get_collection(self.collection_name)

    @staticmethod
    def _blank(value: Any) -> bool:
        return value is None or (isinstance(value, str) and value.strip() == "")

    # -------------------------- public API -----------------------

    def merge_payloads(
        self,
        graphs: Any,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        return default_merge_graphs(graphs, **kwargs)

    def merge_for_set(
        self,
        *,
        question_set_id: str,
        user_name: Optional[str] = None,
        topic_names: Optional[Iterable[str]] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        if self._blank(question_set_id):
            raise ValueError("question_set_id must be a non-blank string")
        if user_name is not None and self._blank(user_name):
            raise ValueError("user_name must be a non-blank string when supplied")

        query, topic_filter = _build_merge_for_set_query(
            question_set_id, user_name, topic_names,
        )
        projection = {
            "networkx_json": 1,
            "question_set_id": 1,
            "topic_name": 1,
            "user_name": 1,
        }
        docs = list(self._collection().find(query, projection))
        graphs, accepted_topics = _graphs_from_merge_docs(docs)

        if not graphs:
            result = _empty_result(
                reason="input_missing", source_graph_count=0,
            )
        else:
            result = default_merge_graphs(graphs, **kwargs)

        return _finalize_merge_for_set_result(
            result,
            question_set_id=question_set_id,
            graph_count=len(graphs),
            accepted_topics=accepted_topics,
            user_name=user_name,
            topic_filter=topic_filter,
        )
