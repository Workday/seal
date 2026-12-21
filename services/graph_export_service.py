"""Graph export/import capabilities (ADR-008 deferred phase).

Converts the platform's native ``networkx_json`` node_link_data payload
to and from portable graph formats:

**Export** (→ string/dict payload)

- ``graphml``         — XML, widely supported by Gephi / Cytoscape / yEd.
- ``dot``             — Graphviz source for visualisation pipelines.
- ``cytoscape_json``  — Cytoscape.js-ready ``{elements: {nodes, edges}}``.
- ``csv_pair``        — Two CSV blobs (nodes.csv + edges.csv) for
                         spreadsheet-driven SME workflows.
- ``node_link_json``  — Native format, passthrough (included so
                         callers can normalise via a single endpoint).

**Import** (→ node_link_data dict)

- ``graphml``         — XML parsed via stdlib ``xml.etree.ElementTree``.
- ``cytoscape_json``  — Reverse of the cytoscape export.

Pure data + stdlib only. ``xml.etree`` handles the GraphML round-trip;
``csv`` handles the CSV pair. No NetworkX import at module level, so
the module is import-safe in the ``databricks_langchain``-free test
sandbox.
"""
from __future__ import annotations

import csv
import io
import json
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple
from xml.etree import ElementTree as ET


SUPPORTED_EXPORT_FORMATS = (
    "graphml",
    "dot",
    "cytoscape_json",
    "csv_pair",
    "node_link_json",
)

SUPPORTED_IMPORT_FORMATS = (
    "graphml",
    "cytoscape_json",
    "node_link_json",
)

GRAPHML_ATTR_NAME = "attr.name"
GRAPHML_ATTR_TYPE = "attr.type"
MIME_APPLICATION_JSON = "application/json"


# ----------------------------------------------------------------------
# Shared coercion helpers
# ----------------------------------------------------------------------

def _coerce_graph(payload: Any) -> Optional[Dict[str, Any]]:
    """Return a normalised ``{nodes, edges, directed}`` dict or None.

    Accepts both NetworkX ≤3.5 ``links`` and ≥3.6 ``edges`` keys (same
    contract as ``graph_diff_service`` / ``graph_coverage_service``).
    """
    if not isinstance(payload, dict):
        return None
    nodes = payload.get("nodes")
    if not isinstance(nodes, list):
        return None
    if isinstance(payload.get("edges"), list):
        edges = payload["edges"]
    elif isinstance(payload.get("links"), list):
        edges = payload["links"]
    else:
        return None
    directed = bool(payload.get("directed", False))
    graph_attrs = payload.get("graph") if isinstance(payload.get("graph"), dict) else {}
    return {
        "nodes": [n for n in nodes if isinstance(n, dict)],
        "edges": [e for e in edges if isinstance(e, dict)],
        "directed": directed,
        "graph": graph_attrs,
    }


def _node_id(node: Dict[str, Any]) -> Optional[str]:
    nid = node.get("id")
    if nid is None:
        return None
    s = str(nid).strip()
    return s or None


