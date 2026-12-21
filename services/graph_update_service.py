"""Incremental knowledge-graph updates (ADR-008 deferred phase).

Applies a small delta (add nodes, add edges, remove nodes, remove edges)
to an existing ``node_link_data`` graph payload without rebuilding from
scratch. This is the counterpart to :mod:`services.graph_merge_service`
— merge collapses N full graphs, update nudges one graph with a diff.

Use cases (per ADR-008): new chunks arrive after the initial build, a
reviewer flags an entity as incorrect and wants it removed, a new
relationship is discovered by a downstream service, or the LLM emits a
patch after re-running extraction on a subset of chunks.

Merge semantics mirror :mod:`graph_merge_service` so repeated passes
converge to the same state as a full rebuild:

* Node conflicts — if the delta adds a node whose canonical id already
  exists, ``mention_count`` is summed, ``source_chunks`` is unioned, and
  scalar attrs like ``label``/``entity_type`` are preserved first-write-
  wins unless ``overwrite_scalars=True`` is passed.
* Edge conflicts — keyed on ``(canonical_source, canonical_target,
  relation_type)``; ``weight`` and ``mention_count`` are summed,
  ``confidence`` is averaged across observations, ``source_chunks`` is
  unioned.
* Removals — removing a node drops all incident edges; removing an edge
  targets a specific triple. Missing targets are silently ignored (the
  removal is idempotent).

The module is stdlib-only and import-safe without ``databricks_langchain``
or NetworkX. Accepts both ``links`` (NetworkX ≤3.5 default) and ``edges``
(≥3.6 default) payload keys. Same contract as ``graph_diff_service``
(iter 54), ``graph_coverage_service`` (iter 57), ``graph_export_service``
(iter 61), and ``graph_merge_service`` (iter 62).
"""
from __future__ import annotations

import re
from collections import OrderedDict
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


__all__ = [
    "default_apply_graph_delta",
    "GraphUpdateService",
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


def _pick_edges(graph: Dict[str, Any]) -> List[Dict[str, Any]]:
    edges = graph.get("edges")
    if not isinstance(edges, list) or not edges:
        alt = graph.get("links")
        if isinstance(alt, list):
            return alt
        return []
    return edges


def _edge_triple(
    source: Any, target: Any, relation: Any, *, normalize_ids: bool
) -> Optional[Tuple[str, str, str]]:
    if source is None or target is None:
        return None
    src = _normalise_id(source) if normalize_ids else str(source)
    tgt = _normalise_id(target) if normalize_ids else str(target)
    if not src or not tgt:
        return None
    rel = str(relation) if relation is not None else ""
    return (src, tgt, rel)


def _merge_sum(current: Any, incoming: Any) -> Any:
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
    if (
        float(total).is_integer()
        and isinstance(incoming, int)
        and (current is None or isinstance(current, int))
    ):
        return int(total)
    return total


def _union_into(target: List[Any], source: Any) -> None:
    if source is None:
        return
    if isinstance(source, (list, tuple, set)):
        items = list(source)
    else:
        items = [source]
    for item in items:
        if item not in target:
            target.append(item)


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


def _load_base_nodes(
    base_graph: Dict[str, Any],
    *,
    normalize_ids: bool,
    node_union: Sequence[str],
) -> "OrderedDict[str, Dict[str, Any]]":
    nodes: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
    for entry in base_graph.get("nodes", []):
        if not isinstance(entry, dict):
            continue
        raw = entry.get("id")
        if raw is None:
            continue
        canonical = _canonical_id(raw, normalize_ids=normalize_ids)
        if not canonical:
            continue
        clone = dict(entry)
        clone["id"] = canonical
        _prepare_union_attrs(clone, node_union)
        nodes[canonical] = clone
    return nodes


def _load_base_edges(
    base_graph: Dict[str, Any],
    *,
    normalize_ids: bool,
    edge_union: Sequence[str],
    edge_avg: Sequence[str],
) -> tuple:
    edges: "OrderedDict[Tuple[str, str, str], Dict[str, Any]]" = OrderedDict()
    edge_avg_state: Dict[Tuple[str, str, str], Dict[str, Dict[str, float]]] = {}
    for entry in _pick_edges(base_graph):
        if not isinstance(entry, dict):
            continue
        triple = _edge_triple(
            entry.get("source"), entry.get("target"),
            entry.get("relation_type") or entry.get("relation"),
            normalize_ids=normalize_ids,
        )
        if triple is None:
            continue
        clone = dict(entry)
        clone["source"] = triple[0]
        clone["target"] = triple[1]
        if triple[2]:
            clone.setdefault("relation_type", triple[2])
        _prepare_union_attrs(clone, edge_union)
        edge_avg_state[triple] = _init_edge_avg_state(clone, edge_avg)
        edges[triple] = clone
    return edges, edge_avg_state


def _ensure_union_bucket(existing: Dict[str, Any], key: str) -> List[Any]:
    bucket = existing.get(key)
    if not isinstance(bucket, list):
        bucket = [] if bucket is None else [bucket]
        existing[key] = bucket
    return bucket


def _remove_incident_edges(
    canonical: str,
    edges: "OrderedDict[Tuple[str, str, str], Dict[str, Any]]",
    edge_avg_state: Dict[Tuple[str, str, str], Dict[str, Dict[str, float]]],
) -> None:
    for triple in list(edges.keys()):
        if triple[0] == canonical or triple[1] == canonical:
            del edges[triple]
            edge_avg_state.pop(triple, None)


def _merge_delta_node_attr(
    existing: Dict[str, Any],
    key: str,
    value: Any,
    *,
    node_sum: Sequence[str],
    node_union: Sequence[str],
    overwrite_scalars: bool,
) -> bool:
    if key in node_sum:
        existing[key] = _merge_sum(existing.get(key), value)
        return True
    if key in node_union:
        bucket = _ensure_union_bucket(existing, key)
        before = len(bucket)
        _union_into(bucket, value)
        return len(bucket) != before
    if overwrite_scalars or existing.get(key) in (None, ""):
        if existing.get(key) != value:
            existing[key] = value
            return True
    return False


def _merge_delta_edge_attr(
    existing: Dict[str, Any],
    key: str,
    value: Any,
    avg_state: Dict[str, Dict[str, float]],
    *,
    edge_sum: Sequence[str],
    edge_avg: Sequence[str],
    edge_union: Sequence[str],
    overwrite_scalars: bool,
) -> bool:
    if key in edge_sum:
        existing[key] = _merge_sum(existing.get(key), value)
        return True
    if key in edge_avg:
        try:
            num = float(value)
        except (TypeError, ValueError):
            return False
        state = avg_state.setdefault(key, {"count": 0, "sum": 0.0})
        state["count"] += 1
        state["sum"] += num
        existing[key] = state["sum"] / state["count"]
        return True
    if key in edge_union:
        bucket = _ensure_union_bucket(existing, key)
        before = len(bucket)
        _union_into(bucket, value)
        return len(bucket) != before
    if overwrite_scalars or existing.get(key) in (None, ""):
        if existing.get(key) != value:
            existing[key] = value
            return True
    return False


def _apply_node_removals(
    delta: Dict[str, Any],
    nodes: "OrderedDict[str, Dict[str, Any]]",
    edges: "OrderedDict[Tuple[str, str, str], Dict[str, Any]]",
    edge_avg_state: Dict[Tuple[str, str, str], Dict[str, Dict[str, float]]],
    *,
    normalize_ids: bool,
) -> tuple:
    removed_node_ids: List[str] = []
    not_found_nodes: List[str] = []
    for raw in delta.get("remove_node_ids") or []:
        if raw is None:
            continue
        canonical = _canonical_id(raw, normalize_ids=normalize_ids)
        if not canonical:
            continue
        if canonical in nodes:
            del nodes[canonical]
            removed_node_ids.append(canonical)
            _remove_incident_edges(canonical, edges, edge_avg_state)
        else:
            not_found_nodes.append(canonical)
    return removed_node_ids, not_found_nodes


def _apply_edge_removals(
    delta: Dict[str, Any],
    edges: "OrderedDict[Tuple[str, str, str], Dict[str, Any]]",
    edge_avg_state: Dict[Tuple[str, str, str], Dict[str, Dict[str, float]]],
    *,
    normalize_ids: bool,
) -> tuple:
    removed_edge_keys: List[str] = []
    not_found_edges: List[str] = []
    for spec in delta.get("remove_edge_keys") or []:
        if not isinstance(spec, dict):
            continue
        triple = _edge_triple(
            spec.get("source"), spec.get("target"),
            spec.get("relation_type") or spec.get("relation"),
            normalize_ids=normalize_ids,
        )
        if triple is None:
            continue
        key_repr = f"{triple[0]}→{triple[1]}|{triple[2]}"
        if triple in edges:
            del edges[triple]
            edge_avg_state.pop(triple, None)
            removed_edge_keys.append(key_repr)
        else:
            not_found_edges.append(key_repr)
    return removed_edge_keys, not_found_edges


def _merge_node_attrs(
    existing: Dict[str, Any],
    entry: Dict[str, Any],
    *,
    node_sum: Sequence[str],
    node_union: Sequence[str],
    overwrite_scalars: bool,
) -> bool:
    touched = False
    for key, value in entry.items():
        if key == "id":
            continue
        if _merge_delta_node_attr(
            existing, key, value,
            node_sum=node_sum, node_union=node_union,
            overwrite_scalars=overwrite_scalars,
        ):
            touched = True
    return touched


def _merge_edge_attrs(
    existing: Dict[str, Any],
    entry: Dict[str, Any],
    avg_state: Dict[str, Dict[str, float]],
    *,
    edge_sum: Sequence[str],
    edge_avg: Sequence[str],
    edge_union: Sequence[str],
    overwrite_scalars: bool,
) -> bool:
    touched = False
    for key, value in entry.items():
        if key in ("source", "target", "relation_type"):
            continue
        if _merge_delta_edge_attr(
            existing, key, value, avg_state,
            edge_sum=edge_sum, edge_avg=edge_avg, edge_union=edge_union,
            overwrite_scalars=overwrite_scalars,
        ):
            touched = True
    return touched


def _ensure_stub_nodes(
    nodes: "OrderedDict[str, Dict[str, Any]]",
    stub_ids: Iterable[str],
    node_union: Sequence[str],
) -> int:
    added = 0
    for stub_id in stub_ids:
        if stub_id in nodes:
            continue
        nodes[stub_id] = {
            "id": stub_id,
            "label": stub_id,
            **{a: [] for a in node_union},
        }
        added += 1
    return added


def _apply_node_additions(
    delta: Dict[str, Any],
    nodes: "OrderedDict[str, Dict[str, Any]]",
    *,
    normalize_ids: bool,
    node_sum: Sequence[str],
    node_union: Sequence[str],
    overwrite_scalars: bool,
) -> tuple:
    nodes_added = 0
    nodes_updated = 0
    for entry in delta.get("add_nodes") or []:
        if not isinstance(entry, dict):
            continue
        raw = entry.get("id")
        if raw is None:
            continue
        canonical = _canonical_id(raw, normalize_ids=normalize_ids)
        if not canonical:
            continue
        if canonical not in nodes:
            clone = dict(entry)
            clone["id"] = canonical
            _prepare_union_attrs(clone, node_union)
            nodes[canonical] = clone
            nodes_added += 1
            continue
        if _merge_node_attrs(
            nodes[canonical], entry,
            node_sum=node_sum, node_union=node_union,
            overwrite_scalars=overwrite_scalars,
        ):
            nodes_updated += 1
    return nodes_added, nodes_updated


def _apply_edge_additions(
    delta: Dict[str, Any],
    nodes: "OrderedDict[str, Dict[str, Any]]",
    edges: "OrderedDict[Tuple[str, str, str], Dict[str, Any]]",
    edge_avg_state: Dict[Tuple[str, str, str], Dict[str, Dict[str, float]]],
    *,
    normalize_ids: bool,
    node_union: Sequence[str],
    edge_sum: Sequence[str],
    edge_avg: Sequence[str],
    edge_union: Sequence[str],
    overwrite_scalars: bool,
) -> tuple:
    stub_nodes_added = 0
    edges_added = 0
    edges_updated = 0
    for entry in delta.get("add_edges") or []:
        if not isinstance(entry, dict):
            continue
        triple = _edge_triple(
            entry.get("source"), entry.get("target"),
            entry.get("relation_type") or entry.get("relation"),
            normalize_ids=normalize_ids,
        )
        if triple is None:
            continue
        stub_nodes_added += _ensure_stub_nodes(nodes, (triple[0], triple[1]), node_union)

        if triple not in edges:
            clone = dict(entry)
            clone["source"] = triple[0]
            clone["target"] = triple[1]
            if triple[2]:
                clone.setdefault("relation_type", triple[2])
            _prepare_union_attrs(clone, edge_union)
            edge_avg_state[triple] = _init_edge_avg_state(clone, edge_avg)
            edges[triple] = clone
            edges_added += 1
            continue

        existing = edges[triple]
        avg_state = edge_avg_state.setdefault(triple, {})
        if _merge_edge_attrs(
            existing, entry, avg_state,
            edge_sum=edge_sum, edge_avg=edge_avg, edge_union=edge_union,
            overwrite_scalars=overwrite_scalars,
        ):
            edges_updated += 1
    return stub_nodes_added, edges_added, edges_updated


def _drop_dangling_edges(
    nodes: "OrderedDict[str, Dict[str, Any]]",
    edges: "OrderedDict[Tuple[str, str, str], Dict[str, Any]]",
    edge_avg_state: Dict[Tuple[str, str, str], Dict[str, Dict[str, float]]],
) -> int:
    dangling_dropped = 0
    for triple in list(edges.keys()):
        if triple[0] not in nodes or triple[1] not in nodes:
            del edges[triple]
            edge_avg_state.pop(triple, None)
            dangling_dropped += 1
    return dangling_dropped


def default_apply_graph_delta(
    base_graph: Any,
    delta: Any,
    *,
    normalize_ids: bool = True,
    overwrite_scalars: bool = False,
    node_sum_attrs: Any = None,
    node_union_attrs: Any = None,
    edge_sum_attrs: Any = None,
    edge_avg_attrs: Any = None,
    edge_union_attrs: Any = None,
) -> Dict[str, Any]:
    """Apply ``delta`` to ``base_graph`` and return the updated payload.

    The delta is a dict with any subset of these keys::

        {
            "add_nodes":         [ node_link_data node, … ],
            "add_edges":         [ node_link_data edge, … ],
            "remove_node_ids":   [ id, … ],
            "remove_edge_keys":  [ {source, target, relation_type?}, … ],
            "new_chunks":        [ chunk_id, … ],   # informational only
        }

    Returns ``{nodes, links, directed, multigraph, graph, summary,
    skipped_reason}`` with ``summary`` counting adds/updates/removes and
    any dangling-edge drops. When ``normalize_ids=False`` id equality is
    case-sensitive; otherwise ids are folded via the same regex used by
    ``graph_merge_service`` (whitespace/underscore/dash → single ``_``).
    """
    if not isinstance(base_graph, dict):
        return _empty_result(reason="input_missing")
    if not isinstance(delta, dict):
        return _empty_result(reason="input_missing", base=base_graph)
    if "nodes" not in base_graph or not isinstance(base_graph.get("nodes"), list):
        return _empty_result(reason="input_missing")

    node_sum = _coerce_attr_tuple(node_sum_attrs, DEFAULT_NODE_SUM_ATTRS)
    node_union = _coerce_attr_tuple(node_union_attrs, DEFAULT_NODE_UNION_ATTRS)
    edge_sum = _coerce_attr_tuple(edge_sum_attrs, DEFAULT_EDGE_SUM_ATTRS)
    edge_avg = _coerce_attr_tuple(edge_avg_attrs, DEFAULT_EDGE_AVG_ATTRS)
    edge_union = _coerce_attr_tuple(edge_union_attrs, DEFAULT_EDGE_UNION_ATTRS)

    nodes = _load_base_nodes(base_graph, normalize_ids=normalize_ids, node_union=node_union)
    edges, edge_avg_state = _load_base_edges(
        base_graph, normalize_ids=normalize_ids, edge_union=edge_union, edge_avg=edge_avg,
    )

    removed_node_ids, not_found_nodes = _apply_node_removals(
        delta, nodes, edges, edge_avg_state, normalize_ids=normalize_ids,
    )
    removed_edge_keys, not_found_edges = _apply_edge_removals(
        delta, edges, edge_avg_state, normalize_ids=normalize_ids,
    )

    nodes_added, nodes_updated = _apply_node_additions(
        delta, nodes,
        normalize_ids=normalize_ids,
        node_sum=node_sum, node_union=node_union,
        overwrite_scalars=overwrite_scalars,
    )
    stub_nodes_added, edges_added, edges_updated = _apply_edge_additions(
        delta, nodes, edges, edge_avg_state,
        normalize_ids=normalize_ids,
        node_union=node_union,
        edge_sum=edge_sum, edge_avg=edge_avg, edge_union=edge_union,
        overwrite_scalars=overwrite_scalars,
    )
    nodes_added += stub_nodes_added

    dangling_dropped = _drop_dangling_edges(nodes, edges, edge_avg_state)

    chunks = delta.get("new_chunks") or []
    new_chunk_ids = [str(c) for c in chunks if isinstance(c, (str, int, float))]

    directed_flag = base_graph.get("directed", True)
    result = {
        "nodes": list(nodes.values()),
        "links": list(edges.values()),
        "directed": bool(directed_flag),
        "multigraph": False,
        "graph": base_graph.get("graph", {}) if isinstance(
            base_graph.get("graph"), dict
        ) else {},
        "summary": {
            "nodes_added": nodes_added,
            "nodes_updated": nodes_updated,
            "nodes_removed": len(removed_node_ids),
            "nodes_not_found": len(not_found_nodes),
            "edges_added": edges_added,
            "edges_updated": edges_updated,
            "edges_removed": len(removed_edge_keys),
            "edges_not_found": len(not_found_edges),
            "dangling_edges_dropped": dangling_dropped,
            "final_node_count": len(nodes),
            "final_edge_count": len(edges),
            "new_chunks": new_chunk_ids,
        },
        "skipped_reason": None,
    }
    return result


def _empty_result(*, reason: Optional[str], base: Any = None) -> Dict[str, Any]:
    if isinstance(base, dict) and isinstance(base.get("nodes"), list):
        nodes = list(base.get("nodes", []))
        links = list(base.get("links") or base.get("edges") or [])
        directed_flag = bool(base.get("directed", True))
        graph_meta = base.get("graph", {}) if isinstance(base.get("graph"), dict) else {}
    else:
        nodes, links = [], []
        directed_flag = True
        graph_meta = {}
    return {
        "nodes": nodes,
        "links": links,
        "directed": directed_flag,
        "multigraph": False,
        "graph": graph_meta,
        "summary": {
            "nodes_added": 0,
            "nodes_updated": 0,
            "nodes_removed": 0,
            "nodes_not_found": 0,
            "edges_added": 0,
            "edges_updated": 0,
            "edges_removed": 0,
            "edges_not_found": 0,
            "dangling_edges_dropped": 0,
            "final_node_count": len(nodes),
            "final_edge_count": len(links),
            "new_chunks": [],
        },
        "skipped_reason": reason,
    }


class GraphUpdateService:
    """Thin service wrapper around :func:`default_apply_graph_delta`.

    Loads a per-topic ``networkx_json`` from ``generated_qna``, applies
    the delta, and optionally persists the updated payload back via
    ``update_one($set=)``. The pure-function path is always exercised so
    callers can test the full contract without a live Mongo connection.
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

    def apply_delta_payload(
        self,
        base_graph: Any,
        delta: Any,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        return default_apply_graph_delta(base_graph, delta, **kwargs)

    def apply_delta_to_topic(
        self,
        *,
        question_set_id: str,
        topic_name: str,
        delta: Any,
        user_name: Optional[str] = None,
        persist: bool = True,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        if self._blank(question_set_id):
            raise ValueError("question_set_id must be a non-blank string")
        if self._blank(topic_name):
            raise ValueError("topic_name must be a non-blank string")
        if user_name is not None and self._blank(user_name):
            raise ValueError("user_name must be a non-blank string when supplied")
        if not isinstance(delta, dict):
            raise ValueError("delta must be a dict")

        query: Dict[str, Any] = {
            "question_set_id": question_set_id,
            "topic_name": topic_name,
        }
        if user_name is not None:
            query["user_name"] = user_name

        projection = {
            "networkx_json": 1,
            "question_set_id": 1,
            "topic_name": 1,
            "user_name": 1,
        }
        doc = self._collection().find_one(query, projection)
        if doc is None or not isinstance(doc.get("networkx_json"), dict):
            result = _empty_result(reason="input_missing")
            result["persisted"] = False
            result["question_set_id"] = question_set_id
            result["topic_name"] = topic_name
            if user_name is not None:
                result["user_name"] = user_name
            return result

        base_graph = doc["networkx_json"]
        result = default_apply_graph_delta(base_graph, delta, **kwargs)
        result["question_set_id"] = question_set_id
        result["topic_name"] = topic_name
        if user_name is not None:
            result["user_name"] = user_name

        if persist and result.get("skipped_reason") is None:
            updated_payload = {
                "nodes": result["nodes"],
                "links": result["links"],
                "directed": result["directed"],
                "multigraph": result["multigraph"],
                "graph": result["graph"],
            }
            self._collection().update_one(
                query, {"$set": {"networkx_json": updated_payload}},
            )
            result["persisted"] = True
        else:
            result["persisted"] = False

        return result