def _edge_endpoints(edge: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    src = edge.get("source")
    tgt = edge.get("target")
    if src is None or tgt is None:
        return None
    s = str(src).strip()
    t = str(tgt).strip()
    if not s or not t:
        return None
    return s, t


def _extra_attrs(entry: Dict[str, Any], *skip: str) -> Dict[str, Any]:
    skip_set = set(skip)
    return {k: v for k, v in entry.items() if k not in skip_set}


# ----------------------------------------------------------------------
# Format-specific exporters
# ----------------------------------------------------------------------

def _scalar_attr(value: Any) -> Tuple[str, str]:
    """Map a Python scalar to (graphml_attr_type, serialised_string)."""
    if value is None:
        return "string", ""
    if isinstance(value, bool):
        return "boolean", "true" if value else "false"
    if isinstance(value, int):
        return "int", str(value)
    if isinstance(value, float):
        return "double", repr(value)
    if isinstance(value, str):
        return "string", value
    # Fall back to a JSON serialisation for lists/dicts so the data
    # round-trips; the GraphML spec doesn't support nested structures
    # natively but Gephi/Cytoscape both accept string-encoded JSON.
    try:
        return "string", json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return "string", str(value)


def _merge_attr_types(
    target: Dict[str, str],
    attrs: Dict[str, Any],
) -> None:
    """Merge inferred GraphML attribute types into ``target``."""
    for k, v in attrs.items():
        attr_type, _ = _scalar_attr(v)
        existing = target.get(k)
        if existing is None:
            target[k] = attr_type
        elif existing != attr_type:
            target[k] = "string"


def _export_graphml(graph: Dict[str, Any]) -> str:
    root = ET.Element("graphml", {
        "xmlns": "http://graphml.graphdrawing.org/xmlns",
    })

    # Collect every attribute name that appears on any node or edge,
    # plus its inferred type. GraphML requires attr declarations up
    # front, keyed by an id that's then referenced in each data cell.
    node_attrs: Dict[str, str] = {}
    edge_attrs: Dict[str, str] = {}
    for node in graph["nodes"]:
        _merge_attr_types(node_attrs, _extra_attrs(node, "id"))
    for edge in graph["edges"]:
        _merge_attr_types(edge_attrs, _extra_attrs(edge, "source", "target"))

    key_ids: Dict[Tuple[str, str], str] = {}
    counter = 0
    for name, attr_type in node_attrs.items():
        key_id = f"n_{counter}"
        counter += 1
        key_ids[("node", name)] = key_id
        ET.SubElement(root, "key", {
            "id": key_id, "for": "node",
            GRAPHML_ATTR_NAME: name, GRAPHML_ATTR_TYPE: attr_type,
        })
    for name, attr_type in edge_attrs.items():
        key_id = f"e_{counter}"
        counter += 1
        key_ids[("edge", name)] = key_id
        ET.SubElement(root, "key", {
            "id": key_id, "for": "edge",
            GRAPHML_ATTR_NAME: name, GRAPHML_ATTR_TYPE: attr_type,
        })

    g = ET.SubElement(root, "graph", {
        "id": "G",
        "edgedefault": "directed" if graph["directed"] else "undirected",
    })
    for node in graph["nodes"]:
        nid = _node_id(node)
        if nid is None:
            continue
        elem = ET.SubElement(g, "node", {"id": nid})
        for k, v in _extra_attrs(node, "id").items():
            _, s = _scalar_attr(v)
            d = ET.SubElement(elem, "data", {"key": key_ids[("node", k)]})
            d.text = s
    for edge in graph["edges"]:
        pair = _edge_endpoints(edge)
        if pair is None:
            continue
        src, tgt = pair
        elem = ET.SubElement(g, "edge", {"source": src, "target": tgt})
        for k, v in _extra_attrs(edge, "source", "target").items():
            _, s = _scalar_attr(v)
            d = ET.SubElement(elem, "data", {"key": key_ids[("edge", k)]})
            d.text = s

    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(
        root, encoding="unicode",
    )


_DOT_SAFE_ID = re.compile(r"^[A-Za-z_]\w*$")


def _dot_quote(value: str) -> str:
    if _DOT_SAFE_ID.match(value):
        return value
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _dot_attrs(attrs: Dict[str, Any]) -> str:
    if not attrs:
        return ""
    parts = []
    for k, v in attrs.items():
        _, s = _scalar_attr(v)
        parts.append(f"{_dot_quote(str(k))}={_dot_quote(s)}")
    return " [" + ", ".join(parts) + "]"


def _export_dot(graph: Dict[str, Any]) -> str:
    header = "digraph" if graph["directed"] else "graph"
    connector = "->" if graph["directed"] else "--"
    lines: List[str] = [f"{header} G {{"]
    for node in graph["nodes"]:
        nid = _node_id(node)
        if nid is None:
            continue
        extra = _extra_attrs(node, "id")
        lines.append(f"  {_dot_quote(nid)}{_dot_attrs(extra)};")
    for edge in graph["edges"]:
        pair = _edge_endpoints(edge)
        if pair is None:
            continue
        src, tgt = pair
        extra = _extra_attrs(edge, "source", "target")
        lines.append(
            f"  {_dot_quote(src)} {connector} {_dot_quote(tgt)}"
            f"{_dot_attrs(extra)};"
        )
    lines.append("}")
    return "\n".join(lines) + "\n"


def _export_cytoscape_json(graph: Dict[str, Any]) -> Dict[str, Any]:
    nodes_out: List[Dict[str, Any]] = []
    edges_out: List[Dict[str, Any]] = []
    for node in graph["nodes"]:
        nid = _node_id(node)
        if nid is None:
            continue
        data = {"id": nid}
        data.update(_extra_attrs(node, "id"))
        nodes_out.append({"data": data, "group": "nodes"})
    for idx, edge in enumerate(graph["edges"]):
        pair = _edge_endpoints(edge)
        if pair is None:
            continue
        src, tgt = pair
        data = {"id": f"e{idx}", "source": src, "target": tgt}
        data.update(_extra_attrs(edge, "source", "target"))
        edges_out.append({"data": data, "group": "edges"})
    return {
        "elements": {"nodes": nodes_out, "edges": edges_out},
        "directed": graph["directed"],
    }


def _collect_csv_fields(
    items: Iterable[Any],
    base_fields: List[str],
    extra_getter,
) -> List[str]:
    fields = list(base_fields)
    for item in items:
        for key in extra_getter(item).keys():
            if key not in fields:
                fields.append(key)
    return fields


def _format_csv_cell(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return value


def _write_csv_rows(rows: Iterable[Dict[str, Any]], fields: List[str]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({f: _format_csv_cell(row.get(f)) for f in fields})
    return buf.getvalue()


def _csv_node_rows(graph: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [
        {"id": _node_id(n), **_extra_attrs(n, "id")}
        for n in graph["nodes"]
        if _node_id(n) is not None
    ]


def _csv_edge_rows(graph: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for edge in graph["edges"]:
        pair = _edge_endpoints(edge)
        if pair is None:
            continue
        src, tgt = pair
        rows.append({"source": src, "target": tgt, **_extra_attrs(edge, "source", "target")})
    return rows


def _export_csv_pair(graph: Dict[str, Any]) -> Dict[str, str]:
    """Two CSV blobs — nodes.csv and edges.csv — with a stable column order."""
    node_fields = _collect_csv_fields(
        graph["nodes"], ["id"], lambda n: _extra_attrs(n, "id"),
    )
    edge_fields = _collect_csv_fields(
        graph["edges"], ["source", "target"],
        lambda e: _extra_attrs(e, "source", "target"),
    )
    return {
        "nodes_csv": _write_csv_rows(_csv_node_rows(graph), node_fields),
        "edges_csv": _write_csv_rows(_csv_edge_rows(graph), edge_fields),
    }


def _export_node_link_json(graph: Dict[str, Any]) -> Dict[str, Any]:
    """Passthrough — returns the normalised node_link_data dict."""
    return {
        "directed": graph["directed"],
        "multigraph": False,
        "graph": graph.get("graph") or {},
        "nodes": [dict(n) for n in graph["nodes"]],
        "links": [dict(e) for e in graph["edges"]],
    }


# ----------------------------------------------------------------------
# Pure export entry point
# ----------------------------------------------------------------------

_EXPORT_META = {
    "graphml":          ("application/xml",  "graph.graphml"),
    "dot":              ("text/vnd.graphviz", "graph.dot"),
    "cytoscape_json":   (MIME_APPLICATION_JSON,  "graph.cytoscape.json"),
    "csv_pair":         (MIME_APPLICATION_JSON,  "graph.csv.json"),
    "node_link_json":   (MIME_APPLICATION_JSON,  "graph.nodelink.json"),
}


def default_graph_export(graph: Any, fmt: Any) -> Dict[str, Any]:
    """Export a node_link_data graph to the requested portable format.

    Returns ``{format, content, content_type, filename, node_count,
    edge_count, skipped_reason}``. ``content`` is a string for
    text formats (graphml, dot) and a dict for JSON-like formats.
    ``skipped_reason`` flags malformed input (``input_missing``) or
    an unknown format (``unknown_format``) and the caller may surface
    that as an HTTP 400.
    """
    fmt_s = str(fmt).strip().lower() if fmt is not None else ""
    if fmt_s not in SUPPORTED_EXPORT_FORMATS:
        return {
            "format": fmt_s or None,
            "content": None,
            "content_type": None,
            "filename": None,
            "node_count": 0,
            "edge_count": 0,
            "skipped_reason": "unknown_format",
            "supported_formats": list(SUPPORTED_EXPORT_FORMATS),
        }
    normalised = _coerce_graph(graph)
    if normalised is None:
        return {
            "format": fmt_s,
            "content": None,
            "content_type": None,
            "filename": None,
            "node_count": 0,
            "edge_count": 0,
            "skipped_reason": "input_missing",
        }

    if fmt_s == "graphml":
        content: Any = _export_graphml(normalised)
    elif fmt_s == "dot":
        content = _export_dot(normalised)
    elif fmt_s == "cytoscape_json":
        content = _export_cytoscape_json(normalised)
    elif fmt_s == "csv_pair":
        content = _export_csv_pair(normalised)
    elif fmt_s == "node_link_json":
        content = _export_node_link_json(normalised)
    else:  # pragma: no cover — guarded by SUPPORTED_EXPORT_FORMATS
        content = None

    content_type, filename = _EXPORT_META[fmt_s]
    return {
        "format": fmt_s,
        "content": content,
        "content_type": content_type,
        "filename": filename,
        "node_count": sum(1 for n in normalised["nodes"] if _node_id(n) is not None),
        "edge_count": sum(1 for e in normalised["edges"] if _edge_endpoints(e) is not None),
        "directed": normalised["directed"],
        "skipped_reason": None,
    }


# ----------------------------------------------------------------------
# Format-specific importers
# ----------------------------------------------------------------------

_GRAPHML_NS = "{http://graphml.graphdrawing.org/xmlns}"


def _graphml_unpack(elem, key_lookup: Dict[str, Dict[str, str]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for data in elem.findall(f"{_GRAPHML_NS}data"):
        kid = data.attrib.get("key")
        if kid is None or kid not in key_lookup:
            continue
        meta = key_lookup[kid]
        out[meta["name"]] = _cast_attr(data.text or "", meta["type"])
    return out


def _cast_attr(raw: str, attr_type: str) -> Any:
    if attr_type == "int":
        try:
            return int(raw)
        except (TypeError, ValueError):
            return raw
    if attr_type == "double":
        try:
            return float(raw)
        except (TypeError, ValueError):
            return raw
    if attr_type == "boolean":
        return raw.strip().lower() in ("1", "true", "yes")
    return raw


def _import_graphml(content: str) -> Dict[str, Any]:
    if not isinstance(content, str) or not content.strip():
        raise ValueError("graphml content must be a non-empty string")
    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        raise ValueError(f"invalid graphml xml: {exc}") from exc

    # Collect key declarations keyed by (domain, attr.name)
    key_lookup: Dict[str, Dict[str, str]] = {}  # id → {"name", "type", "for"}
    for key in root.findall(f"{_GRAPHML_NS}key"):
        kid = key.attrib.get("id")
        if kid is None:
            continue
        key_lookup[kid] = {
            "name": key.attrib.get(GRAPHML_ATTR_NAME, kid),
            "type": key.attrib.get(GRAPHML_ATTR_TYPE, "string"),
            "for": key.attrib.get("for", "node"),
        }

    graph_elem = root.find(f"{_GRAPHML_NS}graph")
    if graph_elem is None:
        raise ValueError("graphml payload has no <graph> element")
    directed = graph_elem.attrib.get("edgedefault", "undirected") == "directed"

    nodes: List[Dict[str, Any]] = []
    for node_elem in graph_elem.findall(f"{_GRAPHML_NS}node"):
        nid = node_elem.attrib.get("id")
        if nid is None:
            continue
        nodes.append({"id": nid, **_graphml_unpack(node_elem, key_lookup)})
    edges: List[Dict[str, Any]] = []
    for edge_elem in graph_elem.findall(f"{_GRAPHML_NS}edge"):
        src = edge_elem.attrib.get("source")
        tgt = edge_elem.attrib.get("target")
        if src is None or tgt is None:
            continue
        edges.append({"source": src, "target": tgt, **_graphml_unpack(edge_elem, key_lookup)})
    return {
        "directed": directed,
        "multigraph": False,
        "graph": {},
        "nodes": nodes,
        "links": edges,
    }


def _flatten_cytoscape_block(
    block: Any,
    required_keys: Iterable[str],
) -> Optional[Dict[str, Any]]:
    if not isinstance(block, dict):
        return None
    data = block.get("data")
    if not isinstance(data, dict):
        return None
    for key in required_keys:
        if data.get(key) in (None, ""):
            return None
    return dict(data)


def _parse_cytoscape_elements(elements: Dict[str, Any]) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    node_blocks = elements.get("nodes") or []
    edge_blocks = elements.get("edges") or []
    nodes: List[Dict[str, Any]] = []
    for block in node_blocks:
        flat = _flatten_cytoscape_block(block, ["id"])
        if flat is not None:
            nodes.append(flat)
    edges: List[Dict[str, Any]] = []
    for block in edge_blocks:
        flat = _flatten_cytoscape_block(block, ["source", "target"])
        if flat is None:
            continue
        flat.pop("id", None)
        edges.append(flat)
    return nodes, edges


def _import_cytoscape_json(payload: Any) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("cytoscape_json payload must be a dict")
    elements = payload.get("elements")
    if not isinstance(elements, dict):
        raise ValueError("cytoscape_json payload requires an 'elements' key")
    nodes, edges = _parse_cytoscape_elements(elements)
    return {
        "directed": bool(payload.get("directed", False)),
        "multigraph": False,
        "graph": {},
        "nodes": nodes,
        "links": edges,
    }


def _import_node_link_json(payload: Any) -> Dict[str, Any]:
    normalised = _coerce_graph(payload)
    if normalised is None:
        raise ValueError("node_link_json payload is not a valid graph")
    return {
        "directed": normalised["directed"],
        "multigraph": False,
        "graph": normalised.get("graph") or {},
        "nodes": [dict(n) for n in normalised["nodes"]],
        "links": [dict(e) for e in normalised["edges"]],
    }


def default_graph_import(content: Any, fmt: Any) -> Dict[str, Any]:
    """Parse a portable graph payload back to node_link_data.

    Returns ``{format, node_link, node_count, edge_count,
    skipped_reason}``. Malformed content raises ``ValueError`` at the
    format-specific parser; callers (the endpoint) convert that to
    HTTP 400.
    """
    fmt_s = str(fmt).strip().lower() if fmt is not None else ""
    if fmt_s not in SUPPORTED_IMPORT_FORMATS:
        return {
            "format": fmt_s or None,
            "node_link": None,
            "node_count": 0,
            "edge_count": 0,
            "skipped_reason": "unknown_format",
            "supported_formats": list(SUPPORTED_IMPORT_FORMATS),
        }
    if fmt_s == "graphml":
        node_link = _import_graphml(content)
    elif fmt_s == "cytoscape_json":
        node_link = _import_cytoscape_json(content)
    elif fmt_s == "node_link_json":
        node_link = _import_node_link_json(content)
    else:  # pragma: no cover
        node_link = None
    return {
        "format": fmt_s,
        "node_link": node_link,
        "node_count": len(node_link["nodes"]) if node_link else 0,
        "edge_count": len(node_link["links"]) if node_link else 0,
        "skipped_reason": None,
    }


# ----------------------------------------------------------------------
# Service layer
# ----------------------------------------------------------------------

class GraphExportService:
    """Export/import graph payloads stored in ``generated_qna``.

    Inline payloads go through the pure functions. The ``export_for_*``
    methods load a stored ``networkx_json`` field from the
    ``generated_qna`` collection, mirroring the lookup pattern in
    ``graph_diff_service`` / ``graph_coverage_service``.
    """

    DEFAULT_COLLECTION = "generated_qna"

    def __init__(self, db=None, collection_name: Optional[str] = None):
        self.collection_name = collection_name or self.DEFAULT_COLLECTION
        if db is None:
            from mongo_db import MongoDB  # type: ignore

            self._db = MongoDB()
        else:
            self._db = db

    def _collection(self):
        return self._db.get_collection(self.collection_name)

    def _load_graph_for(
        self,
        *,
        question_set_id: str,
        topic_name: str,
        user_name: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        query: Dict[str, Any] = {
            "question_set_id": question_set_id,
            "topic_name": topic_name,
        }
        if user_name is not None:
            query["user_name"] = user_name
        doc = self._collection().find_one(query, {"networkx_json": 1, "_id": 0})
        if doc is None:
            return None
        return doc.get("networkx_json")

    # ----- Export -----

    def export_payload(self, graph: Any, fmt: Any) -> Dict[str, Any]:
        return default_graph_export(graph, fmt)

    def export_for_topic(
        self,
        *,
        question_set_id: str,
        topic_name: str,
        fmt: Any,
        user_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        qsid = question_set_id.strip() if isinstance(question_set_id, str) else ""
        topic = topic_name.strip() if isinstance(topic_name, str) else ""
        if not qsid:
            raise ValueError("question_set_id is required")
        if not topic:
            raise ValueError("topic_name is required")
        un = None
        if user_name is not None:
            un_raw = str(user_name).strip()
            if not un_raw:
                raise ValueError("user_name must not be blank when supplied")
            un = un_raw
        graph = self._load_graph_for(
            question_set_id=qsid, topic_name=topic, user_name=un,
        )
        result = default_graph_export(graph, fmt)
        result["question_set_id"] = qsid
        result["topic_name"] = topic
        if un is not None:
            result["user_name"] = un
        if graph is None and result["skipped_reason"] is None:
            result["skipped_reason"] = "input_missing"
        return result

    # ----- Import -----

    def import_payload(self, content: Any, fmt: Any) -> Dict[str, Any]:
        return default_graph_import(content, fmt)
